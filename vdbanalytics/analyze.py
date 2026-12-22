"""Run data-quality, governance and usage checks on one pgvector load."""

from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

import numpy as np
import yaml
from psycopg.errors import UndefinedTable

from .governance import CHECKS as GOVERNANCE_CHECKS, compile_detectors, governance, read_deletions
from .inputs import InputError, timestamp
from .load import connect
from .results import EVIDENCE_LIMIT, finding as _finding, rate as _rate
from .usage import CHECKS as USAGE_CHECKS, ORDER_FIELDS, read_coverage, usage_behavior

TEXT_SQL = """
WITH normalized AS (
    SELECT record_id,
           lower(btrim(regexp_replace(content, '[[:space:]]+', ' ', 'g'))) AS content,
           metadata
    FROM records WHERE load_id = %s AND collection_id = %s
), groups AS (
    SELECT count(*) AS size, min(record_id) AS first_id, max(record_id) AS last_id
    FROM normalized WHERE content <> '' GROUP BY content
), duplicates AS (
    SELECT * FROM groups WHERE size >= %s
)
SELECT count(*),
       count(*) FILTER (WHERE content IS NULL OR content = ''),
       count(*) FILTER (WHERE metadata IS NULL OR metadata = '{}'::jsonb),
       min(record_id) FILTER (WHERE content IS NULL OR content = ''),
       min(record_id) FILTER (WHERE metadata IS NULL OR metadata = '{}'::jsonb),
       count(*) FILTER (WHERE content <> ''),
       (SELECT coalesce(sum(size - 1), 0)::bigint FROM duplicates),
       ARRAY(SELECT ARRAY[first_id, last_id] FROM duplicates ORDER BY first_id LIMIT %s)
FROM normalized
"""


def _read_specs(path):
    """Validate the settings used by the implemented checks before connecting."""
    try:
        with path.open(encoding="utf-8-sig") as stream:
            config = yaml.safe_load(stream)
    except yaml.YAMLError as exc:
        raise InputError("Invalid metrics YAML") from exc

    def number(value, lower, upper=math.inf, integer=False):
        if (type(value) not in (int, float) or not lower <= value <= upper
                or value in (math.inf, -math.inf) or (integer and type(value) is not int)):
            raise ValueError

    def severities(values, *keys):
        if any(values[key] not in ("low", "medium", "high") for key in keys):
            raise ValueError

    try:
        if config["version"] != 1 or config["common"]["timezone"] != "UTC":
            raise ValueError
        specs = config["metrics"]
        missing = specs["missing_fields"]
        broken = specs["broken_vectors"]
        exact = specs["duplicates"]["checks"]["exact_text"]
        near = specs["duplicates"]["checks"]["near_vector"]
        norm = broken["threshold"]["norm_outlier"]
        if any(specs[k]["area"] != "data_quality"
               for k in ("missing_fields", "broken_vectors", "duplicates")):
            raise ValueError
        number(missing["threshold"]["min_count_inclusive"], 1, integer=True)
        number(exact["threshold"]["min_group_size"], 2, integer=True)
        number(exact["severity"]["high_rate_pct_exclusive"], 0, 100)
        number(near["exact_scan"]["max_vectors_per_collection"], 2, integer=True)
        number(near["threshold"]["cosine_min_inclusive"], -1, 1)
        sensitivity = near["threshold"]["sensitivity"]
        if not isinstance(sensitivity, list):
            raise ValueError
        for limit in sensitivity:
            number(limit, -1, 1)
        number(broken["threshold"]["zero_norm"], 0, 0)
        number(norm["min_vectors"], 2, integer=True)
        for key in ("robust_z_factor", "robust_z_abs_min_inclusive", "mad_floor_absolute",
                    "mad_floor_fraction_of_median"):
            number(norm[key], 0)
        if not all(norm[k] > 0 for k in
                   ("robust_z_factor", "robust_z_abs_min_inclusive", "mad_floor_absolute")):
            raise ValueError
        prefix = broken["dimension_validation"]["rejection_reason_prefix"]
        if not isinstance(prefix, str) or not prefix:
            raise ValueError
        severities(missing["severity"], "missing_text", "missing_metadata")
        severities(broken["severity"], "missing", "zero_norm", "norm_outlier", "wrong_dimension")
        for key in ("declared_dimension", "inferred_dimension"):
            number(broken["confidence"][key], 0, 1)
        severities(exact["severity"], "default")
        severities(near["severity"], "default")
        pii = specs["pii_in_text"]
        lineage = specs["age_and_staleness"]["checks"]
        exposure = specs["sensitive_exposure"]
        if any(specs[k]["area"] != "governance" for k in GOVERNANCE_CHECKS):
            raise ValueError
        compile_detectors(pii)
        number(pii["threshold"]["min_matches_per_record_per_type_inclusive"], 1, integer=True)
        number(lineage["age"]["threshold"]["max_age_days"], 0)
        source = lineage["source_staleness"]
        number(source["threshold"]["min_verified_discrepancies_inclusive"], 1, integer=True)
        states = source["parameters"]
        for key in ("deleted_statuses", "current_statuses"):
            if not isinstance(states[key], list) or any(
                not isinstance(state, str) or not state or state != state.strip().lower()
                for state in states[key]
            ):
                raise ValueError
        if set(states["deleted_statuses"]) & set(states["current_statuses"]):
            raise ValueError
        operations = exposure["parameters"]["retrieval_operations"]
        if (not isinstance(operations, list) or not operations
                or any(operation not in ("query", "fetch") for operation in operations)):
            raise ValueError
        number(exposure["threshold"]["min_exposure_events_inclusive"], 1, integer=True)
        for check in (pii, lineage["age"], exposure):
            severities(check["severity"], "default")
        severities(source["severity"], "source_deleted", "version_mismatch")
        number(pii["confidence"]["pattern_match"], 0, 1)
        for key in ("complete_match", "partial_match_only"):
            number(exposure["confidence"][key], 0, 1)
        actor = specs["actor_deviation"]
        unused = specs["unused_records_and_collections"]
        if any(specs[key]["area"] != "usage_behavior" for key in USAGE_CHECKS):
            raise ValueError
        baseline, params = actor["baseline"], actor["parameters"]
        for key in ("min_own_days", "min_peer_actor_days", "min_distinct_peers"):
            number(baseline[key], 1, integer=True)
        number(params["robust_z_factor"], 0)
        number(params["median_floor_fraction"], 0)
        if params["robust_z_factor"] == 0:
            raise ValueError
        for key in ("query_count", "active_hour_count", "distinct_collection_count", "operation_share",
                    "total_records_returned", "records_returned_per_query"):
            floor = params["absolute_mad_floors"][key]
            number(floor, 0)
            if floor == 0:
                raise ValueError
        for key in ("event_count_mad_floor", "distinct_actor_count_mad_floor"):
            floor = params["collection_context"][key]
            number(floor, 0)
            if floor == 0:
                raise ValueError
        for key in ("count_direction", "operation_share_direction"):
            if params[key] not in ("positive", "absolute"):
                raise ValueError
        number(params["min_operation_share_events"], 1, integer=True)
        for key in ("own", "peer"):
            number(params["reference_weights"][key], 0, 1)
            if params["reference_weights"][key] == 0:
                raise ValueError
        number(params["contribution_clip"]["min"], 0, 0)
        cap = params["contribution_clip"]["max"]
        number(cap, 0)
        bands = actor["threshold"]["severity_min_inclusive"]
        for key in ("low", "medium", "high"):
            number(bands[key], 0, cap)
        if not 0 < bands["low"] < bands["medium"] < bands["high"]:
            raise ValueError
        specials = params["special_features"]
        number(specials["unusual_hour"]["full_share_contribution"], 0)
        number(specials["first_observed_collection_access"]["score_if_observed"], 0)
        accounts = params["service_accounts"]
        if (not isinstance(accounts, list)
                or any(not isinstance(account, str) or not account or account != account.strip()
                       for account in accounts)):
            raise ValueError
        order = params["risk_ranking"]["tie_break_order"]
        if not isinstance(order, list) or sorted(order) != sorted(ORDER_FIELDS):
            raise ValueError
        confidence = actor["confidence_parameters"]
        for key in ("own_history_base", "peer_only_base", "history_bonus_max", "agreement_bonus_max"):
            number(confidence[key], 0, 1)
        for key in ("history_days_for_full_bonus", "supporting_features_for_full_bonus"):
            number(confidence[key], 1, integer=True)
        if confidence["peer_only_base"] >= confidence["own_history_base"]:
            raise ValueError
        number(unused["threshold"]["observed_access_count"], 0, 0)
        severities(unused["severity"], "default")
    except (KeyError, TypeError, ValueError, re.error) as exc:
        raise InputError("Invalid or missing analysis settings in metrics YAML") from exc
    return specs


def _text_checks(conn, run_id, collection, specs, metrics, findings):
    missing = specs["missing_fields"]
    exact = specs["duplicates"]["checks"]["exact_text"]
    group_size = exact["threshold"]["min_group_size"]
    n, no_text, no_meta, text_id, meta_id, text_n, duplicates, sample = conn.execute(
        TEXT_SQL, (run_id, collection, group_size, EVIDENCE_LIMIT)
    ).fetchone()
    for key, count, example, label in [
        ("missing_text", no_text, text_id, "text"),
        ("missing_metadata", no_meta, meta_id, "metadata"),
    ]:
        metrics[key] = _rate(count, n)
        if count >= missing["threshold"]["min_count_inclusive"]:
            _finding(findings, collection, key, count, 0, missing["severity"][key], [example],
                     f"{count} of {n} stored records have missing or empty {label}.")
    rate = metrics["exact_duplicates"] = _rate(duplicates, text_n)
    if duplicates:
        severity = exact["severity"]
        high = rate["value"] > severity["high_rate_pct_exclusive"]
        _finding(findings, collection, "exact_duplicates", duplicates, 0,
                 "high" if high else severity["default"], sample,
                 f"{duplicates} of {text_n} text-bearing records are redundant copies in "
                 f"normalized text groups of at least {group_size} records.")
    return n


def _stored_vector_checks(collection, stats, declared, spec, metrics, findings):
    """stats contains record ID, vector dimension and pgvector L2 norm."""
    missing = [record_id for record_id, _, norm in stats if norm is None]
    nonnull = len(stats) - len(missing)
    zero_at = spec["threshold"]["zero_norm"]
    zeros = [record_id for record_id, _, norm in stats if norm == zero_at]
    for key, ids, denominator, label in [
        ("missing", missing, len(stats), "have no embedding"),
        ("zero_norm", zeros, nonnull, "have zero L2 norm"),
    ]:
        name = f"vector_{key}"
        metrics[name] = _rate(len(ids), denominator)
        if ids:
            _finding(findings, collection, name, len(ids), 0, spec["severity"][key],
                     ids[:EVIDENCE_LIMIT], f"{len(ids)} of {denominator} eligible records {label}.")

    reference = declared
    if reference is None:
        modes = Counter(dim for _, dim, norm in stats if norm is not None).most_common(2)
        if modes and (len(modes) == 1 or modes[0][1] > modes[1][1]):
            reference = modes[0][0]
    eligible = [(record_id, norm) for record_id, dim, norm in stats
                if dim == reference and norm is not None and norm > zero_at]
    policy = spec["threshold"]["norm_outlier"]
    cutoff = policy["robust_z_abs_min_inclusive"]
    outliers = []
    if reference is None:
        rate = _rate(None, 0, "No declared dimension or unique modal dimension.")
    elif len(eligible) < policy["min_vectors"]:
        rate = _rate(None, len(eligible), f"Need at least {policy['min_vectors']} comparable vectors.")
    else:
        center = median(norm for _, norm in eligible)
        mad = median(abs(norm - center) for _, norm in eligible)
        scale = max(mad, policy["mad_floor_absolute"], policy["mad_floor_fraction_of_median"] * center)
        for record_id, norm in eligible:
            z = policy["robust_z_factor"] * (norm - center) / scale
            if abs(z) >= cutoff:
                outliers.append({"record_id": record_id, "norm": norm, "robust_z": z})
        rate = _rate(len(outliers), len(eligible))
        rate.update(median_norm=center, mad=mad, scale_used=scale)
        if outliers:
            confidence_key = "declared_dimension" if declared is not None else "inferred_dimension"
            _finding(findings, collection, "vector_norm_outlier", len(outliers),
                     f"Absolute robust z-score below {cutoff:g}", spec["severity"]["norm_outlier"],
                     outliers[:EVIDENCE_LIMIT],
                     f"{len(outliers)} of {len(eligible)} comparable vectors reached the cutoff. "
                     f"Median norm {center:.4g}, MAD {mad:.4g}, scale used {scale:.4g}.",
                     confidence=spec["confidence"][confidence_key])
    metrics["vector_norm_outlier"] = rate
    rate.update(reference_dimension=reference,
                dimension_source="declared" if declared is not None else
                "modal" if reference is not None else "unavailable")
    affected = set(missing) | set(zeros) | {item["record_id"] for item in outliers}
    metrics["stored_vector_defects"] = _rate(len(affected), len(stats))
    if "reason" in rate:
        metrics["stored_vector_defects"].update(status="partial", reason=rate["reason"])


def _cosine_pairs(groups, thresholds):
    """Count unordered qualifying pairs and the distinct records they touch."""
    pairs = dict.fromkeys(thresholds, 0)
    counts = dict.fromkeys(thresholds, 0)
    evidence = {limit: [] for limit in thresholds}
    block_size = 128
    for group in groups.values():
        records = {limit: set() for limit in thresholds}
        ids, embeddings = zip(*group)
        unit = np.asarray(embeddings, dtype=np.float32).astype(np.float64)
        unit /= np.linalg.norm(unit, axis=1, keepdims=True)
        for start in range(0, len(ids), block_size):
            stop = min(start + block_size, len(ids))
            scores = unit[start:stop] @ unit[start:].T
            np.clip(scores, -1, 1, out=scores)
            # Drop self-pairs and the mirrored half of the diagonal block.
            rows, cols = np.tril_indices(stop - start)
            scores[rows, cols] = -np.inf
            for limit in thresholds:
                left, right = np.nonzero(scores >= limit)
                pairs[limit] += len(left)
                records[limit].update(start + int(i) for i in np.unique(left))
                records[limit].update(start + int(i) for i in np.unique(right))
                remaining = EVIDENCE_LIMIT - len(evidence[limit])
                for i, j in zip(left[:remaining], right[:remaining]):
                    evidence[limit].append({"record_ids": [ids[start + i], ids[start + j]],
                                            "cosine_similarity": float(scores[i, j])})
        for limit in thresholds:
            counts[limit] += len(records[limit])
    return pairs, counts, evidence


def _near_duplicates(conn, run_id, collection, stats, spec, metrics, findings):
    counts = Counter(dim for _, dim, norm in stats if norm is not None and norm > 0)
    dimensions = [dim for dim, count in counts.items() if count >= 2]
    eligible = sum(counts[dim] for dim in dimensions)
    cap = spec["exact_scan"]["max_vectors_per_collection"]
    if eligible < 2 or eligible > cap:
        reason = (f"Exact-scan cap is {cap} comparable vectors." if eligible > cap
                  else "No two nonzero vectors share a dimension.")
        metrics["near_duplicates"] = _rate(None, eligible, reason)
        return
    rows = conn.execute(
        "SELECT record_id, vector_dims(embedding), embedding::text FROM records "
        "WHERE load_id = %s AND collection_id = %s AND vector_norm(embedding) > 0 "
        "AND vector_dims(embedding) = ANY(%s::integer[]) ORDER BY record_id",
        (run_id, collection, dimensions),
    )
    groups = defaultdict(list)
    for record_id, dim, raw in rows:
        groups[dim].append((record_id, json.loads(raw)))
    cutoff = spec["threshold"]["cosine_min_inclusive"]
    thresholds = sorted({cutoff, *spec["threshold"]["sensitivity"]})
    pairs, counts, evidence = _cosine_pairs(groups, thresholds)
    rate = metrics["near_duplicates"] = _rate(counts[cutoff], eligible)
    rate.update(cosine_threshold=cutoff, pair_count=pairs[cutoff],
                sensitivity=[{"cosine_threshold": limit, **_rate(counts[limit], eligible),
                              "pair_count": pairs[limit]}
                             for limit in sorted(set(spec["threshold"]["sensitivity"]))])
    if counts[cutoff]:
        _finding(findings, collection, "near_duplicates", counts[cutoff],
                 f"Cosine similarity below {cutoff:g}", spec["severity"]["default"],
                 evidence[cutoff],
                 f"{counts[cutoff]} of {eligible} comparable vectors have a neighbor at cosine "
                 f"similarity ≥ {cutoff:g}, across {pairs[cutoff]} unordered pairs.")


def _score(conn, specs, run_id, as_of, age_days, deletions, coverage):
    try:
        run = conn.execute(
            "SELECT run_id, record_count, rejected_count, event_count FROM load_runs "
            "WHERE %s::text IS NULL OR run_id = %s ORDER BY loaded_at DESC, run_id DESC LIMIT 1",
            (run_id, run_id),
        ).fetchone()
    except UndefinedTable as exc:
        raise InputError("No completed loads. Run load before analyze.") from exc
    if run is None:
        raise InputError("No matching completed load.")
    run_id, expected_records, rejected, expected_events = run
    findings, collections = [], {}
    rows = conn.execute(
        "SELECT collection_id, expected_dimension FROM load_collections "
        "WHERE run_id = %s ORDER BY collection_id",
        (run_id,),
    ).fetchall()
    for collection, dimension in rows:
        metrics = {}
        record_count = _text_checks(conn, run_id, collection, specs, metrics, findings)
        stats = conn.execute(
            "SELECT record_id, vector_dims(embedding), vector_norm(embedding) FROM records "
            "WHERE load_id = %s AND collection_id = %s ORDER BY record_id",
            (run_id, collection),
        ).fetchall()
        _stored_vector_checks(collection, stats, dimension, specs["broken_vectors"], metrics, findings)
        _near_duplicates(conn, run_id, collection, stats,
                         specs["duplicates"]["checks"]["near_vector"], metrics, findings)
        collections[collection] = {"record_count": record_count, "metrics": metrics}
    if sum(item["record_count"] for item in collections.values()) != expected_records:
        raise InputError("This load no longer has its original records. Select a newer load.")

    prefix = specs["broken_vectors"]["dimension_validation"]["rejection_reason_prefix"]
    wrong, conflicts, rejected_events = conn.execute(
        "SELECT count(*) FILTER (WHERE input_kind = 'records' AND starts_with(reason, %s)), "
        "count(*) FILTER (WHERE input_kind = 'records' AND "
        "starts_with(reason, 'expected_dimension conflicts')), "
        "count(*) FILTER (WHERE input_kind = 'events') FROM load_rejections WHERE run_id = %s",
        (prefix, run_id),
    ).fetchone()
    governance_score = governance(conn, run_id, collections, specs, findings, as_of, age_days,
                                  deletions, expected_events)
    ranking, usage_score = usage_behavior(conn, run_id, collections, specs, governance_score,
                                         findings, coverage, rejected_events)
    return findings, {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "run_id": run_id, "collections": collections, "actor_risk_ranking": ranking,
        "load_rejections": {"count": rejected, "wrong_dimension": wrong,
                            "dimension_declaration_conflicts": conflicts},
        "governance": governance_score,
        "usage_behavior": usage_score,
        "unavailable_metrics": {k: "Check is outside the analysis currently implemented."
                                for k in specs if k not in
                                ("missing_fields", "broken_vectors", "duplicates",
                                 *GOVERNANCE_CHECKS, *USAGE_CHECKS)},
    }


def analyze(metrics_path: Path, out: Path, run_id: str | None = None, *,
            as_of: str | None = None, stale_days: float | None = None,
            source_deletions: Path | None = None, log_coverage: Path | None = None) -> dict:
    specs = _read_specs(metrics_path)
    assessment_time = timestamp(as_of, "as_of") if as_of is not None else datetime.now(timezone.utc)
    age_days = (specs["age_and_staleness"]["checks"]["age"]["threshold"]["max_age_days"]
                if stale_days is None else stale_days)
    if not math.isfinite(age_days) or age_days < 0:
        raise InputError("--stale-days must be a non-negative finite number.")
    deletions = read_deletions(source_deletions)
    coverage = read_coverage(log_coverage)
    with connect() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        findings, scorecard = _score(conn, specs, run_id, assessment_time, age_days, deletions, coverage)
    out.mkdir(parents=True, exist_ok=True)
    targets = [out / "findings.jsonl", out / "scorecard.json"]
    inputs = [path for path in (metrics_path, source_deletions, log_coverage) if path is not None]
    for target in targets:
        if target.is_symlink() or (target.exists() and
                                   (not target.is_file() or any(target.samefile(p) for p in inputs))):
            raise InputError(f"Invalid output file: {target}")
    with TemporaryDirectory(dir=out) as directory, ExitStack() as rollback:
        stage = Path(directory)
        with (stage / targets[0].name).open("w", encoding="utf-8") as stream:
            for finding in findings:
                stream.write(json.dumps(finding, allow_nan=False) + "\n")
        (stage / targets[1].name).write_text(
            json.dumps(scorecard, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
        for target in targets:
            if target.exists():
                backup = target.replace(stage / (target.name + ".bak"))
                rollback.callback(backup.replace, target)
            staged = stage / target.name
            staged.replace(target)
            rollback.callback(target.replace, staged)
        rollback.pop_all()
    return {"run_id": scorecard["run_id"], "findings": len(findings),
            "findings_path": str(targets[0]), "scorecard_path": str(targets[1])}

"""Shared scorecard and finding formats."""

EVIDENCE_LIMIT = 5


def rate(count, denominator, reason=None, *, unit="% of eligible records"):
    metric = {"count": count, "denominator": denominator, "unit": unit,
              "value": 100 * count / denominator if denominator and reason is None else None}
    if reason is not None or denominator == 0:
        metric.update(status="unavailable", reason=reason or "No eligible records.")
    return metric


def finding(findings, entity_id, check, observed, expected, severity, evidence, explanation,
            confidence=1.0, *, area="data_quality", entity_type="collection"):
    prefix = {"data_quality": "DQ", "governance": "GOV", "usage_behavior": "UB"}[area]
    findings.append({
        "finding_id": f"{prefix}-{len(findings) + 1:04d}", "area": area, "check": check,
        "entity_type": entity_type, "entity_id": entity_id,
        "observed_value": observed, "expected_value": expected,
        "severity": severity, "confidence": confidence, "evidence": evidence,
        "explanation": explanation,
    })

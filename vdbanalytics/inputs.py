"""Validate the provisional JSONL input contract before database writes."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

import yaml


RECORD_FIELDS = {"record_id", "collection", "text", "embedding"}
EVENT_FIELDS = {"timestamp", "actor", "collection", "operation"}
RECORD_OPTIONAL = {
    "metadata", "created_at", "updated_at", "expected_dimension",
    "source_id", "source_status", "source_version", "indexed_source_version",
}
EVENT_OPTIONAL = {
    "event_id", "records_returned", "returned_ids", "on_behalf_of", "actor_type",
}


class InputError(ValueError):
    """An input file cannot be interpreted under the documented contract."""


def _reject_non_json_number(value: str) -> None:
    raise ValueError(f"non-standard JSON number {value}")


@dataclass(frozen=True)
class InputRow:
    line: int
    value: dict[str, Any] | None
    error: str | None = None


def load_mapping(path: Path | None) -> dict[str, dict[str, str]]:
    """Mapping keys are canonical names; values are incoming field names."""
    if path is None:
        return {"records": {}, "events": {}}
    try:
        with path.open(encoding="utf-8") as stream:
            mapping = yaml.safe_load(stream)
    except yaml.YAMLError as exc:
        raise InputError("Invalid YAML in mapping file") from exc
    if mapping is None:
        mapping = {}
    if not isinstance(mapping, dict):
        raise InputError("Mapping file must contain a YAML object")
    result: dict[str, dict[str, str]] = {}
    for section, allowed in (("records", RECORD_FIELDS | RECORD_OPTIONAL),
                             ("events", EVENT_FIELDS | EVENT_OPTIONAL)):
        entry = mapping.get(section, {})
        if not isinstance(entry, dict):
            raise InputError(f"Mapping section '{section}' must be an object")
        unknown = set(entry) - allowed
        if unknown:
            raise InputError(f"Unknown {section} mapping keys: {', '.join(sorted(unknown))}")
        if any(not isinstance(value, str) or not value for value in entry.values()):
            raise InputError(f"{section} mapping values must be non-empty field names")
        if len({entry.get(name, name) for name in allowed}) != len(allowed):
            raise InputError(f"{section} mapping maps multiple fields to one source field")
        result[section] = entry
    return result


def iter_jsonl(path: Path, required: set[str], mapping: dict[str, str]) -> Iterator[InputRow]:
    """Stop on a missing initial schema and reject malformed later rows individually."""
    saw_object = False
    with path.open(encoding="utf-8-sig") as stream:
        for line_number, raw in enumerate(stream, 1):
            if not raw.strip():
                continue
            try:
                value = json.loads(raw, parse_constant=_reject_non_json_number)
            except (json.JSONDecodeError, ValueError) as exc:
                yield InputRow(line_number, None, f"invalid JSON: {exc}")
                continue
            if not isinstance(value, dict):
                yield InputRow(line_number, None, "JSONL row must be an object")
                continue
            missing = sorted(field for field in required
                             if mapping.get(field, field) not in value)
            if missing:
                reason = "missing required column(s): " + ", ".join(missing)
                if not saw_object:
                    raise InputError(f"{path}:{line_number} {reason}; use --mapping "
                                     "if the source uses different names")
                yield InputRow(line_number, None, reason)
                continue
            saw_object = True
            yield InputRow(line_number, {
                canonical: value.get(mapping.get(canonical, canonical))
                for canonical in required | RECORD_OPTIONAL | EVENT_OPTIONAL
                if mapping.get(canonical, canonical) in value
            })
    if not saw_object:
        raise InputError(f"{path} has no JSON objects")


def nonempty_string(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InputError(f"{field} must be a non-empty string")
    return value.strip()


def timestamp(value: Any, field: str) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise InputError(f"{field} must be an ISO 8601 timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise InputError(f"{field} must be an ISO 8601 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise InputError(f"{field} must include a timezone")
    return parsed.astimezone(timezone.utc)


def embedding(value: Any) -> list[float] | None:
    if value is None:
        return None
    if not isinstance(value, list) or not value:
        raise InputError("embedding must be a non-empty array or null")
    if len(value) > 16000:
        raise InputError("embedding exceeds pgvector's 16000-dimension limit")
    result = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise InputError("embedding elements must be finite numbers")
        # Compare before conversion, since a large JSON integer can overflow float().
        if not abs(item) <= 3.4028234663852886e38:
            raise InputError("embedding elements must be finite and fit in float32")
        result.append(float(item))
    return result


def record(value: dict[str, Any]) -> dict[str, Any]:
    collection = nonempty_string(value.get("collection"), "collection")
    record_id = nonempty_string(value.get("record_id"), "record_id")
    text_value = value.get("text")
    if text_value is not None and not isinstance(text_value, str):
        raise InputError("text must be a string or null")
    vector = embedding(value.get("embedding"))
    metadata = value.get("metadata")
    if metadata is None:
        metadata = {}
    if not isinstance(metadata, dict):
        raise InputError("metadata must be an object")
    for key in ("source_id", "source_status", "source_version", "indexed_source_version"):
        if value.get(key) is not None and not isinstance(value[key], str):
            raise InputError(f"{key} must be a string or null")
    dimension = value.get("expected_dimension")
    if dimension is not None and (isinstance(dimension, bool)
                                  or not isinstance(dimension, int)
                                  or not 1 <= dimension <= 16000):
        raise InputError("expected_dimension must be between 1 and 16000")
    return {
        "collection": collection, "record_id": record_id, "text": text_value,
        "embedding": vector, "metadata": metadata,
        "expected_dimension": dimension,
        "created_at": timestamp(value.get("created_at"), "created_at"),
        "updated_at": timestamp(value.get("updated_at"), "updated_at"),
        **{key: value.get(key) for key in (
            "source_id", "source_status", "source_version", "indexed_source_version"
        )},
    }


def event(value: dict[str, Any], line: int, file_id: str = "input") -> dict[str, Any]:
    occurred_at = timestamp(value.get("timestamp"), "timestamp")
    if occurred_at is None:
        raise InputError("timestamp is required")
    returned = value.get("records_returned")
    if returned is not None and (isinstance(returned, bool)
                                 or not isinstance(returned, int)
                                 or not 0 <= returned <= 2147483647):
        raise InputError("records_returned must be between 0 and 2147483647")
    returned_ids = value.get("returned_ids")
    if returned_ids is not None and (not isinstance(returned_ids, list)
                                     or any(not isinstance(item, str) for item in returned_ids)):
        raise InputError("returned_ids must be an array of record IDs")
    if value.get("on_behalf_of") is not None and not isinstance(value["on_behalf_of"], str):
        raise InputError("on_behalf_of must be a string or null")
    operation = nonempty_string(value.get("operation"), "operation").lower()
    if operation not in {"query", "fetch", "upsert", "delete"}:
        raise InputError("operation must be query, fetch, upsert or delete")
    actor_type = value.get("actor_type")
    if actor_type is not None:
        actor_type = nonempty_string(actor_type, "actor_type").lower()
        if actor_type not in {"service", "user"}:
            raise InputError("actor_type must be service or user")
    source_event_id = value.get("event_id")
    if source_event_id is not None and (not isinstance(source_event_id, str)
                                        or not source_event_id.strip()):
        raise InputError("event_id must be a non-empty string")
    # Escape the reserved prefix so even a supplied fallback lookalike stays distinct.
    if source_event_id is None:
        event_id = f"@line:{file_id}:{line}"
    elif source_event_id.startswith("@"):
        event_id = "@id:" + source_event_id
    else:
        event_id = source_event_id
    return {
        "event_id": event_id,
        "occurred_at": occurred_at,
        "actor_id": nonempty_string(value.get("actor"), "actor"),
        "collection": nonempty_string(value.get("collection"), "collection"),
        "operation": operation,
        "records_returned": returned,
        "returned_ids": returned_ids,
        "end_user_id": value.get("on_behalf_of"),
        "actor_type": actor_type,
        "source_line": line,
    }

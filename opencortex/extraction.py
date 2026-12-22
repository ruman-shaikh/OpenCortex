"""Deterministic extraction of evidence-backed assertions from journal snapshots."""

from dataclasses import dataclass
from datetime import date, datetime, time, timezone
import json
import re

from .journal import Change
from .knowledge import (
    ConstructionBatch, EvidenceRef, GraphFact, SourceRecord, build_graph,
    cell_evidence, span_evidence,
)


def instant(value: str | datetime) -> str:
    """Canonical UTC timestamps sort chronologically in SQLite."""
    if isinstance(value, str):
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            value = datetime.combine(date.fromisoformat(value), time.min, timezone.utc)
        else:
            value = datetime.fromisoformat(value)
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Use YYYY-MM-DD or a timestamp with a UTC offset")
    try:
        return value.astimezone(timezone.utc).isoformat(timespec="microseconds")
    except OverflowError as exc:
        raise ValueError("Timestamp outside supported UTC range") from exc


@dataclass(frozen=True)
class Record:
    subject: str
    valid_from: str
    valid_to: str | None
    facts: list[GraphFact]


def _rows(source: SourceRecord):
    if source.source_type == "json" and isinstance(source.metadata.get("json_payload"), dict):
        # The JSON loader stores a single object as canonical, compact JSON.
        payload = source.metadata["json_payload"]
        text = source.content or ""
        if json.loads(text) != payload:
            raise ValueError("JSON payload disagrees with source text")
        refs = {}
        start = 1  # Skip the opening brace of the canonical snapshot.
        for key in sorted(payload):
            entry = json.dumps(
                {key: payload[key]}, sort_keys=True, ensure_ascii=False, separators=(",", ":")
            )[1:-1]
            end = start + len(entry)
            refs[key] = span_evidence(source, start=start, end=end, text=entry)
            start = end + 1
        yield payload, refs
    elif source.source_type in {"text", "markdown", "email"}:
        # Only explicit labelled fields. Preserve Python character offsets.
        row, refs = {}, {}
        for match in re.finditer(r"^([A-Za-z][\w.-]*)[ \t]*:[ \t]*([^\r\n]+)", source.content or "", re.M):
            key, value = match[1], match[2].rstrip()
            if key in row:
                raise ValueError(f"Repeated field {key!r} in one document")
            if value:
                row[key] = value
                start = match.start(2)
                refs[key] = span_evidence(source, start=start, end=start + len(value), text=value)
        if row:
            yield row, refs
    else:
        for index, row in enumerate(source.records):
            yield row, {
                key: cell_evidence(source, row_index=index, column=key, value=value)
                for key, value in row.items()
            }


def _subject(event: Change, row: dict, index: int) -> str:
    shared = row.get("identity_key")
    if shared not in (None, ""):
        if not isinstance(shared, str) or not re.fullmatch(r"[^:\s]+:\S+", shared):
            raise ValueError("Use a namespaced identity_key such as project:17")
        return "ref:" + shared
    identifier = row.get("id")
    if identifier in (None, ""):
        local = ["position", index]
    elif type(identifier) in (int, str):
        local = ["id", identifier]
    else:
        raise ValueError("Expected a string or integer id")
    return "local:" + json.dumps([event.source, event.key, *local], separators=(",", ":"))


def _target(value) -> tuple[str, dict]:
    if isinstance(value, dict) and set(value) == {"$ref"}:
        key = value["$ref"]
        if not isinstance(key, str) or not re.fullmatch(r"[^:\s]+:\S+", key):
            raise ValueError("Expected a namespaced $ref")
        return "ref:" + key, {"rdf_object_type": "iri"}
    text = value if isinstance(value, str) else json.dumps(
        value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )
    return text, {"rdf_object_type": "literal", "rdf_datatype": type(value).__name__}


def extract(event: Change, *, rows=_rows, technique="explicit_fields") -> list[Record]:
    """Extract a complete document or table snapshot. Reject ambiguous row identity."""
    source = event.snapshot
    if source is None:
        return []
    observed = instant(event.observed_at)
    captured = datetime.fromisoformat(observed)
    records = []
    seen = set()
    for index, (row, refs) in enumerate(rows(source)):
        subject = _subject(event, row, index)
        if subject in seen:
            raise ValueError("Duplicate subject in one snapshot")
        seen.add(subject)
        start = instant(observed if row.get("valid_from") in (None, "") else row["valid_from"])
        end = None if row.get("valid_to") in (None, "") else instant(row["valid_to"])
        if end is not None and end <= start:
            raise ValueError("valid_to must follow valid_from")
        facts = []
        for field, value in row.items():
            if not field.strip():
                raise ValueError("Empty field name")
            if field in {"valid_from", "valid_to", "identity_key"} or value in ("", None):
                continue
            target, properties = _target(value)
            # Cite the identifier and dates alongside each value.
            support: dict[str, EvidenceRef] = {}
            for key in (field, "identity_key", "id", "valid_from", "valid_to"):
                if key in refs:
                    ref = refs[key]
                    support[ref.evidence_id] = ref.model_copy(update={"created_at": captured})
            fact = GraphFact.build(
                subject=subject, predicate=field, object=target,
                properties=properties, evidence=list(support.values()),
                extractor_name="opencortex.fields.v1", technique=technique,
                provenance_metadata={"collection": event.source, "key": event.key,
                                     "sequence": event.sequence, "effective_from": start,
                                     "effective_to": end, "recorded_at": observed},
                validation_status="valid",
            )
            facts.append(fact.model_copy(update={"created_at": captured}))
        records.append(Record(subject, start, end, facts))

    # Only persist assertions that pass the same checks as manually mapped data.
    build_graph(ConstructionBatch(
        source_records=[source], facts=[fact for record in records for fact in record.facts],
    ))
    return records

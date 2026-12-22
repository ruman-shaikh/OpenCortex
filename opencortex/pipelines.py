"""Profile a single connector snapshot and select an evidence-preserving pipeline."""

from collections.abc import Callable
from dataclasses import dataclass
import re

from ._vendor.knowledge_graphs.profiling import DatasetProfiler
from .extraction import Record, _rows, extract
from .journal import Change
from .knowledge import ConstructionBatch, SourceRecord, build_graph, span_evidence


@dataclass(frozen=True)
class Profile:
    kind: str
    rows: int
    nestedness: float
    text_density: float
    structuredness: float


def profile(source: SourceRecord) -> Profile:
    rows = source.records
    payload = source.metadata.get("json_payload")
    if isinstance(payload, dict):
        rows = [payload]
    text = source.content or ""
    types = {source.source_type}
    nested = DatasetProfiler._nestedness(rows, text)
    density = DatasetProfiler._text_density(rows, text)
    structure = DatasetProfiler._structuredness(rows, types)
    kind = DatasetProfiler._data_type(structure, density, nested, types)
    return Profile(kind, len(rows), nested, density, structure)


def _lines(source):
    # Keep labelled fields and capture previously invisible prose as quoted lines.
    row, refs = next(_rows(source), ({}, {}))
    line = 0
    for match in re.finditer(r"[^\r\n]+", source.content or ""):
        text = match[0]
        if not text.strip() or re.match(r"^[A-Za-z][\w.-]*:", text):
            continue
        line += 1
        key = f"line {line}"
        row[key] = text
        refs[key] = span_evidence(source, start=match.start(), end=match.end(), text=text)
    yield row, refs


def _leaves(value, path):
    if isinstance(value, dict) and value and set(value) != {"$ref"}:
        for key, child in value.items():
            yield from _leaves(child, f"{path}.{key}")
    elif isinstance(value, list) and value:
        for i, child in enumerate(value):
            yield from _leaves(child, f"{path}[{i}]")
    else:
        yield path, value


def _nested(source):
    for row, refs in _rows(source):
        fields, support = {}, {}
        for field, value in row.items():
            for path, leaf in _leaves(value, field):
                if path in fields:
                    raise ValueError(f"Ambiguous nested path {path}")
                fields[path], support[path] = leaf, refs[field]
        yield fields, support


Extractor = Callable[[Change], list[Record]]


class Router:
    def __init__(self, overrides: dict[str, Extractor] | None = None):
        self.overrides = overrides or {}

    def __call__(self, event: Change) -> list[Record]:
        source = event.snapshot
        if source is None:
            return []
        if event.source in self.overrides:
            records = self.overrides[event.source](event)
            facts = [fact for record in records for fact in record.facts]
            for record in records:
                for fact in record.facts:
                    meta = fact.provenance_metadata
                    if (not fact.evidence or fact.subject != record.subject
                            or meta.get("collection") != event.source or meta.get("key") != event.key
                            or meta.get("sequence") != event.sequence):
                        raise ValueError("Custom fact lacks matching evidence or provenance")
            build_graph(ConstructionBatch(source_records=[source], facts=facts))
            return records
        info = profile(source)
        if info.nestedness and info.rows:
            return extract(event, rows=_nested, technique="nested_paths")
        if info.kind == "unstructured" and source.source_type in {"text", "markdown", "email"}:
            return extract(event, rows=_lines, technique="document_lines")
        return extract(event)

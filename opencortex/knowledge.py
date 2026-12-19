"""Public API for loading source snapshots and building traceable graphs.

The adapted graph components come from Swaroop Kaza's knowledge_graphs.
See THIRD_PARTY.md for the upstream files, exact excerpts and licence.
"""

from dataclasses import dataclass
from pathlib import Path

from ._vendor.knowledge_graphs.claim import Claim, DocumentRef, Evidence, EvidenceKind, TextSpan
from ._vendor.knowledge_graphs.csv_loader import CsvLoader
from ._vendor.knowledge_graphs.email_loader import EmailLoader
from ._vendor.knowledge_graphs.evidence import cell_evidence, row_evidence, span_evidence
from ._vendor.knowledge_graphs.evidence_graph import EvidenceGraphBuilder
from ._vendor.knowledge_graphs.exact import ExactKeyEntityResolver
from ._vendor.knowledge_graphs.graph_objects import PropertyGraph
from ._vendor.knowledge_graphs.json_loader import JsonLoader
from ._vendor.knowledge_graphs.models import (
    ConstructionBatch, EntityCandidate, EvidenceRef, GraphFact, RelationCandidate, SourceRecord,
)
from ._vendor.knowledge_graphs.property_graph import PropertyGraphBuilder
from ._vendor.knowledge_graphs.text_loader import TextLoader
from ._vendor.knowledge_graphs.validators import EvidenceRequiredValidator, ReferentialIntegrityValidator

__all__ = [
    "Claim", "ConstructionBatch", "DocumentRef", "EntityCandidate", "Evidence", "EvidenceKind",
    "EvidenceRef", "GraphFact", "GraphResult", "PropertyGraph", "RelationCandidate", "SourceRecord",
    "TextSpan", "build_graph", "cell_evidence", "load_source", "row_evidence", "span_evidence", "supported_extensions",
]

_LOADERS = {
    ".csv": CsvLoader, ".json": JsonLoader, ".eml": EmailLoader,
    ".md": TextLoader, ".markdown": TextLoader, ".txt": TextLoader,
}


def supported_extensions() -> frozenset[str]:
    """File types handled by the local snapshot readers."""
    return frozenset(_LOADERS)


def load_source(path: str | Path) -> SourceRecord:
    """Read one local file, retaining its path and source evidence."""
    path = Path(path)
    loader = _LOADERS.get(path.suffix.lower())
    if loader is None:
        raise ValueError(f"Unsupported file type: {path.suffix!r}")
    snapshot, = loader().load(path)
    return snapshot


@dataclass(frozen=True)
class GraphResult:
    """Resolved candidates, their property graph and a separate source audit graph."""

    batch: ConstructionBatch
    graph: PropertyGraph
    evidence_graph: PropertyGraph


def _check_evidence(ref: EvidenceRef, sources: dict[str, SourceRecord]) -> None:
    source = sources.get(ref.source_id)
    if source is None or (ref.source_type, ref.source_name) != (source.source_type, source.source_name):
        raise ValueError(f"Unknown source for evidence {ref.evidence_id}")
    loc = ref.location
    kind = loc.get("kind")
    if kind == "span":
        start, end = loc.get("start"), loc.get("end")
        if (source.content is None or type(start) is not int or type(end) is not int
                or not 0 <= start < end <= len(source.content)
                or source.content[start:end] != ref.text):
            raise ValueError("Evidence span does not match the source text")
    elif kind in {"row", "cell"}:
        index = loc.get("row_index")
        if type(index) is not int or not 0 <= index < len(source.records):
            raise ValueError("Evidence row is outside the source")
        row = source.records[index]
        if kind == "row":
            if repr(row) != ref.text:
                raise ValueError("Evidence row differs from the source")
        else:
            column = loc.get("column")
            if not isinstance(column, str) or column not in row or str(row[column]) != ref.text:
                raise ValueError("Evidence cell differs from the source")
    else:
        raise ValueError(f"Unsupported evidence location: {kind!r}")


def build_graph(batch: ConstructionBatch) -> GraphResult:
    """Validate evidence, reconcile exact identities and build both graphs.

    Pass explicitly mapped candidates. Shared identity keys must include a
    namespace meaningful across all sources in this batch.
    """
    sources = {source.source_id: source for source in batch.source_records}
    for collection in (batch.entities, batch.relations, batch.facts):
        for item in collection:
            for ref in item.evidence:
                _check_evidence(ref, sources)
    resolved = ExactKeyEntityResolver().resolve(batch)
    report = EvidenceRequiredValidator().validate(resolved).merge(
        ReferentialIntegrityValidator().validate(resolved)
    )
    if not report.valid:
        raise ValueError("; ".join(f.message for f in report.findings))
    return GraphResult(
        batch=resolved,
        graph=PropertyGraphBuilder().build(resolved, validation_report=report),
        evidence_graph=EvidenceGraphBuilder().build(resolved),
    )

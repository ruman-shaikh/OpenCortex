# SPDX-License-Identifier: Apache-2.0
# Adapted by OpenCortex from Swaroop Kaza’s knowledge_graphs (62088ee71e03).
# Upstream: src/knowledge_graphs/capabilities/document_ingestion/common.py
# Changes: Keep file location and source evidence helpers. Adjust imports. See THIRD_PARTY.md for exact source lines.

"""Shared helpers for source loaders."""

from __future__ import annotations

from pathlib import Path

from .models import EvidenceRef, JsonDict, SourceRecord


def attach_source_evidence(
    source: SourceRecord,
    *,
    location: JsonDict,
    text: str | None = None,
    metadata: JsonDict | None = None,
) -> SourceRecord:
    """Attach source-level evidence metadata without changing the stable source ID."""

    evidence = EvidenceRef.build(source, location=location, text=text, metadata=metadata or {})
    source.metadata.setdefault("source_evidence", []).append(evidence.model_dump(mode="json"))
    return source


def file_location(path: str | Path, *, kind: str, **extra: Any) -> JsonDict:
    """Build a stable source evidence location for file-backed loaders."""

    payload: JsonDict = {"kind": kind, "path": str(Path(path))}
    payload.update(extra)
    return payload

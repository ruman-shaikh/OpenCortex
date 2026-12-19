# SPDX-License-Identifier: Apache-2.0
# Adapted by OpenCortex from Swaroop Kaza’s knowledge_graphs (62088ee71e03).
# Upstream: src/knowledge_graphs/capabilities/document_ingestion/text_loader.py
# Changes: Use relative imports and remove registry wiring. See THIRD_PARTY.md for exact source lines.

"""Text source loader."""

from __future__ import annotations

from pathlib import Path

from .loader_helpers import (
    attach_source_evidence,
    file_location,
)
from .models import SourceRecord


class TextLoader:
    """Load plain text or markdown into a source record."""

    name = "text_loader"
    source_type = "text"

    def load(self, path: str | Path) -> list[SourceRecord]:
        text_path = Path(path)
        text = text_path.read_text(encoding="utf-8")
        source_type = "markdown" if text_path.suffix.lower() in {".md", ".markdown"} else self.source_type
        source = SourceRecord.from_text(
            text,
            source_type=source_type,
            source_name=str(text_path),
            metadata={"loader": self.name, "suffix": text_path.suffix.lower()},
        )
        attach_source_evidence(
            source,
            location=file_location(text_path, kind=f"{source_type}_file"),
            text=text_path.name,
            metadata={"character_count": len(text)},
        )
        return [source]

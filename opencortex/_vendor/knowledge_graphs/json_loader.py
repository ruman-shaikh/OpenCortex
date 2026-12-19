# SPDX-License-Identifier: Apache-2.0
# Adapted by OpenCortex from Swaroop Kaza’s knowledge_graphs (62088ee71e03).
# Upstream: src/knowledge_graphs/capabilities/document_ingestion/json_loader.py
# Changes: Use relative imports and remove registry wiring. See THIRD_PARTY.md for exact source lines.

"""JSON source loader."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .loader_helpers import (
    attach_source_evidence,
    file_location,
)
from .models import SourceRecord


class JsonLoader:
    """Load JSON files into source records."""

    name = "json_loader"
    source_type = "json"

    def load(self, path: str | Path) -> list[SourceRecord]:
        json_path = Path(path)
        with json_path.open(encoding="utf-8") as handle:
            payload: Any = json.load(handle)
        source = SourceRecord.from_json(
            payload,
            source_name=str(json_path),
            metadata={"loader": self.name},
        )
        attach_source_evidence(
            source,
            location=file_location(json_path, kind="json_file"),
            text=json_path.name,
            metadata={
                "payload_type": type(payload).__name__,
                "record_count": len(payload) if isinstance(payload, list) else None,
            },
        )
        return [source]

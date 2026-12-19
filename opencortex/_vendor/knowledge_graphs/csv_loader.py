# SPDX-License-Identifier: Apache-2.0
# Adapted by OpenCortex from Swaroop Kaza’s knowledge_graphs (62088ee71e03).
# Upstream: src/knowledge_graphs/capabilities/document_ingestion/csv_loader.py
# Changes: Use relative imports and remove registry wiring. See THIRD_PARTY.md for exact source lines.

"""CSV source loader."""

from __future__ import annotations

import csv
from pathlib import Path

from .loader_helpers import (
    attach_source_evidence,
    file_location,
)
from .models import SourceRecord


class CsvLoader:
    """Load CSV rows into one source record."""

    name = "csv_loader"
    source_type = "csv"

    def load(self, path: str | Path) -> list[SourceRecord]:
        csv_path = Path(path)
        with csv_path.open(newline="", encoding="utf-8") as handle:
            rows = [dict(row) for row in csv.DictReader(handle)]
        source = SourceRecord.from_rows(
            rows,
            source_type=self.source_type,
            source_name=str(csv_path),
            metadata={"loader": self.name, "row_count": len(rows)},
        )
        attach_source_evidence(
            source,
            location=file_location(csv_path, kind="csv_file", row_count=len(rows)),
            text=f"{csv_path.name}: {len(rows)} rows",
        )
        return [source]

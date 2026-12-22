"""Read-only connectors for complete, repeatable scans of a bounded source."""

from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
import json
import os
import sqlite3
import stat
from typing import Protocol

from .knowledge import SourceRecord, load_source, supported_extensions


class Connector(Protocol):
    """Implement one instance per independently synchronised collection.

    A key identifies the same logical item across edits. Exhaustion reports a
    complete inventory. Raise on ANY incomplete read, including pagination
    failures, because missing keys are interpreted as deletions.
    """

    @property
    def scope(self) -> str:
        """Stable, non-secret identity of the collection and its key policy."""
        ...

    def scan(self) -> Iterator[tuple[str, SourceRecord]]: ...


def _raise(error: OSError) -> None:
    raise error


@dataclass(frozen=True)
class FolderConnector:
    """One snapshot per supported file, keyed by relative path."""

    root: Path

    def __post_init__(self) -> None:
        object.__setattr__(self, "root", Path(self.root).resolve())

    @property
    def scope(self) -> str:
        return self.root.as_uri()

    def scan(self) -> Iterator[tuple[str, SourceRecord]]:
        if not stat.S_ISDIR(self.root.lstat().st_mode):
            raise NotADirectoryError(self.root)
        for folder, dirs, names in os.walk(self.root, onerror=_raise, followlinks=False):
            dirs.sort()
            for name in sorted(names):
                path = Path(folder, name)
                if path.suffix.lower() not in supported_extensions():
                    continue
                before = path.lstat()
                if not stat.S_ISREG(before.st_mode):
                    continue
                record = load_source(path)
                after = path.lstat()
                if (not os.path.samestat(before, after) or before.st_size != after.st_size
                        or before.st_mtime_ns != after.st_mtime_ns
                        or before.st_ctime_ns != after.st_ctime_ns):
                    raise OSError(f"File changed during scan: {path}")
                yield path.relative_to(self.root).as_posix(), record


@dataclass(frozen=True)
class SQLiteConnector:
    """One snapshot per row in a table with a unique integer or text key."""

    database: Path
    table: str
    key_column: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "database", Path(self.database).resolve())

    @property
    def scope(self) -> str:
        return json.dumps(["sqlite", self.database.as_uri(), self.table, self.key_column])

    def scan(self) -> Iterator[tuple[str, SourceRecord]]:
        uri = self.database.as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.execute("PRAGMA query_only = ON")
            db.execute("PRAGMA trusted_schema = OFF")
            db.execute("BEGIN")
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (self.table,)
            ).fetchone():
                raise ValueError(f"Unknown table: {self.table}")
            table = '"' + self.table.replace('"', '""') + '"'
            cursor = db.execute(f'SELECT * FROM main.{table}')
            columns = [item[0] for item in cursor.description]
            if self.key_column not in columns:
                raise ValueError(f"Unknown key column: {self.key_column}")
            for values in cursor:
                row = dict(zip(columns, values, strict=True))
                key = row[self.key_column]
                if not isinstance(key, (int, str)):
                    raise ValueError("Row keys must be non-null integers or strings")
                if any(isinstance(value, bytes) for value in values):
                    raise ValueError("Binary columns require an explicit mapping")
                # JSON distinguishes primary key 1 from the string "1".
                item_id = json.dumps(key, ensure_ascii=False)
                yield item_id, SourceRecord.from_rows(
                    [row], source_type="sqlite", source_name=f"{self.scope}/{item_id}",
                    metadata={"table": self.table, "key_column": self.key_column, "key": key},
                )


@dataclass(frozen=True)
class PresentationConnector:
    """Snapshot ordinary slide text by stable slide ID, independent of display order."""

    path: Path

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", Path(self.path).resolve())

    @property
    def scope(self) -> str:
        return "slide-text:" + self.path.as_uri()

    def scan(self) -> Iterator[tuple[str, SourceRecord]]:
        from io import BytesIO
        from zipfile import ZipFile

        from pptx import Presentation

        before = self.path.stat()
        if not stat.S_ISREG(before.st_mode) or before.st_size > 128 << 20:
            raise ValueError("Expected a local presentation up to 128 MiB")
        data = self.path.read_bytes()
        after = self.path.stat()
        if not os.path.samestat(before, after) or before.st_ctime_ns != after.st_ctime_ns:
            raise OSError("Presentation changed during scan")
        with ZipFile(BytesIO(data)) as archive:
            parts = archive.infolist()
            if len(parts) != len(set(archive.namelist())) or sum(p.file_size for p in parts) > 128 << 20:
                raise ValueError("Ambiguous or oversized presentation")
        for slide in Presentation(BytesIO(data)).slides:
            key = str(slide.slide_id)
            row = {f"shape {shape.shape_id}": shape.text for shape in slide.shapes
                   if shape.has_text_frame and shape.text.strip()}
            yield key, SourceRecord.from_rows(
                [row], source_type="pptx", source_name=f"{self.scope}#{key}",
                metadata={"slide_id": slide.slide_id},
            )

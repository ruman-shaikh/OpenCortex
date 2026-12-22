"""Transactional change tracking and replay for local, single-user deployments."""

from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from typing import Literal

from .connectors import Connector, SQLiteConnector
from .knowledge import SourceRecord, supported_extensions

ChangeKind = Literal["created", "updated", "deleted"]


@dataclass(frozen=True)
class Change:
    sequence: int
    source: str
    key: str
    kind: ChangeKind
    observed_at: str
    previous_revision: str | None
    revision: str | None
    snapshot: SourceRecord | None


def _revision(record: SourceRecord) -> str:
    # Loader evidence includes capture times. Keep the underlying metadata,
    # including email headers, and ignore timestamps added at ingestion.
    data = record.model_dump(mode="json", exclude={
        "created_at": True, "metadata": {"source_evidence"},
    })
    payload = json.dumps(data, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return sha256(payload.encode()).hexdigest()


_SCHEMA = """
CREATE TABLE IF NOT EXISTS oc_sources (
    name TEXT PRIMARY KEY, scope TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS oc_inventory (
    source TEXT NOT NULL, key TEXT NOT NULL, revision TEXT NOT NULL,
    PRIMARY KEY (source, key)
);
CREATE TABLE IF NOT EXISTS oc_events (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL,
    key TEXT NOT NULL, kind TEXT NOT NULL, observed_at TEXT NOT NULL,
    previous_revision TEXT, revision TEXT, snapshot TEXT
);
"""


class ChangeJournal:
    """A durable inventory and append-only log. Each successful scan commits once."""

    def __init__(self, path: Path):
        self.path = Path(path).resolve()

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.path.suffix.lower() in supported_extensions():
            raise ValueError("Use a dedicated journal path such as .opencortex/state.sqlite3")
        if not self.path.exists():
            self.path.touch(mode=0o600)
        db = sqlite3.connect(self.path, timeout=10)
        try:
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT GLOB 'sqlite_*'"
            )}
            required = {"oc_events", "oc_inventory", "oc_sources"}
            graph_tables = {"oc_projection", "oc_versions", "oc_assertions",
                            "oc_initialized", "oc_runs", "oc_reviews"}
            if tables and (not required <= tables or tables - required - graph_tables):
                raise ValueError("Journal path contains an unrelated database")
            if not tables:
                db.executescript("BEGIN IMMEDIATE;\n" + _SCHEMA + "COMMIT;")
            return db
        except Exception:
            db.close()
            raise

    def sync(self, source: str, connector: Connector) -> list[Change]:
        """Read a complete snapshot. Failure rolls back events and inventory together."""
        if not source.strip():
            raise ValueError("A source name is required")
        if isinstance(connector, SQLiteConnector) and (
            self.path == connector.database or
            (self.path.exists() and connector.database.exists() and self.path.samefile(connector.database))
        ):
            raise ValueError("Use a separate journal database")
        changes = []
        with closing(self._connect()) as db, db:
            # Serialize scans before reading the source so an older scan cannot
            # overwrite a newer one. Intended for bounded local collections.
            db.execute("BEGIN IMMEDIATE")
            scope = connector.scope
            existing = db.execute("SELECT scope FROM oc_sources WHERE name=?", (source,)).fetchone()
            if existing is None:
                db.execute("INSERT INTO oc_sources VALUES (?, ?)", (source, scope))
            elif existing[0] != scope:
                raise ValueError("This source name already belongs to another collection")

            old = dict(db.execute("SELECT key, revision FROM oc_inventory WHERE source=?", (source,)))
            seen: set[str] = set()

            def emit(key: str, kind: ChangeKind, revision: str | None, record: SourceRecord | None) -> None:
                observed = datetime.now(timezone.utc).isoformat()
                cursor = db.execute(
                    """INSERT INTO oc_events
                    (source, key, kind, observed_at, previous_revision, revision, snapshot)
                    VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (source, key, kind, observed, old.get(key), revision,
                     record.model_dump_json() if record is not None else None),
                )
                assert cursor.lastrowid is not None
                changes.append(Change(
                    cursor.lastrowid, source, key, kind, observed, old.get(key), revision, record
                ))

            for key, record in connector.scan():
                if not isinstance(key, str) or not key or key in seen:
                    raise ValueError(f"Invalid or duplicate item key: {key!r}")
                seen.add(key)
                revision = _revision(record)
                if old.get(key) == revision:
                    continue
                emit(key, "updated" if key in old else "created", revision, record)
                db.execute("INSERT OR REPLACE INTO oc_inventory VALUES (?, ?, ?)",
                           (source, key, revision))

            for key in sorted(old.keys() - seen):
                emit(key, "deleted", None, None)
                db.execute("DELETE FROM oc_inventory WHERE source=? AND key=?", (source, key))
        return changes

    def events(self, after: int = 0) -> Iterator[Change]:
        """Replay committed changes in order, strictly after a consumer's last sequence."""
        with closing(self._connect()) as db:
            yield from self._read_events(db, after)

    @staticmethod
    def _read_events(db: sqlite3.Connection, after: int) -> Iterator[Change]:
        """Share the caller's transaction when rebuilding the graph."""
        # Freeze the upper bound for this replay, but release read locks
        # between pages so a consumer can synchronise while it is running.
        end = db.execute("SELECT max(sequence) FROM oc_events").fetchone()[0]
        while end is not None and after < end:
            rows = db.execute(
                """SELECT sequence, source, key, kind, observed_at, previous_revision,
                          revision, snapshot FROM oc_events
                   WHERE sequence > ? AND sequence <= ? ORDER BY sequence LIMIT 64""",
                (after, end),
            ).fetchall()
            if not rows:
                return
            for row in rows:
                snapshot = SourceRecord.model_validate_json(row[-1]) if row[-1] is not None else None
                yield Change(*row[:-1], snapshot)
            after = rows[-1][0]

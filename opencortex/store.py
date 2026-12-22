"""A replayable SQLite graph index over the local change journal."""

from contextlib import closing
from datetime import datetime, timezone
import sqlite3

from .extraction import extract, instant
from .journal import Change, ChangeJournal
from .knowledge import ConstructionBatch, GraphFact, GraphResult, SourceRecord, build_graph


_SCHEMA = """
CREATE TABLE IF NOT EXISTS oc_projection (
    sequence INTEGER PRIMARY KEY REFERENCES oc_events(sequence),
    observed TEXT NOT NULL, error TEXT
);
CREATE TABLE IF NOT EXISTS oc_versions (
    sequence INTEGER NOT NULL REFERENCES oc_projection(sequence),
    source TEXT NOT NULL, item TEXT NOT NULL, subject TEXT NOT NULL,
    starts TEXT NOT NULL, ends TEXT, removed INTEGER NOT NULL,
    PRIMARY KEY (sequence, subject)
);
CREATE INDEX IF NOT EXISTS oc_versions_item ON oc_versions(source, item, sequence);
CREATE TABLE IF NOT EXISTS oc_assertions (
    sequence INTEGER NOT NULL, subject TEXT NOT NULL, predicate TEXT NOT NULL,
    target TEXT NOT NULL, fact TEXT NOT NULL,
    PRIMARY KEY (sequence, subject, predicate),
    FOREIGN KEY (sequence, subject) REFERENCES oc_versions(sequence, subject)
);
CREATE INDEX IF NOT EXISTS oc_edges ON oc_assertions(subject, predicate, target);
"""

# Filter by when the organisation knew something before choosing a version.
# Rank before filtering out deletions and expiry to avoid reviving stale facts.
_AS_OF = """
WITH candidates AS (
    SELECT v.*, row_number() OVER (
        PARTITION BY v.source, v.item, v.subject ORDER BY v.sequence DESC
    ) AS rank
    FROM oc_versions v JOIN oc_projection p USING(sequence)
    WHERE v.starts <= :valid AND p.observed <= :known
      {scope}
)
SELECT a.sequence, a.fact
FROM candidates v JOIN oc_assertions a USING(sequence, subject)
WHERE v.rank=1 AND v.removed=0 AND (v.ends IS NULL OR :valid < v.ends)
ORDER BY a.sequence, a.subject, a.predicate
"""


class GraphStore:
    """Store assertion edges and retain their journal links for exact replay."""

    def __init__(self, journal: ChangeJournal, *, extractor=None):
        self.extractor = extractor
        self.journal = journal
        with closing(journal._connect()) as db:
            db.executescript("BEGIN IMMEDIATE;\n" + _SCHEMA + "COMMIT;")

    def _apply(self, db: sqlite3.Connection, event: Change) -> None:
        seq = event.sequence
        observed = instant(event.observed_at)
        try:
            records = (self.extractor or extract)(event)
        except ValueError as exc:
            # Preserve the previous good projection. A bad item must never be
            # interpreted as an empty collection or block unrelated updates.
            db.execute("INSERT INTO oc_projection VALUES (?, ?, ?)", (seq, observed, str(exc)))
            return
        db.execute("INSERT INTO oc_projection VALUES (?, ?, NULL)", (seq, observed))

        # Each event replaces its own item. Missing rows end at observation time.
        previous = db.execute(
            """SELECT subject FROM oc_versions WHERE source=? AND item=?
               AND removed=0 AND sequence=(
                   SELECT max(sequence) FROM oc_versions WHERE source=? AND item=?
               )""",
            (event.source, event.key, event.source, event.key),
        )
        missing = {subject for subject, in previous} - {r.subject for r in records}
        for subject in sorted(missing):
            db.execute("INSERT INTO oc_versions VALUES (?, ?, ?, ?, ?, NULL, 1)",
                       (seq, event.source, event.key, subject, observed))
        for r in records:
            db.execute("INSERT INTO oc_versions VALUES (?, ?, ?, ?, ?, ?, 0)",
                       (seq, event.source, event.key, r.subject, r.valid_from, r.valid_to))
            db.executemany("INSERT INTO oc_assertions VALUES (?, ?, ?, ?, ?)", (
                (seq, r.subject, f.predicate, f.object, f.model_dump_json()) for f in r.facts
            ))

    def index(self, *, rebuild: bool = False) -> int:
        """Project outstanding events atomically. Return the number consumed."""
        with closing(self.journal._connect()) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            if rebuild:
                db.execute("DELETE FROM oc_assertions")
                db.execute("DELETE FROM oc_versions")
                db.execute("DELETE FROM oc_projection")
            last, = db.execute("SELECT coalesce(max(sequence), 0) FROM oc_projection").fetchone()
            count = 0
            for event in self.journal._read_events(db, after=last):
                self._apply(db, event)
                count += 1
            return count

    def errors(self) -> dict[int, str]:
        """Historical extraction failures keyed by journal sequence."""
        with closing(self.journal._connect()) as db:
            return dict(db.execute("SELECT sequence, error FROM oc_projection WHERE error IS NOT NULL"))

    @staticmethod
    def scoped_facts(db, sources, valid, known):
        """Restrict the as-of view before materialising any fact for research."""
        params = {f"s{i}": name for i, name in enumerate(sorted(sources))}
        if not params:
            return
        placeholders = ",".join(":" + key for key in params)
        sql = _AS_OF.format(scope=f"AND v.source IN ({placeholders})")
        for _, payload in db.execute(sql, dict(params, valid=valid, known=known)):
            yield GraphFact.model_validate_json(payload)

    def graph(self, *, valid_at: str | datetime | None = None,
              known_at: str | datetime | None = None) -> GraphResult:
        """Read the last committed index at two independent instants (both default to now)."""
        now = datetime.now(timezone.utc)
        params = {
            "valid": instant(now if valid_at is None else valid_at),
            "known": instant(now if known_at is None else known_at),
        }
        batch = ConstructionBatch()
        with closing(self.journal._connect()) as db:
            db.execute("BEGIN")
            last = None
            for seq, payload in db.execute(_AS_OF.format(scope=""), params):
                if seq != last:
                    snapshot, = db.execute(
                        "SELECT snapshot FROM oc_events WHERE sequence=?", (seq,)
                    ).fetchone()
                    batch.source_records.append(SourceRecord.model_validate_json(snapshot))
                    last = seq
                batch.facts.append(GraphFact.model_validate_json(payload))
        return build_graph(batch)

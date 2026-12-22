"""Single-user research loop. Each tick scans authorised sources and evaluates pending work."""

from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from difflib import SequenceMatcher
import json
from math import isfinite
from pathlib import Path

from .connectors import Connector
from .extraction import instant
from .journal import ChangeJournal
from .pipelines import Router
from .retrieval import Context, Deterministic, Reasoner, RecommendationAgent, ResearchAgent
from .store import GraphStore


@dataclass(frozen=True)
class Trigger:
    minimum: int = 1
    idle_seconds: float = 0
    interval_seconds: float | None = None
    hops: int = 2
    intent: str = ""

    def __post_init__(self):
        interval = self.interval_seconds
        if (self.minimum < 1 or self.hops < 1 or self.idle_seconds < 0
                or not isfinite(self.idle_seconds)
                or interval is not None and (interval <= 0 or not isfinite(interval))):
            raise ValueError("Invalid trigger limits")


@dataclass(frozen=True)
class Source:
    connector: Connector
    trigger: Trigger | None = None


_SCHEMA = """
CREATE TABLE IF NOT EXISTS oc_initialized (source TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS oc_runs (
    source TEXT, key TEXT, sequence INTEGER, checked TEXT, PRIMARY KEY(source,key)
);
CREATE TABLE IF NOT EXISTS oc_reviews (
    id INTEGER PRIMARY KEY, issued TEXT, message TEXT, trail TEXT,
    fingerprint TEXT UNIQUE, decision TEXT, feedback TEXT, decided TEXT
);
"""


def _contexts(db, allowed, valid, known):
    grouped = defaultdict(list)
    for fact in GraphStore.scoped_facts(db, allowed, valid, known):
        meta = fact.provenance_metadata
        grouped[meta["collection"], meta["key"], fact.subject].append(fact)
    return [Context(*key, tuple(facts)) for key, facts in grouped.items()]


def _values(db, sequence):
    result = {}
    for subject, predicate, target in db.execute(
        "SELECT subject,predicate,target FROM oc_assertions WHERE sequence=?", (sequence,)
    ):
        result[subject, predicate] = target
    return result


def _difference(old, new):
    blocks = SequenceMatcher(None, old, new, autojunk=False).get_matching_blocks()
    return max(len(old), len(new)) - sum(block.size for block in blocks)


def _serialize(trail):
    return dict(links=trail.links, nodes=[
        dict(source=node.source, key=node.key, subject=node.subject,
             facts=[f.model_dump(mode="json") for f in node.facts])
        for node in trail.nodes
    ])


def _trigger(db, rule, stamp, observed, checked, previous, seq):
    """None waits, an empty delta requests a scheduled check of all facts."""
    now = datetime.fromisoformat(stamp)
    if (now - datetime.fromisoformat(observed)).total_seconds() < rule.idle_seconds:
        return None
    if checked and rule.interval_seconds:
        if (now - datetime.fromisoformat(checked)).total_seconds() >= rule.interval_seconds:
            return {}
    if previous == seq:
        return None
    old, new = _values(db, previous), _values(db, seq)
    delta = {k: (old.get(k, ""), new.get(k, "")) for k in sorted(old.keys() | new.keys())
             if old.get(k) != new.get(k)}
    if sum(_difference(*pair) for pair in delta.values()) >= rule.minimum:
        return delta
    return None


def _paths(research, roots, rule, delta):
    for node in roots:
        if delta and not any(subject == node.subject for subject, _ in delta):
            continue
        changed = tuple(f for f in node.facts if (node.subject, f.predicate) in delta)
        focused = Context(node.source, node.key, node.subject, changed)
        anchors = set(focused.identifiers()) if changed else set()
        yield from research.search(node, rule.hops, anchors=anchors)


def _issue(db, stamp, result, delta, previous, intent):
    _, message, trail = result
    root = trail.nodes[0]
    changes = [f"{field} changed from {before!r} to {after!r}"
               for (subject, field), (before, after) in delta.items() if subject == root.subject]
    reason = changes[0] if changes else "Scheduled review"
    fingerprint = json.dumps([(n.source, n.key, n.subject,
                               n.facts[0].provenance_metadata["sequence"]) for n in trail.nodes])
    evidence = _serialize(trail)
    evidence.update(previous_sequence=previous, intent=intent, changes=changes)
    cursor = db.execute("""INSERT OR IGNORE INTO oc_reviews
        (issued,message,trail,fingerprint) VALUES (?,?,?,?)""",
        (stamp, f"{reason}. {message}", json.dumps(evidence), fingerprint))
    return cursor.lastrowid if cursor.rowcount else None


class Monitor:
    def __init__(self, path: Path, sources: dict[str, Source], *, backend: Reasoner | None = None,
                 router: Router | None = None, can_decide: bool = False):
        self.sources = dict(sources)
        self.can_decide = can_decide
        self.journal = ChangeJournal(path)
        self.store = GraphStore(self.journal, extractor=router or Router())
        self.agent = RecommendationAgent(backend or Deterministic())
        with closing(self.journal._connect()) as db:
            db.executescript(_SCHEMA)

    def contexts(self, *, valid_at, known_at):
        with closing(self.journal._connect()) as db:
            return _contexts(db, self.sources, instant(valid_at), instant(known_at))

    def tick(self, *, now=None):
        """Scan once. Call periodically even when there are no new changes."""
        for name, source in self.sources.items():
            self.journal.sync(name, source.connector)
        self.store.index()
        stamp = instant(now or datetime.now(timezone.utc))
        issued = []
        with closing(self.journal._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            research = None
            for name, source in self.sources.items():
                rule = source.trigger
                if rule is None:
                    continue
                baseline = not db.execute(
                    "SELECT 1 FROM oc_initialized WHERE source=?", (name,)
                ).fetchone()
                items = db.execute("""
                    SELECT e.key, e.sequence, p.observed, r.sequence, r.checked, e.kind
                    FROM oc_events e JOIN oc_projection p USING(sequence)
                    LEFT JOIN oc_runs r ON e.source=r.source AND e.key=r.key
                    WHERE e.source=? AND p.error IS NULL AND e.sequence IN (
                        SELECT max(sequence) FROM oc_events JOIN oc_projection USING(sequence)
                        WHERE source=? AND observed<=? GROUP BY key)
                    ORDER BY e.sequence""", (name, name, stamp)).fetchall()
                for key, seq, observed, previous, checked, kind in items:
                    if not baseline and kind != "deleted":
                        delta = _trigger(db, rule, stamp, observed, checked, previous, seq)
                        if delta is None:
                            continue
                        if research is None:
                            contexts = _contexts(db, self.sources, stamp, stamp)
                            research = ResearchAgent(contexts)
                        roots = [node for node in contexts if (node.source, node.key) == (name, key)
                                 and node.facts[0].provenance_metadata["sequence"] == seq]
                        if not roots:
                            # A future effective date may still become eligible.
                            continue
                        result = self.agent.choose(_paths(research, roots, rule, delta), rule.intent)
                        if result:
                            number = _issue(db, stamp, result, delta, previous, rule.intent)
                            if number is not None:
                                issued.append(number)
                    db.execute("INSERT OR REPLACE INTO oc_runs VALUES (?,?,?,?)",
                               (name, key, seq, stamp))
                db.execute("INSERT OR IGNORE INTO oc_initialized VALUES (?)", (name,))
        return issued

    def watch(self, seconds: float):
        """Yield new recommendation IDs until interrupted."""
        from time import sleep

        if not isfinite(seconds) or seconds <= 0:
            raise ValueError("Use a positive finite polling interval")
        while True:
            yield from self.tick()
            sleep(seconds)

    def reviews(self):
        with closing(self.journal._connect()) as db:
            for number, issued, message, payload, decision, feedback in db.execute(
                "SELECT id,issued,message,trail,decision,feedback FROM oc_reviews ORDER BY id"
            ):
                trail = json.loads(payload)
                if all(n["source"] in self.sources for n in trail["nodes"]):
                    yield dict(id=number, issued=issued, message=message, trail=trail,
                               decision=decision, feedback=feedback)

    def decide(self, number: int, decision: str, feedback: str = ""):
        if not self.can_decide or not any(r["id"] == number for r in self.reviews()):
            raise PermissionError("Review unavailable")
        if decision not in {"accept", "dismiss"}:
            raise ValueError("Use accept or dismiss")
        with closing(self.journal._connect()) as db, db:
            cursor = db.execute("""UPDATE oc_reviews SET decision=?, feedback=?, decided=?
                WHERE id=? AND decision IS NULL""",
                (decision, feedback, instant(datetime.now(timezone.utc)), number))
            if not cursor.rowcount:
                raise ValueError("Already decided")

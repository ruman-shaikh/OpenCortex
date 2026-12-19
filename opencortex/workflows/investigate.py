"""Read-only tools. Each investigation receives one file and an isolated graph."""

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path

from ..journal import ChangeJournal
from ..knowledge import SourceRecord, load_source
from ..store import GraphStore
from . import pharma, slides
from .config import Event, Events, Focus, Slide, Trial, local


def digest(data: bytes) -> str:
    return sha256(data).hexdigest()


@dataclass(frozen=True)
class Input:
    path: Path
    rule: Slide | Trial

    @property
    def scope(self):
        return self.path.as_uri()

    def scan(self):
        if isinstance(self.rule, Trial):
            row = pharma.registry(self.path.read_bytes(), self.rule.nct_id)
            record = SourceRecord.from_rows([row], source_type="registry", source_name=self.scope)
        else:
            record = load_source(self.path)
        yield self.path.name, record


def context(root: Path, rule: Slide | Trial, now: datetime) -> dict | None:
    if isinstance(rule, Trial):
        data = local(root, rule.portfolio).read_bytes()
        match = pharma.watchlist(data, rule)
        if match:
            return dict(match, nct_id=rule.nct_id, portfolio_revision=digest(data))
        return None
    focus = Focus.model_validate_json(local(root, rule.focus).read_bytes())
    if focus.document != rule.deck:
        return None
    calendar = local(root, rule.calendar).read_bytes()
    if rule.event_id is None:
        events = Events.validate_json(calendar)
    else:
        # Bind one timed calendar API event explicitly to the permitted project.
        entries = json.loads(calendar)["items"]
        events = [Event(id=e["id"], project=rule.project, document=rule.deck,
                        start=e["start"]["dateTime"]) for e in entries
                  if e["id"] == rule.event_id and e.get("status") != "cancelled"
                  and "dateTime" in e.get("start", {})]
        if len(events) > 1:
            raise ValueError("Duplicate calendar event")
    upcoming = [e for e in events if not e.cancelled and e.project == rule.project
                and e.document == rule.deck and e.start.utcoffset() is not None
                and now < e.start <= now + timedelta(hours=rule.horizon_hours)]
    if not upcoming:
        return None
    event = min(upcoming, key=lambda e: (e.start, e.id))
    deck = local(root, rule.deck).read_bytes()
    return {"event": event.id, "start": event.start.isoformat(), "document": rule.deck,
            "slide": rule.slide, "shape": rule.shape, "deck_revision": digest(deck),
            "old": slides.current(deck, rule)}


def lookup(root: Path, space: Path, rule: Slide | Trial) -> dict | None:
    """Index only the granted input. Fail closed on a rejected latest snapshot."""
    if isinstance(rule, Trial) and rule.refresh_minutes:
        path = pharma.cached(space, rule)
        source_name = f"https://clinicaltrials.gov/api/v2/studies/{rule.nct_id}"
    else:
        path = local(root, rule.source)
        source_name = rule.source
    journal = ChangeJournal(space / "graph.sqlite3")
    source = Input(path, rule)
    revision = digest(path.read_bytes())
    journal.sync(rule.name, source)
    if digest(path.read_bytes()) != revision:
        raise ValueError("Input changed during scan")
    graph = GraphStore(journal)
    graph.index()
    with closing(journal._connect()) as db:
        last, error = db.execute(
            "SELECT sequence, error FROM oc_projection ORDER BY sequence DESC LIMIT 1"
        ).fetchone()
    if error:
        raise ValueError("Rejected input: " + error)
    if isinstance(rule, Slide):
        subject, keys = rule.project, {rule.field}
    else:
        subject, keys = "trial:" + rule.nct_id, {"posted", "status", "url"}
    facts = [f for f in graph.graph().batch.facts
             if f.subject == "ref:" + subject and f.predicate in keys]
    if {f.predicate for f in facts} != keys or len(facts) != len(keys):
        return None
    return {"subject": subject, "fields": {f.predicate: f.object for f in facts},
            "source": source_name, "revision": revision, "sequence": last,
            "evidence": [{"fact": f.fact_id, "field": f.predicate,
                          "sequence": f.provenance_metadata["sequence"],
                          "locations": [e.location for e in f.evidence]} for f in facts]}


def propose(rule: Slide | Trial, work: dict, evidence: dict) -> dict | None:
    fields = evidence["fields"]
    if isinstance(rule, Trial):
        return pharma.brief(work, fields)
    new = fields[rule.field]
    delta = abs(slides.number(new) - slides.number(work["old"]))
    if delta == 0 or delta < rule.minimum_delta:
        return None
    return {"old": work["old"], "new": new, "delta": str(delta)}

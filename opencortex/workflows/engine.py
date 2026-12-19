"""Single-user runner with durable checkpoints and a separate write boundary."""

from contextlib import contextmanager, closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import getpass

from . import slides
from .config import Slide, catalogue, local
from .investigate import context, digest, lookup, propose


def _now():
    return datetime.now(timezone.utc)


def _key(value) -> str:
    return digest(json.dumps(value, sort_keys=True).encode())


def _private(path: Path) -> Path:
    if path.is_symlink():
        raise ValueError("Expected a private state directory")
    path.mkdir(mode=0o700, exist_ok=True)
    return path


def _save(db, run, state, **updates):
    run.update(updates, state=state, updated=_now().isoformat())
    payload = json.dumps(run, sort_keys=True)
    db.execute("UPDATE runs SET payload=? WHERE id=?", (payload, run["id"]))
    db.execute("INSERT INTO history(run, payload) VALUES (?,?)", (run["id"], payload))
    return run


def _load(db, run_id):
    row = db.execute("SELECT payload FROM runs WHERE id=?", (run_id,)).fetchone()
    if not row:
        raise ValueError("Unknown run")
    return json.loads(row[0])


def _latest(db, name):
    row = db.execute("SELECT payload FROM runs WHERE name=? ORDER BY id DESC LIMIT 1",
                     (name,)).fetchone()
    return json.loads(row[0]) if row else None


def _actor():
    try:
        import pwd
        import os
        return pwd.getpwuid(os.getuid()).pw_name
    except ImportError:
        return getpass.getuser()


class Runner:
    """One local operator. The project directory and policy are trusted inputs."""

    def __init__(self, root: Path):
        self.root = Path(root).resolve(strict=True)
        self.state = _private(self.root / ".opencortex")
        self.db = self.state / "actions.sqlite3"
        with self.lock() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS runs (
                           id INTEGER PRIMARY KEY, name TEXT, payload TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS history (
                           seq INTEGER PRIMARY KEY, run INTEGER, payload TEXT)""")

    @contextmanager
    def lock(self):
        if self.db.is_symlink():
            raise ValueError("Expected local workflow state")
        with closing(sqlite3.connect(self.db, timeout=30)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def history(self, *, transitions=False):
        query = "SELECT payload FROM history ORDER BY seq" if transitions else (
            "SELECT payload FROM runs ORDER BY id")
        with self.lock() as db:
            return [json.loads(row[0]) for row in db.execute(query)]

    def _inputs(self, rule):
        work = context(self.root, rule, _now())
        if work is None:
            return None
        grant = digest(rule.model_dump_json().encode())
        space = _private(self.state / grant)
        facts = lookup(self.root, space, rule)
        if facts is None:
            return None
        return {"grant": grant, "context": work, "facts": facts}

    def tick(self, *, steps=2):
        """Poll enabled workflows once. Yield new decisions and per-workflow failures."""
        rules = catalogue(self.root)
        with self.lock() as db:
            names = {r[0] for r in db.execute("SELECT DISTINCT name FROM runs")}
        for name in sorted(names | rules.keys()):
            try:
                with self.lock() as db:
                    result = self._tick(db, name, catalogue(self.root).get(name), steps)
                if result and result["state"] == "ready":
                    result = self.decide(result["id"], "automatic")
                if result:
                    yield result
            except Exception as exc:
                # One broken source or damaged Office package cannot stop other rules.
                yield {"name": name, "state": "error", "error": str(exc)}

    def _tick(self, db, name, rule, steps):
        previous = _latest(db, name)
        status = previous and previous["state"]
        if status == "writing":
            return self._recover(db, previous, rule)
        started = _now()
        inputs = self._inputs(rule) if rule and rule.enabled else None
        same = inputs and previous and status != "stale" and previous["inputs"] == inputs
        if same and status == "ready":
            return previous
        if same and status != "investigating":
            return None
        if not same and status in {"investigating", "pending", "suggested", "ready"}:
            _save(db, previous, "stale")
        if not inputs:
            return None
        if same:
            run = previous
        else:
            # First tool call checkpoints the scoped evidence and work context.
            run_id = db.execute("INSERT INTO runs(name) VALUES (?)", (name,)).lastrowid
            run = dict(id=run_id, name=name, inputs=inputs, started=started.isoformat(),
                       calls=1, mode=rule.mode, cost_usd=0)
            _save(db, run, "investigating")
            # Commit the checkpoint before starting the next tool.
            db.commit()
            if steps == 1:
                return run
            db.execute("BEGIN IMMEDIATE")
            if _load(db, run_id)["state"] != "investigating":
                return None
        started = datetime.fromisoformat(run["started"])
        if (run["calls"] >= rule.max_calls or
                (_now() - started).total_seconds() >= rule.timeout_seconds):
            return _save(db, run, "budget_exhausted")
        run["calls"] += 1
        try:
            proposal = propose(rule, inputs["context"], inputs["facts"])
        except ValueError as exc:
            return _save(db, run, "blocked", error=str(exc))
        if (_now() - started).total_seconds() >= rule.timeout_seconds:
            return _save(db, run, "budget_exhausted")
        if not proposal:
            _save(db, run, "quiet")
            return None
        # Keep the decision when unrelated rows in a file change.
        fingerprint = _key([inputs["grant"], inputs["context"].get("event"),
                            inputs["context"].get("old"), proposal])
        if db.execute("""SELECT 1 FROM runs WHERE name=? AND
                        json_extract(payload,'$.fingerprint')=? AND
                        json_extract(payload,'$.state') IN ('dismissed','accepted')""",
                      (name, fingerprint)).fetchone():
            _save(db, run, "quiet", reason="previously reviewed")
            return None
        state = {"review": "pending", "suggest": "suggested", "automatic": "ready"}[rule.mode]
        return _save(db, run, state, proposal=proposal, fingerprint=fingerprint,
                     surfaced=_now().isoformat())

    def decide(self, run_id: int, action: str, *, replacement: str | None = None,
               saved_seconds: int = 0):
        if action not in {"approve", "dismiss", "automatic", "accept"} or saved_seconds < 0:
            raise ValueError("Invalid decision")
        with self.lock() as db:
            run = _load(db, run_id)
            if run["state"] in {"applied", "dismissed", "accepted", "stale"}:
                return run
            rule = catalogue(self.root).get(run["name"])
            if run["state"] == "writing":
                return self._recover(db, run, rule)
            if run["state"] not in {"pending", "ready", "suggested"}:
                raise ValueError("Run has no proposal")
            if not rule or not rule.enabled or digest(rule.model_dump_json().encode()) != run["inputs"]["grant"]:
                return _save(db, run, "stale")
            actor = _actor()
            if rule.reviewer and rule.mode != "automatic" and actor != rule.reviewer:
                raise PermissionError("Different reviewer required")
            if replacement is not None and action != "approve":
                raise ValueError("Only a reviewer may edit the proposal")
            if action == "dismiss":
                return _save(db, run, "dismissed", reviewer=actor)
            required = {"review": "approve", "automatic": "automatic", "suggest": "accept"}
            if action != required[rule.mode]:
                raise PermissionError("Action outside workflow policy")
            if self._inputs(rule) != run["inputs"]:
                return _save(db, run, "stale")
            if action == "accept":
                return _save(db, run, "accepted", reviewer=actor, saved_seconds=saved_seconds)
            if not isinstance(rule, Slide):
                raise PermissionError("Only slide workflows can write")
            work = run["inputs"]["context"]
            expected = run["proposal"]["new"]
            new = expected if replacement is None else replacement
            if slides.number(new) != slides.number(expected):
                raise ValueError("Replacement must match the cited number")
            path = local(self.root, rule.deck)
            raw = path.read_bytes()
            if digest(raw) != work["deck_revision"]:
                return _save(db, run, "stale")
            output = slides.render(raw, rule, work["old"], new)
            if catalogue(self.root).get(rule.name) != rule or self._inputs(rule) != run["inputs"]:
                return _save(db, run, "stale")
            # Record intent before replacing. A restart can reconcile the exact bytes.
            space = _private(self.state / f"run-{run_id}")
            backup = space / "before.pptx"
            # A crash can leave the backup on disk before SQLite records intent.
            if backup.is_symlink():
                raise ValueError("Expected a private backup")
            if backup.exists():
                if backup.read_bytes() != raw:
                    raise ValueError("Unexpected backup contents")
            else:
                with backup.open("xb") as stream:
                    stream.write(raw)
            _save(db, run, "writing", reviewer=actor, written=new, edited=new != expected,
                  result_revision=digest(output), saved_seconds=saved_seconds)
            db.commit()
            db.execute("BEGIN IMMEDIATE")
            current = _load(db, run_id)
            if current["state"] != "writing":
                return current
            if catalogue(self.root).get(rule.name) != rule or self._inputs(rule) != run["inputs"]:
                return _save(db, run, "stale")
            slides.replace(path, raw, output)
            return _save(db, run, "applied")

    def _recover(self, db, run, rule):
        """Resolve uncertain writes by observation only. Never replay the write."""
        if (isinstance(rule, Slide) and rule.enabled
                and digest(rule.model_dump_json().encode()) == run["inputs"]["grant"]):
            revision = digest(local(self.root, rule.deck).read_bytes())
            if revision == run["result_revision"]:
                return _save(db, run, "applied", recovered=True)
        return _save(db, run, "stale", recovered=True)

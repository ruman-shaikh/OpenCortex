"""Replay local decisions and score labelled scenarios independently of feedback."""

from collections import Counter
from datetime import datetime
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
import json

from .engine import Runner
from .sample import create
from .slides import current
from .config import catalogue


def report(history):
    # Accept transition streams as well as snapshots. Count each run once.
    rows = list({r["id"]: r for r in history}.values())
    shown = [r for r in rows if "surfaced" in r]
    done = [r for r in rows if r["state"] in {"accepted", "applied"}]
    dismissed = sum(r["state"] == "dismissed" for r in rows)
    latency = [(datetime.fromisoformat(r["surfaced"]) - datetime.fromisoformat(r["started"])
                ).total_seconds() for r in shown]
    return {"runs": len(rows), "states": dict(Counter(r["state"] for r in rows)),
            "surfaced": len(shown), "accepted": len(done),
            "edited": sum(bool(r.get("edited")) for r in done), "dismissed": dismissed,
            "acceptance_rate": len(done) / (len(done) + dismissed) if done or dismissed else None,
            "mean_proposal_ms": round(mean(latency) * 1000, 2) if latency else None,
            "tool_calls": sum(r["calls"] for r in rows),
            "external_cost_usd": sum(r["cost_usd"] for r in rows),
            "reported_seconds_saved": sum(r.get("saved_seconds", 0) for r in done)}


def score(cases):
    counts = Counter()
    for item in cases:
        want, got = item["expected"], item["observed"]
        counts["hits" if want and got else "missed" if want else
               "false_alarms" if got else "correct_silence"] += 1
    hits, missed, false = (counts[key] for key in ("hits", "missed", "false_alarms"))
    return {"hits": hits, "missed": missed, "false_alarms": false,
            "correct_silence": counts["correct_silence"],
            "precision": hits / (hits + false) if hits + false else None,
            "recall": hits / (hits + missed) if hits + missed else None}


def benchmark():
    """Use labelled inputs, including expected silence when no run is created."""
    cases = []
    with TemporaryDirectory() as folder:
        root = Path(folder) / "demo"
        create(root)
        runner = Runner(root)
        rules = catalogue(root)

        def collect(label, expected):
            events = list(runner.tick())
            if any(e["state"] == "error" for e in events):
                raise ValueError(events)
            found = {r["name"]: r for r in events if "proposal" in r}
            for name in rules:
                cases.append(dict(scenario=label, name=name, expected=name in expected,
                                  observed=name in found))
            return found

        first = collect("initial", {"forecast", "landscape"})
        runner.decide(first["landscape"]["id"], "accept")
        runner.decide(first["forecast"]["id"], "approve", replacement="135.00")
        verified = current((root / "review.pptx").read_bytes(), rules["forecast"]) == "135.00"
        collect("replay", set())
        source = root / "finance.csv"
        for value, label, wanted in [(137, "small adjustment", set()),
                                     (150, "material change", {"forecast"})]:
            source.write_text(f"identity_key,forecast\nproject:atlas,{value}\n")
            found = collect(label, wanted)
        runner.decide(found["forecast"]["id"], "dismiss")
        collect("dismissed", set())
        (root / "active.json").write_text('{"document":"other.pptx"}')
        source.write_text("identity_key,forecast\nproject:atlas,170\n")
        collect("inactive document", set())
        return {**score(cases), "cases": cases, "edit_verified": verified,
                "feedback": report(runner.history(transitions=True))}

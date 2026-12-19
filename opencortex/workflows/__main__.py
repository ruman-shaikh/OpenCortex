"""Command line entry point for local workflows."""

import argparse
import json
import math
from pathlib import Path
import time

from .engine import Runner
from .evaluation import benchmark, report
from .pharma import download
from .sample import create


def emit(item):
    print(json.dumps(item, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("sample", help="Create inputs in a new workspace")
    commands.add_parser("benchmark")
    commands.add_parser("report")
    commands.add_parser("fetch-study", help="Print a public v2 record").add_argument("nct_id")
    run = commands.add_parser("run")
    run.add_argument("--watch", type=float, help="Poll interval in seconds")
    run.add_argument("--steps", type=int, choices=(1, 2), default=2)
    history = commands.add_parser("history")
    history.add_argument("--transitions", action="store_true")
    for name in ("approve", "accept", "dismiss"):
        cmd = commands.add_parser(name)
        cmd.add_argument("id", type=int)
        if name == "approve":
            cmd.add_argument("--replacement", help="Alternative formatting of the same figure")
        if name != "dismiss":
            cmd.add_argument("--saved-seconds", type=int, default=0)
    args = parser.parse_args()
    if args.command == "sample":
        create(args.root)
        return
    if args.command == "benchmark":
        result = benchmark()
        emit(result)
        if result["missed"] or result["false_alarms"] or not result["edit_verified"]:
            raise SystemExit(1)
        return
    if args.command == "fetch-study":
        emit(json.loads(download(args.nct_id)))
        return
    runner = Runner(args.root)
    if args.command == "run":
        if args.watch is not None and (not math.isfinite(args.watch) or args.watch <= 0):
            parser.error("Use a finite positive watch interval")
        while True:
            failed = False
            for event in runner.tick(steps=args.steps):
                emit(event)
                failed |= event["state"] in {"error", "blocked", "budget_exhausted"}
            if args.watch is None:
                if failed:
                    raise SystemExit(1)
                return
            time.sleep(args.watch)
    elif args.command == "history":
        for row in runner.history(transitions=args.transitions):
            emit(row)
    elif args.command == "report":
        emit(report(runner.history(transitions=True)))
    else:
        emit(runner.decide(args.id, args.command, replacement=getattr(args, "replacement", None),
                           saved_seconds=getattr(args, "saved_seconds", 0)))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (OSError, KeyError, ValueError) as exc:
        raise SystemExit(str(exc)) from exc

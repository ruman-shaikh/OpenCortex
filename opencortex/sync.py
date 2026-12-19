"""Run a local connector once or on a timer, or replay change summaries."""

import argparse
from collections.abc import Sequence
import json
import math
from pathlib import Path
import sqlite3
import time

from .connectors import Connector, FolderConnector, SQLiteConnector
from .journal import Change, ChangeJournal


def _print(change: Change) -> None:
    # Deliberately keep document and row contents out of the console.
    print(json.dumps({
        "sequence": change.sequence, "source": change.source, "key": change.key,
        "kind": change.kind, "observed_at": change.observed_at,
        "previous_revision": change.previous_revision, "revision": change.revision,
    }), flush=True)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, default=Path(".opencortex/state.sqlite3"))
    commands = parser.add_subparsers(dest="operation", required=True)
    scan = argparse.ArgumentParser(add_help=False)
    scan.add_argument("name", help="Stable name for this collection")
    scan.add_argument("path", type=Path)
    scan.add_argument("--watch", type=float, metavar="SECONDS", help="Repeat until interrupted")
    commands.add_parser("folder", parents=[scan], help="Read a directory recursively")
    table = commands.add_parser("sqlite", parents=[scan], help="Read a SQLite table")
    table.add_argument("--table", required=True)
    table.add_argument("--key", required=True, help="Unique integer or text column")
    replay = commands.add_parser("events", help="Replay change summaries")
    replay.add_argument("--after", type=int, default=0, help="Last processed sequence")
    args = parser.parse_args(argv)

    try:
        journal = ChangeJournal(args.state)
        if args.operation == "events":
            for event in journal.events(args.after):
                _print(event)
            return 0
        if args.watch is not None and (not math.isfinite(args.watch) or args.watch <= 0):
            parser.error("--watch requires a positive, finite interval")
        connector: Connector
        if args.operation == "folder":
            connector = FolderConnector(args.path)
        else:
            connector = SQLiteConnector(args.path, args.table, args.key)
        while True:
            for event in journal.sync(args.name, connector):
                _print(event)
            if args.watch is None:
                return 0
            time.sleep(args.watch)
    except KeyboardInterrupt:
        return 130
    except (ValueError, OSError, sqlite3.Error) as exc:
        parser.exit(1, f"Sync failed: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())

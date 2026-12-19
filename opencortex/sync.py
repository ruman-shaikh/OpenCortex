"""Run a local connector once or on a timer, or replay change summaries."""

import argparse
from collections.abc import Sequence
import json
import math
from pathlib import Path
import sqlite3
import sys
import time

from .connectors import Connector, FolderConnector, SQLiteConnector
from .journal import Change, ChangeJournal
from .store import GraphStore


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
    index = commands.add_parser("index", help="Consume journal events and report extraction errors")
    index.add_argument("--rebuild", action="store_true", help="Recreate the graph index from history")
    graph = commands.add_parser("graph", help="Read a graph as JSON after indexing pending changes")
    graph.add_argument("--valid-at", help="When the facts apply (ISO date or offset timestamp)")
    graph.add_argument("--known-at", help="Only use information available at this instant")
    graph.add_argument("--evidence", action="store_true", help="Print the evidence graph instead")
    args = parser.parse_args(argv)

    try:
        journal = ChangeJournal(args.state)
        if args.operation == "events":
            for event in journal.events(args.after):
                _print(event)
            return 0
        if args.operation in ("index", "graph"):
            store = GraphStore(journal)
            count = store.index(rebuild=args.operation == "index" and args.rebuild)
            errors = store.errors()
            if args.operation == "index":
                print(json.dumps({"consumed": count, "errors": errors}))
            else:
                if errors:
                    print("Journal contains rejected revisions. Run index for details.", file=sys.stderr)
                result = store.graph(valid_at=args.valid_at, known_at=args.known_at)
                print((result.evidence_graph if args.evidence else result.graph).to_json())
            return 0
        if args.watch is not None and (not math.isfinite(args.watch) or args.watch <= 0):
            parser.error("--watch requires a positive, finite interval")
        connector: Connector
        if args.operation == "folder":
            connector = FolderConnector(args.path)
        else:
            connector = SQLiteConnector(args.path, args.table, args.key)
        while True:
            changes = journal.sync(args.name, connector)
            store = GraphStore(journal)
            store.index()
            errors = store.errors()
            for event in changes:
                _print(event)
                if event.sequence in errors:
                    print(f"Graph skipped event {event.sequence}. Run index for details.", file=sys.stderr)
            if args.watch is None:
                return 0
            time.sleep(args.watch)
    except KeyboardInterrupt:
        return 130
    except (ValueError, OSError, sqlite3.Error) as exc:
        parser.exit(1, f"Sync failed: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())

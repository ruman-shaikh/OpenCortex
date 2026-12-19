from contextlib import closing, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from opencortex.connectors import FolderConnector, SQLiteConnector
from opencortex.journal import ChangeJournal
from opencortex.knowledge import (
    ConstructionBatch, EntityCandidate, SourceRecord, build_graph, row_evidence,
)
from opencortex.sync import main


class SyncTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / "inbox"
        self.folder.mkdir()
        self.path = self.folder / "brief.md"
        self.state = self.root / "state.db"
        self.journal = ChangeJournal(self.state)
        self.files = FolderConnector(self.folder)
        self.db = self.root / "test data #1.db"
        self.table = SQLiteConnector(self.db, "projects", "id")

    def execute(self, sql):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.executescript(sql)

    def test_lifecycle_restart_and_historical_replay(self):
        self.path.write_text("£20", encoding="utf-8")
        created, = self.journal.sync("docs", self.files)
        self.assertEqual((created.kind, created.key), ("created", "brief.md"))
        restarted = ChangeJournal(self.state)
        self.assertEqual(restarted.sync("docs", self.files), [])
        self.path.write_text("£30", encoding="utf-8")
        updated, = restarted.sync("docs", self.files)
        self.assertEqual(updated.previous_revision, created.revision)
        self.path.unlink()
        deleted, = restarted.sync("docs", self.files)
        self.assertEqual(deleted.previous_revision, updated.revision)
        self.assertIsNone(deleted.snapshot)
        self.assertIsNone(deleted.revision)
        self.assertEqual(restarted.sync("docs", self.files), [])
        self.path.write_text("£20", encoding="utf-8")
        restored, = restarted.sync("docs", self.files)
        self.assertEqual(restored.revision, created.revision)
        self.assertEqual(list(restarted.events(after=created.sequence)), [updated, deleted, restored])
        events = list(self.journal.events())
        self.assertEqual([e.kind for e in events], ["created", "updated", "deleted", "created"])
        self.assertEqual(events[1].snapshot.content, "£30")

    def test_content_corrections_even_with_old_or_equal_mtime(self):
        for value, timestamp in [("May", 500), ("Jun", 500), ("Jul", 400)]:
            self.path.write_text(value)
            os.utime(self.path, (timestamp, timestamp))
            event, = self.journal.sync("docs", self.files)
            self.assertEqual(event.snapshot.content, value)
        self.path.touch()
        self.assertEqual(self.journal.sync("docs", self.files), [])

    def test_nested_files_and_header_only_edits(self):
        nested = self.folder / "sub"
        nested.mkdir()
        mail = nested / "message.eml"
        mail.write_text("Subject: old\n\nSame body")
        (self.folder / "readme.TXT").write_text("notes")
        (self.folder / "other.bin").write_bytes(b"x")
        (self.folder / "sheet.csv").write_text("id,name\n17,Atlas\n")
        (self.folder / "a.json").write_text('{"id":17}')
        self.assertEqual(len(self.journal.sync("docs", self.files)), 4)
        mail.write_text("Subject: new\n\nSame body")
        event, = self.journal.sync("docs", self.files)
        self.assertEqual(event.key, "sub/message.eml")
        self.assertEqual(event.snapshot.metadata["headers"]["subject"], "new")
        self.assertEqual(self.journal.sync("docs", self.files), [])

    def test_skip_symlinks(self):
        other = self.root / "private.txt"
        other.write_text("Outside the selected directory")
        try:
            self.path.symlink_to(other)
            (self.folder / "back").symlink_to(self.root, target_is_directory=True)
        except OSError:
            self.skipTest("Symlinks unavailable")
        self.assertEqual(self.journal.sync("docs", self.files), [])

    def test_failed_scan_does_not_advance_inventory_or_infer_deletions(self):
        self.path.write_text("first")
        missing = self.folder / "old.txt"
        missing.write_text("archive")
        initial = self.journal.sync("docs", self.files)
        self.path.write_text("second")
        missing.unlink()
        bad = self.folder / "z.json"
        bad.write_text("{")
        with self.assertRaises(ValueError):
            self.journal.sync("docs", self.files)
        self.assertEqual(list(self.journal.events()), initial)
        bad.unlink()
        self.assertEqual([e.kind for e in self.journal.sync("docs", self.files)],
                         ["updated", "deleted"])
        self.folder.rename(self.root / "offline")
        with self.assertRaises(OSError):
            self.journal.sync("docs", self.files)
        self.assertEqual(len(list(self.journal.events())), 4)

    def test_independent_sources_and_binding(self):
        self.path.write_text("A")
        self.journal.sync("one", self.files)
        self.journal.sync("two", self.files)
        with self.assertRaisesRegex(ValueError, "another collection"):
            self.journal.sync("one", FolderConnector(self.root))
        self.path.unlink()
        self.assertEqual(self.journal.sync("one", self.files)[0].source, "one")
        self.assertEqual(self.journal.sync("two", self.files)[0].source, "two")

    def test_table_updates_and_graph_handoff(self):
        self.execute("CREATE TABLE projects(id INTEGER PRIMARY KEY, name TEXT);"
                     "INSERT INTO projects VALUES(17, 'Atlas'), (20, 'Other');")
        before = self.db.read_bytes()
        self.assertEqual(len(self.journal.sync("portfolio", self.table)), 2)
        self.assertEqual(before, self.db.read_bytes())
        self.execute("UPDATE projects SET name='Redesign' WHERE id=17; DELETE FROM projects WHERE id=20;")
        updated, deleted = self.journal.sync("portfolio", self.table)
        self.assertEqual((updated.key, deleted.key), ("17", "20"))
        self.assertEqual(self.journal.sync("portfolio", self.table), [])
        source = list(self.journal.events(after=2))[0].snapshot
        row, = source.records
        candidate = EntityCandidate.build(
            entity_type="Project", name=row["name"], evidence=[row_evidence(source, 0, row)],
            extractor_name="tests", technique="mapping",
        )
        result = build_graph(ConstructionBatch(source_records=[source], entities=[candidate]))
        self.assertEqual(result.graph.nodes[0].properties["name"], "Redesign")

    def test_duplicate_key_rolls_back_and_types_are_distinct(self):
        self.execute("CREATE TABLE projects(id, name); INSERT INTO projects VALUES(1,'A'),(1,'B');")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.journal.sync("table", self.table)
        self.assertEqual(list(self.journal.events()), [])
        self.execute("UPDATE projects SET id='1' WHERE name='B';")
        self.assertEqual({e.key for e in self.journal.sync("table", self.table)}, {'"1"', '1'})

    def test_sqlite_read_constraints(self):
        with self.assertRaises(sqlite3.OperationalError):
            self.journal.sync("table", self.table)
        self.assertFalse(self.db.exists())
        self.execute("CREATE TABLE projects(id, name); INSERT INTO projects VALUES(NULL,'A');")
        with self.assertRaises(ValueError):
            self.journal.sync("table", self.table)
        with self.assertRaises(ValueError):
            self.journal.sync("table", SQLiteConnector(self.db, "projects", "bogus"))
        with self.assertRaisesRegex(ValueError, "separate"):
            ChangeJournal(self.db).sync("table", self.table)
        with self.assertRaisesRegex(ValueError, "unrelated"):
            ChangeJournal(self.db).sync("docs", self.files)
        self.execute("UPDATE projects SET id=123, name=X'FF';")
        with self.assertRaisesRegex(ValueError, "Binary"):
            self.journal.sync("table", self.table)
        self.assertEqual(list(self.journal.events()), [])

    def test_custom_connector_interrupted_after_first_item(self):
        class Pages:
            scope = "pages:v1"

            def scan(self):
                yield "a", SourceRecord.from_text("partial")
                raise TimeoutError("Second page failed")

        with self.assertRaises(TimeoutError):
            self.journal.sync("pages", Pages())
        self.assertEqual(list(self.journal.events()), [])

    def test_cli_watch_and_cursor_without_payloads(self):
        self.path.write_text("Private body")
        args = ["--state", str(self.state)]
        stream = StringIO()
        with redirect_stdout(stream), patch("opencortex.sync.time.sleep", side_effect=KeyboardInterrupt):
            self.assertEqual(main(args + ["folder", "docs", str(self.folder), "--watch", "1"]), 130)
        self.assertNotIn("Private body", stream.getvalue())
        self.assertEqual(json.loads(stream.getvalue())["kind"], "created")
        with redirect_stdout(StringIO()) as replay:
            self.assertEqual(main(args + ["events", "--after", "1"]), 0)
        self.assertEqual(replay.getvalue(), "")

    def test_replay_is_bounded_while_writer_appends(self):
        self.execute("CREATE TABLE projects(id INTEGER PRIMARY KEY);"
                     + "".join(f"INSERT INTO projects VALUES({i});" for i in range(70)))
        first = self.journal.sync("portfolio", self.table)
        replay = self.journal.events()
        self.assertEqual(next(replay), first[0])
        self.execute("INSERT INTO projects VALUES(99);")
        new = self.journal.sync("portfolio", self.table)
        self.assertEqual(list(replay), first[1:])
        self.assertEqual(list(self.journal.events(first[-1].sequence)), new)

import json
import sqlite3
import unittest
from contextlib import closing, redirect_stdout
from datetime import datetime
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from opencortex.connectors import FolderConnector, SQLiteConnector
from opencortex.journal import ChangeJournal
from opencortex.store import GraphStore
from opencortex.sync import main


class StoreTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.files = self.path / "documents"
        self.files.mkdir()
        self.source = FolderConnector(self.files)
        self.journal = ChangeJournal(self.path / "journal.db")
        self.record = self.files / "budget.csv"

    def sync_at(self, when):
        # Control the observation clock independently of effective dates.
        with patch("opencortex.journal.datetime") as clock:
            clock.now.return_value = datetime.fromisoformat(when)
            return self.journal.sync("files", self.source)

    def test_upgrade_existing_journal_and_rebuild_identical_graph(self):
        self.record.write_text("id,forecast\n17,120\n")
        self.journal.sync("files", self.source)
        store = GraphStore(self.journal)
        self.assertEqual(store.index(), 1)
        initial = store.graph()
        self.assertEqual(len(initial.graph.edges), 2)
        forecast = next(f for f in initial.batch.facts if f.predicate == "forecast")
        self.assertEqual(forecast.evidence[0].location, {"kind":"cell","row_index":0,"column":"forecast"})
        self.assertEqual(forecast.evidence[0].text, "120")
        self.record.unlink()
        restarted = GraphStore(ChangeJournal(self.journal.path))
        self.assertEqual(restarted.index(), 0)
        self.assertEqual(restarted.graph().graph.to_json(), initial.graph.to_json())
        self.assertEqual(restarted.index(rebuild=True), 1)
        replay = restarted.graph()
        self.assertEqual(replay.graph.to_json(), initial.graph.to_json())
        self.assertEqual(replay.evidence_graph.to_json(), initial.evidence_graph.to_json())

    def test_link_explicit_references_and_retain_conflicting_values(self):
        (self.files / "note.json").write_text(json.dumps({
            "identity_key":"project:17", "status":"red", "owner":{"$ref":"team:ops"},
        }))
        (self.files / "ops.json").write_text('[{"identity_key":"team:ops","name":"Operations"}]')
        (self.files / "report.md").write_text("identity_key: project:17\nstatus: green\n")
        (self.files / "message.eml").write_text("Subject: A\n\nidentity_key: project:17\nstatus: green")
        (self.files / "plain.txt").write_text("Unstructured prose without any fields.")
        self.journal.sync("files", self.source)
        store = GraphStore(self.journal)
        store.index()
        self.assertEqual(store.errors(), {})
        graph = store.graph().graph
        owner, = [e for e in graph.edges if e.type == "owner"]
        self.assertEqual((owner.source_id, owner.target_id), ("ref:project:17", "ref:team:ops"))
        status = {e.properties["object"]: e.properties["assertion_count"]
                  for e in graph.edges if e.type == "status"}
        self.assertEqual(status, {"red":1, "green":2})
        self.assertEqual(len(graph.edges), 4)
        (self.files / "report.md").unlink()
        self.journal.sync("files", self.source)
        store.index()
        green, = [e for e in store.graph().graph.edges if e.properties["object"] == "green"]
        self.assertEqual(green.properties["assertion_count"], 1)

    def test_sqlite_key_is_scoped_and_numeric_types_are_preserved(self):
        db = self.path / "source.db"
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("CREATE TABLE p(id INTEGER PRIMARY KEY, forecast INTEGER)")
            conn.execute("INSERT INTO p VALUES(17,0)")
        self.record.write_text("id,forecast\n17,0\n")
        self.journal.sync("files", self.source)
        self.journal.sync("db", SQLiteConnector(db, "p", "id"))
        store = GraphStore(self.journal)
        store.index()
        facts = [f for f in store.graph().batch.facts if f.predicate == "forecast"]
        self.assertEqual(len({f.subject for f in facts}), 2)
        self.assertEqual({f.properties["rdf_datatype"] for f in facts}, {"str", "int"})

    def test_rejection_is_local_and_preserves_last_good_state(self):
        self.record.write_text("id,forecast\n1,90\n")
        self.journal.sync("files", self.source)
        self.record.write_text("id,forecast\n1,100\n1,400\n")
        (self.files / "other.txt").write_text("status: accepted")
        self.journal.sync("files", self.source)
        store = GraphStore(self.journal)
        self.assertEqual(store.index(), 3)
        self.assertIn("Duplicate", store.errors()[2])
        self.assertEqual({f.object for f in store.graph().batch.facts}, {"1","90","accepted"})
        self.record.write_text("id,forecast\n1,100\n")
        self.journal.sync("files", self.source)
        self.assertEqual(store.index(), 1)
        self.assertEqual({f.object for f in store.graph().batch.facts}, {"1","100","accepted"})

    def test_interrupted_rebuild_preserves_graph_and_cursor(self):
        self.record.write_text("id,forecast\n1,100\n")
        self.journal.sync("files", self.source)
        store = GraphStore(self.journal)
        store.index()
        before = store.graph().graph.to_json()
        with patch("opencortex.store.extract", side_effect=RuntimeError("interrupted")):
            with self.assertRaises(RuntimeError):
                store.index(rebuild=True)
        self.assertEqual(store.graph().graph.to_json(), before)
        self.assertEqual(store.index(), 0)

    def test_corrected_forecast_two_clocks(self):
        self.record.write_text("id,forecast,valid_from\n17,120,2026-06-01\n")
        self.sync_at("2026-06-01T12:00:00Z")
        self.record.write_text("id,forecast,valid_from\n17,135,2026-06-02\n")
        self.sync_at("2026-06-05T12:00:00Z")
        store = GraphStore(self.journal)
        self.assertEqual(store.index(), 2)

        def forecast(valid, known):
            result = store.graph(valid_at=valid, known_at=known)
            return [f.object for f in result.batch.facts if f.predicate == "forecast"]

        self.assertEqual(forecast("2026-06-02", "2026-06-01"), [])
        self.assertEqual(forecast("2026-06-02", "2026-06-02"), ["120"])
        self.assertEqual(forecast("2026-06-01", "2026-06-06"), ["120"])
        self.assertEqual(forecast("2026-06-02", "2026-06-05T12:59:59+01:00"), ["120"])
        self.assertEqual(forecast("2026-06-02", "2026-06-05T13:00:00+01:00"), ["135"])
        self.assertEqual(forecast("2026-06-02", "2026-06-06"), ["135"])
        self.assertEqual(store.index(rebuild=True), 2)
        self.assertEqual(forecast("2026-06-02", "2026-06-02"), ["120"])
        self.assertEqual(forecast("2026-06-02", "2026-06-06"), ["135"])
        with self.assertRaises(ValueError):
            store.graph(known_at="2026-06-02T01:00:00")

    def test_scheduled_replacement_expiry_and_row_removal(self):
        self.record.write_text("id,forecast\n1,100\n2,200\n")
        self.sync_at("2026-06-01T00:00:00Z")
        self.record.write_text("id,forecast,valid_from,valid_to\n1,125,2026-06-05,2026-06-07\n")
        self.sync_at("2026-06-03T00:00:00Z")
        store = GraphStore(self.journal)
        store.index()

        def values(day):
            result = store.graph(valid_at=f"2026-06-0{day}", known_at="2026-06-09")
            return {f.object for f in result.batch.facts if f.predicate == "forecast"}

        self.assertEqual(values(2), {"100","200"})
        self.assertEqual(values(3), {"100"})
        self.assertEqual(values(5), {"125"})
        self.assertEqual(values(7), set())
        self.record.unlink()
        self.sync_at("2026-06-06T00:00:00Z")
        store.index()
        self.assertEqual(values(5), {"125"})
        self.assertEqual(values(6), set())
        self.assertEqual(len(store.graph(valid_at="2026-06-06", known_at="2026-06-05").graph.edges), 2)

    def test_invalid_date_and_untrusted_ref_are_rejected(self):
        self.record.write_text("valid_from,valid_to,amount\n2026-01-02,2026-01-01,200\n")
        (self.files / "invalid.json").write_text('{"who":{"$ref":"unscoped"}}')
        self.journal.sync("files", self.source)
        store = GraphStore(self.journal)
        store.index()
        self.assertEqual(len(store.errors()), 2)
        self.assertFalse(store.graph().graph.edges)

    def test_cli_historical_view_and_rebuild(self):
        self.record.write_text("id,amount,valid_from\n1,100,2026-06-01\n")
        args = ["--state", str(self.journal.path)]
        def cli(*command):
            with redirect_stdout(StringIO()) as out:
                self.assertEqual(main(args + list(command)), 0)
            return json.loads(out.getvalue())
        cli("folder", "files", str(self.files))
        self.assertEqual(cli("index")["consumed"], 0)
        self.assertEqual(cli("index", "--rebuild")["consumed"], 1)
        self.assertEqual(cli("graph", "--valid-at", "2026-05-31")["edges"], [])
        self.assertEqual(len(cli("graph", "--valid-at", "2026-06-01")["edges"]), 2)
        self.assertGreater(len(cli("graph", "--evidence", "--valid-at", "2026-06-01")["nodes"]), 0)

    def test_json_citations_and_provenance_are_specific_to_the_value(self):
        (self.files / "data.json").write_text(
            '{"z":"£", "extra":{"a":8}, "forecast":135, "identity_key":"project:17"}',
            encoding="utf-8",
        )
        self.journal.sync("files", self.source)
        store = GraphStore(self.journal)
        store.index()
        result = store.graph()
        forecast, = [f for f in result.batch.facts if f.predicate == "forecast"]
        self.assertEqual(forecast.evidence[0].text, '"forecast":135')
        self.assertEqual(forecast.provenance_metadata["key"], "data.json")

    def test_backdated_correction_same_start_and_distinct_knowledge_times(self):
        self.record.write_text("id,price,valid_from\n7,50,2026-01-01\n")
        self.sync_at("2026-02-01T00:00:00Z")
        self.record.write_text("id,price,valid_from\n7,55,2026-01-01\n")
        self.sync_at("2026-03-01T00:00:00Z")
        store = GraphStore(self.journal)
        store.index()
        for known, expected in [("2026-01-31", []), ("2026-02-01", ["50"]), ("2026-03-01", ["55"])]:
            results = store.graph(valid_at="2026-01-10", known_at=known)
            self.assertEqual([f.object for f in results.batch.facts if f.predicate == "price"], expected)

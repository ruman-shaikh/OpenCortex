from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from opencortex.connectors import FolderConnector
from opencortex.extraction import extract
from opencortex.knowledge import SourceRecord
from opencortex.pipelines import Router, profile
from opencortex.research import Monitor, Source, Trigger
from opencortex.research_demo import demo


class Feed:
    scope = "local:feed"

    def __init__(self):
        self.row = {"code": "A17", "cost": 32}

    def scan(self):
        yield "item", SourceRecord.from_rows([self.row], source_type="csv", source_name="feed")


class ResearchTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.state = self.root / "journal.db"
        self.docs = self.root / "documents"
        self.docs.mkdir()
        self.brief = self.docs / "plan.md"
        self.brief.write_text("Budget for A17")
        self.feed = Feed()

    def monitor(self, rule=Trigger(), **kwargs):
        return Monitor(self.state, {
            "work": Source(FolderConnector(self.docs), rule),
            "feed": Source(self.feed),
        }, **kwargs)

    def test_two_directions_and_feedback(self):
        monitor = demo(self.root)
        a, b = monitor.reviews()
        self.assertEqual(a["trail"]["links"], ["PX-42", "V17"])
        self.assertEqual(b["trail"]["links"], ["V17", "PX-42"])
        self.assertIn("July", a["message"])
        self.assertIn("August", b["message"])
        self.assertIn("June", b["message"])
        for review in (a, b):
            for node in review["trail"]["nodes"]:
                for fact in node["facts"]:
                    self.assertTrue(fact["evidence"][0]["location"])
        self.assertEqual(monitor.tick(), [])
        reader = Monitor(self.root / "state.db", monitor.sources)
        with self.assertRaises(PermissionError):
            reader.decide(a["id"], "accept")
        monitor.decide(a["id"], "dismiss", "already known")
        monitor.decide(b["id"], "accept")
        self.assertEqual(next(reader.reviews())["feedback"], "already known")
        with self.assertRaises(ValueError):
            monitor.decide(a["id"], "accept")
        self.assertNotIn("August", (self.root / "docs/brief.md").read_text())
        restricted = Monitor(self.root / "state.db", {"briefs": monitor.sources["briefs"]},
                             can_decide=True)
        self.assertFalse(list(restricted.reviews()))
        with self.assertRaises(PermissionError):
            restricted.decide(a["id"], "accept")
        now = datetime.now(timezone.utc)
        self.assertEqual({n.source for n in restricted.contexts(valid_at=now, known_at=now)}, {"briefs"})

    def test_accumulation_idle_restart_and_revert(self):
        rule = Trigger(minimum=4, idle_seconds=60)
        monitor = self.monitor(rule)
        self.assertFalse(monitor.tick())
        later = datetime.now(timezone.utc) + timedelta(minutes=2)
        self.brief.write_text("Budget for A17!!")
        self.assertFalse(monitor.tick(now=later))
        self.brief.write_text("Budget for A17")
        self.assertFalse(monitor.tick(now=later))
        self.brief.write_text("Budget for A17!!!!")
        self.assertFalse(monitor.tick())
        self.assertEqual(self.monitor(rule).tick(now=later), [1])
        self.assertFalse(monitor.tick(now=later))
        self.assertEqual(len(list(monitor.journal.events())), 5)

    def test_scheduled_review_and_deduplication(self):
        monitor = self.monitor(Trigger(interval_seconds=30))
        self.assertFalse(monitor.tick())
        start = datetime.now(timezone.utc)
        self.assertFalse(monitor.tick(now=start + timedelta(seconds=20)))
        self.assertEqual(monitor.tick(now=start + timedelta(seconds=31)), [1])
        self.assertFalse(monitor.tick(now=start + timedelta(seconds=62)))
        self.feed.row["cost"] = 44
        self.assertEqual(monitor.tick(now=start + timedelta(seconds=93)), [2])
        self.assertIn("44", list(monitor.reviews())[-1]["message"])

    def test_connector_extractor_and_abstaining_backend(self):
        calls = []

        def pipeline(event):
            calls.append(profile(event.snapshot).kind)
            return extract(event)

        class Quiet:
            def recommend(self, trail, intent):
                calls.append(intent)
                return None

        monitor = self.monitor(Trigger(intent="budget"), router=Router({"feed": pipeline}),
                               backend=Quiet())
        monitor.tick()
        self.brief.write_text("Budget for A17 updated")
        self.assertFalse(monitor.tick())
        self.assertEqual(calls, ["structured", "budget"])
        self.assertFalse(list(monitor.reviews()))

    def test_historical_conflict_expiry_and_replay(self):
        self.feed.row = {"identity_key": "org:42", "cost": 18, "valid_to": "2090-01-01"}
        self.brief.write_text("identity_key: org:42\ncost: 18")
        monitor = self.monitor()
        monitor.tick()
        before = datetime.now(timezone.utc)
        self.brief.write_text("identity_key: org:42\ncost: 23")
        self.assertEqual(monitor.tick(), [1])
        self.assertIn("conflicting", next(monitor.reviews())["message"])
        now = datetime.now(timezone.utc)
        for rebuild in (False, True):
            monitor.store.index(rebuild=rebuild)
            historical = monitor.contexts(valid_at=now, known_at=before)
            self.assertEqual({f.object for n in historical for f in n.facts}, {"18"})
            current = monitor.contexts(valid_at="2091-01-01", known_at=now)
            self.assertEqual([n.source for n in current], ["work"])

    def test_changed_identifier_limits_search_and_hops(self):
        monitor = self.monitor(Trigger(hops=1))
        (self.docs / "index.json").write_text('{"nested":{"link":"A17","code":"B22"}}')
        self.assertFalse(monitor.tick())
        self.brief.write_text("Budget for A17\nReview B22")
        self.assertFalse(monitor.tick())
        self.brief.write_text("Budget for A17\nReview B22 today")
        self.assertEqual(self.monitor().tick(), [1])
        self.assertEqual(next(monitor.reviews())["trail"]["links"], ["B22", "A17"])

    def test_new_document_after_empty_baseline(self):
        self.brief.unlink()
        monitor = self.monitor()
        monitor.tick()
        self.brief.write_text("No common subject")
        self.assertFalse(monitor.tick())
        (self.docs / "second.md").write_text("Check A17")
        self.assertEqual(monitor.tick(), [1])

    def test_presentation_research_never_modifies_deck(self):
        from pptx import Presentation
        from opencortex.connectors import PresentationConnector

        path = self.root / "review.pptx"
        deck = Presentation()
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        box = slide.shapes.add_textbox(0, 0, 1000000, 1000000)
        box.text = "Review"
        deck.save(path)
        monitor = Monitor(self.state, {
            "slides": Source(PresentationConnector(path), Trigger()),
            "feed": Source(self.feed),
        }, can_decide=True)
        monitor.tick()
        box.text = "Review A17"
        deck.save(path)
        original = path.read_bytes()
        self.assertEqual(monitor.tick(), [1])
        review = next(monitor.reviews())
        self.assertIn("cost = 32", review["message"])
        self.assertEqual(review["trail"]["nodes"][0]["key"], str(slide.slide_id))
        monitor.decide(1, "accept")
        self.assertEqual(original, path.read_bytes())
        self.assertFalse(monitor.tick())

    def test_backend_failure_retries_without_losing_pending_work(self):
        class Interrupted:
            def recommend(self, trail, intent):
                raise RuntimeError("interrupted")

        monitor = self.monitor(backend=Interrupted())
        monitor.tick()
        self.brief.write_text("A17 cost review")
        with self.assertRaises(RuntimeError):
            monitor.tick()
        self.assertFalse(list(monitor.reviews()))
        resumed = self.monitor()
        self.assertEqual(next(resumed.watch(1)), 1)
        self.assertTrue(next(resumed.reviews())["trail"]["previous_sequence"])
        self.assertFalse(resumed.tick())

    def test_custom_pipeline_cannot_misattribute_evidence(self):
        def incorrect(event):
            records = extract(event)
            records[0].facts[0].provenance_metadata["collection"] = "work"
            return records

        monitor = self.monitor(router=Router({"feed": incorrect}))
        monitor.tick()
        self.assertIn("provenance", next(iter(monitor.store.errors().values())))
        self.brief.write_text("A17 cost review")
        self.assertFalse(monitor.tick())

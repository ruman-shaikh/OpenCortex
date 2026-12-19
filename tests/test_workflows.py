from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from pptx import Presentation

from opencortex.workflows import pharma, slides
from opencortex.workflows.config import catalogue
from opencortex.workflows.engine import Runner
from opencortex.workflows.evaluation import benchmark, report, score
from opencortex.workflows.sample import create


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "workspace"
        create(self.root)
        self.runner = Runner(self.root)
        self.deck = self.root / "review.pptx"
        self.original = self.deck.read_bytes()

    def read(self, name):
        return json.loads((self.root / name).read_bytes())

    def write(self, name, obj):
        (self.root / name).write_text(json.dumps(obj))

    def configure(self, idx=0, **fields):
        rules = self.read("workflows.json")
        rules[idx].update(fields)
        self.write("workflows.json", rules)

    def scan(self, **options):
        return {r["name"]: r for r in self.runner.tick(**options)}

    def test_project_time_focus_and_cancellation(self):
        self.configure(1, enabled=False)
        original = self.read("calendar.json")[0]
        for changes in ({"project": "project:other"}, {"document": "other.pptx"},
                        {"cancelled": True}, {"start": "2020-01-01T00:00:00Z"},
                        {"start": "2099-01-01T00:00:00Z"}):
            self.write("calendar.json", [dict(original, **changes)])
            self.assertEqual(self.scan(), {})
        self.write("calendar.json", [original])
        self.write("active.json", {"document": "other.pptx"})
        self.assertEqual(self.scan(), {})
        self.write("active.json", {"document": "review.pptx"})
        self.assertEqual(self.scan()["forecast"]["state"], "pending")

    def test_time_window_changes_without_a_source_change(self):
        event = self.read("calendar.json")[0]
        self.configure(horizon_hours=1)
        self.assertNotIn("forecast", self.scan())
        then = datetime.fromisoformat(event["start"]) - timedelta(minutes=30)
        with patch("opencortex.workflows.engine._now", return_value=then):
            self.assertIn("forecast", self.scan())

    def test_timed_calendar_export(self):
        self.configure(event_id="meeting")
        start = self.read("calendar.json")[0]["start"]
        item = {"id": "meeting", "start": {"dateTime": start}}
        self.write("calendar.json", {"items": [dict(item, status="cancelled")]})
        self.assertNotIn("forecast", self.scan())
        self.write("calendar.json", {"items": [item]})
        self.assertEqual(self.scan()["forecast"]["inputs"]["context"]["event"], "meeting")

    def test_resume_checkpoint_with_citations(self):
        first = self.scan(steps=1)["forecast"]
        self.assertEqual(first["calls"], 1)
        self.runner = Runner(self.root)
        resumed = self.scan()["forecast"]
        self.assertEqual(resumed["id"], first["id"])
        self.assertEqual(resumed["calls"], 2)
        self.assertEqual(resumed["inputs"], first["inputs"])
        loc = resumed["inputs"]["facts"]["evidence"][0]["locations"][0]
        self.assertEqual(loc, {"kind": "cell", "column": "forecast", "row_index": 0})
        self.assertEqual(self.scan(), {})

    def test_budget_survives_restart(self):
        self.configure(max_calls=1)
        self.scan(steps=1)
        self.runner = Runner(self.root)
        results = self.scan()
        self.assertEqual(results["forecast"]["state"], "budget_exhausted")
        self.assertEqual(results["landscape"]["state"], "suggested")
        self.assertEqual(self.deck.read_bytes(), self.original)

    def test_expired_checkpoint(self):
        self.configure(timeout_seconds=1)
        self.scan(steps=1)
        then = datetime.now(timezone.utc) + timedelta(minutes=1)
        with patch("opencortex.workflows.engine._now", return_value=then):
            self.assertEqual(self.scan()["forecast"]["state"], "budget_exhausted")

    def test_workflows_and_sources_are_independent(self):
        self.configure(enabled=False)
        (self.root / "finance.csv").unlink()
        self.assertEqual(set(self.scan()), {"landscape"})
        self.configure(enabled=True)
        self.configure(1, enabled=False)
        self.assertEqual(self.scan()["forecast"]["state"], "error")
        self.assertEqual(self.runner.history()[0]["state"], "stale")

    def test_paths_and_symlinks(self):
        self.configure(source="../outside.csv")
        self.assertEqual(self.scan()["forecast"]["state"], "error")
        (self.root / "link.csv").symlink_to(self.root / "finance.csv")
        self.configure(source="link.csv")
        self.assertEqual(self.scan()["forecast"]["state"], "error")
        self.assertEqual(self.deck.read_bytes(), self.original)

    def test_invalid_duplicate_or_ambiguous_configuration(self):
        rules = self.read("workflows.json")
        for invalid in ([rules[0], rules[0]], [dict(rules[0], mode="review", reviewer=None)],
                        [dict(rules[1], mode="automatic")], [dict(rules[1], refresh_minutes=60)]):
            self.write("workflows.json", invalid)
            with self.assertRaises(ValueError):
                catalogue(self.root)

    def test_rejected_source_does_not_fall_back_to_previous_value(self):
        self.scan()
        (self.root / "finance.csv").write_text(
            "identity_key,forecast\nproject:atlas,110\nproject:atlas,160\n")
        self.assertEqual(self.scan()["forecast"]["state"], "error")
        with self.assertRaises(ValueError):
            self.runner.decide(1, "approve")
        self.assertEqual(self.deck.read_bytes(), self.original)

    def test_suggest_only_and_wrong_reviewer(self):
        results = self.scan()
        with self.assertRaises(PermissionError):
            self.runner.decide(results["landscape"]["id"], "approve")
        with patch("opencortex.workflows.engine._actor", return_value="another-user"):
            with self.assertRaises(PermissionError):
                self.runner.decide(1, "approve")
        with self.assertRaises(ValueError):
            self.runner.decide(1, "approve", replacement="137")
        self.assertEqual(self.deck.read_bytes(), self.original)

    def test_stale_policy_source_meeting_and_deck(self):
        for change in ("policy", "source", "meeting", "deck"):
            with self.subTest(change=change):
                row = self.scan()["forecast"]
                if change == "policy":
                    self.configure(minimum_delta="3")
                elif change == "source":
                    (self.root / "finance.csv").write_text("identity_key,forecast\nproject:atlas,155\n")
                elif change == "meeting":
                    event = self.read("calendar.json")[0]
                    self.write("calendar.json", [dict(event, id="rescheduled")])
                else:
                    deck = Presentation(self.deck)
                    deck.slides[0].shapes.title.text = "Changed elsewhere"
                    deck.save(self.deck)
                before = self.deck.read_bytes()
                self.assertEqual(self.runner.decide(row["id"], "approve")["state"], "stale")
                self.assertEqual(self.deck.read_bytes(), before)

    def test_precision_edit_preserves_every_other_part_and_retries(self):
        self.scan()
        result = self.runner.decide(1, "approve", replacement="135.00", saved_seconds=45)
        self.assertTrue(result["edited"])
        self.assertEqual((self.runner.state / "run-1/before.pptx").read_bytes(), self.original)
        after = self.deck.read_bytes()
        with ZipFile(BytesIO(self.original)) as a, ZipFile(BytesIO(after)) as b:
            self.assertEqual(a.namelist(), b.namelist())
            diff = [n for n in a.namelist() if a.read(n) != b.read(n)]
            self.assertEqual(diff, ["ppt/slides/slide2.xml"])
            self.assertEqual(a.read(diff[0]).replace(b">120<", b">135.00<"), b.read(diff[0]))
        self.assertEqual(self.runner.decide(1, "approve"), result)
        self.assertEqual(self.scan(), {})
        self.assertEqual(self.deck.read_bytes(), after)
        self.assertEqual(report(self.runner.history(transitions=True))["reported_seconds_saved"], 45)

    def test_reordered_slide_relationships(self):
        deck = Presentation(self.deck)
        ids = deck._element.get_or_add_sldIdLst()
        ids.insert(0, ids[1])
        deck.save(self.deck)
        self.configure(slide=1, mode="automatic")
        self.assertEqual(self.scan()["forecast"]["state"], "applied")
        with ZipFile(self.deck) as z:
            self.assertIn(b">135<", z.read("ppt/slides/slide2.xml"))

    def test_ambiguous_shape_and_corrupt_package_fail_independently(self):
        deck = Presentation(self.deck)
        deck.slides[1].shapes.title.name = "forecast"
        deck.save(self.deck)
        self.assertEqual(self.scan()["forecast"]["state"], "error")
        self.deck.write_bytes(b"broken")
        self.assertEqual(self.scan()["forecast"]["state"], "error")
        self.assertEqual(self.runner.history()[0]["name"], "landscape")

    def test_crash_after_replacement_recovers_once(self):
        self.scan()
        replace = slides.replace

        def interrupt(*args):
            replace(*args)
            raise OSError("simulated interruption")

        with patch.object(slides, "replace", side_effect=interrupt):
            with self.assertRaises(OSError):
                self.runner.decide(1, "approve")
        after = self.deck.read_bytes()
        self.runner = Runner(self.root)
        result = self.scan()["forecast"]
        self.assertTrue(result["recovered"])
        self.assertEqual(result["state"], "applied")
        self.assertEqual(self.scan(), {})
        self.assertEqual(self.deck.read_bytes(), after)

    def test_crash_before_replacement_requires_new_review(self):
        self.scan()
        with patch.object(slides, "replace", side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                self.runner.decide(1, "approve")
        self.assertEqual(self.scan()["forecast"]["state"], "stale")
        self.assertEqual(self.scan()["forecast"]["state"], "pending")
        self.assertEqual(self.deck.read_bytes(), self.original)

    def test_dismiss_suppresses_repeated_suggestion(self):
        self.scan()
        self.runner.decide(1, "dismiss")
        source = self.root / "finance.csv"
        source.write_text("identity_key,forecast,note\nproject:atlas,135,edited\n")
        self.assertEqual(self.scan(), {})
        source.write_text("identity_key,forecast\nproject:atlas,145\n")
        self.assertEqual(self.scan()["forecast"]["proposal"]["new"], "145")

    def test_registry_date_and_portfolio_membership(self):
        path = self.root / "portfolio.csv"
        for nct, date in [("NCT03548935", "2021-11-19"), ("NCT00000000", "2020-01-01")]:
            path.write_text(f"portfolio,nct_id,reviewed\nExample,{nct},{date}\n")
            self.assertNotIn("landscape", self.scan())
        path.write_text("portfolio,nct_id,reviewed\nExample,NCT03548935,2021-11-18\n")
        item = self.scan()["landscape"]["proposal"]
        self.assertIn("2021-11-19", item["brief"])
        self.assertEqual(item["citation"], "https://clinicaltrials.gov/study/NCT03548935")

    def test_live_registry_cache_and_failure(self):
        self.configure(1, source=None, refresh_minutes=60)
        raw = (self.root / "study.json").read_bytes()
        with patch.object(pharma, "download", return_value=raw) as fetch:
            item = self.scan()["landscape"]
            self.assertEqual(item["state"], "suggested")
            self.assertEqual(self.scan(), {})
            fetch.assert_called_once_with("NCT03548935")
        with patch.object(pharma.time, "time", return_value=10**10), patch.object(
                pharma, "download", side_effect=OSError("offline")):
            self.assertEqual(self.scan()["landscape"]["state"], "error")
        with self.assertRaises(ValueError):
            pharma.registry(raw, "NCT00000000")

    def test_feedback_and_misses(self):
        result = benchmark()
        self.assertTrue(result["edit_verified"])
        self.assertEqual((result["hits"], result["correct_silence"]), (3, 9))
        self.assertEqual(result["feedback"]["edited"], 1)
        self.assertEqual(result["feedback"]["dismissed"], 1)
        counts = score([dict(expected=True, observed=False), dict(expected=False, observed=True)])
        self.assertEqual((counts["missed"], counts["false_alarms"]), (1, 1))

    def test_portfolio_acceptance_survives_an_unrelated_update(self):
        row = self.scan()["landscape"]
        self.runner.decide(row["id"], "accept")
        with (self.root / "portfolio.csv").open("a") as stream:
            stream.write("Unrelated,NCT00000000,2025-01-01\n")
        self.assertEqual(self.scan(), {})
        study = self.read("study.json")
        study["protocolSection"]["statusModule"]["lastUpdatePostDateStruct"]["date"] = "2022-01-01"
        self.write("study.json", study)
        self.assertIn("2022-01-01", self.scan()["landscape"]["proposal"]["brief"])

    def test_retry_after_backup_before_intent(self):
        self.scan()
        space = self.runner.state / "run-1"
        space.mkdir()
        (space / "before.pptx").write_bytes(self.original)
        self.assertEqual(self.runner.decide(1, "approve")["state"], "applied")

    def test_source_changes_during_render(self):
        self.scan()
        render = slides.render

        def changed(*args):
            result = render(*args)
            (self.root / "finance.csv").write_text("identity_key,forecast\nproject:atlas,180\n")
            return result

        with patch.object(slides, "render", side_effect=changed):
            self.assertEqual(self.runner.decide(1, "approve")["state"], "stale")
        self.assertEqual(self.deck.read_bytes(), self.original)

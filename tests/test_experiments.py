import json
import tempfile
import unittest
from pathlib import Path

import comparison
import experiments as ex


def record(key, runs, journal, workload="Edit clip"):
    run = ex.begin(key, workload, runs, journal)
    runs[key] = ex.finish(run, [[23, 48, None]] * 30, journal)


class Experiments(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "sample.json"
        self.runs = {}
        self.old = [{"uid": "old", "state": "applied", "batch": "original"}]
        self.batch = [{"uid": str(i), "batch": "focus", "batch_size": 2, "state": "applied"} for i in range(2)]

    def test_batch_and_new_baseline(self):
        record("A", self.runs, self.old)
        self.path.write_text(json.dumps(self.runs))
        runs = ex.load_runs(self.path)
        record("B", runs, self.batch + self.old)
        self.assertEqual(runs["B"]["batch"], "focus")
        self.assertFalse(ex.unpaired(runs))
        record("A", runs, self.old)
        self.assertTrue(ex.unpaired(runs))
        self.assertIn("Unpaired", comparison.report(runs))
        self.assertTrue(all(delta == "—" for *_, delta in comparison.summary(runs)))

    def test_partial_or_legacy_batch_never_claims_verification(self):
        record("A", self.runs, self.old)
        for edits in (self.batch[:1], [dict(self.batch[0], batch_size=None)]):
            record("B", self.runs, edits + self.old)
            self.assertNotIn("batch", self.runs["B"])
            self.assertIn("incomplete", ex.status(self.runs))

    def test_no_inferred_link(self):
        for edits in (self.batch + self.old, self.old, [], [dict(self.old[0], state="pending")]):
            record("A", self.runs, [])
            record("B", self.runs, edits, "Different scene")
            self.assertTrue(ex.unpaired(self.runs))
            self.assertNotIn("batch", self.runs["B"])
        record("B", self.runs, self.batch + self.old)
        self.assertNotIn("batch", self.runs["B"])

    def test_restore_and_edits_during_capture(self):
        record("A", self.runs, self.old)
        b = ex.begin("B", "Edit clip", self.runs, self.batch + self.old)
        self.old[0]["state"] = "restored"
        run = ex.finish(b, [[4]], self.batch + self.old)
        self.assertIn("during", run["note"])
        self.assertNotIn("batch", run)
        record("B", self.runs, self.batch + self.old)
        self.assertNotIn("batch", self.runs["B"])

    def test_legacy_and_recovery(self):
        legacy = {key: {"date": "old", "rows": [[24, 43, None]]} for key in "AB"}
        self.path.write_text(json.dumps(legacy))
        loaded = ex.load_runs(self.path)
        self.assertIn("Legacy", ex.status(loaded))
        self.assertEqual(list(comparison.summary(loaded))[2][1].count, 0)
        for data in ("{", "[]", '{"A":{"date":"old","rows":[[1,"bad"]]}}'):
            self.path.write_text(data)
            with self.assertRaises(ValueError):
                ex.load_runs(self.path)
            self.assertEqual(self.path.read_text(), data)

    def test_frames_are_separate(self):
        capture = dict(Frames=2500, DurationSeconds=42, OnePercentLowFPS=41, P99Ms=19, InvalidRows=1)
        frame = dict(Schema="illusion.frames.v1", A=capture, B=capture, Warnings=["Different workloads"])
        self.path.write_text(json.dumps(frame), encoding="utf-8-sig")
        text = ex.frame_summary(self.path)
        self.assertIn("Different workloads", text)
        self.assertIn("41.0 FPS", text)
        capture["P99Ms"] = -2
        self.path.write_text(json.dumps(frame))
        with self.assertRaises(ValueError):
            ex.frame_summary(self.path)

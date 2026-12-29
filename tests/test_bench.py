"""PresentMon itself is never run here. A stand-in script plays its part."""

import hashlib
import io
import random
import sys
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import bench
import boost
import fetch_presentmon
from bench import BETTER, FRAME_METRICS, MIXED, NO_DIFFERENCE, NO_VERDICT, WORSE, Metric, Run

DATA = Path(__file__).parent / "data"  # Written by PresentMon 2.6.1 from Intel's public sample trace
HEAD = {
    "v1": "Application,ProcessID,SwapChainAddress,Runtime,Dropped,PresentMode,msBetweenPresents",
    "v2": "Application,ProcessID,SwapChainAddress,FrameType,PresentMode,FrameTime,DisplayedTime",
    "new": "Application,ProcessID,SwapChainAddress,FrameType,PresentMode,MsBetweenPresents,"
    "MsUntilDisplayed,MsBetweenAppStart",
}
FPS = FRAME_METRICS[0]


class Files(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "frames.csv"

    def write(self, layout, rows):
        self.path.write_text("\n".join([HEAD[layout], *rows, ""]), encoding="utf-8-sig")
        return self.path


class Parsing(Files):
    def test_real_files_agree_in_every_layout(self):
        seen = {
            k: bench.parse_csv(DATA / f"presentmon-{k}.csv", app="dwm.exe")
            for k in ("default", "v1", "v2")
        }
        # DWM drew 40 frames on two swap chains. Version 1 also lists frames that were still in flight.
        self.assertEqual([(f.frames, f.other) for f in seen.values()], [(25, 15), (26, 17), (25, 15)])
        self.assertEqual({f.dropped for f in seen.values()}, {0})
        for f in seen.values():
            self.assertAlmostEqual(f.fps, seen["v1"].fps, delta=1)
            self.assertIsNone(f.low)  # Forty frames cannot give a 1% low.
            self.assertEqual(f.invalid, 0)
        self.assertIsNone(seen["v1"].generated)
        self.assertEqual(seen["v2"].generated, 0)
        self.assertEqual(seen["default"].fps, seen["v2"].fps)
        self.assertNotEqual(bench.parse_csv(DATA / "presentmon-v2.csv").app, "dwm.exe")

    def test_statistics(self):
        rows = [f"g.exe,9,0xA,DXGI,0,Composed: Flip,{t}" for t in [10] * 198 + [50, 40]]
        f = bench.parse_csv(self.write("v1", rows))
        self.assertEqual((f.frames, f.dropped, f.generated, f.other), (200, 0, None, 0))
        self.assertAlmostEqual(f.fps, 1000 * 200 / 2070)
        self.assertAlmostEqual(f.low, 1000 / 45)
        self.assertEqual(f.p99, 10)
        self.assertAlmostEqual(f.seconds, 2.07)

    def test_dropped_and_generated_stay_apart(self):
        rows = [f"g.exe,9,0xA,Application,Composed: Flip,10,{'NA' if i < 5 else 10}" for i in range(100)]
        rows += ["g.exe,9,0xA,Intel XeSS-FG,Composed: Flip,0,5"] * 60 + [
            "g.exe,9,0xA,AMD AFMF,Composed: Flip,0,5"
        ] * 40
        rows += ["g.exe,9,0xA,Application,Composed: Flip,0.0000,5"] * 3
        f = bench.parse_csv(self.write("v2", rows))
        self.assertEqual((f.frames, f.dropped, f.generated, f.skipped), (100, 5, 100, 3))
        self.assertAlmostEqual(f.fps, 100)
        rows = [
            "g.exe,9,0xA,Application,Composed: Flip,10,NA,10",
            "g.exe,9,0xA,Application,Composed: Flip,10,5,10",
        ]
        f = bench.parse_csv(self.write("new", rows))
        self.assertEqual((f.frames, f.dropped, f.basis), (2, 1, "msbetweenappstart"))

    def test_repeated_pictures_are_not_frames(self):
        repeat = "g.exe,9,0xA,Repeated,Composed: Flip,20,NA"
        with self.assertRaisesRegex(ValueError, "no frames"):
            bench.parse_csv(self.write("v2", [repeat] * 300))
        real = "g.exe,9,0xA,Application,Composed: Flip,20,20"
        f = bench.parse_csv(self.write("v2", [real] * 300 + [repeat] * 300))
        self.assertEqual((f.frames, f.repeated, f.dropped, round(f.fps)), (300, 300, 0, 50))
        self.assertIn("no new frame", bench.frame_flags(f, 6)[0])

    def test_hidden_and_switching_games_are_flagged(self):
        def flags(rows, seconds=6):
            return " ".join(bench.frame_flags(bench.parse_csv(self.write("v2", rows)), seconds))

        lost = ["g.exe,9,0xA,Application,Composed: Flip,20,NA"] * 300
        self.assertIn("0 of 300 frames reached the screen", flags(lost))
        # 1000 FPS on a 60 Hz screen loses most frames, and that is fine.
        fast = [
            f"g.exe,9,0xA,Application,Composed: Flip,1,{'5' if i % 16 == 0 else 'NA'}"
            for i in range(6000)
        ]
        self.assertEqual(flags(fast), "")
        both = [
            f"g.exe,9,0xA,Application,{'Composed: Flip' if i < 100 else 'Hardware: Legacy Flip'},20,20"
            for i in range(300)
        ]
        self.assertIn("switched between window and full screen", flags(both))

    def test_a_copy_is_recognized_by_its_frames(self):
        """Saving a file again changes its bytes, the process number and the name, but not the frames."""
        times = [10 + n % 7 for n in range(400)]
        rows = lambda pid, app="g.exe", times=times: [f"{app},{pid},0xA,DXGI,0,x,{t}" for t in times]  # noqa: E731
        first = bench.parse_csv(self.write("v1", rows(5)))
        again = bench.parse_csv(self.write("v1", ["", *rows(77, "other.exe")]))
        self.assertEqual(first.mark, again.mark)
        self.assertEqual((first.pid, again.pid), (5, 77))
        self.assertNotEqual(first.mark, bench.parse_csv(self.write("v1", rows(5, times=times[::-1]))).mark)
        self.assertNotEqual(first.mark, bench.parse_csv(self.write("v1", rows(5, times=[*times, 11]))).mark)

    def test_busiest_chain_and_target(self):
        rows = (
            ["dwm.exe,1,0xD,DXGI,0,x,5"] * 50
            + ["g.exe,9,0xA,DXGI,0,x,10"] * 20
            + ["g.exe,9,0xB,DXGI,0,x,1"] * 5
        )
        self.write("v1", rows)
        f = bench.parse_csv(self.path)
        self.assertEqual((f.app, f.frames, f.other), ("g.exe", 20, 5))
        self.assertEqual(bench.parse_csv(self.path, pid=1).app, "dwm.exe")
        self.assertEqual(bench.parse_csv(self.path, app="G.EXE").frames, 20)
        with self.assertRaisesRegex(ValueError, "no frames"):
            bench.parse_csv(self.path, app="other.exe")

    def test_a_field_too_long_for_csv_is_a_damaged_file(self):
        with self.assertRaises(ValueError):
            bench.parse_csv(self.write("v1", ["g.exe,9,0xA,DXGI,0,x," + "1" * 200000]))

    def test_reading_can_be_cancelled(self):
        stop = threading.Event()
        stop.set()
        path = self.write("v1", ["g.exe,9,0xA,DXGI,0,x,10"] * 5000)
        for work in (lambda: bench.parse_csv(path, cancel=stop), lambda: bench.digest(path, cancel=stop)):
            with self.assertRaises(bench.CaptureError) as caught:
                work()
            self.assertEqual(caught.exception.code, "cancelled")

    def test_damaged_rows_are_counted(self):
        good = ["g.exe,9,0xA,DXGI,0,x,10"] * 10
        f = bench.parse_csv(self.write("v1", good + ["g.exe,9,0xA", "g.exe,x,0xA,DXGI,0,x,10",
                                                      "g.exe,9,0xA,DXGI,0,x,oops", "g.exe,9,0xA,DXGI,0,x,-4",
                                                      "g.exe,9,0xA,DXGI,0,x,nan"]))  # fmt: skip
        self.assertEqual((f.frames, f.invalid), (10, 5))
        for text in ("", "a,b\n1,2\n", HEAD["v1"]):
            self.path.write_text(text)
            with self.assertRaises(ValueError):
                bench.parse_csv(self.path)


FAKE = """
import sys, time
from pathlib import Path
mode, log, args = sys.argv[1], Path(sys.argv[2]), sys.argv[3:]
if '--terminate_existing_session' in args:
    log.write_text(args[args.index('--session_name') + 1]); sys.exit(0)
if mode == 'denied':
    sys.stderr.buffer.write('error: failed to start trace session: access denied.'.encode('utf-16-le')); sys.exit(6)
if mode == 'broken': sys.exit(3)
if mode == 'hang':
    name = args[args.index('--session_name') + 1]
    while not log.exists() or log.read_text() != name: time.sleep(.02)
    sys.exit(0)
if mode == 'good': Path(args[args.index('--output_file') + 1]).write_text(Path(log).read_text())
"""


class Capture(Files):
    def run_fake(self, mode, log=None, **options):
        script = self.root / "fake.py"
        script.write_text(FAKE)
        log, real = log or self.root / "log.txt", bench.subprocess.Popen
        calls = self.calls = []

        def popen(command, **keys):
            calls.append((command, keys))
            return real([sys.executable, str(script), mode, str(log), *command[1:]], **keys)

        with patch("bench.subprocess.Popen", popen):
            return bench.capture(1234, 10, self.path, exe="PresentMon.exe", **options)

    def test_success_is_hidden_and_targets_one_process(self):
        source = self.write("v1", ["g.exe,9,0xA,DXGI,0,x,10"]).rename(self.root / "source.csv")
        self.assertEqual(self.run_fake("good", source), self.path)
        command, keys = self.calls[0]
        self.assertEqual(command[command.index("--process_id") + 1], "1234")
        self.assertEqual(keys["creationflags"], bench.subprocess.CREATE_NO_WINDOW)

    def test_failures_are_named(self):
        for mode, code in (("denied", "permission"), ("broken", "failed"), ("silent", "empty")):
            with self.assertRaises(bench.CaptureError) as caught:
                self.run_fake(mode)
            self.assertEqual(caught.exception.code, code)
        with self.assertRaises(ValueError):
            bench.capture(1, 1, self.path, exe="x")

    def test_cancel_closes_the_windows_trace(self):
        cancel = threading.Event()
        threading.Timer(0.3, cancel.set).start()
        with self.assertRaises(bench.CaptureError) as caught:
            self.run_fake("hang", cancel=cancel)
        self.assertEqual(caught.exception.code, "cancelled")
        self.assertIn("--terminate_existing_session", self.calls[1][0])

    def test_a_trace_that_stays_is_stopped_or_reported(self):
        """PresentMon's own word is not enough. Windows is asked whether the trace is gone."""
        source = self.write("v1", ["g.exe,9,0xA,DXGI,0,x,10"]).rename(self.root / "source.csv")
        for answers, fails in (
            ([True, None, False], False),
            ([True, None, True], True),
            ([False], False),
        ):
            asked = []

            def trace(session, stop=False, answers=iter(answers), asked=asked):
                asked.append((session, stop))
                return next(answers)

            with patch("bench._trace", trace):
                if fails:
                    with self.assertRaises(bench.CaptureError) as caught:
                        self.run_fake("good", source)
                    self.assertEqual(caught.exception.code, "cleanup")
                    self.assertIn("Restarting Windows", str(caught.exception))
                else:
                    self.run_fake("good", source)
            self.assertEqual([stop for _, stop in asked], [False, True, False][: len(answers)])
            self.assertTrue(all(name.startswith("Kiln-") for name, _ in asked))

    def test_a_refused_stop_with_no_answer_is_reported(self):
        """The stop command fails, PresentMon has to be ended and Windows will not say what is left."""
        for code, trace, expected in (
            (5, None, "cleanup"),
            (5, False, "cancelled"),
            (0, None, "cancelled"),
        ):
            cancel = threading.Event()
            threading.Timer(0.2, cancel.set).start()
            real = bench.subprocess.Popen

            def stop(command, code=code, **keys):
                child.kill()
                return bench.subprocess.CompletedProcess(command, code)

            def popen(command, **keys):
                nonlocal child
                child = real([sys.executable, "-c", "import time; time.sleep(30)"], **keys)
                return child

            child = None
            with (
                patch("bench.subprocess.Popen", popen),
                patch("bench.subprocess.run", stop),
                patch("bench._trace", lambda *a, trace=trace, **k: trace),
                self.assertRaises(bench.CaptureError) as caught,
            ):
                bench.capture(1, 10, self.path, exe="x", cancel=cancel)
            self.assertEqual(caught.exception.code, expected)

    def test_the_question_to_windows(self):
        self.assertIs(bench._trace("Kiln-" + "0" * 12), False)

    def test_only_the_pinned_program_runs(self):
        with self.assertRaises(bench.CaptureError) as caught:
            bench.find_presentmon([self.root])
        self.assertEqual(caught.exception.code, "missing")
        (self.root / "PresentMon.exe").write_bytes(b"other")
        with self.assertRaises(bench.CaptureError) as caught:
            bench.find_presentmon([self.root])
        self.assertEqual(caught.exception.code, "changed")
        with patch("bench.PRESENTMON_SHA256", hashlib.sha256(b"other").hexdigest()):
            self.assertEqual(bench.find_presentmon([self.root]), self.root / "PresentMon.exe")

    def test_permission_message(self):
        with patch.dict(bench.os.environ, USERDOMAIN="PC", USERNAME="O'Neil"):
            text, command = bench.permission_help()
        self.assertIn("sign out", text)
        self.assertTrue(command.endswith("-Member 'PC\\O''Neil'"))
        self.assertIs(type(bench.can_capture()), bool)


class Fetching(Files):
    def fetch(self, data):
        opened = []

        def opener(url, timeout):
            opened.append(url)
            return io.BytesIO(data)

        return fetch_presentmon.fetch(self.root, opener), opened

    def test_download_is_verified_and_reused(self):
        data = b"program"
        with (
            patch("bench.PRESENTMON_SIZE", 7),
            patch("bench.PRESENTMON_SHA256", hashlib.sha256(data).hexdigest()),
        ):
            target, opened = self.fetch(data)
            self.assertEqual((target.read_bytes(), opened), (data, [bench.PRESENTMON_URL]))
            self.assertIn("Permission is hereby granted", (self.root / "LICENSE.txt").read_text())
            self.assertEqual(self.fetch(b"unused")[1], [])
            target.write_bytes(b"changed")
            for bad in (b"program!", b"progrem", b""):
                with self.assertRaises(SystemExit):
                    self.fetch(bad)
            self.assertEqual(target.read_bytes(), b"changed")

    def test_pin(self):
        self.assertTrue(
            bench.PRESENTMON_URL.startswith("https://github.com/GameTechDev/PresentMon/releases/")
        )
        self.assertIn(f"/v{bench.PRESENTMON_VERSION}/", bench.PRESENTMON_URL)
        self.assertEqual(len(bench.PRESENTMON_SHA256), 64)


def runs(a, b, **changes):
    """Alternating A and B runs of average FPS, with matching lows and frame times."""
    result = []
    for i, (x, y) in enumerate(zip(a, b)):
        for key, fps in (("A", x), ("B", y)):
            metrics = dict(fps=fps, low=fps * 0.7, p99=1000 / (fps * 0.6))
            fixed = dict(
                scene="Arena", game="g.exe", driver="1", basis="frametime", generated=False, seconds="30",
                display="1920x1080@144", mains=True, windows="10", mode="Composed: Flip",
            )  # fmt: skip
            when = 1000.0 + len(result)
            result.append(Run(key, metrics, fixed, key, (), 10.0, when, f"run {len(result)}"))
    return [replace(r, **changes) for r in result]


class Comparing(unittest.TestCase):
    def test_clear_changes(self):
        for a, b, verdict in (
            ([100, 101, 102], [120, 121, 122], BETTER),
            ([120, 121, 122], [100, 101, 102], WORSE),
            ([100, 101, 102], [101, 102, 103], NO_DIFFERENCE),
            ([100, 100, 100], [100.5, 100.5, 100.5], NO_DIFFERENCE),  # Under the 1% floor
            ([90, 100, 110], [111, 115, 119], NO_DIFFERENCE),  # Smaller than this PC's own spread
        ):
            result = bench.compare(runs(a, b))
            self.assertEqual((result.verdict, result.reasons), (verdict, ()), (a, b))
        first = bench.compare(runs([100, 101, 102], [120, 121, 122])).results[0]
        self.assertEqual((first.a, first.b, first.range_a, first.change, first.threshold),
                         (101, 121, (100, 102), 20, 2))  # fmt: skip

    def test_lower_is_better_for_frame_time(self):
        metric = FRAME_METRICS[2]
        self.assertEqual(bench.judge(metric, [20, 20.1, 20.2], [10, 10.1, 10.2]).verdict, BETTER)
        self.assertEqual(bench.judge(metric, [10, 10.1, 10.2], [20, 20.1, 20.2]).verdict, WORSE)

    def test_small_background_steps_are_not_news(self):
        metric = Metric("dpc", "DPC", "%", False, 0.1)
        self.assertEqual(bench.judge(metric, [0.02] * 3, [0.05] * 3).verdict, NO_DIFFERENCE)
        self.assertEqual(bench.judge(metric, [0.0] * 3, [2.0] * 3).verdict, WORSE)

    def test_noise_alone_rarely_wins(self):
        """Two identical PCs with 2% run-to-run noise. A false winner must stay rare."""
        dice = random.Random(7)
        for repeats, limit in ((3, 0.07), (5, 0.01)):
            false = sum(
                bench.judge(FPS, *([dice.gauss(100, 2) for _ in range(repeats)] for _ in "AB")).verdict
                != NO_DIFFERENCE
                for _ in range(4000)
            )
            self.assertLess(false / 4000, limit)

    def test_mixed(self):
        items = runs([100, 101, 102], [120, 121, 122])
        items = [
            replace(r, metrics={**r.metrics, "p99": 20 if r.condition == "B" else 10}) for r in items
        ]
        self.assertEqual(bench.compare(items).verdict, MIXED)

    def test_unfit_runs_give_no_verdict(self):
        good = runs([100, 101, 102], [120, 121, 122])
        one = good[2]
        one = replace(one, ident="new", when=2000.0)
        cases = {
            "2 of 3": good[:-1],
            "Game minimised": [*good, replace(one, flags=("Game minimised",))],
            "graphics driver": [*good, replace(one, fixed={**one.fixed, "driver": "2"})],
            "frame generation": [*good, replace(one, fixed={**one.fixed, "generated": True})],
            "scene": [*good, replace(one, fixed={**one.fixed, "scene": "Menu"})],
            "length": [*good, replace(one, fixed={**one.fixed, "seconds": "60"})],
            "full screen mode": [
                *good,
                replace(one, fixed={**one.fixed, "mode": "Hardware: Legacy Flip"}),
            ],
            "Settings changed": [*good, replace(one, state="other")],
            "Other apps": [*good, replace(one, others=40.0)],
            "some of the A runs": [*good, replace(one, eased=True)],
            "no comparable": [replace(r, metrics={}) for r in good],
        }
        for reason, items in cases.items():
            result = bench.compare(items)
            self.assertEqual(result.verdict, NO_VERDICT, reason)
            self.assertIn(reason, " ".join(result.reasons))
            self.assertTrue(all(r.verdict == NO_VERDICT and r.change is None for r in result.results))
        self.assertEqual(bench.compare([]).verdict, NO_VERDICT)

    def test_one_pair_repeated_is_not_three_runs(self):
        a, b = Run("A", {"fps": 100}), Run("B", {"fps": 120})
        self.assertEqual(bench.compare([a, b] * 3).verdict, NO_VERDICT)
        good = runs([100, 100, 100], [120, 120, 120])
        self.assertEqual(bench.compare(good).verdict, BETTER)
        same_name = [replace(r, ident="x" + r.condition) for r in good]
        same_time = [replace(r, when=1.0 if r.condition == "A" else 2.0) for r in good]
        nameless = [replace(r, ident="") for r in good]
        for items in (same_name, same_time, nameless):
            result = bench.compare(items)
            self.assertEqual(result.verdict, NO_VERDICT)
            self.assertIn("more than once", " ".join(result.reasons))

    @staticmethod
    def labeled(processes, marks=None, programs=("p",) * 6):
        """A A B B B A, the order Kiln asks for, with what each recording says about where it came from."""
        good = sorted(runs([100, 101, 102], [125, 126, 127]), key=lambda r: r.condition)
        order = [good[i] for i in (0, 1, 3, 4, 5, 2)]
        marks = marks or [f"m{n}" for n in range(6)]
        return [replace(r, when=1000.0 + n, fixed={**r.fixed, "process": processes[n], "recording": marks[n], "program": programs[n]}) for n, r in enumerate(order)]

    def test_each_part_of_the_test_is_one_run_of_the_game(self):
        for fine in ("111111", "112221", "112223"):  # A change may need the game to start again
            self.assertEqual(bench.compare(self.labeled(fine)).verdict, BETTER, fine)
        for bad in ("123456", "121111", "112321", "112223".replace("11", "19", 1)):
            result = bench.compare(self.labeled(bad))
            self.assertEqual(result.verdict, NO_VERDICT, bad)
            self.assertIn("closed and opened again", " ".join(result.reasons))
            self.assertTrue(all(r.change is None for r in result.results))

    def test_the_same_frames_under_another_name(self):
        """A copy gets a new name, time and process number. The frames in it stay the same."""
        for marks in (["a", "a", "b", "c", "d", "e"], ["a", "b", "c", "c", "d", "e"], ["a", "b", "a", "c", "d", "e"]):
            result = bench.compare(self.labeled("112223", marks))
            self.assertEqual(result.verdict, NO_VERDICT)
            self.assertIn("more than once", " ".join(result.reasons))

    def test_another_program_with_the_same_name(self):
        result = bench.compare(self.labeled("112223", programs=("p", "p", "q", "q", "q", "p")))
        self.assertEqual(result.verdict, NO_VERDICT)
        self.assertIn("program file was not the same", " ".join(result.reasons))

    def test_runs_saved_before_this_was_recorded_still_count(self):
        self.assertEqual(bench.compare(runs([100, 101, 102], [125, 126, 127])).verdict, BETTER)

    def test_other_load_must_match_unless_that_was_the_change(self):
        items = [
            replace(r, others=30.0 if r.condition == "A" else 5.0) for r in runs([1, 1, 1], [2, 2, 2])
        ]
        result = bench.compare(items)
        self.assertEqual(result.verdict, NO_VERDICT)
        self.assertIn("could explain", result.reasons[0])
        self.assertEqual(bench.lighter(items), "B")
        meant = [replace(r, eased=r.condition == "B") for r in items]
        result = bench.compare(meant)
        self.assertEqual(result.verdict, BETTER)
        self.assertIn("part of the change", result.notes[0])
        # A game session on the busy side explains nothing.
        wrong = [replace(r, eased=r.condition == "A") for r in items]
        self.assertEqual(bench.compare(wrong).verdict, NO_VERDICT)

    def test_unknown_conditions_give_no_verdict_but_keep_the_numbers(self):
        good = runs([100, 101, 102], [120, 121, 122])
        cases = [("graphics driver", "driver"), ("scene", "scene"), ("frame generation", "generated")]
        for text, key in cases:
            for blank in (None, ""):
                items = [replace(good[0], fixed={**good[0].fixed, key: blank}), *good[1:]]
                result = bench.compare(items)
                self.assertEqual(result.verdict, NO_VERDICT)
                self.assertIn(text, result.reasons[0])
                self.assertEqual((result.results[0].a, result.results[0].b), (101, 121))
        missing = [replace(r, fixed={}, others=None) for r in good]
        text = " ".join(bench.compare(missing).reasons)
        for word in ("game", "driver", "power source", "Windows version", "load from other apps"):
            self.assertIn(word, text)

    def test_idle_runs_need_no_game(self):
        shot = bench.Background(10.0, 10, 95.0, 0.3, 0.2, 7.5, 9 << 30, 24 << 30, 8 << 30, 212)
        fixed = dict(scene="Idle desktop", game="", display="x", driver="1", mains=True, windows="10")
        items = [
            replace(bench.background_run(key, replace(shot, idle=95.0 if key == "A" else 98.0), fixed=fixed),
                    when=float(n + 1))
            for n, key in enumerate("AABBBA")
        ]  # fmt: skip
        self.assertEqual(bench.compare(items, bench.BACKGROUND_METRICS).verdict, BETTER)

    def test_going_back_to_a_is_required(self):
        items = runs([100, 101, 102], [120, 121, 122])
        grouped = [
            replace(r, when=1.0 + i) for i, r in enumerate(sorted(items, key=lambda r: r.condition))
        ]
        result = bench.compare(grouped)
        self.assertEqual(result.verdict, NO_VERDICT)
        self.assertIn("one more A run", result.reasons[0])

    def test_a_pc_that_slows_down_by_itself_wins_nothing(self):
        """Nothing was changed. The PC only gets hotter. The recommended order must not call it."""
        taken = []
        while key := bench.next_condition(taken):
            fps = 100 - 2 * len(taken)
            base = runs([fps], [fps])[0]
            taken.append(
                replace(base, condition=key, state=key, when=1.0 + len(taken), ident=str(len(taken)))
            )
        self.assertEqual("".join(r.condition for r in taken), "AABBBA")
        self.assertEqual(bench.compare(taken).verdict, NO_DIFFERENCE)
        blocks = [replace(r, condition=c) for r, c in zip(taken, "AAABBB")]
        self.assertEqual(bench.next_condition(blocks), "A")

    def test_impossible_numbers_never_win(self):
        good = runs([100, 101, 102], [120, 121, 122])
        for bad in (-5, 0, float("nan"), float("inf"), "fast", True):
            items = [
                replace(r, metrics={"fps": bad} if r.condition == "A" else {"fps": 9}) for r in good
            ]
            self.assertEqual(bench.compare(items).verdict, NO_VERDICT, bad)
        self.assertFalse(bench.BACKGROUND_METRICS[0].possible(120))

    def test_lost_frames_are_told(self):
        items = [
            replace(r, metrics={**r.metrics, "shown": r.metrics["fps"] / 2})
            for r in runs([90] * 3, [120] * 3)
        ]
        self.assertIn("50% of the frames rendered in A", " ".join(bench.compare(items).notes))


class Saving(Files):
    def test_round_trip_and_damage(self):
        items = runs([100, 101, 102], [120, 121, 122], flags=("x",))
        bench.save_runs(self.path, items)
        self.assertEqual(bench.load_runs(self.path), items)
        text = self.path.read_text()
        for bad in ("{", "[]", text.replace(bench.FORMAT, "x"), text.replace('"A"', '"C"', 1),
                    text.replace("100", "NaN", 1), text.replace('"flags"', '"flag"', 1),
                    text.replace('"fps": 100', '"fps": -100', 1), text.replace("1000.0", "0", 1),
                    text.replace("1000.0", "9e12", 1), text.replace('"run 0"', '""', 1),
                    text.replace('"others": 10.0', '"others": 400', 1), text.replace('"fps"', '"speed"', 1),
                    text.replace('"eased": false', '"eased": 1', 1)):  # fmt: skip
            self.assertNotEqual(bad, text)
            self.path.write_text(bad)
            with self.assertRaises(ValueError):
                bench.load_runs(self.path)
            self.assertEqual(self.path.read_text(), bad)

    def test_deep_nesting_is_only_a_damaged_file(self):
        self.path.write_text("[" * 200000)
        with self.assertRaises(ValueError):
            bench.load_runs(self.path)


class Measuring(Files):
    def test_run_from_a_live_process(self):
        me = boost.table()[bench.os.getpid()]
        game = boost.Game(me.pid, me.created, me.name, boost.image(me.pid, me.created))
        front = patch("boost.foreground_pid", lambda: me.pid)
        front.start()
        self.addCleanup(front.stop)
        rows = [f"g.exe,{me.pid},0xA,DXGI,0,x,10"] * 600

        def record(pid, seconds, output, cancel=None):
            time.sleep(pause)
            return self.write("v1", rows)

        pause = 0.2

        run, frames = bench.measure(game, "A", "Arena", 6, state="s", record=record)
        self.assertEqual((run.flags, run.condition, run.state, frames.frames), ((), "A", "s", 600))
        self.assertEqual((run.fixed["scene"], run.fixed["basis"]), ("Arena", "msbetweenpresents"))
        self.assertTrue(run.others is None or 0 <= run.others <= 100)
        self.assertEqual((run.fixed["process"], run.fixed["recording"]), (f"{me.pid}-{me.created}", frames.mark))
        self.assertIn(game.path.lower(), run.fixed["program"])
        run, _ = bench.measure(game, "A", "Arena", 60, record=record)
        self.assertIn("Only 6 of 60", run.flags[0])
        contexts = [dict(scene="x", mains=True), dict(scene="x", mains=False)]
        with patch("bench.context", side_effect=contexts):
            run, _ = bench.measure(game, "B", "x", 6, record=record)
        self.assertIn("power source changed", run.flags[0])
        for other in (replace(game, created=1), replace(game, path=r"C:\X\other.exe")):
            with self.assertRaisesRegex(bench.CaptureError, "closed"):
                bench.measure(other, "A", "x", 6, record=record)
        first, second = (
            bench.measure(game, "A", "x", 6, record=record, eased=e)[0] for e in (False, True)
        )
        self.assertNotEqual(first.ident, second.ident)
        self.assertEqual((first.eased, second.eased, first.fixed["seconds"]), (False, True, "6"))
        pause = 1.2
        with patch("boost.foreground_pid", lambda: 4):
            run, _ = bench.measure(game, "A", "x", 6, record=record)
        self.assertIn("not in front", run.flags[0])

    def test_a_game_that_was_replaced_does_not_count(self):
        """The game closes and Windows gives its PID to another program before the recording ends."""
        me = boost.table()[bench.os.getpid()]
        game = boost.Game(me.pid, me.created, me.name, boost.image(me.pid, me.created))
        later = {me.pid: me._replace(created=me.created + 5)}
        for after in (later, {}):
            tables = iter([{me.pid: me}, after])
            with (
                patch("boost.table", lambda tables=tables: next(tables)),
                self.assertRaisesRegex(bench.CaptureError, "closed or restarted"),
            ):
                bench.measure(
                    game, "A", "x", 6,
                    record=lambda *a, **k: self.write("v1", [f"g.exe,{me.pid},0xA,DXGI,0,x,10"] * 600),
                )  # fmt: skip

    def test_snapshot(self):
        shot = bench.snapshot(0.4, step=0.2)
        for value in (shot.idle, shot.dpc, shot.interrupt, shot.busiest):
            self.assertTrue(0 <= value <= 100)
        self.assertGreater(shot.limit, shot.commit)
        self.assertGreater(shot.processes, 5)
        run = bench.background_run("A", shot)
        self.assertEqual(run.metrics["idle"], shot.idle)
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(bench.CaptureError):
            bench.snapshot(5, cancel=cancel)

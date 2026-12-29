"""Every process touched here is started by these tests. Nothing else on the PC is opened for writing."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

import boost
from boost import BELOW, IDLE, NORMAL, Game, Row, Session

BASE = Path(sys._base_executable).parent
PLAY = "steamapps/common/Kiln Test"  # A folder Kiln knows as a game library
QUIET = subprocess.CREATE_NO_WINDOW
SERVE = """
import os, subprocess, sys, time
print(os.getpid(), flush=True)
kids = []
for line in sys.stdin:
    what, _, arg = line.strip().partition(' ')
    if what == 'spawn':
        kids.append(subprocess.Popen([arg, '-c', sys.argv[1], sys.argv[1]], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, text=True, creationflags=0x08000000))
        print(kids[-1].stdout.readline().strip(), flush=True)
    elif what == 'grandchild':
        kids[-1].stdin.write('spawn ' + arg + '\\n'); kids[-1].stdin.flush()
        print(kids[-1].stdout.readline().strip(), flush=True)
    elif what == 'burn':
        end = time.time() + float(arg)
        while time.time() < end: pass
        print('ok', flush=True)
    elif what == 'quit':
        break
"""
# The middle process exits, so the app is not part of the test's own process tree.
STUB = """
import subprocess, sys
subprocess.Popen(sys.argv[1:], stdin=sys.stdin, stdout=sys.stdout, creationflags=0x08000000)
"""


def state(pid, access=boost.QUERY):
    with boost._open(pid, boost.table()[pid].created, access) as handle:
        return boost._read(handle)


def force(pid, value):
    with boost._open(pid, boost.table()[pid].created, boost.QUERY | boost.SET) as handle:
        boost._write_priority(handle, value[0])
        boost._write_throttle(handle, *value[1:])


class Program:
    def __init__(self, exe):
        self.exe = str(exe)
        env = dict(os.environ, PYTHONHOME=str(BASE))
        self.pipe = subprocess.Popen(
            [sys._base_executable, "-c", STUB, self.exe, "-c", SERVE, SERVE],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            env=env,
            creationflags=QUIET,
        )
        self.pid = int(self.pipe.stdout.readline())
        self.pipe.wait(10)

    def ask(self, command):
        self.pipe.stdin.write(command + "\n")
        self.pipe.stdin.flush()
        return self.pipe.stdout.readline().strip()

    def close(self):
        if not self.pipe.stdin.closed:
            created = boost.table().get(self.pid)
            self.pipe.stdin.close()
            until = time.time() + 10
            while created and boost._alive(self.pid, created.created) and time.time() < until:
                time.sleep(0.02)
            self.pipe.stdout.close()


def wait(check, seconds=10):
    until = time.time() + seconds
    while time.time() < until:
        if value := check():
            return value
        time.sleep(0.02)
    raise AssertionError("Timed out")


class LiveCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name).resolve()
        # Unique names, so test runs at the same time cannot see each other's programs.
        tag = uuid.uuid4().hex[:8]
        cls.key, cls.game_exe = f"kilnapp{tag}.exe", f"kilnplay{tag}.exe"
        for folder, name in (("app", cls.key), ("game", cls.game_exe), (PLAY, "kilnplay.exe")):
            target = cls.root / folder
            target.mkdir(parents=True)
            shutil.copy(sys._base_executable, target / name)
            for dll in BASE.glob("*.dll"):
                shutil.copy(dll, target)

    def setUp(self):
        self.path = self.root / f"{uuid.uuid4().hex}.json"
        self.app = self.run_program("app", self.key)
        self.play = self.run_program("game", self.game_exe)
        proc = boost.table()[self.play.pid]
        self.game = Game(proc.pid, proc.created, proc.name, self.play.exe)

    def run_program(self, folder, name):
        program = Program(self.root / folder / name)
        self.addCleanup(program.close)
        return program

    def session(self, **options):
        options = {"poll": 0.05, "sample": 0.1, "audio": set, "path": self.path, **options}
        session = Session(self.game, [self.app.exe], **options)
        self.addCleanup(session.stop)
        session.start()
        wait(lambda: session.report().state != "starting")
        return session


class SessionTests(LiveCase):
    def test_exact_values_return_and_the_file_goes(self):
        for original in ([NORMAL, 0, 0], [BELOW, 0, 0], [NORMAL, 4, 4], [NORMAL, 5, 4]):
            with self.subTest(original=original):
                force(self.app.pid, original)
                session = self.session()
                self.assertEqual(state(self.app.pid), [IDLE, original[1] | 1, original[2] | 1])
                saved = boost.load_state(self.path)["rows"]
                self.assertEqual([r["before"] for r in saved], [original])
                self.assertEqual(state(self.play.pid)[0], NORMAL)
                report = session.stop()
                self.assertEqual(state(self.app.pid), original)
                self.assertEqual((report.state, report.restored, report.failed), ("finished", 1, ()))
                self.assertFalse(self.path.exists())

    def test_game_exit_ends_the_session(self):
        session = self.session()
        self.play.close()
        report = wait(lambda: (r := session.report()).state == "finished" and r)
        self.assertEqual(report.reason, "game closed")
        self.assertEqual(state(self.app.pid), [NORMAL, 0, 0])

    def test_children_started_mid_session(self):
        session = self.session()
        same = int(self.app.ask("spawn " + self.app.exe))
        wait(lambda: state(same) == [IDLE, 1, 1])
        # Windows gave this child idle priority. Its own original would have been normal.
        row = wait(
            lambda: next((r for r in boost.load_state(self.path)["rows"] if r["pid"] == same), None)
        )
        self.assertEqual((row["before"], row["inferred"]), ([NORMAL, 0, 0], True))
        report = session.stop()
        self.assertEqual(report.restored, 2)
        self.assertEqual(state(same), [NORMAL, 0, 0])

    def test_game_started_by_a_slowed_launcher_is_not_slowed(self):
        session = self.session()
        child = int(self.app.ask("spawn " + str(self.root / PLAY / "kilnplay.exe")))
        wait(lambda: state(child) == [NORMAL, 0, 0])
        wait(lambda: session.report().repaired)
        # A later choice by the program itself is respected.
        force(child, [IDLE, 0, 0])
        time.sleep(0.4)
        self.assertEqual(state(child)[0], IDLE)
        self.assertEqual(state(self.app.pid)[0], IDLE)
        session.stop()
        self.assertEqual(state(child)[0], IDLE)

    def test_app_exit_mid_session(self):
        session = self.session()
        self.app.close()
        report = session.stop()
        self.assertEqual((report.restored, report.failed), (0, ()))
        self.assertFalse(self.path.exists())

    def test_app_changes_itself_mid_session(self):
        session = self.session()
        force(self.app.pid, [BELOW, 1, 1])
        report = session.stop()
        self.assertEqual(state(self.app.pid), [BELOW, 0, 0])
        self.assertEqual((report.kept, report.restored), (1, 0))

    def test_sound_puts_the_app_back(self):
        playing = set()
        session = self.session(audio=lambda: playing)
        playing.add(self.app.pid)
        wait(lambda: state(self.app.pid) == [NORMAL, 0, 0])
        self.assertIn("sound", wait(lambda: session.report().spared)[0])
        self.assertEqual(session.stop().failed, ())

    def test_sparing_an_app_also_frees_its_newest_child(self):
        session = self.session(poll=60)
        child = int(self.app.ask("spawn " + str(self.root / PLAY / "kilnplay.exe")))
        self.assertEqual(state(child)[0], IDLE)
        session._spare(self.app.exe.lower(), "Playing or recording sound")
        self.assertEqual((state(self.app.pid)[0], state(child)[0]), (NORMAL, NORMAL))

    def test_usage_is_measured(self):
        session = Session(self.game, [self.app.exe], poll=0.05, sample=0.4, audio=set, path=self.path)
        self.addCleanup(session.stop)
        session.start()
        self.app.ask("burn 0.8")
        wait(lambda: session.report().state == "running")
        self.app.ask("burn 0.3")
        time.sleep(0.15)
        report = session.stop()
        self.assertEqual([u.app for u in report.usage], [self.key])
        self.assertGreater(report.before, 0)
        self.assertGreater(report.during, 0)
        self.assertLessEqual(report.before, 101)

    def test_excluded_apps_cannot_be_forced(self):
        for patched in ({self.key: boost.VOICE}, {self.key: boost.ANTICHEAT}):
            with patch.dict(boost._LOCKED, patched):
                session = self.session()
                self.assertEqual(state(self.app.pid), [NORMAL, 0, 0])
                self.assertIn(self.key, session.stop().notes[0])
        self.game = Game(self.game.pid, self.game.created, self.game.name, self.app.exe)
        session = self.session()  # Same folder as the game
        self.assertEqual(state(self.app.pid), [NORMAL, 0, 0])
        session.stop()

    def test_process_tree_of_the_game_is_protected(self):
        inside = int(self.play.ask("spawn " + self.app.exe))
        session = self.session()
        self.assertEqual(state(inside), [NORMAL, 0, 0])
        self.assertEqual(state(self.app.pid)[0], IDLE)
        session.stop()

    def test_failed_write_leaves_the_original(self):
        with patch("boost._write_priority", side_effect=OSError("no")):
            session = self.session()
            report = session.stop()
        self.assertEqual(state(self.app.pid), [NORMAL, 0, 0])
        self.assertTrue(report.failed)
        self.assertFalse(self.path.exists())

    def test_nothing_changes_if_originals_cannot_be_saved(self):
        def refuse(session, *rows):
            raise OSError("disk full")

        with patch.object(Session, "_save", refuse):
            session = self.session()
            report = wait(lambda: (r := session.report()).state == "finished" and r)
        self.assertIn("disk full", report.reason)
        self.assertEqual(state(self.app.pid), [NORMAL, 0, 0])

    def test_failed_restore_is_retried_at_next_launch(self):
        session = self.session()
        with patch("boost._restore", side_effect=OSError("busy")):
            report = session.stop()
        self.assertIn("busy", report.failed[0])
        self.assertEqual(state(self.app.pid), [IDLE, 1, 1])
        self.assertEqual(boost.recover(self.path).restored, 1)
        self.assertEqual(state(self.app.pid), [NORMAL, 0, 0])
        self.assertFalse(self.path.exists())

    def test_one_session_at_a_time(self):
        self.session()
        with self.assertRaisesRegex(RuntimeError, "already running"):
            Session(self.game, [self.app.exe], path=self.path).start()
        with self.assertRaisesRegex(RuntimeError, "already running"):
            boost.recover(self.path)

    def test_closed_game_and_reused_pid(self):
        old = Game(self.game.pid, self.game.created - 1, "x", self.game.path)
        with self.assertRaisesRegex(ValueError, "closed"):
            Session(old, [self.app.exe], path=self.path).start()
        self.assertFalse(self.path.exists())
        created = boost.table()[self.app.pid].created
        force(self.app.pid, [IDLE, 1, 1])
        row = Row(self.app.pid, created - 1, "x", [NORMAL, 0, 0], [IDLE, 1, 1], created)
        self.assertEqual(boost._restore(row), "gone")
        self.assertEqual(state(self.app.pid), [IDLE, 1, 1])

    def test_listing_never_offers_the_game(self):
        apps = {a.key: a for a in boost.available(self.game, audio=set)}
        key = self.app.exe.lower()
        self.assertTrue(apps[self.play.exe.lower()].locked)
        self.assertFalse(apps[key].locked)
        self.assertFalse(apps[key].selected)
        loud = {a.key: a for a in boost.available(self.game, audio=lambda: {self.app.pid})}
        self.assertIn("sound", loud[key].locked)


class CrashTests(LiveCase):
    def crash(self, ending):
        code = f"""
import sys, time, os; sys.path.insert(0, {str(Path(boost.__file__).parent)!r})
import boost
from pathlib import Path
game = boost.Game({self.game.pid}, {self.game.created}, 'game', {self.game.path!r})
s = boost.Session(game, [{self.app.exe!r}], path=Path({str(self.path)!r}), poll=.05, sample=.05, audio=set)
s.start()
while s.report().state != 'running': time.sleep(.02)
{ending}
"""
        return subprocess.run([sys.executable, "-c", code], creationflags=QUIET, timeout=30)

    def test_killed_kiln_is_repaired_at_next_launch(self):
        self.assertEqual(self.crash("os._exit(9)").returncode, 9)
        self.assertEqual(state(self.app.pid), [IDLE, 1, 1])
        orphan = int(self.app.ask("spawn " + str(self.root / PLAY / "kilnplay.exe")))
        self.assertEqual(state(orphan)[0], IDLE)
        result = boost.recover(self.path)
        self.assertEqual((result.restored, result.failed), (1, ()))
        self.assertEqual(state(self.app.pid), [NORMAL, 0, 0])
        self.assertEqual(state(orphan)[0], NORMAL)
        self.assertFalse(self.path.exists())
        self.assertEqual(boost.recover(self.path), boost.Recovery())

    def test_normal_exit_restores_by_itself(self):
        self.assertEqual(self.crash("").returncode, 0)
        self.assertEqual(state(self.app.pid), [NORMAL, 0, 0])
        self.assertFalse(self.path.exists())

    def test_damaged_file_is_kept_aside(self):
        good = dict(format=boost.FORMAT, owner=[5, 5], rows=[], cpu_sets=None, power=None)
        row = asdict(Row(self.app.pid, 1, "x", [NORMAL, 0, 0], [IDLE, 1, 1], 1))
        self.assertTrue(boost._valid_row(row))
        for data in (
            "{",
            "[]",
            json.dumps({**good, "rows": [{}]}),
            json.dumps({**good, "rows": [{**row, "after": [0x100, 1, 1]}]}),
            json.dumps({**good, "rows": [{**row, "after": [IDLE, None, 1]}]}),
            json.dumps({**good, "rows": [{**row, "observed": [0x100, 0, 0]}]}),
            json.dumps({**good, "rows": [{**row, "todo": ["everything"]}]}),
            json.dumps({**good, "power": {"before": "x", "after": "y"}}),
            json.dumps({**good, "cpu_sets": {"pid": 5}}),
        ):
            self.path.write_text(data)
            result = boost.recover(self.path)
            self.assertTrue(result.failed and result.message)
            self.assertFalse(self.path.exists())
            kept = next(self.root.glob(self.path.stem + ".unreadable-*"))
            self.assertEqual(kept.read_text(), data)
            kept.unlink()
        self.assertEqual(state(self.app.pid), [NORMAL, 0, 0])


class CpuSetTests(LiveCase):
    def rows(self, cores=8, threads=2, caches=1, efficiency=1):
        return [
            boost.CpuSet(
                256 + i,
                0,
                i,
                i // threads * threads,
                i * caches // (cores * threads),
                i * efficiency // (cores * threads),
            )
            for i in range(cores * threads)
        ]

    def test_layout_gates(self):
        self.assertEqual(boost.game_cpu_sets(self.rows()), [258, 260, 262, 264, 266, 268, 270])
        self.assertEqual(len(boost.game_cpu_sets(self.rows(threads=1))), 7)
        for bad in (self.rows(6), self.rows(16, caches=2), self.rows(16, efficiency=2)):
            with self.assertRaises(ValueError):
                boost.game_cpu_sets(bad)

    def test_assign_and_clear_on_the_test_game(self):
        ids = [r.id for r in boost.cpu_layout()][-1:]
        with patch("boost.game_cpu_sets", return_value=ids):
            session = self.session(cpu_sets=True)
        with boost._open(self.game.pid, self.game.created) as handle:
            self.assertEqual(boost._get_sets(handle), ids)
            self.assertEqual(boost.load_state(self.path)["cpu_sets"]["ids"], ids)
            session.stop()
            self.assertEqual(boost._get_sets(handle), [])

    def test_refused_game_is_tried_once(self):
        attempts, real = [], boost._open

        def guarded(pid, created, access=boost.QUERY):
            if access & boost.SET_LIMITED:
                attempts.append(pid)
                raise PermissionError(5, "denied")
            return real(pid, created, access)

        with patch("boost.game_cpu_sets", return_value=[256]), patch("boost._open", guarded):
            session = self.session(cpu_sets=True)
            time.sleep(0.2)
            report = session.stop()
        self.assertEqual(attempts, [self.game.pid])
        self.assertTrue(any("skipped" in n for n in report.notes))
        self.assertEqual(report.restored, 1)


class FakePower:
    """Stands in for powrprof.dll. The real setter is never called by a test."""

    def __init__(self, value=uuid.UUID(int=0), refuse=0, ignore=False):
        self.value, self.refuse, self.ignore, self.writes = value, refuse, ignore, []

    def PowerGetEffectiveOverlayScheme(self, raw):
        raw[:] = list((getattr(self, "effective", None) or self.value).bytes_le)
        return 0

    def PowerGetUserConfiguredACPowerMode(self, raw):
        raw[:] = list(self.value.bytes_le)
        return 0

    def PowerSetUserConfiguredACPowerMode(self, guid):
        self.writes.append(uuid.UUID(bytes_le=bytes(guid)))
        if not self.refuse and not self.ignore:
            self.value = self.writes[-1]
        return self.refuse


class PowerTests(LiveCase):
    def test_round_trip(self):
        fake = FakePower()
        session = self.session(power_mode=True, mode=boost.PowerMode(fake, lambda: True))
        self.assertEqual(str(fake.value), boost.BEST_PERFORMANCE)
        self.assertEqual(boost.load_state(self.path)["power"]["before"], str(uuid.UUID(int=0)))
        self.assertEqual(session.stop().failed, ())
        self.assertEqual(fake.value.int, 0)

    def test_refused_missing_or_on_battery(self):
        class Missing:
            pass

        for mode in (
            boost.PowerMode(FakePower(refuse=5), lambda: True),
            boost.PowerMode(FakePower(ignore=True), lambda: True),
            boost.PowerMode(FakePower(), lambda: False),
            boost.PowerMode(Missing(), lambda: True),
        ):
            session = self.session(power_mode=True, mode=mode)
            report = session.stop()
            self.assertTrue(any("Power mode left alone" in n for n in report.notes))
            self.assertEqual((report.restored, report.failed), (1, ()))
            self.assertFalse(self.path.exists())

    def test_the_chosen_mode_goes_back_not_the_one_in_force(self):
        """Windows may run another mode than the chosen one for a while, for example while a game is open."""
        chosen = uuid.UUID("961cc777-2547-4f9d-8174-7d86181b8a7a")
        fake = FakePower(chosen)
        fake.effective = uuid.UUID(int=0)
        session = self.session(power_mode=True, mode=boost.PowerMode(fake, lambda: True))
        fake.effective = None
        session.stop()
        self.assertEqual(fake.value, chosen)

    def test_unplugged_before_the_end_waits(self):
        fake, plugged = FakePower(), [True]
        mode = boost.PowerMode(fake, lambda: plugged[0])
        session = self.session(power_mode=True, mode=mode)
        plugged[0] = False
        self.assertIn("plugged in", session.stop().failed[0])
        self.assertEqual(state(self.app.pid), [NORMAL, 0, 0])
        plugged[0] = True
        self.assertEqual(boost.recover(self.path, mode).failed, ())
        self.assertEqual(fake.value.int, 0)

    def test_changed_by_the_user_is_kept(self):
        fake, chosen = FakePower(), uuid.uuid4()
        session = self.session(power_mode=True, mode=boost.PowerMode(fake, lambda: True))
        fake.value = chosen
        session.stop()
        self.assertEqual(fake.value, chosen)


class RuleTests(unittest.TestCase):
    def test_never_slowed(self):
        safe = r"C:\Program Files\X\\"
        for name in (
            "Discord.exe", "obs64.exe", "steam.exe", "EasyAntiCheat_EOS.exe", "BEService.exe",
            "RainbowSix_BE.exe", "vgc.exe", "MsMpEng.exe", "lghub_agent.exe", "iCUE.exe", "nvcontainer.exe",
            "voicemeeter8x64.exe", "explorer.exe", "audiodg.exe", "tailscaled.exe", "Memory Compression",
            "NVIDIA Overlay.exe", "vrserver.exe", "AutoHotkey64.exe", "parsecd.exe",
        ):  # fmt: skip
            self.assertTrue(boost.classify(name, safe + name).locked, name)
        self.assertTrue(boost.classify("anything.exe", str(boost.SYSTEM / "anything.exe")).locked)
        self.assertTrue(boost.classify("unknown.exe", None).locked)

    def test_safe_defaults(self):
        for name in ("steamwebhelper.exe", "chrome.exe", "EpicGamesLauncher.exe", "SignalRGB.exe"):
            self.assertTrue(boost.classify(name, "C:\\X\\" + name).selected, name)
        kind = boost.classify("Photoshop.exe", r"C:\X\Photoshop.exe")
        self.assertEqual((kind.selected, kind.locked), (False, ""))
        self.assertFalse(set(boost._DEFAULTS) & set(boost._LOCKED))

    def test_game_detection(self):
        lib = r"D:\SteamLibrary\steamapps\common"
        self.assertTrue(boost.is_game(lib + r"\Hades\Hades.exe"))
        self.assertTrue(boost.is_game(r"C:\Own\game.exe", {r"c:\own\game.exe"}))
        for path in (
            None,
            r"C:\Own\game.exe",
            lib + r"\Hades\UnityCrashHandler64.exe",
            lib + r"\wallpaper_engine\wallpaper64.exe",
            lib + r"\Six\RainbowSix_BE.exe",
            r"C:\Program Files\Epic Games\Launcher\EpicGamesLauncher.exe",
        ):
            self.assertFalse(boost.is_game(path), path)
        self.assertEqual(boost._game_folder(lib + r"\Six\bin\x64\six.exe"), lib.lower() + "\\six\\")
        self.assertEqual(boost._game_folder(r"C:\Games\six.exe"), "")

    def test_parent_must_be_older(self):
        def proc(pid, ppid, created):
            return boost.Proc(pid, ppid, created, 0, "x", 1, 0, 0, 0)

        items = {
            p.pid: p for p in (proc(10, 4, 100), proc(11, 10, 110), proc(12, 10, 50), proc(13, 11, 120))
        }
        self.assertEqual(boost.tree(10, items), {10, 11, 13})

    def test_process_table_matches_windows(self):
        me = boost.table()[os.getpid()]
        self.assertEqual(me.ppid, os.getppid())
        self.assertTrue(0 < me.created <= boost._now())
        self.assertEqual(me.name.lower(), Path(boost.image(me.pid, me.created)).name.lower())

    def test_unknown_audio_never_preselects_browsers(self):
        me = boost.table()[os.getpid()]
        browser = me._replace(pid=99999992, ppid=0, name="chrome.exe")
        items = {me.pid: me, browser.pid: browser}
        for audio, expected in ((lambda: None, False), (set, True)):
            apps = boost.available(None, items, audio, lambda pid, _: "C:\\X\\" + items[pid].name)
            self.assertEqual(next(a for a in apps if a.name == "chrome.exe").selected, expected)

    TOOLS = (
        "T3 Code.exe", "T3 Code (Nightly).exe", "t3code.exe", "codex.exe", "codex-x86_64-pc-windows-msvc.exe", "Claude.exe", "claude.exe", "node.exe",
        "python.exe", "pythonw.exe", "python3.12.exe", "py.exe", "git.exe", "git-remote-https.exe", "bash.exe", "sh.exe", "cmd.exe", "powershell.exe", "pwsh.exe",
        "WindowsTerminal.exe", "OpenConsole.exe", "wezterm-gui.exe", "Cursor.exe", "Code.exe", "bun.exe", "uv.exe", "rg.exe", "gh.exe",
    )  # fmt: skip

    def test_coding_tools_are_never_ticked(self):
        for name in self.TOOLS:
            kind = boost.classify(name, "C:\\X\\" + name)
            self.assertEqual((kind.category, kind.selected, kind.locked), (boost.TOOLS, False, ""), name)
        for name in ("codecs.exe", "Notion.exe", "Photoshop.exe", "shell.exe", "Gitter.exe", "Cursors.exe"):
            self.assertEqual(boost.classify(name, "C:\\X\\" + name).category, boost.OTHER, name)

    def listed(self, *procs, paths=None):
        me = boost.table()[os.getpid()]
        items = {me.pid: me, **{p.pid: p._replace(session=me.session) for p in procs}}
        find = lambda pid, created: (paths or {}).get(pid, "C:\\Apps\\" + items[pid].name)  # noqa: E731
        return {a.key: a for a in boost.available(None, items, set, find)}

    def test_a_browser_that_a_coding_tool_drives_is_not_ticked(self):
        """Agents and bots start browsers of their own. Slowing those breaks their work."""
        chrome, a, b = "c:\\apps\\chrome.exe", 99999980, 99999984
        self.assertTrue(self.listed(fake_proc(a, 4, 5, "chrome.exe"))[chrome].selected)
        for tool in self.TOOLS:
            apps = self.listed(fake_proc(a, 4, 5, tool), fake_proc(a + 1, a, 6, "helper.exe"), fake_proc(a + 2, a + 1, 7, "chrome.exe"), fake_proc(b, 4, 5, "chrome.exe"))
            self.assertEqual((apps[chrome].selected, apps[chrome].locked), (False, ""), tool)
        for folder in ("C:\\TestProfile\\AppData\\Local\\ms-playwright\\chromium-1\\", "C:\\TestProfile\\.cache\\puppeteer\\", "D:\\work\\node_modules\\x\\"):
            apps = self.listed(fake_proc(a, 4, 5, "chrome.exe"), paths={a: folder + "chrome.exe"})
            self.assertFalse(apps[(folder + "chrome.exe").lower()].selected, folder)

    def test_programs_with_the_same_name_are_listed_apart(self):
        a, b, d = 99999980, 99999984, 99999988
        paths = {a: "C:\\One\\Worker.exe", b: "c:\\one\\worker.EXE", d: "D:\\Two\\Worker.exe"}
        apps = self.listed(*(fake_proc(n, 4, 5, "Worker.exe") for n in paths), paths=paths)
        one, two = apps["c:\\one\\worker.exe"], apps["d:\\two\\worker.exe"]
        self.assertEqual((one.pids, two.pids, one.name, two.path), ((a, b), (d,), "Worker.exe", paths[d]))

    def test_an_unreadable_copy_does_not_hide_behind_a_readable_one(self):
        a, b = 99999980, 99999984
        apps = self.listed(fake_proc(a, 4, 5, "Worker.exe"), fake_proc(b, 4, 5, "Worker.exe"), paths={b: None})
        self.assertEqual((apps["c:\\apps\\worker.exe"].pids, apps["worker.exe"].pids), ((a,), (b,)))
        self.assertTrue(apps["worker.exe"].locked)


def fake_proc(pid, ppid, created, name="x.exe", session=1, private=0):
    return boost.Proc(pid, ppid, created, 0, name, session, private, 0, 0)


class FakeWindows:
    """Stands in for the process calls, so no process is ever opened. A handle is just the PID."""

    def __init__(self, *procs):
        self.procs = {p.pid: p for p in procs}
        self.values, self.sets, self.writes, self.refuse, self.opened = {}, {}, [], set(), set()
        self.paths = {}

    def table(self):
        return dict(self.procs)

    @contextmanager
    def open(self, pid, created, access=boost.QUERY):
        if pid not in self.procs or self.procs[pid].created != created:
            raise boost.Gone
        self.opened.add(pid)
        yield pid

    def read(self, pid):
        return list(self.values.setdefault(pid, [NORMAL, 0, 0]))

    def priority(self, pid, value):
        self.writes.append((pid, "priority", value))
        if "priority" in self.refuse:
            raise OSError("priority denied")
        self.values[pid][0] = value

    def throttle(self, pid, control, state):
        self.writes.append((pid, "throttle", control, state))
        if "throttle" in self.refuse:
            raise OSError("throttle denied")
        self.values[pid][1:] = [control, state]

    def set_sets(self, pid, ids):
        self.writes.append((pid, "sets", list(ids)))
        if "sets" in self.refuse:
            raise PermissionError(5, "denied")
        self.sets[pid] = list(ids)

    def image(self, pid, created):
        p = self.procs.get(pid)
        return self.paths.get(pid, "C:\\Apps\\" + p.name) if p else None

    def install(self, case):
        for name, fake in dict(
            table=self.table, _open=self.open, _read=self.read, _write_priority=self.priority,
            _write_throttle=self.throttle, image=self.image, _set_sets=self.set_sets,
            _get_sets=lambda pid: list(self.sets.get(pid, [])), _pin=lambda pid, created: None,
        ).items():  # fmt: skip
            p = patch(f"boost.{name}", fake)
            p.start()
            case.addCleanup(p.stop)


class FakeCase(unittest.TestCase):
    """The failures found in review, replayed without touching any process."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "session.json"
        self.me = fake_proc(os.getpid(), 0, 1, "kiln.exe")
        self.game_proc = fake_proc(900, 0, 2, "game.exe")
        self.win = FakeWindows(self.me, self.game_proc)
        self.win.paths[900] = r"D:\Games\Game\game.exe"
        self.win.install(self)
        clock = patch("boost._now", lambda: 120)
        clock.start()
        self.addCleanup(clock.stop)
        self.game = Game(900, 2, "game.exe", self.win.paths[900])

    def add(self, *args, value=None, **keys):
        proc = fake_proc(*args, **keys)
        self.win.procs[proc.pid] = proc
        if value:
            self.win.values[proc.pid] = list(value)
        return proc

    def session(self, *apps, audio=set, **options):
        apps = [a if "\\" in a else "C:\\Apps\\" + a for a in apps]  # Where FakeWindows puts a program
        s = Session(self.game, apps, path=self.path, audio=audio, **options)
        s._session, s.owner = 1, [self.me.pid, self.me.created]
        return s

    def save(self, *rows, **extra):
        boost._dump(self.path, [5, 5], rows, extra.get("sets"), extra.get("power"), game=extra.get("game"))

    def saved(self):
        return boost.load_state(self.path)["rows"]


class ChildRepair(FakeCase):
    def game_child(self, pid=11, name="play.exe", created=220):
        """A game that a slowed launcher started."""
        self.win.paths[pid] = "D:\\Steam\\steamapps\\common\\Play\\" + name
        return self.add(pid, 10, created, name, value=[IDLE, 0, 0])

    def test_only_a_verified_game_gets_its_priority_back(self):
        """OBS, Discord and a worker may want to be idle. Windows does not tell who chose it."""
        self.add(10, 0, 100, "launcher.exe", value=[IDLE, 1, 1])
        self.game_child()
        for pid, name in ((20, "obs64.exe"), (21, "discord.exe"), (22, "customworker.exe")):
            self.add(pid, 10, 220, name, value=[IDLE, 0, 0])
        # A locked program stays locked, wherever it is installed.
        self.win.paths[20] = "D:\\Steam\\steamapps\\common\\OBS\\obs64.exe"
        s = self.session("launcher.exe", audio=lambda: {21, 22})
        s.rows = {(10, 100): Row(10, 100, "launcher.exe", [NORMAL, 0, 0], [IDLE, 1, 1], 120)}
        s._slow(self.win.table())
        self.assertEqual(self.win.writes, [(11, "priority", NORMAL)])
        note = next(n for n in s._notes if n.startswith("customworker.exe"))
        self.assertIn("may still run at low priority", note)

    def test_a_program_from_the_games_own_folder_counts_as_the_game(self):
        self.add(10, 0, 100, "launcher.exe", value=[IDLE, 1, 1])
        self.add(11, 10, 220, "real.exe", value=[IDLE, 0, 0])
        self.win.paths[11] = "D:\\Games\\Game\\bin\\real.exe"
        self.save(Row(10, 100, "launcher.exe", [NORMAL, 0, 0], [IDLE, 1, 1], 120), game=self.game.path)
        with patch("boost._now", lambda: 230):
            boost.recover(self.path)
        self.assertEqual(self.win.values[11][0], NORMAL)

    def test_a_reused_parent_pid_proves_nothing(self):
        """The slowed launcher (PID 10) is gone. Another program has its number and started OBS."""
        self.add(10, 0, 200, "other.exe")
        self.add(11, 10, 220, "obs64.exe", session=2, value=[IDLE, 0, 0])
        self.save(Row(10, 100, "launcher.exe", [NORMAL, 0, 0], [IDLE, 1, 1], 120))
        self.assertEqual(boost.recover(self.path).gone, 1)
        self.assertEqual(self.win.writes, [])
        # The same while a session runs, now in this session and as a verified game.
        self.game_child()
        s = self.session("launcher.exe")
        s.rows = {(10, 100): Row(10, 100, "launcher.exe", [NORMAL, 0, 0], [IDLE, 1, 1], 120)}
        s._slow(self.win.table())
        self.assertEqual(self.win.writes, [])

    def test_a_vanished_parent_proves_nothing_after_a_crash(self):
        self.game_child()
        self.save(Row(10, 100, "launcher.exe", [NORMAL, 0, 0], [IDLE, 1, 1], 120))
        boost.recover(self.path)
        self.assertEqual(self.win.writes, [])

    def test_guarded_programs_are_never_written(self):
        """Even with a proven parent, these belong to someone else."""
        self.add(10, 0, 100, "launcher.exe", value=[IDLE, 1, 1])
        kinds = {
            20: "easyanticheat.exe",
            21: "msmpeng.exe",
            22: "explorer.exe",
            23: "hidden.exe",
            24: "far.exe",
        }
        for pid, name in kinds.items():
            self.add(pid, 10, 220, name, session=2 if pid == 24 else 1, value=[IDLE, 0, 0])
        self.win.paths[23] = None
        s = self.session("launcher.exe")
        s.rows = {(10, 100): Row(10, 100, "launcher.exe", [NORMAL, 0, 0], [IDLE, 1, 1], 120)}
        s._slow(self.win.table())
        with patch("boost._now", lambda: 230):
            boost._restore_all(list(s.rows.values()), None, None)
        self.assertEqual({w[0] for w in self.win.writes}, {10})
        self.assertFalse(self.win.opened & set(kinds))  # Not even opened to look

    def test_the_repair_is_on_disk_before_the_write(self):
        self.add(10, 0, 100, "launcher.exe", value=[IDLE, 1, 1])
        self.game_child()
        seen, write = [], self.win.priority

        def look(pid, value):
            seen.append(
                [(r["pid"], r["before"][0], r["after"][0]) for r in self.saved() if r["pid"] == pid]
            )
            write(pid, value)

        s = self.session("launcher.exe")
        s.rows = {(10, 100): Row(10, 100, "launcher.exe", [NORMAL, 0, 0], [IDLE, 1, 1], 120)}
        with patch("boost._write_priority", look):
            s._slow(self.win.table())
        self.assertEqual(seen, [[(11, NORMAL, IDLE)]])
        self.assertEqual(self.win.values[11][0], NORMAL)
        self.assertEqual([r["pid"] for r in self.saved()], [10])  # Done, so nothing is left to repeat.

    def test_a_child_from_after_the_restore_is_left_alone(self):
        """It started when its parent was already back to normal. Idle is its own choice."""
        self.add(10, 0, 100, "launcher.exe", value=[IDLE, 1, 1])
        self.game_child()
        self.save(Row(10, 100, "launcher.exe", [NORMAL, 0, 0], [IDLE, 1, 1], 120))
        with patch("boost._now", lambda: 210):
            boost.recover(self.path)
        self.assertEqual({w[0] for w in self.win.writes}, {10})

    def test_a_child_from_before_the_slowdown_is_left_alone(self):
        """Its parent still ran at full speed then, so idle is its own choice."""
        self.add(10, 0, 100, "launcher.exe", value=[IDLE, 1, 1])
        self.game_child(created=110)
        s = self.session("launcher.exe")
        s.rows = {(10, 100): Row(10, 100, "launcher.exe", [NORMAL, 0, 0], [IDLE, 1, 1], 120)}
        s._slow(self.win.table())
        self.assertEqual(self.win.writes, [])

    def test_a_child_gets_what_windows_would_have_passed_on(self):
        """A launcher that ran below normal passes that on. Kiln must not raise its children higher."""
        self.add(10, 0, 100, "launcher.exe", value=[IDLE, 1, 1])
        self.game_child()
        s = self.session("launcher.exe")
        s.rows = {(10, 100): Row(10, 100, "launcher.exe", [BELOW, 0, 0], [IDLE, 1, 1], 120)}
        s._slow(self.win.table())
        self.assertEqual(self.win.values[11][0], BELOW)


class Restoring(FakeCase):
    row = staticmethod(lambda **k: Row(10, 100, "app.exe", [NORMAL, 0, 0], [IDLE, 1, 1], 120, **k))

    def test_unreadable_throttling_keeps_the_record(self):
        self.add(10, 0, 100, "app.exe", value=[IDLE, None, None])
        self.save(self.row())
        result = boost.recover(self.path)
        self.assertEqual((result.restored, result.kept, len(result.failed)), (0, 0, 1))
        self.assertEqual(self.win.writes, [(10, "priority", NORMAL)])  # The readable half is done.
        self.assertEqual(self.saved()[0]["before"], [NORMAL, 0, 0])
        self.win.values[10] = [IDLE, 1, 1]  # Readable again. The app has since chosen idle itself.
        self.win.writes.clear()
        self.assertEqual(boost.recover(self.path).restored, 1)
        self.assertEqual(self.win.writes, [(10, "throttle", 0, 0)])
        self.assertFalse(self.path.exists())

    def test_one_refused_half_does_not_stop_the_other(self):
        for refused, other in (("throttle", "priority"), ("priority", "throttle")):
            with self.subTest(refused=refused):
                self.add(10, 0, 100, "app.exe", value=[IDLE, 1, 1])
                self.win.refuse, self.win.writes = {refused}, []
                self.save(self.row())
                self.assertIn("denied", boost.recover(self.path).failed[0])
                self.assertEqual({w[1] for w in self.win.writes}, {"priority", "throttle"})
                self.win.refuse = set()
                self.assertEqual(boost.recover(self.path).restored, 1)
                self.assertEqual(self.win.values[10], [NORMAL, 0, 0])

    def test_a_write_that_does_not_stick_is_not_a_restore(self):
        self.add(10, 0, 100, "app.exe", value=[IDLE, 1, 1])
        self.save(self.row())
        with patch("boost._write_throttle", lambda *a: None):
            self.assertTrue(boost.recover(self.path).failed)
        self.assertTrue(self.path.exists())

    def test_the_apps_own_flags_survive(self):
        """The app turned on another power flag meanwhile. Only Kiln's bit goes."""
        self.add(10, 0, 100, "app.exe", value=[IDLE, 5, 5])
        self.save(self.row())
        self.assertEqual(boost.recover(self.path).restored, 1)
        self.assertEqual(self.win.values[10], [NORMAL, 4, 4])


class Applying(FakeCase):
    def test_a_priority_that_changed_since_review_is_never_written(self):
        for current in ([boost.REALTIME, 0, 0], [boost.HIGH, 0, 0], [NORMAL, 4, 4]):
            with self.subTest(current=current):
                self.add(10, 0, 100, "app.exe", value=current)
                row = Row(10, 100, "app.exe", [NORMAL, 0, 0], [IDLE, 1, 1], 120, inferred=True,
                          observed=[IDLE, 0, 0])  # fmt: skip
                with self.assertRaises(ValueError):
                    boost._apply(row)
                self.assertEqual((self.win.writes, row.todo), ([], []))

    def test_nothing_is_restored_when_nothing_was_written(self):
        """The app moves itself to Kiln's exact values between the review and the write."""
        self.add(10, 0, 100, "app.exe")
        s, save = self.session("app.exe"), Session._save

        def change(session, *rows, **options):
            save(session, *rows, **options)
            self.win.values[10] = [IDLE, 1, 1]

        with patch.object(Session, "_save", change):
            s._slow(self.win.table())
        self.assertEqual((self.win.writes, s.rows), ([], {}))
        self.assertIn("Changed", s._failed[0])

    def test_a_refused_second_write_takes_back_only_the_first(self):
        self.add(10, 0, 100, "app.exe")
        self.win.refuse = {"priority"}
        s = self.session("app.exe")
        s._slow(self.win.table())
        self.assertEqual(
            self.win.writes, [(10, "throttle", 1, 1), (10, "priority", IDLE), (10, "throttle", 0, 0)]
        )
        self.assertEqual((self.win.values[10], s.rows, self.saved()), ([NORMAL, 0, 0], {}, []))

    def test_a_failed_save_leaves_no_rows_to_restore(self):
        self.add(10, 0, 100, "app.exe")
        s = self.session("app.exe")
        with patch("boost._dump", side_effect=OSError("disk full")), self.assertRaises(OSError):
            s._slow(self.win.table())
        self.assertEqual((s.rows, self.win.writes), ({}, []))


class Records(FakeCase):
    def test_a_spared_app_leaves_the_file_too(self):
        self.add(10, 0, 100, "chrome.exe")
        playing = set()
        s = self.session("chrome.exe", audio=lambda: playing)
        s._slow(self.win.table())
        self.assertEqual(len(self.saved()), 1)
        playing.add(10)
        s._slow(self.win.table())
        self.assertEqual((s.rows, self.saved()), ({}, []))
        self.assertEqual(self.win.values[10], [NORMAL, 0, 0])

    def test_an_app_that_closed_leaves_the_file_too(self):
        self.add(10, 0, 100, "app.exe")
        s = self.session("app.exe")
        s._slow(self.win.table())
        del self.win.procs[10]
        s._prune(self.win.table())
        self.assertEqual(self.saved(), [])


class SameName(FakeCase):
    """Only the file the person picked is slowed. Another program with that name is somebody else's."""

    def test_a_program_from_another_folder(self):
        self.add(10, 0, 100, "Worker.exe")
        self.add(11, 0, 100, "Worker.exe")
        self.win.paths[11] = "D:\\Other\\Worker.exe"
        s = self.session("C:\\apps\\WORKER.exe")
        s._baseline(self.win.table(), self.win.table(), 1)
        s._slow(self.win.table())
        self.assertEqual(self.win.values.get(10), [IDLE, 1, 1])
        self.assertNotIn(11, self.win.values)
        # Copies that start later follow the same rule.
        self.add(12, 0, 110, "Worker.exe")
        self.add(13, 0, 110, "Worker.exe")
        self.win.paths[13] = "D:\\Other\\Worker.exe"
        self.add(14, 0, 110, "Worker.exe")
        self.win.paths[14] = None
        s._slow(self.win.table())
        s._count(self.win.table())
        self.assertEqual(self.win.values.get(12), [IDLE, 1, 1])
        self.assertFalse({11, 13, 14} & self.win.values.keys())
        self.assertFalse({11, 13, 14} & self.win.opened)
        self.assertIn("did not identify", " ".join(s._notes))
        self.assertEqual(sorted(r["pid"] for r in self.saved()), [10, 12])
        s._applied = s._began = s._thread_start = 0
        s._publish("running")
        (usage,) = s.report().usage
        self.assertEqual((usage.app, usage.path, usage.processes), ("Worker.exe", "c:\\apps\\worker.exe", 2))

    def test_sound_in_the_other_program_changes_nothing(self):
        self.add(10, 0, 100, "Worker.exe")
        self.add(11, 0, 100, "Worker.exe")
        self.win.paths[11] = "D:\\Other\\Worker.exe"
        playing = set()
        s = self.session("Worker.exe", audio=lambda: playing)
        s._slow(self.win.table())
        playing.add(11)
        s._slow(self.win.table())
        self.assertEqual((self.win.values[10], s._spared), ([IDLE, 1, 1], {}))
        playing.add(10)
        s._slow(self.win.table())
        self.assertEqual(self.win.values[10], [NORMAL, 0, 0])

    def test_a_name_alone_slows_nothing(self):
        self.add(10, 0, 100, "Worker.exe")
        s = Session(self.game, ["Worker.exe"], path=self.path, audio=set)
        s._session, s.owner = 1, [self.me.pid, self.me.created]
        s._slow(self.win.table())
        self.assertEqual(self.win.writes, [])


class Sound(FakeCase):
    def test_unknown_sound_slows_nothing_new(self):
        self.add(10, 0, 100, "chrome.exe")
        answer = [None]
        s = self.session("chrome.exe", audio=lambda: answer[0])
        s._slow(self.win.table())
        self.assertEqual((self.win.writes, s.rows), ([], {}))
        self.assertIn("sound", " ".join(s._notes))
        answer[0] = set()  # Windows answers again, so the app gets its turn.
        s._slow(self.win.table())
        self.assertEqual(self.win.values[10], [IDLE, 1, 1])

    def test_lasting_silence_from_windows_puts_apps_back(self):
        self.add(10, 0, 100, "chrome.exe")
        answer = [set()]
        s = self.session("chrome.exe", audio=lambda: answer[0])
        s._slow(self.win.table())
        answer[0] = None
        s._slow(self.win.table())
        self.assertEqual(self.win.values[10][0], IDLE)  # One missed answer is no reason to flap.
        s._slow(self.win.table())
        s._slow(self.win.table())
        self.assertEqual(self.win.values[10], [NORMAL, 0, 0])

    def test_a_call_is_noticed_at_the_next_check(self):
        """Not at one check in five, which left a voice call slowed for ten seconds."""
        self.add(10, 0, 100, "chrome.exe")
        looks, restored = [], []

        def table():
            looks.append(1)
            return self.win.table()

        def throttle(pid, control, state):
            if not state:
                restored.append(len(looks))
            self.win.throttle(pid, control, state)

        s = self.session(
            "chrome.exe", audio=lambda: {10} if len(looks) >= 3 else set(), poll=0.01, sample=0.01
        )
        threading.Timer(0.5, s._halt.set).start()
        with patch("boost.table", table), patch("boost._write_throttle", throttle):
            s._run()
        self.assertEqual(restored, [3])

    def test_a_failed_call_means_unknown(self):
        """Every step that Windows can refuse must end in None, never in a shorter list."""
        real, steps = boost.com_call, []

        def count(pointer, slot, *args):
            steps.append(slot)
            return real(pointer, slot, *args)

        with patch("boost.com_call", count):
            if boost.audio_pids() is None or 3 not in steps:
                self.skipTest("This PC has no working sound devices.")
        for number, slot in enumerate(steps):
            if slot == 2:  # Release
                continue
            calls = []

            def fail(pointer, slot, *args, number=number, calls=calls):
                calls.append(slot)
                return -1 if len(calls) == number + 1 else real(pointer, slot, *args)

            with patch("boost.com_call", fail):
                self.assertIsNone(boost.audio_pids(), f"step {number} {slot}")


class Lifecycle(FakeCase):
    def run_session(self, s, *tables):
        """Feed fixed process lists, one per look."""
        tables = [dict(t) for t in tables]
        looks = iter(tables)
        last = tables[-1]
        with patch("boost.table", lambda: next(looks, last)):
            s._run()
        return s.report()

    def test_nothing_changes_when_the_game_closed_while_measuring(self):
        app = self.add(10, 0, 100, "app.exe")
        before = self.win.table()
        del self.win.procs[900]
        s = self.session("app.exe", sample=0.01, poll=0.01, cpu_sets=True)
        report = self.run_session(s, before, {self.me.pid: self.me, 10: app})
        self.assertEqual((report.reason, self.win.writes), ("game closed", []))

    def test_a_launcher_that_hands_over_and_exits_still_counts(self):
        s, folder = self.session(), "D:\\Games\\Game\\"
        self.assertTrue(s._playing(self.win.table()))
        del self.win.procs[900]
        self.add(901, 900, 300, "real.exe")
        self.win.paths[901] = folder + "bin\\real.exe"
        self.assertTrue(s._playing(self.win.table()))
        del self.win.procs[901]
        self.assertFalse(s._playing(self.win.table()))

    def test_another_program_with_the_games_number_does_not_count(self):
        s = self.session()
        self.add(900, 0, 250, "other.exe")
        self.add(901, 900, 300, "real.exe")
        self.win.paths[901] = "D:\\Games\\Game\\real.exe"
        self.assertFalse(s._playing(self.win.table()))


class CpuSetWrites(FakeCase):
    def assign(self):
        s = self.session(cpu_sets=True)
        with patch("boost.game_cpu_sets", return_value=[1, 2]):
            s._extras(self.win.table())
        return s

    def test_a_refused_assignment_is_not_reset(self):
        self.win.refuse = {"sets"}
        s = self.assign()
        self.assertEqual(self.win.writes, [(900, "sets", [1, 2])])
        self.assertIsNone(s.sets)
        self.assertIn("skipped", s._notes[0])
        self.assertIsNone(boost.load_state(self.path)["cpu_sets"])

    def test_a_partial_assignment_is_taken_back(self):
        def partial(pid, ids):
            self.win.writes.append((pid, "sets", list(ids)))
            self.win.sets[pid] = ids[:1]
            if ids:
                raise OSError("Windows did not keep the CPU assignment.")

        with patch("boost._set_sets", partial):
            s = self.assign()
        self.assertEqual((self.win.writes[-1], s.sets), ((900, "sets", []), None))

    def test_a_later_choice_by_the_game_is_kept(self):
        s = self.assign()
        self.assertEqual(s.sets["ids"], [1, 2])
        self.win.sets[900] = [2]
        self.win.writes.clear()
        boost._restore_all([], s.sets, None)
        self.assertEqual((self.win.writes, self.win.sets[900]), ([], [2]))
        self.win.sets[900] = [2, 1]  # Kiln's own assignment, whatever order Windows lists it in
        boost._restore_all([], s.sets, None)
        self.assertEqual(self.win.sets[900], [])

    def test_an_unknown_result_stays_on_record(self):
        with patch("boost._get_sets", side_effect=[[], OSError("unreadable")]):
            self.win.refuse = {"sets"}
            s = self.assign()
        self.assertEqual((s.sets["ids"], len(self.win.writes)), ([1, 2], 1))
        self.assertEqual(boost.load_state(self.path)["cpu_sets"]["ids"], [1, 2])

    def test_a_game_with_anti_cheat_is_left_alone(self):
        self.add(30, 0, 100, "easyanticheat.exe")
        s = self.assign()
        self.assertEqual((self.win.writes, s.sets), ([], None))
        self.assertIn("anti-cheat", s._notes[0])

class Killed(BaseException):
    """Kiln ends here, the way a crash or Task Manager ends it. Nothing after it runs."""


class Interrupted(FakeCase):
    """What the next launch may do depends on what Kiln really did, not on what it planned."""

    def crash(self, values, where, *, after=False, priority_only=False):
        """Slow one app and end Kiln at the first call of one setter."""
        self.add(10, 0, 100, "app.exe", value=values)
        s = self.session("app.exe")
        real = getattr(boost, where)

        def end(*args):
            if after:
                real(*args)
            raise Killed

        with patch(f"boost.{where}", end), self.assertRaises(Killed):
            s._slow(self.win.table())
        self.win.writes.clear()

    def test_changes_kiln_never_made_are_not_reversed(self):
        self.crash([NORMAL, 0, 0], "_write_throttle")
        self.win.values[10] = [IDLE, 1, 1]  # The app picks the same values itself.
        result = boost.recover(self.path)
        self.assertEqual((self.win.writes, result.restored), ([], 0))
        self.assertIn("app.exe", result.unsure)
        self.assertFalse(self.path.exists())

    def test_only_the_finished_half_goes_back(self):
        self.crash([NORMAL, 0, 0], "_write_priority")
        self.assertEqual(self.win.values[10], [NORMAL, 1, 1])
        self.win.values[10][0] = IDLE
        result = boost.recover(self.path)
        self.assertEqual(self.win.writes, [(10, "throttle", 0, 0)])
        self.assertIn("app.exe", result.unsure)

    def test_an_untouched_app_is_not_worth_a_warning(self):
        self.crash([NORMAL, 0, 0], "_write_throttle")
        self.assertEqual(boost.recover(self.path), boost.Recovery())
        self.assertEqual(self.win.writes, [])

    def test_apps_that_were_not_reached_are_not_in_the_file_as_changed(self):
        self.add(12, 0, 101, "app.exe")
        self.crash([NORMAL, 0, 0], "_write_priority")
        self.win.values[12] = [IDLE, 1, 1]
        boost.recover(self.path)
        self.assertEqual({w[0] for w in self.win.writes}, {10})

    def test_a_confirmed_change_is_on_disk_at_once(self):
        self.add(10, 0, 100, "app.exe")
        s = self.session("app.exe")
        s._slow(self.win.table())
        self.assertEqual((self.saved()[0]["todo"], self.saved()[0]["trying"]), (["throttle", "priority"], ""))
        self.win.writes.clear()
        self.assertEqual(boost.recover(self.path).restored, 1)
        self.assertEqual(self.win.values[10], [NORMAL, 0, 0])

    def test_priority_alone_is_recorded_and_restored_alone(self):
        self.add(10, 0, 100, "app.exe", value=[NORMAL, None, None])
        s = self.session("app.exe")
        s._slow(self.win.table())
        self.assertEqual(self.saved()[0]["todo"], ["priority"])
        self.win.values[10] = [IDLE, 0, 0]  # Readable now
        self.assertEqual((boost.recover(self.path).restored, self.win.values[10]), (1, [NORMAL, 0, 0]))
        self.assertFalse(self.path.exists())

    def test_records_from_earlier_builds_with_an_impossible_half(self):
        """They asked for a throttle restore without an original, which raised TypeError on every launch."""
        self.add(10, 0, 100, "app.exe", value=[IDLE, 0, 0])
        self.save(Row(10, 100, "app.exe", [NORMAL, None, None], [IDLE, None, None], 120))
        data = json.loads(self.path.read_text())
        data["rows"][0]["todo"] = ["throttle", "priority"]
        del data["rows"][0]["trying"]
        self.path.write_text(json.dumps(data))
        self.assertIn("left them alone", boost.recover(self.path).message)
        self.assertEqual(self.win.writes, [])
        self.assertFalse(self.path.exists())

    def test_legacy_intent_is_not_proof_of_a_write(self):
        self.add(10, 0, 100, "app.exe", value=[IDLE, 1, 1])
        self.win.sets[900] = [1, 2]
        for kind in ("process", "sets", "power"):
            with self.subTest(kind):
                if kind == "process":
                    self.save(Row(10, 100, "app.exe", [NORMAL, 0, 0], [IDLE, 1, 1], 120))
                    data = json.loads(self.path.read_text())
                    del data["rows"][0]["trying"]
                    self.path.write_text(json.dumps(data))
                elif kind == "sets":
                    self.save(sets=dict(pid=900, created=2, ids=[1, 2]))
                else:
                    self.save(power=dict(before=str(uuid.UUID(int=0)), after=boost.BEST_PERFORMANCE))
                raw = self.path.read_bytes()
                with patch("boost.PowerMode", side_effect=AssertionError("unexpected power call")):
                    self.assertIn("left them alone", boost.recover(self.path).message)
                self.assertIn(raw, [p.read_bytes() for p in self.path.parent.glob("*.unconfirmed-*.json")])
                self.assertFalse(self.path.exists())
                self.assertEqual(self.win.writes, [])

    def legacy(self, *rows, **more):
        self.save(*rows, **more)
        data = json.loads(self.path.read_text())
        for row in data["rows"]:
            del row["trying"]
        self.path.write_text(json.dumps(data))

    def test_the_warning_names_what_may_still_be_slow(self):
        """Apps that closed since then are fine again, so only the ones still open are named."""
        self.add(10, 0, 100, "app.exe", value=[IDLE, 1, 1])
        slowed = [Row(p, 100, n, [NORMAL, 0, 0], [IDLE, 1, 1], 120) for p, n in ((10, "app.exe"), (12, "closed.exe"))]
        self.legacy(*slowed, sets=dict(pid=900, created=2, ids=[1]), power=dict(before=str(uuid.UUID(int=0)), after=boost.BEST_PERFORMANCE))
        self.assertEqual(set(boost.recover(self.path).unsure), {"app.exe", "game.exe", boost.POWER_NAME})
        self.assertEqual(boost.notice(self.path), ["app.exe", "game.exe", boost.POWER_NAME])
        boost.recover(self.path)  # The next start has nothing new, but nobody pressed Got it yet
        self.assertEqual(len(boost.notice(self.path)), 3)
        boost.warn(["other.exe", "app.exe"], self.path)
        self.assertEqual(len(boost.notice(self.path)), 4)
        boost.dismiss(self.path)
        boost.dismiss(self.path)
        self.assertEqual(boost.notice(self.path), [])
        self.assertTrue(list(self.path.parent.glob("*.unconfirmed-*.json")))  # The old file itself is kept

    def test_many_apps_never_hide_the_power_mode(self):
        apps = [f"app{n}.exe" for n in range(60)]
        boost.warn([*apps, boost.POWER_NAME], self.path)
        self.assertEqual(boost.notice(self.path), [*apps, boost.POWER_NAME])
        boost.warn(["late.exe"], self.path)  # Nor does a second warning
        self.assertEqual(boost.notice(self.path), [*apps, "late.exe", boost.POWER_NAME])
        saved = json.loads(self.path.with_name("boost-notice.json").read_text())
        self.assertEqual((saved["power"], boost.POWER_NAME in saved["names"]), (True, False))
        boost.dismiss(self.path)
        boost.warn(["app.exe"], self.path)
        self.assertEqual(boost.notice(self.path), ["app.exe"])

    def test_a_warning_from_an_earlier_version_keeps_the_power_mode(self):
        apps = [f"app{n}.exe" for n in range(60)]
        self.path.with_name("boost-notice.json").write_text(json.dumps(dict(names=[*apps, boost.POWER_NAME])))
        self.assertEqual(boost.notice(self.path)[-1], boost.POWER_NAME)
        self.assertEqual(len(boost.notice(self.path)), 61)

    def test_no_warning_when_everything_has_closed(self):
        self.legacy(Row(12, 100, "closed.exe", [NORMAL, 0, 0], [IDLE, 1, 1], 120))
        result = boost.recover(self.path)
        self.assertEqual((result.unsure, result.failed, boost.notice(self.path)), ((), (), []))
        self.assertFalse(self.path.exists())

    def test_an_interrupted_change_is_kept_for_the_warning(self):
        self.add(10, 0, 100, "app.exe", value=[IDLE, 0, 0])
        self.save(Row(10, 100, "app.exe", [NORMAL, 0, 0], [IDLE, 1, 1], 120, todo=[], trying="priority"))
        self.assertEqual(boost.recover(self.path).unsure, ("app.exe",))
        self.assertEqual(boost.notice(self.path), ["app.exe"])

    def test_a_damaged_warning_is_no_warning(self):
        for text in ("{", "[1]", '{"names": 3}', "[" * 20000):
            self.path.with_name("boost-notice.json").write_text(text)
            self.assertEqual(boost.notice(self.path), [])

    def test_unissued_parent_priority_never_repairs_a_child(self):
        self.add(10, 0, 100, "launcher.exe")
        self.add(11, 10, 220, "child.exe", value=[IDLE, 0, 0])
        self.win.paths[11] = r"D:\Games\Game\child.exe"
        for trying in ("", "priority", "throttle"):
            row = Row(10, 100, "launcher.exe", [NORMAL, 0, 0], [IDLE, 1, 1], 120, todo=[], trying=trying)
            self.save(row, game=self.game.path)
            boost.recover(self.path)
            self.assertEqual(self.win.writes, [])

    def test_unreadable_session_does_not_block_startup(self):
        self.save(Row(10, 100, "app.exe", [NORMAL, None, None], [IDLE, None, None], 120, todo=[], trying="throttle"))
        self.assertTrue(boost.recover(self.path).failed)
        self.path.write_text("[" * 20000 + "]" * 20000)
        self.assertTrue(boost.recover(self.path).failed)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.win.writes, [])

    def test_no_change_without_a_record_of_the_attempt(self):
        self.add(10, 0, 100, "app.exe")
        s, dump, calls = self.session("app.exe"), boost._dump, []

        def full(*args, **more):
            calls.append(1)
            if len(calls) > 1:
                raise OSError("disk full")
            return dump(*args, **more)

        with patch("boost._dump", full), self.assertRaises(OSError):
            s._slow(self.win.table())
        self.assertEqual(self.win.writes, [])

    def test_an_interrupted_cpu_assignment_is_not_taken_back_blindly(self):
        self.win.sets[900] = []
        s = self.session(cpu_sets=True)
        with (
            patch("boost.game_cpu_sets", return_value=[1, 2]),
            patch("boost._set_sets", side_effect=Killed),
            self.assertRaises(Killed),
        ):
            s._extras(self.win.table())
        self.win.sets[900] = [1, 2]  # The game's own choice
        self.assertEqual(boost.recover(self.path).unsure, ("game.exe",))
        self.assertEqual((self.win.writes, self.path.exists()), ([], False))


class Coordination(FakeCase):
    def test_a_file_that_cannot_be_deleted_still_ends_the_session(self):
        self.add(10, 0, 100, "app.exe")
        s = self.session("app.exe", sample=0.01, poll=0.01)
        threading.Timer(0.3, s._halt.set).start()
        with patch.object(Path, "unlink", side_effect=PermissionError(5, "Access is denied")):
            s._run()
        self.assertEqual((s.report().state, self.win.values[10]), ("finished", [NORMAL, 0, 0]))
        self.assertIn("denied", " ".join(s.report().failed))
        self.assertEqual(self.saved(), [])  # So a later launch has nothing left to reverse.

    def test_a_broken_save_at_the_end_still_ends_the_session(self):
        self.add(10, 0, 100, "app.exe")
        s = self.session("app.exe", sample=0.01, poll=0.01)
        s._applied = None
        with patch("boost._restore_all", side_effect=RuntimeError("broken")):
            s._halt.set()
            s._run()
        self.assertEqual(s.report().state, "finished")
        self.assertIn("broken", " ".join(s.report().failed))

    def test_recovery_and_start_wait_for_each_other(self):
        order, inside = [], threading.Event()

        def slow(*args, **more):
            order.append("recover")
            inside.set()
            time.sleep(0.2)
            order.append("recovered")
            return boost.Recovery()

        self.path.write_text("{}")
        with patch("boost._recover", slow), patch.object(Session, "_claim", lambda s: order.append("claim") or (_ for _ in ()).throw(RuntimeError("enough"))):
            first = threading.Thread(target=boost.recover, args=(self.path,))
            first.start()
            inside.wait(5)
            self.path.unlink()
            with patch("boost._alive", return_value=True), self.assertRaisesRegex(RuntimeError, "enough"):
                self.session().start()
            first.join()
        self.assertEqual(order[:2], ["recover", "recovered"])
        self.assertEqual(order[-1], "claim")


class Weakened(FakeCase):
    """Efficiency mode may do nothing. Kiln has to say so, before and during a session."""

    def test_the_policy_is_reported(self):
        with patch("boost.throttling_off", return_value=True):
            self.assertEqual(boost.limits(), [boost.POLICY_NOTE])
            s = self.session("app.exe", sample=0.01, poll=0.01)
            threading.Timer(0.2, s._halt.set).start()
            s._run()
        self.assertIn(boost.POLICY_NOTE, s.report().notes)
        self.assertIn("lower priority", boost.POLICY_NOTE)

    def test_best_performance_is_reported(self):
        fake = FakePower(uuid.UUID(boost.BEST_PERFORMANCE))
        with patch("boost.throttling_off", return_value=False):
            self.assertEqual(boost.limits(boost.PowerMode(fake, lambda: True)), [boost.MODE_NOTE])
            self.assertEqual(boost.limits(boost.PowerMode(FakePower(), lambda: True)), [])

    def test_the_policy_is_read_and_never_written(self):
        class Key:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

        for answer, expected in ((1, True), (0, False), (FileNotFoundError(), False), (PermissionError(), None)):
            found = dict(side_effect=answer) if isinstance(answer, OSError) else dict(return_value=(answer, 4))
            with (
                self.subTest(answer=answer),
                patch("boost.reg.OpenKey", return_value=Key()) as opened,
                patch("boost.reg.QueryValueEx", **found),
            ):
                self.assertIs(boost.throttling_off(), expected)
                self.assertEqual(opened.call_args[0][3] & boost.reg.KEY_SET_VALUE, 0)


if __name__ == "__main__":
    unittest.main()

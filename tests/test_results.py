"""Results page: every recording goes through the buttons a person presses."""

import threading
import unittest
from unittest.mock import patch

from PySide6.QtCore import QThread
from window import WindowTest

import bench
import demo
import engine
import experiments
from ui import model, tweaks
from ui.rows import Rows


class Recording(WindowTest):
    scan = False

    def page(self, part="fps"):
        page = self.window.goto("Results", part).parts[part]
        if part != "work":
            page.count.setInterval(1)
        if part == "fps":
            self.wait(lambda: page.allowed == "yes" and page.game.currentData())
            page.scene.setText("Training map")
        return page

    def press(self, page, action):
        """Use the action the list offers. A missing or disabled one fails the test."""
        row = next(r for r in page.list.rows() if any(a[0] == action and "off" not in a for a in r.actions))
        page.list.acted.emit(row.key, action)

    def finished(self, page):
        self.wait(lambda: not page.recording)
        self.assertIsNone(self.desk.recorder)

    def held(self):
        """Keep one recording open until the test lets it go."""
        gate = threading.Event()
        self.addCleanup(gate.set)
        real = self.world.measure

        def slow(*args, cancel=None, **kw):
            while not gate.wait(0.01):
                if cancel.is_set():
                    raise bench.CaptureError("cancelled", "Recording cancelled.")
            return real(*args, cancel=cancel, **kw)

        self.enterContext(patch("bench.measure", slow))
        return gate

    def test_all_four_buttons_record(self):
        for part in ("fps", "idle"):
            for condition in "AB":
                with self.subTest(part=part, condition=condition):
                    page = self.page(part)
                    self.press(page, condition)
                    self.assertTrue(page.recording)
                    self.finished(page)
                    self.assertEqual(page.runs[-1].condition, condition)
            self.assertEqual([r.condition for r in bench.load_runs(page.path)], ["A", "B"])

    def test_a_scene_name_comes_first(self):
        page = self.page()
        page.scene.setText(" ")
        self.press(page, "A")
        self.assertFalse(page.recording)
        self.assertIn("Name the scene", page.notice.text.text())

    def test_a_failed_save_is_said_out_loud(self):
        for part in ("fps", "idle"):
            page = self.page(part)
            with patch("bench.save_runs", side_effect=OSError("Disk full")):
                self.press(page, "A")
                self.finished(page)
            self.assertEqual(len(page.runs), 1)
            self.assertIn("Disk full", page.notice.text.text())
            self.assertFalse(page.notice.isHidden())

    def test_a_refused_job_ends_the_recording(self):
        page = self.page()
        with patch.object(self.desk.jobs, "run", return_value=False):
            self.press(page, "A")
            self.finished(page)
        self.assertIn("did not start", page.notice.text.text())
        self.press(page, "A")
        self.finished(page)
        self.assertEqual(len(page.runs), 1)

    def test_only_one_measurement_at_a_time(self):
        gate = self.held()
        first, idle = self.page(), self.page("idle")
        self.press(first, "A")
        self.press(idle, "A")
        self.assertFalse(idle.recording)
        self.assertIn("still running", idle.notice.text.text())
        work = self.page("work")
        self.press(work, "A")
        self.assertIsNone(work.capture)
        gate.set()
        self.finished(first)
        self.press(work, "A")
        self.assertTrue(work.capture)
        self.press(idle, "A")
        self.assertFalse(idle.recording)
        self.press(work, "cancel")
        self.assertIsNone(self.desk.recorder)

    def test_cancel_in_every_phase(self):
        self.held()
        page = self.page()
        page.count.setInterval(60000)
        self.press(page, "A")
        self.press(page, "cancel")  # During the countdown
        self.finished(page)
        page.count.setInterval(1)
        self.press(page, "A")
        self.wait(lambda: not page.count.isActive())
        self.press(page, "cancel")  # During the recording
        self.finished(page)
        self.assertEqual(page.runs, [])

    def test_a_setting_changed_during_the_run(self):
        gate = self.held()
        page = self.page()
        self.press(page, "A")
        self.wait(lambda: not page.count.isActive())
        self.desk.history.rows.insert(0, dict(id="x", uid="u1", title="X", when=1, before=0, after=1, state="applied"))
        gate.set()
        self.finished(page)
        self.assertEqual(page.runs, [])
        self.assertIn("changed while", page.notice.text.text())

    def test_a_different_boost_session_during_the_run(self):
        gate = self.held()
        make = lambda: demo.Session(demo.GAME, ["chrome.exe"])  # noqa: E731
        first, second = make(), make()
        for s in (first, second):
            s.start()
        self.desk.session = first
        page = self.page()
        for swap in (lambda: setattr(self.desk, "session", second), second.stop):
            gate.clear()
            self.press(page, "A")
            self.wait(lambda: not page.count.isActive())
            swap()
            gate.set()
            self.finished(page)
            self.assertEqual(page.runs, [])
            self.assertIn("Game Boost", page.notice.text.text())
        self.desk.session = None

    def test_an_unconfirmed_change_blocks_recording(self):
        page = self.page()
        self.desk.history.rows.insert(0, dict(id="x", uid="u1", title="X", when=1, before=0, after=1, state="pending"))
        self.press(page, "A")
        self.assertFalse(page.recording)
        self.assertIn("unconfirmed", page.notice.text.text())
        page.notice.action()
        self.assertEqual(self.window.pages["Results"].tabs.current(), "history")

    def test_the_same_settings_on_both_sides_are_named(self):
        page = self.page()
        for c in "AABBBA":
            self.press(page, c)
            self.finished(page)
        self.assertIn("same:settings", {r.key for r in page.list.rows()})

    def test_a_file_is_read_away_from_the_window_and_can_be_cancelled(self):
        page = self.page()
        path = self.folder / "frames.csv"
        path.write_text("Application,ProcessID,SwapChainAddress,Dropped,PresentMode,msBetweenPresents\n" + "g.exe,9,0xA,0,x,10\n" * 400)
        window, threads, real, gate = QThread.currentThread(), [], bench.parse_csv, threading.Event()

        def parse(*args, **kw):
            threads.append(QThread.currentThread() is window)
            while not gate.wait(0.01):
                if kw["cancel"].is_set():
                    raise bench.CaptureError("cancelled", "Cancelled.")
            return real(*args, **kw)

        with patch("ui.ask.open_file", return_value=str(path)), patch("bench.parse_csv", parse):
            self.press(page, "import A")
            self.assertTrue(page.recording)
            self.press(page, "cancel")
            self.finished(page)
            self.assertEqual(page.runs, [])
            gate.set()
            self.press(page, "import A")
            self.finished(page)
        self.assertEqual((len(page.runs), set(threads)), (1, {False}))

    def test_copied_files_never_become_a_gain(self):
        """One recording, saved six times with small changes, once read as three runs before and three after."""
        page = self.page()
        head = "Application,ProcessID,SwapChainAddress,Dropped,PresentMode,msBetweenPresents\n"
        copies = [head + "\n" * n + f"g{n}.exe,{9 + n},0xA,0,x,10\n" * 400 for n in range(6)]
        for n, text in enumerate(copies):
            path = self.folder / f"copy{n}.csv"
            path.write_text(text)
            with patch("ui.ask.open_file", return_value=str(path)):
                self.press(page, "import " + "AABBBA"[n])
                self.finished(page)
        self.assertEqual((len(page.runs), self.tell.call_count), (1, 5))

    def test_files_from_different_starts_of_the_game_give_no_answer(self):
        page = self.page()
        head = "Application,ProcessID,SwapChainAddress,Dropped,PresentMode,msBetweenPresents\n"
        for n, c in enumerate("AABBBA"):
            path = self.folder / f"run{n}.csv"
            path.write_text(head + f"g.exe,{9 + n},0xA,0,x,{8 if c == 'B' else 10}\ng.exe,{9 + n},0xA,0,x,{10 + n / 10}\n" * 400)
            with patch("ui.ask.open_file", return_value=str(path)):
                self.press(page, "import " + c)
                self.finished(page)
        self.assertEqual(len(page.runs), 6)
        rows = {r.key: r for r in page.list.rows()}
        self.assertEqual(rows["verdict"].title, "No verdict yet")
        self.assertIn("closed and opened again", rows["verdict"].body)
        self.assertNotIn("%", " ".join(str(r.meta) for k, r in rows.items() if k.startswith("m:")))

    def test_a_damaged_recording_is_refused(self):
        page = self.page()
        path = self.folder / "frames.csv"
        path.write_text("Application,ProcessID,SwapChainAddress,Dropped,PresentMode,msBetweenPresents\ng.exe,9,0xA,0,x," + "1" * 200000)
        with patch("ui.ask.open_file", return_value=str(path)):
            self.press(page, "import A")
            self.finished(page)
        self.tell.assert_called_once()
        self.assertEqual(page.runs, [])


class Damage(WindowTest):
    scan = False

    def before(self):
        for name in ("fps-runs.json", "idle-runs.json", "samples.json"):
            (self.folder / name).write_text("[" * 200000)

    def test_nested_files_do_not_stop_the_page(self):
        page = self.window.goto("Results")
        for part in page.parts.values():
            if hasattr(part, "damaged"):
                self.assertTrue(part.damaged)
        self.assertTrue((self.folder / "fps-runs.json").read_text().startswith("[["))
        self.assertIsInstance(page.parts["fps"].list, Rows)


class Outcomes(WindowTest):
    """What the pages say after a change must match History, also when Windows gave no clear answer."""

    WINDOWED = "dx:windowed"

    def apply(self, *ids):
        """Run a review with exactly these settings through the shared screen."""
        page = self.window.goto("Tweaks")
        pairs = [(e, c) for e in self.desk.entries for c in e.choices if c.setting.id in ids]
        self.assertEqual(len(pairs), len(ids))
        page.look_over("Test", pairs)
        page.flow.apply()
        self.wait(lambda: page.flow.stack.currentIndex() == 2 and self.settled())
        return page.flow

    def undo(self, flow):
        flow.undo_all()
        self.wait(lambda: flow.stack.currentIndex() == 2 and self.settled())

    def said(self, flow):
        return flow.headline.text() + " " + flow.summary.text()

    def history(self):
        return self.window.goto("Results", "history").parts["history"]

    def test_written_but_unverified_is_never_called_unchanged(self):
        before = dict(self.world.registry)
        self.world.late[self.WINDOWED] = "The device stopped answering."
        flow = self.apply(self.WINDOWED)
        self.assertNotEqual(self.world.registry, before)
        self.assertEqual(self.stored[0]["state"], "pending")
        self.assertIn("Change unconfirmed. Check History", self.said(flow))
        self.assertNotIn("Nothing was changed", self.said(flow))
        self.assertFalse(flow.back_out.isHidden())
        self.world.late.clear()
        self.undo(flow)
        self.assertEqual(self.world.registry, before)
        self.assertIn("Everything is back", self.said(flow))

    def test_nothing_changed_needs_proof(self):
        self.world.refuse[self.WINDOWED] = "Access is denied by a policy."
        flow = self.apply(self.WINDOWED)
        self.assertIn("Nothing was changed", self.said(flow))
        self.assertTrue(flow.back_out.isHidden())
        row = self.history().list.row(self.stored[0]["uid"])
        self.assertEqual((row.meta[0][0], row.actions), ("Not applied", ()))
        self.assertIn("Nothing was changed", row.body)
        self.assertIn("denied by a policy", row.body)

    def test_a_missing_receipt_is_unconfirmed(self):
        real = self.world.exchange

        def silent(request):
            list(real(request))  # The helper does the work, then the connection drops.
            return iter(())

        with patch("elevation.exchange", silent):
            flow = self.apply("service:DiagTrack", "service:MapsBroker")
        self.assertIn("2 changes unconfirmed", self.said(flow))
        self.assertIn("stopped early", flow.trouble.text.text())
        self.assertFalse(flow.back_out.isHidden())
        self.assertNotIn("circle-check", {r.lead for r in flow.done_list.rows()})
        self.undo(flow)
        self.assertEqual({r["state"] for r in self.stored}, {"restored"})

    def test_a_partial_undo_is_not_everything(self):
        flow = self.apply(self.WINDOWED, "DragFullWindows")
        self.world.refuse[self.WINDOWED] = "Access is denied."
        self.undo(flow)
        self.assertIn("1 of 2 changes undone", self.said(flow))
        self.assertNotIn("Everything is back", self.said(flow))
        self.assertFalse(flow.back_out.isHidden())
        self.world.refuse.clear()
        self.undo(flow)
        self.assertIn("Everything is back", self.said(flow))

    def test_an_undo_that_stops_early_names_the_rest(self):
        flow = self.apply(self.WINDOWED, "service:DiagTrack")
        with patch("elevation.exchange", side_effect=ConnectionError("Administrator disconnected.")):
            self.undo(flow)
        self.assertNotIn("Everything is back", self.said(flow))
        self.assertIn("still in place", self.said(flow))
        self.assertFalse(flow.back_out.isHidden())

    def test_the_manual_dialog_keeps_undo_for_an_unconfirmed_change(self):
        page = self.window.goto("Tweaks", "manual")
        e = next(e for e in self.desk.entries if e.tier == "manual" and e.state == "available" and e.setting.mode == "service")
        real = self.world.exchange
        dialog = tweaks.Manual(page, e)
        dialog.agree.setChecked(True)
        with patch("elevation.exchange", lambda request: iter([] if list(real(request)) else [])):
            dialog.apply()
            self.wait(lambda: not dialog.busy and self.settled())
        text = dialog.result.text.text()
        self.assertIn("unconfirmed", text)
        self.assertNotIn("Nothing was changed", text)
        self.assertEqual(dialog.result.button.text(), "Undo")
        dialog.result.action()
        self.wait(lambda: not dialog.busy and self.settled())
        self.assertEqual(self.stored[0]["state"], "restored")
        dialog.close()

    def test_the_manual_dialog_needs_the_tick_itself(self):
        """Not only a gray button: the action refuses too."""
        page = self.window.goto("Tweaks", "manual")
        e = next(e for e in self.desk.entries if e.tier == "manual" and e.state == "available")
        dialog = tweaks.Manual(page, e)
        dialog.apply()
        self.assertFalse(dialog.busy or self.desk.writing or self.stored)
        dialog.close()

    def test_history_shows_both_values_and_every_state(self):
        self.apply(self.WINDOWED)
        history, row = self.history(), self.desk.history.rows[0]
        body = history.list.row(row["uid"]).body
        self.assertIn("Old value: SwapEffectUpgradeEnable=0;", body)
        self.assertIn("Kiln's value: SwapEffectUpgradeEnable=1;", body)
        now = self.world.boot
        for change, text, actions in (
            (dict(state="pending", verification="failed"), "Unconfirmed", ["check", "undo"]),
            (dict(state="pending", verification="externally changed"), "Changed by something else", ["check", "undo"]),
            (dict(state="applied", verification="externally changed"), "Changed by something else", ["check", "undo"]),
            (dict(state="applied", verification="failed", error="Interrupted change. Retry Undo."), "Undo not finished", ["check", "undo"]),
            (dict(state="applied", verification="restart pending", activation="reboot", when=int(now) + 9), "Restart to finish", ["undo"]),
            (dict(state="applied", verification="restart pending", activation="reboot", when=int(now) - 9), "Saved. The PC has restarted since", ["undo"]),
            (dict(state="applied", verification="restart pending", activation="sign out", when=int(now) + 9, logon=7), "Sign out to finish", ["undo"]),
            (dict(state="applied", verification="restart pending", activation="sign out", when=int(now) + 9, logon=6), "Saved. You have signed in again since", ["undo"]),
            (dict(state="restored", verification="restored"), "Undone", []),
            (dict(state="restored", verification="failed"), "Not applied", []),
        ):  # fmt: skip
            with self.subTest(text=text, state=change["state"]):
                old = dict(row)
                row.update(change)
                history.fill()
                shown = history.list.row(row["uid"])
                self.assertEqual((shown.meta[0][0], [a[0] for a in shown.actions]), (text, actions))
                row.clear()
                row.update(old)

    def test_checking_again_never_talks_about_undo_that_did_not_happen(self):
        self.world.late[self.WINDOWED] = "The device stopped answering."
        self.apply(self.WINDOWED)
        self.world.late.clear()
        history, uid = self.history(), self.stored[0]["uid"]
        key = self.world.registry
        for value, text in ((None, "is in place"), ([1, "SwapEffectUpgradeEnable=0;"], "nothing to undo")):
            self.desk.history.rows[0].update(state="pending")
            if value:
                key[engine.GRAPHICS, "DirectXUserGlobalSettings"] = value
            history.act(uid, "check")
            self.wait(self.settled)
            self.assertIn(text, history.notice.text.text())
            self.assertNotIn("was not undone", history.notice.text.text())

    def test_undo_says_when_a_restart_is_left(self):
        row = dict(when=5, activation="reboot", restore_pending=None, logon=None)
        self.assertEqual(model.after_undo({**row, "when": int(self.world.boot) + 5}), "")  # It never took effect.
        self.assertIn("Restart", model.after_undo(row))
        self.assertIn("Sign out", model.after_undo({**row, "activation": "sign out"}))
        self.assertIn("Restart", model.after_undo({**row, "activation": "", "restore_pending": int(self.world.boot) + 5}))


class InForce(unittest.TestCase):
    def test_only_confirmed_changes_count(self):
        row = {"id": "x", "uid": "u", "after": 1, "state": "applied"}
        nothing = experiments.in_force([])
        self.assertNotEqual(experiments.in_force([row]), nothing)
        for change in (dict(state="pending"), dict(state="restored"), dict(verification="externally changed")):
            self.assertEqual(experiments.in_force([{**row, **change}]), nothing, change)
        # A change that waits for a restart does nothing yet, and neither does undoing it.
        self.assertEqual(experiments.in_force([row], {"u"}), nothing)
        self.assertEqual(experiments.in_force([{**row, "state": "restored"}], {"u"}), experiments.in_force([row]))


if __name__ == "__main__":
    unittest.main()

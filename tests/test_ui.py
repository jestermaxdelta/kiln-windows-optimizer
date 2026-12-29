"""The five pages on a pretend PC: scan, plan, apply, undo, manual changes, boost, polling and access."""

import dataclasses
import json
import threading
import types
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import QAbstractButton, QComboBox, QLabel, QLineEdit, QScrollArea
from window import WindowTest

import experiments
import hwcheck
import profiles
import workflows
from ui import model, tweaks, words
from ui.rows import Rows
from ui.widgets import Poll


class Home(WindowTest):
    def home(self):
        return self.window.pages["Home"]

    def finish(self, flow):
        self.wait(lambda: flow.stack.currentIndex() == 2 and self.settled())

    def test_one_ranked_list_without_duplicates(self):
        home = self.home()
        rows = [r for r in home.list.rows() if not r.header]
        self.assertEqual(len(rows), len({r.key for r in rows}))
        self.assertEqual(len(rows), len({r.title for r in rows}))
        order = [level for level, _, _ in home.ranked()]
        self.assertEqual(order, sorted(order, key=hwcheck.LEVELS.index))
        big = sum(level in ("high", "medium") for level in order)
        self.assertEqual(home.headline.text(), f"{big} things are holding this PC back")
        fixed = {pair[0].key for pair in self.desk.fixes.values()}
        self.assertTrue(fixed)
        self.assertFalse(fixed & {r.key[4:] for r in rows if r.key.startswith("set:")})

    def test_good_pc_invents_no_work(self):
        report = self.desk.report
        self.desk.report = dataclasses.replace(report, findings=tuple(f for f in report.findings if f.severity == "info"))
        self.desk.entries, self.desk.fixes, self.desk.plan.advice = [], {}, {}
        home = self.home()
        with patch.object(home, "launchers", return_value=[]):
            home.show_state()
            self.assertEqual(home.headline.text(), "This PC is in good shape")
            self.assertIn("No configuration problems found", home.subline.text())
            self.assertNotIn("Fix", [a[1] for r in home.list.rows() for a in r.actions])
            # Nothing applies at all, so the button leads to a measurement instead of an empty plan.
            self.assertEqual(home.main.text(), "Test before and after")
            home.optimize()
            self.assertEqual(self.window.pages["Results"].tabs.current(), "fps")

    def basics_done(self):
        """A PC like the stock desktops: nothing to fix, only extras with a cost."""
        self.desk.ticks = {False: frozenset(), True: self.desk.ticks[True] - self.desk.ticks[False]}
        self.desk.fixes = {}
        report = self.desk.report
        keep = ("startup-load", "ram-speed", "memory-integrity")
        self.desk.report = dataclasses.replace(report, findings=tuple(f for f in report.findings if f.id in keep))
        home = self.home()
        home.show_state()
        return home

    def test_an_empty_recommendation_opens_on_maximum(self):
        home = self.basics_done()
        self.assertEqual(home.main.text(), "Optimize this PC")
        home.optimize()
        flow = home.flow
        self.assertEqual(flow.modes.current(), "max")
        self.assertEqual(flow.modes.buttons["core"].text(), "Recommended (0)")
        chosen = flow.chosen()
        self.assertEqual(flow.modes.buttons["max"].text(), f"Maximum performance ({len(chosen)})")
        self.assertTrue(chosen)
        self.assertIn("basics are already right", flow.intro.text())
        rows = {r.key: r for r in flow.list.rows()}
        for e, _ in chosen:
            self.assertIn("Cost: ", rows[e.key].body, e.title)
        flow.modes.choose("core")
        self.assertFalse(flow.chosen())
        self.assertIn("extras are under Maximum", flow.intro.text())
        self.assertFalse(flow.go.isEnabled())

    def test_the_plan_lists_other_help_once(self):
        home = self.basics_done()
        home.optimize()
        flow = home.flow
        rows = flow.list.rows()
        keys = [r.key for r in rows]
        self.assertEqual(len(keys), len(set(keys)))
        at = keys.index("head:others")
        others = {r.key for r in rows[at + 1 :] if r.key.startswith(("find:", "tip:", "go:"))}
        self.assertEqual(others, {"find:startup-load", "find:ram-speed", "go:boost"})  # No status lines
        row = next(r for r in rows if r.key == "go:boost")
        self.assertIn("Epic", row.body)
        flow.act("find:ram-speed", "why")  # Opens the steps without losing the plan
        self.assertTrue(next(r for r in flow.list.rows() if r.key == "find:ram-speed").open)
        self.assertEqual(flow.stack.currentIndex(), 0)
        flow.act("find:startup-load", "go")
        self.assertEqual(self.window.pages["Apps"].tabs.current(), "startup")

    def test_home_forgets_what_was_just_fixed(self):
        wanted = {"find:repair-tcp-window", "find:windowed-games", "find:game-mode"}
        self.assertLessEqual(wanted, {r.key for r in self.home().list.rows()})
        self.home().optimize()
        self.home().flow.apply()
        self.wait(lambda: self.home().flow.stack.currentIndex() == 2 and self.settled())
        self.home().flow.leave()
        rows = {r.key for r in self.home().list.rows()}
        self.assertFalse(wanted & rows)
        self.assertIn("find:ram-speed", rows)  # Nothing Kiln did could change this one

    def test_a_change_during_the_check_is_read_again(self):
        self.desk.scan()
        self.desk.after()
        self.assertTrue(self.desk.outdated)
        self.wait(self.settled)
        self.assertFalse(self.desk.outdated)

    def test_a_tip_is_not_called_a_cost(self):
        remote = types.SimpleNamespace(id="DragFullWindows", mode="registry")
        self.assertEqual(words.caution(remote, "Useful in remote sessions."), "\nNote: Useful in remote sessions.")
        looks = types.SimpleNamespace(id="EnableTransparency", mode="registry")
        self.assertTrue(words.caution(looks, words.LOOKS["EnableTransparency"]).startswith("\nCost: "))
        self.assertEqual(words.caution(looks, ""), "")

    def test_the_download_repair_never_asks_for_a_sign_out(self):
        fix = types.SimpleNamespace(mode="stack", activation="sign out")
        self.assertEqual(model.activation(fix), "reconnect")
        self.assertEqual(model.value(fix, "HighlyRestricted"), "Very limited")

    def test_every_fix_on_home_is_in_the_plan(self):
        """A finding with a Fix button must not vanish when you press Optimize instead."""
        home = self.home()
        fixable = {r.data.id for r in home.list.rows() if r.key.startswith("find:") and any(a[0] == "fix" for a in r.actions)}
        self.assertIn("repair-tcp-window", fixable)
        home.optimize()
        shown = {e.key for e, _, _ in home.flow.offers}
        self.assertFalse({key for key in fixable if self.desk.fixes[key][0].key not in shown})
        self.assertIn("stack:tcp", {c.setting.id for _, c in home.flow.chosen()})

    def test_a_plan_with_nothing_to_switch_offers_a_measurement(self):
        home = self.basics_done()
        self.desk.ticks = {False: frozenset(), True: frozenset()}
        home.show_state()
        home.optimize()
        flow = home.flow
        first = flow.list.rows()[0]
        self.assertEqual((first.title, first.actions[0][0]), ("No configuration problems found", "measure"))
        flow.act("none", "measure")
        self.assertEqual(home.stack.currentIndex(), 0)
        self.assertEqual(self.window.pages["Results"].tabs.current(), "fps")

    def test_ticks_come_from_the_engine(self):
        """Whatever tier a choice has, only the engine's own answer ticks it."""
        entry = next(e for e, c, found in self.desk.offers() if not found and e.tier == "experimental" and e.choices)
        home = self.home()
        for wanted in (False, True):
            self.desk.ticks = {m: frozenset({entry.choices[0].setting.id} if wanted else ()) for m in (False, True)}
            home.optimize()
            self.assertEqual(entry.key in home.flow.wanted(False), wanted)
        self.assertNotIn("core", {e.tier for e, _ in home.flow.chosen() if e.setting.id in self.desk.known})

    def test_plan_ticks_by_tier_and_never_shows_manual(self):
        home = self.home()
        home.optimize()
        flow = home.flow
        tiers = {e.key: (e.tier, found) for e, _, found in flow.offers}
        self.assertNotIn("manual", {t for t, _ in tiers.values()})
        self.assertTrue(all(tiers[k][1] or tiers[k][0] == "core" for k, on in flow.on.items() if on))
        flow.modes.choose("max")
        self.assertTrue(any(on and tiers[k][0] == "max" for k, on in flow.on.items()))
        loose = [k for k, on in flow.on.items() if on and tiers[k][0] in ("experimental", "preference") and not tiers[k][1]]
        self.assertEqual(loose, [])
        self.assertIn("experimental", {t for t, _ in tiers.values()})

    def test_apply_with_one_blocked_restart_and_undo(self):
        before = (dict(self.world.registry), dict(self.world.power), dict(self.world.index), dict(self.world.hklm))
        self.world.refuse["DiagTrack"] = "Access is denied by a policy."
        home = self.home()
        home.optimize()
        flow = home.flow
        flow.modes.choose("max")
        wanted = {c.setting.id for _, c in flow.chosen()}
        self.assertIn("service:DiagTrack", wanted)
        flow.apply()
        self.finish(flow)
        rows = {r.title: r for r in flow.done_list.rows()}
        blocked = next(r for t, r in rows.items() if "Telemetry" in t)
        self.assertEqual(blocked.meta[0][0], "Not applied")
        self.assertIn("denied", blocked.body)
        self.assertIn("Restart to finish", [r.meta[0][0] for r in rows.values() if r.meta])
        self.assertFalse([r for r in rows.values() if r.meta and r.meta[0][0] == "Applied" and "Telemetry" in r.title])
        self.assertFalse(self.home().waits.isHidden())
        self.assertIn("need a restart", self.home().waits.text.text())
        self.world.refuse.clear()
        flow.undo_all()
        self.finish(flow)
        self.assertIn("undone", flow.headline.text())
        clean = lambda d: {k: v for k, v in d.items() if v is not None}  # noqa: E731
        after = (self.world.registry, self.world.power, self.world.index, self.world.hklm)
        self.assertEqual([clean(d) for d in after], [clean(d) for d in before])

    def test_power_plan_and_its_settings_never_share_a_batch(self):
        class Fake:
            def __init__(self, key, mode):
                self.key, self.setting = key, type("S", (), {"mode": mode})

        offers = [(Fake("plan", ""), Fake("", "plan")), (Fake("a", ""), Fake("", "index")), (Fake("b", ""), Fake("", "registry"))]
        self.assertEqual(model.exclusive(dict(plan=True, a=True, b=True), offers), dict(plan=True, a=False, b=True))
        self.assertEqual(model.exclusive(dict(plan=True, a=True, b=True), offers, last="a"), dict(plan=False, a=True, b=True))

    def test_damaged_history_is_reported(self):
        self.desk.history.error = "History is read-only."
        self.home().notices()
        self.assertIn("could not read its History", self.home().unsure.text.text())


class Damaged(WindowTest):
    scan = False

    def before(self):
        (self.folder / "changes.json").write_text("not json")

    def test_window_opens_and_leaves_the_file_alone(self):
        self.assertIn("could not read its History", self.window.pages["Home"].unsure.text.text())
        self.assertEqual((self.folder / "changes.json").read_text(), "not json")


class Manual(WindowTest):
    def before(self):
        self.shown = []

    def privileged(self):
        page = self.window.goto("Tweaks", "manual")
        page.privileged()
        self.wait(lambda: self.desk.privileged and self.settled())
        return page

    def manual(self):
        return [e for e in self.desk.entries if e.tier == "manual"]

    def test_each_manual_tweak_applies_alone_after_its_warning_and_undoes(self):
        page = self.privileged()
        keys = [e.key for e in self.manual() if e.state == "available"]
        self.assertTrue(keys)
        kinds = {e.kind for e in self.manual() if e.state == "available"}
        self.assertTrue({"vendor", "xbox", "memory"} <= kinds, kinds)
        for key in keys:
            if not any(e.key == key and e.state == "available" for e in self.desk.entries):
                self.privileged()
            e = next(e for e in self.desk.entries if e.key == key)
            with self.subTest(e.title):
                count = len(self.stored)
                dialog = tweaks.Manual(page, e)
                self.assertTrue(all(dialog.warnings(e, e.choices[0].setting)))
                self.assertFalse(dialog.go.isEnabled())
                dialog.agree.setChecked(True)
                self.assertTrue(dialog.go.isEnabled())
                dialog.apply()
                self.wait(lambda: not dialog.busy and self.settled())
                self.assertEqual(len(self.stored), count + 1, dialog.result.text.text())
                self.assertEqual((self.stored[0]["state"], self.stored[0]["tier"]), ("applied", "manual"))
                dialog.undo(self.stored[0]["uid"])
                self.wait(lambda: not dialog.busy and self.settled())
                self.assertEqual(self.stored[0]["state"], "restored", dialog.result.text.text())
                dialog.close()

    def test_memory_warning_shows_this_pc(self):
        page = self.privileged()
        e = next(e for e in self.manual() if e.kind == "memory")
        text = " ".join(tweaks.Manual(page, e).warnings(e, e.choices[0].setting))
        self.assertIn("16 GB", text)
        self.assertTrue(any("16 GB" in r.body for r in page.static["manual"]))

    def test_lookalike_services_are_locked(self):
        page = self.window.goto("Tweaks", "manual")
        locked = [r for r in page.list.rows() if "only looks like Intel or HP" in r.body]
        self.assertTrue(locked)
        self.assertTrue(all(r.locked and not r.actions for r in locked))

    def test_manual_can_never_enter_a_batch(self):
        page = self.privileged()
        e = next(e for e in self.manual() if e.state == "available")
        choice = e.choices[0]
        # Not by picking, not through the review screen, not in the plan at either level.
        self.assertFalse(page.pick(e, choice))
        self.assertFalse(page.selected)
        page.look_over("Test", [(e, choice)])
        self.assertEqual((page.flow.offers, page.flow.chosen()), ([], []))
        self.assertNotIn(e.key, page.pool)
        flow = self.window.pages["Home"].screen()
        flow.plan()
        for maximum in (False, True):
            self.assertNotIn(choice.setting.id, self.desk.ticks[maximum])
            flow.modes.choose("max" if maximum else "core")
            self.assertNotIn(e.key, flow.on)
        # Not in a saved set or an imported one.
        self.assertFalse(profiles.portable(choice.setting))
        path = self.folder / "set.json"
        path.write_text(json.dumps({"format": profiles.PROFILE_FORMAT, "settings": [choice.setting.id]}))
        with patch("ui.ask.open_file", return_value=str(path)):
            page.act("import", "import")
        self.wait(lambda: not self.desk.jobs.busy("set"))
        self.assertFalse(page.flow.chosen())
        # And the engine refuses a mixed batch on its own.
        safe = next(e for e in self.desk.entries if e.state == "available" and e.tier == "core")
        with self.assertRaises(ValueError):
            workflows.apply_batch(self.desk.history, [safe.choices[0], choice])
        self.assertFalse(self.stored)


class Tweaks(WindowTest):
    def test_rows_say_what_they_cost_and_need(self):
        page = self.window.goto("Tweaks", "all")
        for e in self.desk.entries:
            if e.tier == "manual":
                continue
            row = page.pool[e.key]
            self.assertTrue(row.title and e.what, e.key)
            text = " ".join(m[0] if isinstance(m, tuple) else m for m in row.meta)
            self.assertIn(words.TIERS[e.tier], text)
            if e.admin and e.state == "available":
                self.assertIn("administrator", text, e.title)
            if e.setting.activation == "reboot" and e.state == "available":
                self.assertIn("restart", text.lower(), e.title)

    def test_search_covers_the_whole_app_and_clears_with_escape(self):
        self.window.search()
        page = self.window.pages["Tweaks"]
        page.open_part("privacy")
        for text, expected in (("discord", ""), ("mouse", ""), ("dns", "Elsewhere in Kiln"), ("xbox live", "Elsewhere in Kiln")):
            page.find.setText(text)
            self.qt.processEvents()
            rows = page.list.rows()
            self.assertGreater(len(rows), 1, text)
            self.assertEqual(page.tabs.current(), "all")
            if expected:
                self.assertIn(expected, [r.title for r in rows])
        page.find.setText("zzzz")
        self.qt.processEvents()
        self.assertEqual(page.list.rows()[0].title, "Nothing matches")
        self.window.escape()
        self.assertEqual(page.find.text(), "")

    def test_filters(self):
        page = self.window.goto("Tweaks", "all")
        page.tier.setCurrentIndex(page.tier.findData("experimental"))
        shown = [r for r in page.list.rows() if not r.header]
        self.assertTrue(shown and all(r.data.tier == "experimental" for r in shown))
        page.tier.setCurrentIndex(0)
        page.state.setCurrentIndex(page.state.findData("blocked"))
        self.assertTrue(all(r.locked for r in page.list.rows() if not r.header))

    def test_left_out_comes_from_the_engine(self):
        page = self.window.goto("Tweaks", "left")
        self.assertEqual([r.title for r in page.list.rows()], list(self.desk.plan.left_out))
        self.assertTrue(all(r.body for r in page.list.rows()))


class Undo(WindowTest):
    def test_every_refusal_says_what_to_do_next(self):
        for part, text in words.REFUSED:
            self.assertEqual(words.refused("Prefix " + part), text)
            self.assertRegex(text, r"(?i)undo|set it by hand|check the value|sets that|pick the closest", part)
        self.assertIn("press Undo again", words.refused("Something new happened."))

    def test_a_feature_waits_for_a_restart_after_undo(self):
        """Windows takes the old value back only at the next restart. History must keep saying so."""
        page = self.window.goto("Tweaks", "manual")
        page.privileged()
        self.wait(lambda: self.desk.privileged and self.settled())
        e = next(e for e in self.desk.entries if e.kind == "features" and e.state == "available")
        done = []
        self.desk.apply_manual(e.choices[0], lambda results, error: done.append((results, error)))
        self.wait(lambda: done and self.settled())
        uid = self.stored[0]["uid"]
        history = self.window.goto("Results", "history").parts["history"]
        history.act(uid, "undo")
        self.wait(self.settled)
        self.qt.processEvents()
        self.assertEqual(self.stored[0]["state"], "restored")
        row = next(r for r in history.list.rows() if r.key == uid)
        self.assertIn("Undone. Restart to finish", [m[0] if isinstance(m, tuple) else m for m in row.meta])
        self.assertIn("1 change needs a restart", self.window.pages["Home"].waits.text.text())
        self.world.boot += 10**6  # After the restart it is simply undone.
        self.assertEqual(model.waiting(self.desk.history), (0, 0))

    def test_a_newer_change_blocks_undoing_the_older_one(self):
        e = self.entry("driver:base:limit")
        for n in (0, 1):
            done = []
            choice = next(c for c in self.entry("driver:base:limit").choices if c.setting.id == e.choices[n].setting.id)
            self.desk.apply([choice], None, lambda results, error: done.append((results, error)))
            self.wait(lambda: done and self.settled())
            self.assertEqual(done[0][1], "")
        history = self.window.goto("Results", "history").parts["history"]
        older = self.stored[1]
        history.act(older["uid"], "undo")
        self.wait(self.settled)
        self.assertIn("Undo the newer change first", history.notice.text.text())
        self.assertEqual(self.stored[1]["state"], "applied")
        for n in (0, 1):
            history.act(self.stored[n]["uid"], "undo")
            self.wait(self.settled)
        self.assertEqual([r["state"] for r in self.stored], ["restored", "restored"])


class Boost(WindowTest):
    def test_session_from_start_to_report(self):
        page = self.window.goto("Boost")
        self.wait(lambda: page.apps and page.game)
        rows = page.list.rows()
        self.assertTrue(any(r.locked and "Anti-cheat" in r.title for r in rows))
        page.start()
        self.wait(lambda: page.stack.currentIndex() == 1)
        self.assertIsNotNone(self.desk.session)
        self.desk.session.show("running", 75)
        self.qt.processEvents()
        self.assertIn("Boosting", page.state.text())
        self.assertEqual(page.time.text(), "1:15")
        page.stop()
        self.wait(lambda: self.desk.session is None)
        self.assertIn("back to normal", page.state.text())
        self.assertIn("Did your FPS change?", [r.title for r in page.live.rows()])

    def test_closing_kiln_stops_the_session(self):
        page = self.window.goto("Boost")
        self.wait(lambda: page.apps and page.game)
        page.start()
        self.wait(lambda: self.desk.session is not None)
        session = self.desk.session
        with patch.object(session, "stop", wraps=session.stop) as stop:
            self.window.close()
        stop.assert_called_once_with("Kiln closed")


class Bench(WindowTest):
    def verdict(self, gain, order="AABBBA"):
        self.world.gain = gain
        page = self.window.goto("Results", "fps").parts["fps"]
        self.wait(lambda: page.allowed == "yes" and page.game.currentData())
        page.scene.setText("Training map")
        for condition in order:
            page.cancel, page.pending = threading.Event(), condition
            page.run_now()
            self.wait(lambda: not page.recording)
        self.page = page
        return [r.title for r in page.list.rows()]

    def test_no_difference_is_a_normal_answer(self):
        self.assertIn("No measurable difference", self.verdict(0.0))

    def test_a_clear_gain_is_named(self):
        self.assertIn("Faster after the change", self.verdict(30.0))

    def test_the_page_leads_back_to_the_start(self):
        """Six runs in blocks prove nothing yet. The page says what to do, in its own words."""
        self.assertIn("No verdict yet", self.verdict(30.0, "AAABBB"))
        rows = {r.key: r for r in self.page.list.rows()}
        self.assertIn("record one more run without it", rows["verdict"].body)
        self.assertIn("Undo your change", rows["runA"].body)
        self.assertEqual(rows["runA"].actions[-1][2], "primary")
        self.assertIn("without your change", rows["m:fps"].body)

    def test_a_calmer_pc_needs_a_yes(self):
        from dataclasses import replace

        self.verdict(30.0)
        self.page.runs = [replace(r, others=30.0 if r.condition == "A" else 4.0) for r in self.page.runs]
        self.page.fill()
        row = next(r for r in self.page.list.rows() if r.key == "verdict")
        self.assertEqual((row.title, row.actions[0][0]), ("No verdict yet", "eased"))
        self.page.act("verdict", "eased")
        self.assertIn("Faster after the change", [r.title for r in self.page.list.rows()])

    def test_the_same_file_counts_once(self):
        page = self.window.goto("Results", "fps").parts["fps"]
        path = self.folder / "frames.csv"
        path.write_text("Application,ProcessID,SwapChainAddress,Dropped,PresentMode,msBetweenPresents\n" + "g.exe,9,0xA,0,x,10\n" * 400)
        with patch("ui.ask.open_file", return_value=str(path)), patch("ui.ask.tell") as told:
            page.load_file("A")
            page.load_file("B")
        self.assertEqual((len(page.runs), told.call_count), (1, 1))

    def test_undoing_a_change_leads_back_to_the_same_state(self):
        rows = [{"id": "x", "after": 1, "state": "applied"}]
        self.assertNotEqual(experiments.in_force(rows), experiments.in_force([]))
        self.assertEqual(experiments.in_force([{**rows[0], "state": "restored"}]), experiments.in_force([]))


class Window_(WindowTest):
    def test_polling_stops_when_hidden_or_minimised(self):
        page = self.window.goto("Apps", "running")
        poll = page.parts["running"].poll
        self.assertTrue(poll.isActive())
        self.window.goto("Home")
        self.assertFalse(poll.isActive())
        self.window.goto("Apps", "running")
        self.assertTrue(poll.isActive())
        with patch.object(type(self.window), "isMinimized", return_value=True):
            poll.turn()
            self.assertFalse(poll.isActive())
        self.window.changeEvent(QEvent(QEvent.Type.WindowStateChange))
        self.assertTrue(poll.isActive())
        for name in ("Boost", "Results", "Tweaks", "Home"):
            self.window.goto(name)
        busy = [t for t in self.window.findChildren(QTimer) if isinstance(t, Poll) and t.isActive() and not t.widget.isVisible()]
        self.assertEqual(busy, [])

    def test_nothing_is_cut_off_at_the_smallest_size(self):
        self.window.resize(950, 640)
        parts = {"Home": [""], "Boost": [""], "Tweaks": [k for k, _ in (*tweaks.SIDES, *tweaks.EXTRA)],
                 "Apps": ["startup", "running", "store", "storage"], "Results": ["fps", "idle", "work", "history"]}  # fmt: skip
        for name, sides in parts.items():
            for side in sides:
                page = self.window.goto(name, side)
                self.qt.processEvents()
                self.assertEqual((self.window.width(), self.window.height()), (950, 640), name)
                for area in page.findChildren(QScrollArea):
                    if area.isVisible():
                        self.assertEqual(area.horizontalScrollBar().maximum(), 0, (name, side))
                for w in page.findChildren(QLabel) + page.findChildren(QAbstractButton):
                    if w.isVisible() and w.text():
                        need = w.heightForWidth(w.width()) if isinstance(w, QLabel) and w.wordWrap() else w.sizeHint().height()
                        wide = 0 if isinstance(w, QLabel) and w.wordWrap() else w.minimumSizeHint().width()
                        self.assertGreaterEqual(w.height() + 1, need, (name, side, w.text()))
                        self.assertGreaterEqual(w.width() + 1, wide, (name, side, w.text()))

    def test_keyboard_and_screen_reader_names(self):
        for name in ("Home", "Boost", "Tweaks", "Apps", "Results"):
            self.window.goto(name)
        for kind in (QComboBox, QLineEdit, Rows, QAbstractButton):
            for w in self.window.findChildren(kind):
                if w.isHidden():
                    continue
                named = w.accessibleName() or getattr(w, "text", lambda: "")()
                self.assertTrue(named, (kind.__name__, w.parent()))
        listing = self.window.pages["Tweaks"].list
        self.assertEqual(listing.focusPolicy(), Qt.FocusPolicy.StrongFocus)
        index = next(i for i, r in enumerate(listing.rows()) if not r.header)
        spoken = listing.model().index(index).data(Qt.ItemDataRole.AccessibleTextRole)
        self.assertIn(listing.rows()[index].title, spoken)

    def test_pages_stay_alive(self):
        first = self.window.goto("Tweaks")
        self.window.goto("Home")
        self.assertIs(self.window.goto("Tweaks"), first)

    def test_close_waits_for_a_change_in_progress(self):
        self.desk.writing = True
        try:
            self.window.close()
            self.assertTrue(self.window.isVisible())
            self.tell.assert_called_once()
        finally:
            self.desk.writing = False


if __name__ == "__main__":
    unittest.main()


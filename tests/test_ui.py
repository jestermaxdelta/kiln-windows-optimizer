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

import boost
import demo
import experiments
import hwcheck
import machine
import oem
import profiles
import workflows
from ui import model, network, tweaks, words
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

    def test_an_empty_recommendation_ticks_nothing(self):
        """The basics are right. Kiln says so, points to the likely gains and never opens Maximum by itself."""
        home = self.basics_done()
        self.assertEqual(home.main.text(), "Optimize this PC")
        home.optimize()
        flow = home.flow
        self.assertIn("basics are already right", flow.intro.text())
        self.assertEqual(flow.modes.current(), "core")
        self.assertEqual(flow.modes.buttons["core"].text(), "Recommended (0)")
        self.assertFalse(flow.chosen())
        self.assertFalse(flow.go.isEnabled())
        first = flow.list.rows()[0]
        self.assertEqual(first.title, "The basics are already right")
        self.assertIn(("max", "See Maximum performance", "primary"), first.actions)
        for key, action, page in (("none:boost", "boost", "Boost"), ("none:check", "hardware", "Home")):
            home.optimize()
            self.assertIn(action, [a[0] for a in flow.list.row(key).actions])
            flow.list.acted.emit(key, action)
            self.assertEqual((self.window.active, home.stack.currentIndex()), (page, 0))
        self.window.goto("Home")
        home.optimize()
        flow.list.acted.emit("none", "max")
        self.assertEqual(flow.modes.current(), "max")
        chosen = flow.chosen()
        self.assertEqual(flow.modes.buttons["max"].text(), f"Maximum performance ({len(chosen)})")
        self.assertTrue(chosen)
        rows = {r.key: r for r in flow.list.rows()}
        for e, _ in chosen:
            self.assertIn("Cost: ", rows[e.key].body, e.title)

    def test_every_finding_says_why_and_how(self):
        home = self.home()
        for f in self.desk.report.findings:
            with self.subTest(f.id):
                hit = self.desk.fixes.get(f.id)
                closed = home.finding(f, hit)
                names = [a[0] for a in closed.actions]
                self.assertIn("why", names)
                self.assertEqual("how" in names, bool(f.action.steps and not hit))
                if f.severity != "info":
                    self.assertTrue({"fix", "go", "open", "how"} & set(names), names)
                for action, text in (("why", f.detail), ("how", f.action.steps[0] if f.action.steps else "")):
                    if action in names:
                        home.act_on(closed, action)
                        opened = next(r for r in home.list.rows() if r.key == closed.key)
                        self.assertTrue(opened.open)
                        self.assertIn(text, opened.detail)
                        home.act_on(closed, action)
                self.assertFalse(home.finding(f, hit).open)
        ram = next(r for r in home.list.rows() if r.key == "find:ram-speed")
        self.assertEqual([a[1] for a in ram.actions], ["How to fix", "Why"])

    def test_the_plan_lists_other_help_once(self):
        home = self.basics_done()
        home.optimize()
        flow = home.flow
        rows = flow.list.rows()
        keys = [r.key for r in rows]
        self.assertEqual(len(keys), len(set(keys)))
        at = keys.index("head:others")
        others = {r.key for r in rows[at + 1 :] if r.key.startswith(("find:", "tip:", "go:"))}
        self.assertEqual(others, {"find:startup-load", "find:ram-speed"})  # No status lines, Game Boost stands above
        flow.act("find:ram-speed", "how")  # Opens the steps without losing the plan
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
        self.assertEqual(words.caution(words.Note("Useful in remote sessions.")), "\nNote: Useful in remote sessions.")
        self.assertTrue(words.caution(words.LOOKS["EnableTransparency"]).startswith("\nCost: "))
        self.assertEqual(words.caution(""), "")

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
        self.assertEqual((first.title, first.actions[0][0]), ("The basics are already right", "measure"))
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
        self.assertIn("1 was not applied", flow.summary.text())
        self.assertIn("Restart to finish", [r.meta[0][0] for r in rows.values() if r.meta])
        self.assertFalse([r for r in rows.values() if r.meta and r.meta[0][0] == "Applied" and "Telemetry" in r.title])
        self.assertFalse(self.home().waits.isHidden())
        self.assertRegex(self.home().waits.text.text(), "needs? a restart")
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

    def test_every_intel_and_hp_service_is_listed(self):
        """Known ones explained, unknown ones with a warning, vital ones locked with the reason. Lookalikes stay out."""
        rows = {r.title: r for r in self.window.goto("Tweaks", "manual").list.rows()}
        titles = " | ".join(rows)
        for name, (display, *_) in demo.SERVICES.items():
            if oem.named(name, display):
                self.assertIn(display, titles)
        for display in demo.LOOKALIKES.values():
            self.assertNotIn(display, titles)
        known, unknown = rows["Turn off Intel Driver & Support Assistant"], rows["Turn off HP TechPulse Core"]
        self.assertIn("looks for newer ones", known.body)
        self.assertIn("Cost: Intel Driver & Support Assistant stops finding updates", known.body)
        self.assertIn(oem.UNKNOWN, unknown.body)
        self.assertEqual([r.actions[0][0] for r in (known, unknown)], ["manual", "manual"])
        for title, why in (("Intel(R) Rapid Storage Technology Service", "drives"), ("HP Hotkey UWP Service", "driver")):
            self.assertTrue(rows[title].locked and not rows[title].actions)
            self.assertIn("Kiln leaves this one on.", rows[title].body)
            self.assertIn(why, rows[title].body)
        mine = [r for t, r in rows.items() if "Intel" in t or "HP" in t]
        for r in mine:
            self.assertNotRegex(r.body, r"(?i)this windows service|dependenc|vendor")
        self.assertEqual(len({r.body for r in mine if not r.header}), len([r for r in mine if not r.header]))

    def test_an_unknown_service_warns_in_its_dialog(self):
        page = self.window.goto("Tweaks", "manual")
        e = next(e for e in self.desk.entries if "TechPulse" in e.title)
        dialog = tweaks.Manual(page, e)
        text = " ".join(dialog.warnings(e, e.choices[0].setting))
        self.assertIn(oem.UNKNOWN, e.what)  # Shown right above the warning
        self.assertIn("Leave it on unless you know what it is", text)
        self.assertIn("Kiln can't tell whether this PC needs it", text)
        self.assertIn("Make a restore point first", text)
        dialog.close()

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

    def rows_in(self, change=lambda: None):
        """{control: entry} for the pretend PC, with the administrator's part of the list."""
        change()
        return {e.key: e for e in model.inventory(workflows.scan_plan(privileged=True))}

    def test_every_row_has_a_true_label_and_cost(self):
        rows = self.rows_in()
        self.assertGreater(len(rows), 120)
        extra = [*words.SETTINGS.values(), *words.PREFIXES.values(), *words.NIC.values(), *words.DRIVER.values(), *words.POWER.values()]
        for title, _, cost in [(e.title, e.what, e.cost) for e in rows.values()] + extra:
            with self.subTest(title):
                # A cost names something you lose. "No cost", "still works" and where to use it are tips.
                if not isinstance(cost, words.Note):
                    self.assertNotRegex(cost, r"(?i)^no (cost|downside)|^nothing|still works|privacy choice|stay(s)? (installed|untouched|the same)|^little to gain|^useful|affects downloads")
        for e in rows.values():
            with self.subTest(e.title):
                if e.key in ("stack:tcp", "stack:rss") or e.setting.id == "hklm:repair-paging":
                    self.assertEqual(e.evidence, words.REPAIR)
                if e.tier in ("core", "max"):
                    self.assertNotEqual(e.evidence, words.EVIDENCE["preference"])
                    self.assertTrue(e.cost)
        self.assertEqual(words.evidence(network.netlab.StackSetting("tcp")), words.REPAIR)

    def test_labels_do_not_depend_on_the_value(self):
        """The same control before and after a change, and in the plan and in Tweaks: one label."""
        first = self.rows_in()

        def reached():
            w = self.world
            w.power.update({("epp", "AC"): 0, ("min", "AC"): 100, ("max", "AC"): 100, ("display", "AC"): 600})
            w.index.update(parking=100, parking1=100, aspm=0, usb=0, boost=2)
            for name in ("DiagTrack", "MapsBroker", "SysMain"):
                w.hklm[machine.SERVICES + "\\" + name, "Start"] = 4
            w.driver.update(power=[1, False], refresh=[1, False])

        after = self.rows_in(reached)
        self.assertGreater(len(set(first) & set(after)), 120)
        for key in set(first) & set(after):
            with self.subTest(first[key].title):
                self.assertEqual((first[key].tier, first[key].evidence, first[key].title), (after[key].tier, after[key].evidence, after[key].title))
        low = next(e for e in after.values() if e.title.startswith("Lowest CPU speed"))
        self.assertEqual((low.tier, low.evidence), ("max", "Windows setting, gain not measured"))

    def test_no_tick_makes_the_pc_slower_by_surprise(self):
        """A tick says on or off. A control with levels opens a list instead."""
        page = self.window.goto("Tweaks", "power")
        rows = {e.title: page.row(e) for e in self.desk.entries if e.state == "available"}
        row = rows["Highest CPU speed, plugged in"]
        self.assertIsNone(row.check)
        self.assertEqual(row.actions, (("choose", "Choose"),))
        text = " ".join(m[0] if isinstance(m, tuple) else m for m in row.meta)
        self.assertIn("Now: 100%", text)
        self.assertNotIn("Changes to", text)
        offered = {e.key for e, *_ in self.desk.offers()}
        for e in self.desk.entries:
            if e.setting.mode in ("power", "plan", "pref") and e.state == "available":
                self.assertTrue(e.choose, e.title)
            if e.choose and not any(c.setting.id in self.desk.ticks[True] for c in e.choices):
                self.assertNotIn(e.key, offered, e.title)
        for ticked in self.desk.ticks.values():
            for c in self.desk.plan.choices:
                if c.setting.id in ticked and c.setting.mode == "power":
                    self.assertGreaterEqual(100 - c.after if ":epp:" in c.setting.id else c.after, 100 - c.before if ":epp:" in c.setting.id else c.before)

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
        self.desk.apply_manual(e.choices[0], lambda results, error: done.append((results, error)), asked="asks")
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


class Approval(WindowTest):
    """Every place that starts the administrator helper says beforehand what Windows will do."""

    SAYS = {
        "asks": "Windows will ask for",
        "silent": "no Windows prompt",
        "refuses": "Windows is set to refuse",
        "unknown": "Windows may ask for your approval",
    }

    def each(self):
        for state, text in self.SAYS.items():
            self.world.consent = state
            yield state, text

    def machine(self, tier=("core", "max", "experimental")):
        return [e for e in self.desk.entries if e.admin and e.state == "available" and e.tier in tier and e.kind != "features"]

    def plan(self, entries):
        page = self.window.goto("Tweaks")
        page.look_over("Test", [(e, e.choices[0]) for e in entries])
        for e in entries:
            page.flow.tick(e.key, True)
        return page.flow

    def test_the_plan_bar_and_the_wait(self):
        for state, text in self.each():
            admin = self.machine()[:2]
            flow = self.plan(admin)
            self.assertIn(text, flow.needs.text())
            if state == "silent":
                self.assertIn("The admin changes start as soon as you press Apply", flow.needs.text())
            flow.apply()
            self.assertIn(text, flow.now.text())
            self.wait(lambda: flow.stack.currentIndex() == 2 and self.settled())
            self.confirm.reset_mock()
            flow.undo_all()
            # Without a prompt this button would be the only step, so Kiln asks itself.
            self.assertEqual(self.confirm.called, state != "asks")
            if self.confirm.called:
                self.assertIn(text, self.confirm.call_args.args[2])
            self.assertIn(text, flow.now.text())
            self.wait(lambda: flow.stack.currentIndex() == 2 and self.settled())
            self.assertFalse([r for r in self.stored if r["state"] != "restored"])

    def test_saying_no_to_undo_all_leaves_everything(self):
        self.world.consent = "silent"
        flow = self.plan(self.machine()[:2])
        flow.apply()
        self.wait(lambda: flow.stack.currentIndex() == 2 and self.settled())
        self.confirm.return_value = False
        before = self.world.elevated
        flow.undo_all()
        self.assertEqual((flow.stack.currentIndex(), self.world.elevated, self.desk.writing), (2, before, False))

    def test_user_changes_say_nothing_about_it(self):
        user = next(e for e in self.desk.entries if not e.admin and not e.retried and e.state == "available" and e.tier != "manual")
        for _ in self.each():
            self.assertNotRegex(self.plan([user]).needs.text(), r"(?i)approval|prompt|admin")

    def test_nvidia_settings_may_be_retried_as_administrator(self):
        for state, text in (("asks", "Windows may ask"), ("silent", "no Windows prompt"), ("unknown", "tries again as administrator")):
            self.world.consent = state
            self.assertIn(text, self.plan([self.entry("driver:")]).needs.text())

    def test_nothing_starts_on_an_old_promise(self):
        """The prompt was announced, then somebody set Windows to never notify."""
        flow = self.plan(self.machine()[:1])
        self.assertIn("Windows will ask", flow.needs.text())
        self.world.consent = "silent"
        flow.apply()
        self.assertFalse(self.desk.writing)
        self.assertEqual((flow.stack.currentIndex(), self.stored), (0, []))
        self.assertIn("press Apply again", flow.note.text.text())
        self.assertIn("no Windows prompt", flow.needs.text())
        flow.apply()
        self.wait(lambda: self.stored and self.settled())

    def test_the_manual_warning(self):
        page = self.window.goto("Tweaks", "manual")
        for state, text in self.each():
            e = self.machine(("manual",))[0]
            dialog = tweaks.Manual(page, e)
            self.assertIn(text, dialog.facts.text())
            if state == "silent":
                self.assertIn(f"as soon as you press “{dialog.go.text()}”", dialog.facts.text())
            dialog.agree.setChecked(True)
            dialog.apply()
            self.assertIn("Approve the prompt" if state == "asks" else text, dialog.result.text.text())
            self.wait(lambda: not dialog.busy and self.settled())
            dialog.undo(self.stored[0]["uid"])
            self.assertIn(text, dialog.result.text.text())
            self.wait(lambda: not dialog.busy and self.settled())
            dialog.close()

    def test_the_manual_warning_never_starts_on_an_old_promise(self):
        page = self.window.goto("Tweaks", "manual")
        dialog = tweaks.Manual(page, self.machine(("manual",))[0])
        dialog.agree.setChecked(True)
        self.world.consent = "silent"
        dialog.apply()
        self.assertFalse(dialog.busy or self.desk.writing or dialog.agree.isChecked() or self.stored)
        self.assertIn("no Windows prompt", dialog.facts.text())
        dialog.close()

    def test_history(self):
        done = []
        self.desk.apply([e.choices[0] for e in self.machine()[:2]], None, lambda *a: done.append(a), asked="asks")
        self.wait(lambda: done and self.settled())
        history = self.window.goto("Results", "history").parts["history"]
        uid, batch = self.stored[0]["uid"], self.stored[0]["batch"]
        self.confirm.return_value = False
        for _, text in self.each():
            history.act(uid, "undo")
            self.assertIn(text, self.confirm.call_args.args[2])
            history.act("batch:" + batch, "batch")
            self.assertIn(text, self.confirm.call_args.args[2])
            history.act(uid, "check")  # Reads only, but it starts the helper as well
            self.assertIn(text, history.notice.text.text())
            self.assertIn("Kiln only reads", history.notice.text.text())
            self.wait(self.settled)
        self.confirm.return_value = True
        self.world.consent = "silent"
        history.act("batch:" + batch, "batch")
        self.assertIn("no Windows prompt", history.notice.text.text())
        self.wait(self.settled)

    def test_the_administrator_check(self):
        for _, text in self.each():
            page = self.window.goto("Tweaks", "manual")
            page.refresh()
            row = next(r for r in page.static["manual"] if r.key.startswith("scan:"))
            self.assertIn(text, row.body)
            self.assertIn("Check", row.actions[0][1])
        self.world.consent = "silent"
        page.privileged()
        self.assertFalse(self.desk.jobs.busy("plan"), "It must not start on an old promise")
        self.assertIn("press Check now", page.notice.text.text())
        page.privileged()
        self.assertIn("no Windows prompt", page.notice.text.text())
        self.wait(lambda: self.desk.privileged and self.settled())

    # The setting changes after the click, while the work waits for another job.

    def switched(self, click, state="silent"):
        """Click while the engine is busy, change the Windows setting, then let the work go on."""
        gate, before = threading.Event(), self.world.elevated
        self.desk.jobs.run("hold", lambda: gate.wait(30), lambda _: None, engine=True)
        try:
            click()
            self.world.consent = state
        finally:
            gate.set()
        self.wait(self.settled)
        self.assertEqual(self.world.elevated, before, "The helper started on an old promise")

    def test_a_waiting_plan_goes_back_to_review(self):
        user = next(e for e in self.desk.entries if not e.admin and not e.retried and e.state == "available" and e.tier in ("core", "max"))
        flow = self.plan([user, *self.machine()[:1]])
        self.switched(flow.apply)
        self.assertEqual((flow.stack.currentIndex(), self.stored), (0, []))
        self.assertIn("press Apply again", flow.note.text.text())
        self.assertIn("starts as soon as you press Apply", flow.needs.text())
        self.assertEqual(len(flow.chosen()), 2)
        flow.apply()
        self.wait(lambda: flow.stack.currentIndex() == 2 and self.settled())
        self.assertEqual({r["state"] for r in self.stored}, {"applied"})

        self.world.consent = "asks"
        self.switched(flow.undo_all)
        self.assertEqual({r["state"] for r in self.stored}, {"applied"})
        self.assertIn("approval differently", flow.trouble.text.text())
        self.assertTrue(flow.back_out.isVisibleTo(flow))
        self.confirm.reset_mock()
        flow.undo_all()
        self.assertIn("no Windows prompt", self.confirm.call_args.args[2])
        self.wait(lambda: flow.stack.currentIndex() == 2 and self.settled())
        self.assertEqual({r["state"] for r in self.stored}, {"restored"})

    def test_a_waiting_manual_change_goes_back_to_review(self):
        page = self.window.goto("Tweaks", "manual")
        dialog = tweaks.Manual(page, self.machine(("manual",))[0])
        dialog.agree.setChecked(True)
        self.switched(dialog.apply)
        self.assertEqual((self.stored, dialog.busy, dialog.agree.isChecked()), ([], False, False))
        self.assertTrue(dialog.agree.isEnabled())
        self.assertIn("no Windows prompt", dialog.facts.text())
        self.assertIn("tick the box again", dialog.result.text.text())
        dialog.agree.setChecked(True)
        dialog.apply()
        self.wait(lambda: not dialog.busy and self.settled())
        self.world.consent = "asks"
        self.switched(lambda: dialog.undo(self.stored[0]["uid"]))
        self.assertEqual(self.stored[0]["state"], "applied")
        self.assertIn("approval differently", dialog.result.text.text())
        self.assertIn("no Windows prompt", dialog.facts.text())
        dialog.close()

    def test_waiting_work_in_history(self):
        done = []
        self.desk.apply([e.choices[0] for e in self.machine()[:2]], None, lambda *a: done.append(a), asked="asks")
        self.wait(lambda: done and self.settled())
        history = self.window.goto("Results", "history").parts["history"]
        uid, batch = self.stored[0]["uid"], self.stored[0]["batch"]
        for key, action in ((uid, "undo"), ("batch:" + batch, "batch"), (uid, "check")):
            self.world.consent = "asks"
            self.switched(lambda key=key, action=action: history.act(key, action))
            self.assertEqual({r["state"] for r in self.stored}, {"applied"})
            self.assertIn("approval differently", history.notice.text.text())

    def test_the_answer_to_a_question_only_counts_for_that_question(self):
        """The dialog said Windows will ask. The setting changed before the person pressed Undo."""
        done = []
        self.desk.apply([e.choices[0] for e in self.machine()[:1]], None, lambda *a: done.append(a), asked="asks")
        self.wait(lambda: done and self.settled())
        history = self.window.goto("Results", "history").parts["history"]

        def yes(*_):
            self.world.consent = "silent"
            return True

        before = self.world.elevated
        with patch.object(self.confirm, "side_effect", yes):
            history.act(self.stored[0]["uid"], "undo")
        self.wait(self.settled)
        self.assertEqual((self.world.elevated, self.stored[0]["state"]), (before, "applied"))
        self.assertIn("approval differently", history.notice.text.text())

    def test_a_waiting_administrator_check(self):
        page = self.window.goto("Tweaks", "manual")
        page.refresh()
        self.switched(page.privileged)
        self.assertFalse(self.desk.privileged)
        self.assertIn("press Check now", page.notice.text.text())
        row = next(r for r in page.static["manual"] if r.key.startswith("scan:"))
        self.assertIn("no Windows prompt", row.body)


class Boost(WindowTest):
    def test_two_programs_with_one_name_can_be_told_apart(self):
        page = self.window.goto("Boost")
        self.wait(lambda: page.apps and page.game)
        make = lambda path: boost.App(path.lower(), "Worker.exe", boost.OTHER, False, "", (1,), path)  # noqa: E731
        page.show_apps([make("C:\\One\\Worker.exe"), make("D:\\Two\\Worker.exe"), dataclasses.replace(make("D:\\Two\\Solo.exe"), name="Solo.exe")], page.game)
        rows = {r.key: r for r in page.list.rows()}
        self.assertIn("In C:\\One.", rows["c:\\one\\worker.exe"].body)
        self.assertIn("In D:\\Two.", rows["d:\\two\\worker.exe"].body)
        self.assertNotIn("D:", rows["d:\\two\\solo.exe"].body)
        page.tick_app("d:\\two\\worker.exe", True)
        self.assertEqual([a.path for a in page.chosen()], ["D:\\Two\\Worker.exe"])

    def test_coding_tools_start_unticked(self):
        page = self.window.goto("Boost")
        self.wait(lambda: page.apps and page.game)
        tool = next(a for a in page.apps if a.category == boost.TOOLS)
        self.assertNotIn(tool, page.chosen())
        self.assertFalse(next(r for r in page.list.rows() if r.key == tool.key).check)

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

    def started(self):
        page = self.window.goto("Boost")
        self.wait(lambda: page.apps and page.game)
        page.start()
        self.wait(lambda: self.desk.session and not self.desk.jobs.busy("start"))
        return page, self.desk.session

    def test_the_same_game_again_after_done(self):
        page, _ = self.started()
        page.stop()
        self.wait(lambda: self.desk.session is None)
        self.assertEqual(page.stop_button.text(), "Done")
        page.stop_button.click()
        self.wait(lambda: page.go.isEnabled())
        self.assertEqual(page.stack.currentIndex(), 0)
        page.go.click()
        self.wait(lambda: self.desk.session and self.desk.session.report().state == "running")
        self.assertIn("Boosting", page.state.text())

    def test_closing_kiln_stops_the_session(self):
        _, session = self.started()
        with patch.object(session, "stop", wraps=session.stop) as stop:
            self.window.close()
            self.wait(lambda: self.desk.jobs.closed)
        stop.assert_called_once_with("Kiln closed")
        self.assertFalse(self.window.isVisible())

    def test_closing_waits_until_everything_is_back(self):
        """A stop that ran out of time is not finished. Kiln stays open, keeps answering and asks again."""
        _, session = self.started()
        asked, go, real, threads = [], threading.Event(), session.stop, set()

        def slow(reason="stopped", timeout=20):
            threads.add(threading.current_thread())
            asked.append(reason)
            go.wait(20)
            return real(reason) if len(asked) > 2 else dataclasses.replace(session.report(), state="restoring")

        with patch.object(session, "stop", slow):
            self.window.close()
            self.wait(lambda: asked)
            self.window.close()  # Pressing X again changes nothing
            self.assertTrue(self.window.isVisible())
            self.assertFalse(self.desk.jobs.closed)
            self.assertEqual(self.window.leave_title.text(), "Putting everything back")
            go.set()
            self.wait(lambda: self.desk.jobs.closed)
        self.assertEqual(len(asked), 3)
        self.assertNotIn(threading.main_thread(), threads)

    def test_closing_says_what_did_not_go_back(self):
        _, session = self.started()
        bad = dataclasses.replace(session.report(), state="finished", failed=("chrome.exe: Access is denied",))
        with patch.object(session, "stop", lambda *_: bad):
            self.window.close()
            self.wait(lambda: not self.window.leave_button.isHidden())
        self.assertEqual(self.window.leave_title.text(), "Not everything went back")
        self.assertIn("chrome.exe: Access is denied. Restart", self.window.leave_text.text())
        self.assertFalse(self.desk.jobs.closed)
        self.window.leave_button.click()
        self.assertTrue(self.desk.jobs.closed)

    def test_a_session_that_hangs_can_be_left(self):
        _, session = self.started()
        go = threading.Event()
        self.addCleanup(go.set)
        with patch.object(session, "stop", lambda *_: go.wait(20) and session.report()), patch("ui.shell.WAIT", 20):
            self.window.close()
            self.wait(lambda: not self.window.leave_button.isHidden())
            self.window.leave_button.click()
            self.assertTrue(self.desk.jobs.closed)
            go.set()
            self.desk.jobs.wait()

    def test_start_and_close_take_turns(self):
        """Closing while the boost still starts: the start ends first, then all of it is put back."""
        page = self.window.goto("Boost")
        self.wait(lambda: page.apps and page.game)
        log, go = [], threading.Event()
        start, stop = demo.Session.start, demo.Session.stop

        def slow(session):
            log.append(("start", threading.current_thread() is threading.main_thread()))
            go.wait(20)
            start(session)
            log.append(("started", False))

        def halt(session, *args):
            log.append(("stop", threading.current_thread() is threading.main_thread()))
            return stop(session, *args)

        with patch.object(demo.Session, "start", slow), patch.object(demo.Session, "stop", halt):
            page.start()
            self.wait(lambda: log)
            self.window.close()
            self.assertFalse(self.desk.jobs.closed)
            go.set()
            self.wait(lambda: self.desk.jobs.closed)
        self.assertEqual(log, [("start", False), ("started", False), ("stop", False)])

    def test_a_boost_that_does_not_start(self):
        page = self.window.goto("Boost")
        self.wait(lambda: page.apps and page.game)
        with patch.object(demo.Session, "start", side_effect=ValueError("The game has already closed.")):
            page.start()
            self.wait(lambda: self.desk.session is None)
        self.assertEqual(page.stack.currentIndex(), 0)
        self.assertIn("The game has already closed.", page.trouble.text.text())
        self.wait(lambda: page.go.isEnabled())

    def refuse(self, *keys):
        """Let the job runner turn these jobs away, as it does when the same job still runs."""
        real = self.desk.jobs.run
        return patch.object(self.desk.jobs, "run", lambda key, *a, **k: False if key in keys else real(key, *a, **k))

    def test_a_start_that_is_turned_away(self):
        page = self.window.goto("Boost")
        self.wait(lambda: page.apps and page.game)
        before = self.desk.boosts
        with self.refuse("start"):
            page.go.click()
            self.qt.processEvents()
        self.assertIsNone(self.desk.session)
        self.assertEqual((page.stack.currentIndex(), self.desk.boosts), (0, before))
        self.assertIn("Try again", page.trouble.text.text())
        self.assertTrue(page.go.isEnabled())
        page.go.click()  # The same button works as soon as Kiln can take it
        self.wait(lambda: self.desk.session and self.desk.session.report().state == "running")
        self.assertEqual(page.stack.currentIndex(), 1)
        self.assertTrue(page.trouble.isHidden())

    def test_a_stop_that_is_turned_away(self):
        page, session = self.started()
        with self.refuse("stop"):
            page.stop_button.click()
            self.qt.processEvents()
        page.tick()  # The clock goes on and must not hide the message
        self.assertIs(self.desk.session, session)
        self.assertEqual((page.stop_button.text(), page.stop_button.isEnabled()), ("Stop boost", True))
        self.assertIn("Press Stop boost again", page.state_text.text())
        self.assertIn("Boosting", page.state.text())
        page.stop_button.click()
        self.wait(lambda: self.desk.session is None)
        self.assertIn("back to normal", page.state.text())
        self.assertNotIn("Press Stop", page.state_text.text())

    def test_try_again_when_closing_left_something(self):
        _, session = self.started()
        bad = dataclasses.replace(session.report(), state="finished", failed=("chrome.exe: Access is denied",))
        answers, threads = [boost.Recovery(failed=("chrome.exe: Access is denied",)), boost.Recovery(restored=1)], []

        def recover(*_):
            threads.append(threading.current_thread())
            return answers.pop(0)

        with patch.object(session, "stop", lambda *_: bad), patch.object(boost, "recover", recover):
            self.window.close()
            self.wait(lambda: not self.window.retry_button.isHidden())
            self.assertEqual([b.property("kind") for b in (self.window.retry_button, self.window.leave_button)], ["primary", ""])
            self.assertEqual((self.window.retry_button.text(), self.window.leave_button.text()), ("Try again", "Close anyway"))
            self.window.retry_button.click()  # Still refused: the same choice comes back
            self.wait(lambda: len(answers) == 1 and not self.window.retry_button.isHidden())
            self.assertEqual(self.window.leave_title.text(), "Not everything went back")
            self.assertFalse(self.desk.jobs.closed)
            self.window.retry_button.click()
            self.wait(lambda: self.desk.jobs.closed)
        self.assertNotIn(threading.main_thread(), threads)

    def test_a_power_policy_is_named_before_the_start(self):
        """Windows can switch off the efficiency half. Say so first. Best performance may weaken it too."""
        page = self.window.goto("Boost")
        self.wait(lambda: page.apps and page.game)
        self.assertTrue(page.weak.isHidden())
        page.power_ok = True
        page.power.setChecked(True)
        self.assertEqual(page.weak.text.text(), boost.MODE_NOTE)
        for text in (boost.MODE_NOTE, boost.POLICY_NOTE):  # Nobody has documented this, so it stays a "may"
            self.assertRegex(text, r"\bmay\b")
            self.assertNotRegex(text, r"no effect on|has no effect|only half of")
        self.world.hklm[boost.THROTTLING] = 1
        page.find()
        self.wait(lambda: page.weak.text.text() == boost.POLICY_NOTE)
        self.assertFalse(page.weak.isHidden())

    def test_the_core_experiment_says_what_it_really_does(self):
        page = self.window.goto("Boost")
        self.assertIn("one thread per core", page.cores.text())
        self.assertIn("cannot use the second thread", page.cores.toolTip())


class Recovering(WindowTest):
    scan = False

    def test_unconfirmed_apps_stay_on_home_until_dismissed(self):
        """Kiln cannot know whether these are still slowed. It names them, says what helps, and stops for good on Got it."""
        boost.warn(["chrome.exe", "Fax.exe", boost.POWER_NAME])
        home = self.window.pages["Home"]
        self.window.begin()
        self.wait(self.settled)
        text = home.leftover.text.text()
        self.assertFalse(home.leftover.isHidden())
        self.assertIn("Google Chrome and Fax", text)
        self.assertIn("Close and reopen", text)
        self.assertIn("power mode", text)
        self.assertNotRegex(text, r"(?i)session|record|unconfirmed|\.json|\.exe")
        home.show_unconfirmed()  # The next start shows it again, because nobody has read it yet
        self.assertFalse(home.leftover.isHidden())
        self.assertEqual(home.leftover.button.text(), "Got it")
        home.leftover.button.click()
        self.assertTrue(home.leftover.isHidden())
        home.show_unconfirmed()
        self.assertTrue(home.leftover.isHidden())
        self.assertEqual(boost.notice(), [])

    def test_many_unclear_apps_still_name_the_power_mode(self):
        boost.warn([*(f"App{n}.exe" for n in range(60)), boost.POWER_NAME])
        home = self.window.pages["Home"]
        home.show_unconfirmed()
        text = home.leftover.text.text()
        self.assertIn("App7 and 52 more", text)
        self.assertIn("power mode", text)

    def test_only_the_power_mode_is_unclear(self):
        boost.warn([boost.POWER_NAME])
        home = self.window.pages["Home"]
        home.show_unconfirmed()
        self.assertNotIn("reopen", home.leftover.text.text())
        self.assertIn("power mode", home.leftover.text.text())

    def test_the_last_session_comes_first(self):
        """No new boost and no check of this PC until the last session is dealt with, off the window's thread."""
        go, threads = threading.Event(), []

        def slow(*_):
            threads.append(threading.current_thread())
            go.wait(20)
            return boost.Recovery(restored=2, unsure=("Fax.exe",))

        with patch.object(boost, "recover", slow):
            self.window.begin()
            page = self.window.goto("Boost")
            self.wait(lambda: page.apps and page.game and threads)
            self.assertFalse(page.go.isEnabled())
            self.assertIn("last game session", page.count.text())
            page.start()
            self.assertIsNone(self.desk.session)
            self.assertFalse(self.desk.jobs.busy("scan"))
            go.set()
            self.wait(lambda: page.go.isEnabled())
        self.wait(self.settled)
        self.assertIsNot(threads[0], threading.main_thread())
        said = self.window.pages["Home"].recovered.text.text()
        self.assertIn("put 2 apps back", said)

    def test_closing_during_recovery_waits(self):
        go = threading.Event()
        with patch.object(boost, "recover", lambda *_: go.wait(20) and boost.Recovery()):
            self.window.begin()
            self.window.close()
            self.qt.processEvents()
            self.assertFalse(self.desk.jobs.closed)
            go.set()
            self.wait(lambda: self.desk.jobs.closed)


class Bench(WindowTest):
    def verdict(self, gain, order="AABBBA"):
        self.world.gain = gain
        page = self.window.goto("Results", "fps").parts["fps"]
        self.wait(lambda: page.allowed == "yes" and page.game.currentData())
        page.scene.setText("Training map")
        page.count.setInterval(1)
        for condition in order:
            page.list.acted.emit("run" + condition, condition)  # The same signal the button sends
            self.assertTrue(page.recording)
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
            for c in "AB":
                page.list.acted.emit("run" + c, f"import {c}")
                self.wait(lambda: not page.recording)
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


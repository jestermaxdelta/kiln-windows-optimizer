"""What Kiln says about Windows' approval prompt, for every way User Account Control can be set."""

import re
import unittest
import winreg
from pathlib import Path
from unittest.mock import MagicMock, patch

import elevation
from elevation import ASKS, REFUSES, SILENT, UNKNOWN
from ui import words

STATES = (ASKS, SILENT, REFUSES, UNKNOWN)


class Consent(unittest.TestCase):
    def state(self, token=(False, 3), **policy):
        values = {"EnableLUA": 1, "ConsentPromptBehaviorAdmin": 5, "ConsentPromptBehaviorUser": 3, "ValidateAdminCodeSignatures": 0, **policy}
        with patch("elevation._token", return_value=token), patch("elevation._policy", values.get):
            return elevation.consent()

    def test_an_administrator_account(self):
        for value in range(1, 6):
            self.assertEqual(self.state(ConsentPromptBehaviorAdmin=value), ASKS, value)
        self.assertEqual(self.state(ConsentPromptBehaviorAdmin=0), SILENT)  # "Never notify"

    def test_an_ordinary_account(self):
        user = (False, 1)
        self.assertEqual(self.state(user, ConsentPromptBehaviorUser=0), REFUSES)
        for value in (1, 3):
            # The setting for administrators says nothing about this account.
            self.assertEqual(self.state(user, ConsentPromptBehaviorUser=value, ConsentPromptBehaviorAdmin=0), ASKS)

    def test_kiln_already_runs_as_administrator(self):
        for kind in (1, 2):
            self.assertEqual(self.state((True, kind), ConsentPromptBehaviorAdmin=5), SILENT)

    def test_anything_unclear_is_unknown(self):
        for policy in (
            dict(ConsentPromptBehaviorAdmin=None), dict(ConsentPromptBehaviorAdmin=9),
            dict(EnableLUA=0), dict(EnableLUA=None),  # Switched off, but the restart has not happened yet
            dict(ValidateAdminCodeSignatures=1, ConsentPromptBehaviorAdmin=0),
            dict(TypeOfAdminApprovalMode=2, ConsentPromptBehaviorAdmin=0),
        ):  # fmt: skip
            self.assertEqual(self.state(**policy), UNKNOWN, policy)
        self.assertEqual(self.state((False, 1), ConsentPromptBehaviorUser=2), UNKNOWN)
        self.assertEqual(self.state((False, 7)), UNKNOWN)
        self.assertEqual(self.state(TypeOfAdminApprovalMode=1), ASKS)

    def test_a_failed_read_is_unknown(self):
        with patch("elevation._token", side_effect=OSError("denied")):
            self.assertEqual(elevation.consent(), UNKNOWN)
        with patch("elevation._token", return_value=(False, 3)):
            for error in (PermissionError("denied"), OSError("gone")):
                with patch("elevation.reg.OpenKey", side_effect=error):
                    self.assertEqual(elevation.consent(), UNKNOWN)
            with patch("elevation.reg.OpenKey", MagicMock()), patch("elevation.reg.QueryValueEx", return_value=("0", winreg.REG_SZ)):
                self.assertEqual(elevation.consent(), UNKNOWN)

    def test_the_policy_is_opened_for_reading_only(self):
        with patch("elevation.reg.OpenKey", side_effect=FileNotFoundError) as opened:
            self.assertIsNone(elevation._policy("EnableLUA"))
        access = opened.call_args.args[3]
        self.assertEqual(access & (winreg.KEY_SET_VALUE | winreg.KEY_CREATE_SUB_KEY), 0)
        source = Path(elevation.__file__).read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"reg\.(SetValue|CreateKey|DeleteValue|DeleteKey)", source))

    def test_this_pc_gives_an_answer(self):
        self.assertIn(elevation.consent(), STATES)


class Wording(unittest.TestCase):
    def test_a_prompt_is_only_promised_when_it_comes(self):
        for say in (lambda s: words.approval(s, "Apply"), lambda s: words.approval(s, "Apply", True), words.started):
            self.assertIn("Windows will ask for your approval", say(ASKS))
            for state in (SILENT, REFUSES, UNKNOWN):
                self.assertNotIn("will ask for", say(state))

    def test_no_prompt_is_said_plainly(self):
        for many, text in ((False, "The admin change starts as soon as you press Apply."), (True, "The admin changes start as soon as you press Apply.")):
            told = words.approval(SILENT, "Apply", many)
            self.assertIn(text, told)
            self.assertIn("no Windows prompt", told)
        self.assertIn("no Windows prompt", words.started(SILENT))

    def test_unknown_is_true_either_way(self):
        self.assertRegex(words.approval(UNKNOWN, "Apply"), r"may ask .* If it does not, .* can start as soon as you press Apply")
        self.assertEqual(words.approval(UNKNOWN, "Apply"), words.approval("something new", "Apply"))

    def test_nobody_is_told_to_change_uac(self):
        told = [f(s) for s in STATES for f in (lambda s: words.approval(s, "Apply"), words.started, words.retried)]
        for text in told:
            self.assertNotRegex(text, r"(?i)\buac\b|user account control|never notify|turn off|lower|switch off")

    def test_no_page_promises_a_prompt_by_itself(self):
        """Only words.py may say it, because only there the state is known."""
        root = Path(words.__file__).parent
        for path in root.glob("*.py"):
            if path.name != "words.py":
                self.assertNotRegex(path.read_text(encoding="utf-8"), r"Windows (will|may) ask for (your )?approval\b(?! for \{admin\})", path.name)

"""Boundary tests. Every Win32 privilege, process and pipe operation is simulated."""

import ast
import ctypes
import json
import os
import sys
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import MagicMock, Mock, call, patch

import elevation as admin
import engine
import helper_bootstrap as boot
import machine
import workflows

ROOT = Path(__file__).resolve().parents[1]
NONCE = "a" * 64
SCAN = {"verb": "scan", "items": []}


class Helper(unittest.TestCase):
    def setUp(self):
        self.shell = self.enterContext(patch("elevation.shell"))
        self.kernel = self.enterContext(patch("elevation.kernel"))
        self.win = self.enterContext(patch("elevation.win", MagicMock(wraps=None)))
        for name in (
            "GENERIC_READ",
            "GENERIC_WRITE",
            "OPEN_EXISTING",
            "PIPE_ACCESS_DUPLEX",
            "FILE_FLAG_FIRST_PIPE_INSTANCE",
            "FILE_FLAG_OVERLAPPED",
            "PIPE_TYPE_MESSAGE",
            "PIPE_READMODE_MESSAGE",
            "WAIT_OBJECT_0",
        ):
            setattr(self.win, name, 1)
        self.enterContext(patch.object(sys, "frozen", True, create=True))
        self.enterContext(patch.object(sys, "executable", r"C:\Kiln\Kiln.exe"))
        self.enterContext(patch("elevation._running", False))
        self.pipe = MagicMock()
        self.pipe.fileno.return_value = 8
        self.enterContext(patch("elevation.PipeConnection", return_value=nullcontext(self.pipe)))
        self.launch = self.enterContext(patch("elevation.launch", return_value=99))
        self.peer = self.enterContext(patch("elevation.peer"))
        self.receive = self.enterContext(patch("elevation.receive"))
        self.shell.IsUserAnAdmin.return_value = True

    def test_all_authorization_factors(self):
        for active in (True, False):
            for frozen in (True, False):
                for privileged in (True, False):
                    sys.frozen = frozen
                    admin._running = active
                    self.shell.IsUserAnAdmin.return_value = privileged
                    self.assertEqual(bool(admin.authorized()), active and frozen and privileged)

    def test_helper_handles_disconnect_without_a_second_write(self):
        self.receive.side_effect = [SCAN, True]
        self.pipe.send_bytes.side_effect = [None, BrokenPipeError()]
        with patch("elevation.inventory", return_value=({}, {})):
            self.assertEqual(admin.helper("321", NONCE), 2)
        self.peer.assert_called_once_with(self.pipe, 321, server=True)
        self.assertEqual(self.pipe.send_bytes.call_count, 2)
        self.assertFalse(admin.authorized())

    def test_helper_ack_and_cleanup(self):
        req = {"verb": "apply", "items": [{"id": "hklm:test", "uid": "1" * 32, "review": "0" * 64}]}
        self.receive.side_effect = [req, True]

        def serve(*args):
            self.assertTrue(admin.authorized())
            yield {"uid": "1" * 32, "state": "stored"}

        with (
            patch("elevation.protected_history", return_value=nullcontext(Mock())),
            patch("elevation.dispatch", serve),
        ):
            self.assertEqual(admin.helper("321", NONCE), 0)
        self.assertFalse(admin.authorized())
        self.assertEqual(json.loads(self.pipe.send_bytes.call_args_list[0].args[0]), NONCE)

    def test_exchange_checks_nonce_and_ack(self):
        self.win.CreateFile.return_value = 80
        self.win.WaitForMultipleObjects.return_value = self.win.WAIT_OBJECT_0
        self.win.ConnectNamedPipe.return_value.GetOverlappedResult.return_value = (0, 0)
        self.kernel.GetProcessId.return_value = 42
        self.receive.side_effect = [NONCE, {"settings": [], "blocked": {}}, "mismatch"]
        self.enterContext(patch("elevation.consent", return_value=admin.ASKS))
        self.enterContext(admin.reviewed(admin.ASKS))
        with patch("elevation.secrets.token_hex", return_value=NONCE):
            self.assertEqual(list(admin.exchange(SCAN)), [{"settings": [], "blocked": {}}])
            self.peer.assert_called_once_with(self.pipe, 42, server=False)
            self.assertEqual(
                self.pipe.send_bytes.call_args_list, [call(admin.encode(SCAN)), call(b"true")]
            )
            with self.assertRaises(PermissionError):
                list(admin.exchange(SCAN))
        self.assertEqual(self.win.CloseHandle.call_args_list, [call(99), call(80)] * 2)

    def test_the_helper_only_starts_the_way_the_person_was_told(self):
        states = (admin.ASKS, admin.SILENT, admin.REFUSES, admin.UNKNOWN)
        for told in ("", *states):
            for now in states:
                self.launch.reset_mock()
                self.win.CloseHandle.reset_mock()
                self.launch.side_effect = OSError("stop here")
                with patch("elevation.consent", return_value=now), admin.reviewed(told):
                    with self.assertRaises(OSError) as caught:
                        list(admin.exchange(SCAN))
                self.assertEqual(self.launch.called, told == now, (told, now))
                self.assertEqual(isinstance(caught.exception, admin.ApprovalChanged), told != now)
                self.win.CloseHandle.assert_called_once()  # The image is not kept locked
        with self.assertRaises(admin.ApprovalChanged):
            admin.check_reviewed()  # The review ended with its own work

    def test_the_last_look_is_right_before_the_start(self):
        """The pipe takes time to open. A change during that time still counts."""
        now = [admin.ASKS]
        self.win.ConnectNamedPipe.side_effect = lambda *a, **k: now.__setitem__(0, admin.SILENT) or MagicMock()
        with patch("elevation.consent", lambda: now[0]), admin.reviewed(admin.ASKS), self.assertRaises(admin.ApprovalChanged):
            list(admin.exchange(SCAN))
        self.launch.assert_not_called()

    def test_protected_directory_and_lock(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))

        def locate(*args):
            args[-1].value = str(directory)
            return 0

        self.shell.SHGetFolderPathW.side_effect = locate
        self.win.CreateFile.return_value = 17

        def permissions(script):
            self.assertIn("Get-Acl -LiteralPath $dir", script)
            self.assertIn("GetOwner([Security.Principal.SecurityIdentifier])", script)
            self.assertIn("-band 0xD0156", script)
            self.assertIn("{throw 'Untrusted history permissions'}", script)

        with patch("engine.powershell", side_effect=permissions) as ps:
            with admin.protected_history() as history:
                self.assertEqual(history.path, directory / "Kiln.MachineHistory" / "history.json")
            self.win.CloseHandle.assert_called_once_with(17)
            ps.side_effect = PermissionError("weak ACL")
            with self.assertRaises(PermissionError), admin.protected_history():
                self.fail()
        self.assertEqual(self.win.CreateFile.call_count, 1)

    def test_replayed_uid_and_fingerprint(self):
        item = machine.Machine("hklm", "probe", ("fake", "fake"), 1, "Probe", "none")
        item.read = Mock(return_value=0)
        history = Mock(rows=[])
        history.apply.return_value = {"verification": "stored"}
        request = {"id": item.id, "uid": "3" * 32, "review": "4" * 64}

        def send():
            return next(
                admin.dispatch(
                    dict(verb="apply", items=[request]), lambda undo: ({item.id: item}, {}), history
                )
            )

        self.assertEqual(send()["state"], "failed")
        request["review"] = admin.fingerprint(item, 0)
        history.rows = [dict(uid=request["uid"], id="other", state="restored")]
        self.assertEqual(send()["state"], "failed")
        history.apply.assert_not_called()
        history.rows = []
        self.assertEqual(send()["state"], "stored")

    def test_receipt_identity(self):
        history = Mock()
        row = dict(uid="1" * 32, id="test", batch="test")
        reply = dict(uid="2" * 32, state="stored", message="")
        with patch("elevation.exchange", return_value=[reply]), self.assertRaises(ConnectionError):
            workflows._report(history, dict(verb="apply"), [row], Mock())
        history.update.assert_not_called()


class Peer(unittest.TestCase):
    def test_both_peer_identities(self):
        def pid(handle, ptr):
            ptr._obj.value = 55
            return True

        pipe = Mock()
        pipe.fileno.return_value = 123
        with (
            patch("elevation.kernel") as kernel,
            patch("elevation.session") as session,
            patch("elevation.psutil.Process"),
            patch("elevation.os.path.samefile") as same,
        ):
            kernel.GetNamedPipeServerProcessId.side_effect = pid
            kernel.GetNamedPipeClientProcessId.side_effect = pid
            for server in (True, False):
                for sessions, equal in [([2, 3], True), ([2, 2], False)]:
                    session.side_effect = sessions
                    same.return_value = equal
                    with self.assertRaises(PermissionError):
                        admin.peer(pipe, 55, server=server)
                with self.assertRaises(PermissionError):
                    admin.peer(pipe, 54, server=server)
                session.side_effect = [2, 2]
                same.return_value = True
                admin.peer(pipe, 55, server=server)


class Bootstrap(unittest.TestCase):
    def test_hook_order_and_early_scrub(self):
        # The dispatch must be the very first thing after `import sys`, before any other import.
        _, first, second, *_ = ast.parse((ROOT / "app.py").read_text("utf8")).body
        self.assertEqual(ast.unparse(first), "import sys")
        self.assertIsInstance(second, ast.If)
        self.assertIn("'--kiln-helper'", ast.unparse(second.test))
        self.assertIn("sys.exit(helper_bootstrap.main())", ast.unparse(second))
        self.assertIn("--runtime-hook helper_runtime.py", (ROOT / "build.ps1").read_text("utf8"))
        self.assertIn("helper_bootstrap.prepare()", (ROOT / "helper_runtime.py").read_text("utf8"))
        self.assertLess(
            (ROOT / "helper_bootstrap.py").read_text().index("os.environ.clear()"),
            (ROOT / "helper_bootstrap.py").read_text().index("import ctypes"),
        )
        kernel, shell = Mock(), Mock()

        def locate(buf, size):
            buf.value = r"C:\Windows\System32"
            return len(buf.value)

        kernel.GetSystemDirectoryW.side_effect = locate

        def programs(*args):
            args[-1].value = r"C:\Program Files"
            return 0

        shell.SHGetFolderPathW.side_effect = programs
        fake_env = {
            name: "untrusted"
            for name in (
                "OPENSSL_CONF",
                "COR_ENABLE_PROFILING",
                "COR_PROFILER",
                "COR_PROFILER_PATH",
                "CORECLR_ENABLE_PROFILING",
                "DOTNET_STARTUP_HOOKS",
                "PSModulePath",
                "PATH",
                "TMP",
                "TEMP",
                "PYTHONPATH",
            )
        }
        with (
            patch.object(boot, "_environment", None),
            patch.object(sys, "frozen", True, create=True),
            patch.object(sys, "argv", ["Kiln.exe", "--kiln-helper", "100", NONCE]),
            patch.object(os, "environ", fake_env),
            patch.object(os, "chdir"),
            patch.object(ctypes, "WinDLL", side_effect=[kernel, shell]),
            patch("helper_bootstrap.private_directory") as mkdir,
            patch("atexit.register"),
            patch("engine.subprocess.run", return_value=Mock(returncode=0, stdout=b"")) as run,
        ):
            boot.prepare()
            self.assertEqual(fake_env["PATH"], r"C:\Windows\System32")
            self.assertNotIn("untrusted", fake_env.values())
            self.assertEqual(fake_env["TEMP"], fake_env["TMP"])
            self.assertEqual(mkdir.call_args.args[-1], fake_env["TMP"])
            self.assertTrue(fake_env["TEMP"].startswith("C:\\Windows\\Temp\\Kiln-"))
            expected = fake_env.copy()
            fake_env["COR_PROFILER"] = "late change"
            engine.powershell("fixture")
            self.assertEqual(run.call_args.kwargs["env"], expected)
            self.assertEqual(run.call_args.args[0][1:4], ["-NoProfile", "-NonInteractive", "-Command"])
            self.assertEqual(run.call_args.kwargs["creationflags"], 0x08000000)

    def test_private_acl(self):
        kernel, adv = Mock(), Mock()
        with patch.object(ctypes, "WinDLL", return_value=adv):
            boot.private_directory(ctypes, kernel, "placeholder")
        self.assertEqual(
            adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.call_args.args[0],
            "O:BAG:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)",
        )
        kernel.CreateDirectoryW.assert_called_once()
        kernel.LocalFree.assert_called_once()

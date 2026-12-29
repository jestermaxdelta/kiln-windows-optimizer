import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import dns.message
import dns.rrset

import elevation
import engine
import netlab as n

GUID = "bb420cc8-2833-4861-b169-80030a083ae0"


def example(**changes):
    return dict(
        dict(
            guid=GUID,
            physical=True,
            managed=False,
            static=[],
            servers=["192.0.2.1"],
            address="192.0.2.2",
            gateway="192.0.2.1",
            policy="NotConfigured",
            tcp="Disabled",
            rss="Enabled",
        ),
        **changes,
    )


class Benchmarks(unittest.TestCase):
    def test_reply_required(self):
        def reply(q, *args, **kwargs):
            msg = dns.message.make_response(q)
            if q.question[0].name.to_text() == "example.com.":
                msg.answer.append(dns.rrset.from_text("example.com.", 60, "IN", "A", "192.0.2.9"))
            return dns.message.from_wire(msg.to_wire())

        with patch.object(n.dns.query, "udp", side_effect=reply):
            self.assertIsNotNone(n.lookup("1.1.1.1", "example.com", "192.0.2.2"))
            self.assertIsNone(n.lookup("1.1.1.1", "example.org", "192.0.2.2"))
        with patch.object(n.dns.query, "udp", side_effect=TimeoutError):
            self.assertIsNone(n.lookup("1.1.1.1", "example.com", "192.0.2.2"))

    def test_distribution(self):
        self.assertEqual(
            n.summarize([None, *range(1, 21)]), dict(n=20, attempts=21, median=10.5, p95=19, jitter=5)
        )
        self.assertIsNone(n.summarize([None])["median"])
        self.assertIsNone(n.recommendation([]))

    @patch("netlab.time.sleep")
    def test_dedup_and_failed_secondary(self, sleep):
        def probe(ip, name, src):
            self.assertEqual(src, "192.0.2.2")
            return {"1.1.1.1": 1, "1.0.0.1": None, "9.9.9.9": 2}.get(ip, 5)

        p = Mock(side_effect=probe)
        rows = n.benchmark(example(servers=["1.1.1.1", "1.1.1.1"]), p)["rows"]
        self.assertEqual(p.call_count, 36 * 6)
        self.assertEqual(n.recommendation(rows)["ip"], "9.9.9.9")
        self.assertFalse(any(r["complete"] for r in rows if r["provider"] == "Cloudflare"))
        self.assertEqual(sum(r["current"] for r in rows), 1)

    def test_managed_or_virtual(self):
        for data in (example(managed=True), example(physical=False)):
            with self.assertRaises(ValueError):
                n.benchmark(data)
            with patch.object(n, "adapter", return_value=data), self.assertRaises(ValueError):
                n.StackSetting("tcp").read()

    @patch("netlab.benchmark", return_value={})
    def test_route_drift(self, bench):
        with (
            patch.object(n, "adapter", side_effect=[example(), example(gateway="192.0.2.3")]),
            self.assertRaises(ValueError),
        ):
            n.run_test()
        with (
            patch.object(n, "adapter", return_value=example(address="192.0.2.33")),
            self.assertRaises(ValueError),
        ):
            n.Resolver(GUID, "1.1.1.1", example()).ready()

    @patch("netlab.time.sleep")
    def test_latency(self, sleep):
        with patch.object(n, "adapter", return_value=example()):
            data = n.path_test(example(), lambda ip: 0 if ip == "192.0.2.1" else None)
        self.assertEqual(data["rows"]["Router"]["median"], 0)
        self.assertEqual(data["rows"]["Cloudflare"]["n"], 0)


class NetworkChanges(unittest.TestCase):
    def test_constrained_commands(self):
        pair = n.PAIRS["Quad9"]
        cmd = n.setter(GUID, [], pair)
        self.assertIn("-AddressFamily IPv4", cmd)
        self.assertIn(
            "$v4 | Set-DnsClientServerAddress -ServerAddresses @('9.9.9.9','149.112.112.112')", cmd
        )
        self.assertIn("-ResetServerAddresses", n.setter(GUID, pair, []))
        for args in [
            (GUID + "'", [], pair),
            (GUID, ["1.1.1.1;"], pair),
            (GUID, [], ["::1"]),
            (GUID, [], ["0.0.0.0"]),
            (GUID, [], [0]),
        ]:
            with self.assertRaises(ValueError):
                n.setter(*args)
        with self.assertRaises(ValueError):
            n.Resolver(GUID, "192.0.2.7")

    def test_stack_scope_and_policy(self):
        self.assertIn("Set-NetTCPSetting -SettingName Internet -AutoTuningLevelLocal Normal", n.stack_script("tcp", "Restricted", "Normal"))
        self.assertIn("ReceiveSideScaling Disabled", n.stack_script("rss", "Enabled", "Disabled"))
        with self.assertRaises(ValueError):
            n.stack_script("rss", "Enabled", "Disabled;")
        with (
            patch.object(n, "adapter", return_value=example(policy="Disabled")),
            self.assertRaises(ValueError),
        ):
            n.StackSetting("tcp").read()

    def test_effective_overrides(self):
        with (
            patch.object(n, "adapter", return_value=example(static=["8.8.8.8"])),
            self.assertRaises(ValueError),
        ):
            n.Resolver(GUID, "Automatic").read()

    @patch("netlab.time.sleep")
    @patch("netlab.lookup", return_value=10)
    @patch("netlab.windows_lookup", return_value=True)
    def test_dns_journal_round_trip(self, system_dns, probe, sleep):
        for before in ([], ["192.0.2.1", "192.0.2.3"]):
            info = example(static=before, servers=before or ["192.0.2.1"])
            entry = n.Resolver(GUID, "1.0.0.1", info)
            self.assertEqual(entry.target, ["1.0.0.1", "1.1.1.1"])

            def change(cmd):
                value = entry.target if info["static"] == before else before
                route = (info["address"], info["gateway"]) if value == entry.target else None
                self.assertEqual(cmd, n.setter(GUID, info["static"], value, route))
                info.update(static=value, servers=value or ["192.0.2.1"])

            with (
                tempfile.TemporaryDirectory() as d,
                patch.object(n, "adapter", return_value=info),
                patch.object(n, "elevated", side_effect=change),
            ):
                journal = engine.Journal(Path(d) / "history.json")
                journal.apply(entry, before)
                restored = engine.resolve(entry.id, [])
                self.assertEqual(restored.read(), entry.target)
                journal.undo(restored, journal.rows[0])
                self.assertEqual(restored.read(), before)

    @patch("netlab.time.sleep")
    @patch("netlab.lookup", return_value=None)
    @patch("netlab.elevated")
    def test_unreachable_rollback(self, admin, probe, sleep):
        s = n.Resolver(GUID, "1.1.1.1")
        with (
            patch.object(n, "adapter", return_value=example(static=s.target, servers=s.target)),
            self.assertRaisesRegex(RuntimeError, "restoration"),
        ):
            s.write_checked(s.target, [])
        self.assertEqual(admin.call_count, 2)
        admin.assert_called_with(n.setter(GUID, s.target, []))

    @patch("netlab.powershell", return_value="3")
    def test_elevation_failure(self, ps):
        script = n.setter(GUID, [], n.PAIRS["Google"])
        with patch("elevation.consent", return_value="silent"):
            with elevation.reviewed("asks"), self.assertRaises(elevation.ApprovalChanged):
                n.elevated(script)
            ps.assert_not_called()
            with elevation.reviewed("silent"), self.assertRaises(RuntimeError):
                n.elevated(script)

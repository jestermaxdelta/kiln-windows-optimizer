"""DNS and latency tests and the adapter page. The tests only measure, and only when asked."""

import csv
import threading

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget

import netlab
from ui import ask, model, words
from ui.rows import Row
from ui.widgets import Notice, Tabs, box

SEARCH = [
    Row("go:dns", "DNS test", "Compare your DNS with Cloudflare, Google and Quad9.", actions=(("goto", "Open"),), lead="globe",
        find="resolver 1.1.1.1 8.8.8.8 9.9.9.9 dhcp ipv4 network", data="dns"),
    Row("go:latency", "Latency test", "See how much a download slows your connection down.", actions=(("goto", "Open"),), lead="activity",
        find="ping jitter loss bufferbloat icmp router network", data="latency"),
    Row("go:adapter", "Network adapter", "Link speed, errors and the download window.", actions=(("goto", "Open"),), lead="network",
        find="mtu rss tcp errors drops ethernet wifi network", data="adapter"),
]  # fmt: skip


class Panel(QWidget):
    """Tabs above the network list. The list itself belongs to the Tweaks page."""

    changed = Signal()

    def __init__(self, desk, look_over):
        super().__init__()
        self.desk, self.look_over = desk, look_over
        self.view, self.info, self.error = "settings", None, ""
        self.dns, self.idle, self.busy_run, self.running = None, None, None, ""
        self.stop = threading.Event()
        col = box(self, gap=6)
        self.tabs = Tabs([("settings", "Settings"), ("dns", "DNS test"), ("latency", "Latency"), ("adapter", "Adapter")], name="Network views")
        self.tabs.changed.connect(self.show_view)
        col.addWidget(self.tabs)
        self.notice = Notice("warning")
        col.addWidget(self.notice)
        desk.changed.connect(self.forget)

    def show_view(self, view):
        self.view = view
        self.tabs.choose(view, quiet=True)
        self.notice.say("")
        if view != "settings" and not self.info:
            self.detect()
        self.changed.emit()

    def forget(self):
        if self.info:
            self.info = None
            if self.view != "settings":
                self.detect()

    def detect(self):
        def done(info):
            self.info, self.error = info, ""
            self.changed.emit()

        def failed(error):
            self.info, self.error = None, str(error)
            self.changed.emit()

        self.error = ""
        self.desk.jobs.run("adapter", netlab.adapter, done, failed)

    @property
    def limited(self):
        return self.info["managed"] or not self.info["physical"]

    def rows(self):
        if self.error:
            return [Row("retry", "No network connection found", self.error, actions=(("retry", "Look again"),), lead="circle-alert", tone="danger")]
        if not self.info:
            return [Row("wait", "Looking at your connection…", "This takes a few seconds.")]
        return {"dns": self.dns_rows, "latency": self.latency_rows, "adapter": self.adapter_rows}[self.view]()

    def restricted(self):
        return Row("limited", "This network is managed", "It runs through work, school or VPN software, so Kiln does not test or change it.", lead="lock-keyhole", locked=True)

    # DNS ------------------------------------------------------------------------------

    def dns_rows(self):
        info = self.info
        now = ", ".join(dict.fromkeys(info["servers"])) or "none reported"
        busy = self.running == "dns"
        rows = [Row("dns", "Which DNS answers fastest here?",
                    f"DNS turns names like example.com into addresses. A faster one can open websites sooner. It does not change ping in a game.\nYou use {now}, {'set by hand' if info['static'] else 'from your router'}.",
                    actions=() if self.limited else (("dns", "Testing…", "off") if busy else ("dns", "Test DNS", "primary"),), lead="globe")]  # fmt: skip
        if self.limited:
            return [*rows, self.restricted()]
        if busy:
            rows.append(Row("dnsbusy", "Asking each server 36 times", "Up to a minute. You can use the rest of Kiln meanwhile."))
        data = self.dns
        if data and not busy and netlab.fresh(data) and data["connection"] == netlab.connection(info):
            best = netlab.recommendation(data["rows"])
            now_ = next((r for r in data["rows"] if r["current"] and r["complete"]), None)
            if not best:
                verdict = "No server answered every time. Keep what you have and test again later."
            elif best["current"]:
                verdict = "You already use the fastest one."
            elif now_ and now_["median"] - best["median"] < 1:
                verdict = "Yours is within 1 ms of the fastest. Not worth changing."
            elif now_:
                verdict = f"{best['provider'] or best['ip']} answers {now_['median'] - best['median']:.0f} ms sooner than yours."
            else:
                verdict = f"{best['provider'] or best['ip']} was the fastest reliable one."
            rows.append(Row("head:dns", verdict, "Typical answer time, then the slow ones (95 of 100 are faster than that).", actions=(("csv", "Save as CSV"),), header=True))
            for r in data["rows"]:
                name = r["provider"] or "Your DNS"
                if r["median"] is None:
                    text = "No answer"
                else:
                    text = f"{r['median']:.1f} ms typical, {r['p95']:.1f} ms for the slow ones, {r['n']} of {r['attempts']} answered"
                meta = (("In use now", "accent"),) if r["current"] else ()
                can = r["provider"] and r["complete"] and r["primary"] and not r["current"]
                rows.append(Row("ip:" + r["ip"], f"{name}  {r['ip']}", text, meta, (("use", "Use this"),) if can else ()))
        elif data and not busy:
            rows.append(Row("stale", "Your connection changed since the last test", "Run it again for this connection."))
        if info["static"] and not busy:
            rows.append(Row("auto", "Go back to automatic DNS", "Uses the DNS your router hands out.", actions=(("auto", "Review"),), lead="rotate-ccw"))
        return rows

    # Latency --------------------------------------------------------------------------

    def latency_rows(self):
        rows = [Row("lat", "Does your ping jump when something downloads?", "Run the first test while nothing downloads. Then start a big download yourself and run the second. Each takes about ten seconds.", lead="activity")]
        if self.limited:
            return [*rows, self.restricted()]
        link = netlab.connection(self.info)
        good = lambda d: bool(d and netlab.fresh(d) and d["connection"] == link)  # noqa: E731
        idle = self.idle if good(self.idle) else None
        busy = self.busy_run if good(self.busy_run) else None
        for key, title, data, ready in (("idle", "1. Quiet connection", idle, True), ("loaded", "2. During a download", busy, bool(idle))):
            running = self.running == key
            text = "Measuring…" if running else self.path_text(data, idle if key == "loaded" else None) if data else ("Not measured yet." if ready else "Run the first test before this one.")
            state = "off" if self.running or not ready else "primary" if not data else ""
            rows.append(Row(key, title, text, actions=((key, "Measuring…" if running else "Measure again" if data else "Measure", state),)))
        if idle and busy:
            jump = {k: (busy["rows"][k]["median"] or 0) - (idle["rows"][k]["median"] or 0) for k in ("Router", "Cloudflare")}
            if jump["Router"] >= 10:
                text = "Even your router answers later. That points to Wi-Fi or something busy at home."
            elif jump["Cloudflare"] >= 20:
                text = "The delay builds up on your internet line. Limit the download, or use a router with smart queue management."
            else:
                text = "Your ping stays steady. Nothing to fix here."
            rows.append(Row("verdict", f"Ping rises by {max(0, jump['Cloudflare']):.0f} ms during a download", text, lead="gauge"))
        return rows

    @staticmethod
    def path_text(data, idle):
        parts = []
        for name, s in data["rows"].items():
            if s["n"]:
                parts.append(f"{'Router' if name == 'Router' else 'Internet'}: {s['median']:g} ms, slow ones {s['p95']:g} ms, {s['n']} of {s['attempts']} answered")
            else:
                parts.append(f"{name}: no answer")
        rate = data.get("mbps")
        if rate is not None:
            parts.append(f"The connection moved {rate:.0f} Mbps meanwhile")
        return "\n".join(parts)

    # Adapter --------------------------------------------------------------------------

    def adapter_rows(self):
        info = self.info
        shown = lambda v: "not reported" if v is None else f"{v:,}"  # noqa: E731
        rows = [
            Row("nic", f"{info['name']}, {info['speed']}", f"{info['description']}. Largest packet {info['mtu']} bytes.", ("The speed of the link to your router, not of your internet line",), lead="network"),
            Row("errors", f"{shown(info['errors'])} errors, {shown(info['drops'])} dropped packets", "Counted since the adapter last started. A number that keeps growing while you download points to a cable, Wi-Fi or driver problem.", lead="activity"),
        ]
        if self.limited:
            return [*rows, self.restricted()]
        rows.append(Row("head:stack", "Windows network settings", header=True))
        for s, current, allowed in model.network_settings(info):
            title, what, cost = words.explain(s)
            done = current == s.target
            meta = (("Already done", "accent"),) if done else (f"Now: {current or 'unknown'}", "Needs administrator approval")
            rows.append(Row(s.id, title, what + words.caution(cost), meta, (("stack", "Review"),) if allowed and not done else ()))
        return rows

    # Actions --------------------------------------------------------------------------

    def act(self, key, action):
        if action == "retry":
            self.detect()
            self.changed.emit()
        elif action == "dns":
            self.measure("dns", lambda: netlab.run_test(self.stop), lambda data: setattr(self, "dns", data))
        elif action == "idle":
            self.busy_run = None
            self.measure("idle", lambda info=self.info: netlab.path_test(info, cancel=self.stop), lambda data: setattr(self, "idle", data))
        elif action == "loaded":
            self.measure("loaded", lambda info=self.info: netlab.path_test(info, cancel=self.stop), lambda data: setattr(self, "busy_run", data))
        elif action in ("use", "auto"):
            target = "Automatic" if action == "auto" else key.removeprefix("ip:")
            self.review(netlab.Resolver(self.info["guid"], target, self.info), "Change DNS")
        elif action == "stack":
            self.review(netlab.resolve(key), "One change")
        elif action == "csv":
            self.export()

    def measure(self, key, work, keep):
        def done(data):
            self.running = ""
            keep(data)
            self.changed.emit()

        def failed(error):
            self.running = ""
            self.notice.say(str(error))
            self.changed.emit()

        if self.desk.jobs.run("measure", work, done, failed):
            self.running = key
            self.notice.say("")
            self.changed.emit()

    def review(self, setting, title):
        def ready(pair):
            e, c = pair
            if setting.mode == "dns":
                e.title = f"Use {setting.id.rpartition(':')[2]} for DNS" if c.after else "Go back to automatic DNS"
                e.what = "Sets the DNS servers of this network adapter. If none of them answers afterwards, Kiln puts the old ones back."
                e.cost = "Names on your home network and filters on your router may stop working. Quad9 also blocks known harmful sites."
            self.look_over(title, [pair])

        self.desk.prepare(setting, ready, lambda e: self.notice.say(words.blocked(e) or "It is already set this way."))

    def export(self):
        rows = self.dns["rows"]
        path = ask.save_file(self, "Save DNS timings", "DNS timings.csv", "CSV (*.csv)")
        if path:
            try:
                with open(path, "w", encoding="utf-8-sig", newline="") as file:
                    out = csv.DictWriter(file, fieldnames=rows[0].keys())
                    out.writeheader()
                    out.writerows(rows)
            except OSError as exc:
                ask.tell(self, "The file was not saved", str(exc))

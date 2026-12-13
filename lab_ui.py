"""Network and graphics pages populated from read-only worker snapshots."""

import csv

from PySide6.QtWidgets import QComboBox, QFileDialog, QFrame

import netlab
import vendor
from visual import INK, JADE, SUB, box, button, label, panel, rule, section


def tabs(app, names, attr):
    h = box(horizontal=True, gap=9)

    def activate(name):
        setattr(app, attr, name)
        app.render()

    for name in names:
        h.addWidget(
            button(
                name.replace("&", "&&"),
                lambda n=name: activate(n),
                "primary" if getattr(app, attr) == name else "",
            )
        )
    h.addStretch()
    app.body.addLayout(h)


def search(app, query):
    def open_tab(group, name):
        setattr(app, "graphics_tab" if group == "Graphics" else "network_tab", name)
        app.goto(group)

    found = False
    for group, name, detail, terms in [
        (
            "Network",
            "DNS test",
            "Compare current DNS with Cloudflare, Google and Quad9.",
            "resolver 1.1.1.1 8.8.8.8 9.9.9.9 DHCP IPv4",
        ),
        (
            "Network",
            "Latency",
            "Measure ping to the router and Cloudflare at idle and under load.",
            "jitter loss bufferbloat ICMP",
        ),
        (
            "Network",
            "Adapter & TCP",
            "Check link speed, MTU, receive-side scaling and TCP auto-tuning.",
            "network RSS errors drops ethernet",
        ),
        (
            "Graphics",
            "Driver controls",
            "Check the global 3D settings available on NVIDIA and AMD Radeon drivers.",
            "gpu vsync anti lag fps frame cap "
            + " ".join(v[0] for v in (vendor.NV | vendor.AMD).values()),
        ),
    ]:
        if query in " ".join((group, name, detail, terms)).casefold():
            found = True
            app.card(
                group + "   ·   " + name,
                detail,
                "gpu" if group == "Graphics" else "network",
                button("Open", lambda g=group, n=name: open_tab(g, n)),
            )
    return found


def graphics(app):
    tabs(app, ["Driver controls", "Windows & games"], "graphics_tab")
    if app.graphics_tab != "Driver controls":
        return False
    if "drivers" in app.jobs:
        app.card(
            "Reading graphics drivers",
            "Checking supported global settings through NVIDIA NVAPI and AMD ADLX…",
            "gpu",
        )
        return True
    data = app.results.get("drivers", {})
    if not data:
        app.card(
            "No compatible driver interface",
            app.errors.get(
                "drivers",
                "Install a compatible vendor driver or use Windows & games to set individual GPU preferences.",
            ),
            "info",
        )
    for brand, rows in data.items():
        name = "NVIDIA" if brand == "nv" else "AMD Radeon"
        if not rows or isinstance(rows, str):
            app.card(
                name,
                rows or "The driver exposed no supported controls. Check the vendor application.",
                "gpu",
            )
            continue
        devices = dict.fromkeys((token, device) for token, _, _, device in rows)
        for token, device in devices:
            w, c = panel(gap=12)
            app.body.addWidget(w)
            section(c, device, label("Global 3D settings", 13, JADE, 600))
            c.addWidget(
                label(
                    "Changes affect supported games and apps. Individual game profiles may override them.",
                    13,
                    SUB,
                    400,
                    True,
                )
            )
            for dev, key, current, _ in rows:
                if dev != token:
                    continue
                if not vendor.valid(key, current):
                    c.addWidget(
                        label(key + " · driver-specific value, manage in the vendor app", 13, SUB)
                    )
                    continue
                options = vendor.choices(key)
                item = vendor.DriverSetting(token, key, int(next(iter(options))))
                actual = current if brand == "amd" else current[0]
                rule(c)
                h = box(horizontal=True, gap=14)
                info = box(gap=4)
                info.addWidget(label(item.title.split(" · ", 1)[-1], 15, INK, 650, True))
                info.addWidget(label(item.why, 13, SUB, 400, True))
                info.addWidget(label("Current    " + item.describe(current), 13, JADE, 550, True))
                h.addLayout(info, 1)
                cb = QComboBox()
                cb.setFixedSize(190, 36)
                cb.addItem("Choose a value", None)
                for value, description in options.items():
                    if value != actual:
                        cb.addItem(description, int(value))
                review = button(
                    "Review",
                    lambda box=cb, t=token, k=key, b=current: app.direct_change(
                        vendor.DriverSetting(t, k, box.currentData()), b
                    ),
                )
                review.setEnabled(False)
                cb.currentIndexChanged.connect(lambda index, b=review: b.setEnabled(index > 0))
                h.addWidget(cb)
                h.addWidget(review)
                c.addLayout(h)
    app.card(
        "Test one variable",
        "For latency-sensitive games, compare the same scene with the in-game limiter first. Avoid stacked limiters. Test NVIDIA Reflex or AMD Anti-Lag 2 inside titles that support them.",
        "gauge",
        button("Compare", lambda: app.goto("Compare")),
    )
    return True


def network(app):
    tabs(app, ["DNS test", "Latency", "Adapter & TCP", "Guided steps"], "network_tab")
    app.network_label = label("Reading current traffic…", 14, JADE, 600, True)
    app.body.addWidget(app.network_label)
    if app.network_tab == "Guided steps":
        return False
    if "adapter" in app.jobs:
        app.card(
            "Detecting network",
            "Reading the default IPv4 route, DNS source and Windows network settings…",
            "network",
        )
        return True
    if "adapter" in app.errors or "adapter" not in app.results:
        app.card(
            "No active IPv4 adapter",
            app.errors.get("adapter", "Rescan when connected."),
            "circle-alert",
            button("Retry", app.refresh),
        )
        return True
    info = app.results["adapter"]
    limited = info["managed"] or not info["physical"]
    if limited:
        app.card(
            "Read-only network",
            "Managed or virtual route detected. Direct DNS tests and changes are unavailable. Review network policy with your administrator.",
            "lock-keyhole",
        )
    if app.network_tab == "Latency":
        latency(app, info, limited)
        return True
    if app.network_tab == "Adapter & TCP":
        app.card(
            info["name"] + "   ·   " + info["speed"],
            info["description"]
            + f"\nIPv4 MTU   {info['mtu']} bytes    ·    Negotiated link speed can differ from internet throughput.",
            "network",
        )
        errors, drops = info["errors"], info["drops"]
        app.card(
            "Adapter counters",
            f"Packet errors    {errors if errors is not None else 'Unavailable'}      •      Discards    {drops if drops is not None else 'Unavailable'}\nCumulative counters since adapter reset. Refresh under load to check for increases. These do not measure internet packet loss.",
            "activity",
        )
        w, c = panel()
        app.body.addWidget(w)
        section(c, "Windows transport settings")
        for key in netlab.STACK:
            s = netlab.StackSetting(key)
            current = info[key]
            done = current == s.target
            b = button(
                "Configured" if done else "Review", lambda x=s, y=current: app.direct_change(x, y)
            )
            b.setEnabled(
                not limited
                and not done
                and current in netlab.STACK[key][2]
                and (key != "tcp" or info["policy"] == "NotConfigured")
            )
            app.entry(
                c,
                s.title,
                s.why,
                s.icon,
                b,
                f"Current    {current or 'Unknown'}    ·    Target    {s.target}",
            )
        return True
    running = "benchmark" in app.jobs
    go = button("Testing…" if running else "Test DNS", app.start_dns, "primary", "scan-line")
    go.setEnabled(not limited and not app.network_busy())
    addresses = ", ".join(dict.fromkeys(info["servers"])) or "No IPv4 DNS reported"
    mode = "Manual" if info["static"] else "Automatic"
    app.card(
        info["name"] + "   ·   " + info["speed"],
        mode
        + "    "
        + addresses
        + "\n36 public lookups per resolver over IPv4. Compare response times and reliability on this connection.",
        "globe",
        go,
    )
    if running:
        app.card(
            "Comparing resolvers",
            "Testing both addresses per provider. Blocked requests may extend this run to about a minute. You can use other pages.",
            "clock-3",
        )
    elif "benchmark" in app.errors:
        app.card("Test unavailable", app.errors["benchmark"], "circle-alert")
    elif "benchmark" in app.results:
        result = app.results["benchmark"]
        if result["connection"] == netlab.connection(info):
            results(app, result, info, limited)
        else:
            app.card(
                "Connection changed",
                "Run a new test to compare the current route and resolver list.",
                "refresh-cw",
            )
    else:
        app.card(
            "What gets tested",
            "Cloudflare, Google Public DNS, Quad9 and up to two configured IPv4 servers. Quad9 filters known malicious domains. Changing providers can affect filtering and local name resolution.",
            "info",
        )
    if info["static"] and not limited and not running:
        app.card(
            "Return to automatic DNS",
            "Use the IPv4 DNS servers supplied by your network. A previous manual list is saved in History.",
            "rotate-ccw",
            button(
                "Review",
                lambda: app.direct_change(
                    netlab.Resolver(info["guid"], "Automatic", info), info["static"]
                ),
            ),
        )
    app.card(
        "What these numbers mean",
        "The median is typical lookup time. P95 measures slower answers. Lower is faster. Tests bypass the Windows cache and include warm resolver caches. DNS won’t change the route of an established game connection. VPNs and DNS interception can distort results.",
        "info",
    )
    return True


def results(app, result, info, limited):
    rows = result["rows"]
    best = netlab.recommendation(rows)
    w, c = panel(gap=10)
    app.body.addWidget(w)
    section(
        c,
        "Resolver timings   ·   " + result["when"],
        button("Export CSV", lambda: export(rows, app), "link", "download"),
    )
    if best:
        current = next((r for r in rows if r["current"] and r["complete"]), None)
        gap = current["median"] - best["median"] if current else None
        conclusion = "Fastest reliable median    " + best["ip"]
        if best["current"]:
            conclusion += "    ·    Already configured"
        elif gap is not None and gap < 1:
            conclusion += "    ·    Your current DNS is within 1 ms"
        c.addWidget(label(conclusion, 14, JADE, 600, True))
        tail = min((r for r in rows if r["complete"]), key=lambda r: r["p95"])
        if tail != best:
            c.addWidget(
                label(
                    f"Lowest P95    {tail['ip']}    ·    {tail['p95']:.1f} ms for slower lookups",
                    13,
                    SUB,
                    500,
                    True,
                )
            )
    else:
        c.addWidget(
            label("No fully reliable result. Keep your current DNS and retest.", 14, SUB, 550, True)
        )
    top = max([r["median"] or 0 for r in rows] + [1])
    for row in [None, *rows]:
        rule(c)
        h = box(horizontal=True, gap=9)
        if row is None:
            h.addWidget(label("Resolver", 13, SUB, 600), 1)
            for title, width in [("Median", 77), ("P95", 74), ("Valid", 57), ("", 81)]:
                txt = label(title, 13, SUB, 600)
                txt.setFixedWidth(width)
                h.addWidget(txt)
        else:
            name = row["provider"] or "Configured DNS"
            v = box(gap=2)
            v.addWidget(label(name + ("   ·   current" if row["current"] else ""), 14, INK, 600, True))
            v.addWidget(label(row["ip"], 12, SUB))
            h.addLayout(v, 1)
            bar = QFrame()
            bar.setFixedSize(76, 6)
            bar.setStyleSheet("background:#edf3ef;border-radius:3px;")
            fill = QFrame(bar)
            fill.setFixedSize(int(76 * (row["median"] or 0) / top), 6)
            fill.setStyleSheet(
                "background:" + ("#178c70" if row["complete"] else "#d38545") + ";border-radius:3px;"
            )
            h.addWidget(bar)
            for field, width in [("median", 77), ("p95", 74), ("n", 57)]:
                value = row[field]
                text = (
                    f"{value}/{row['attempts']}"
                    if field == "n"
                    else f"{value:.1f} ms"
                    if value is not None
                    else "—"
                )
                txt = label(text, 13, INK, 600 if field == "median" else 450)
                txt.setFixedWidth(width)
                h.addWidget(txt)
            if row["provider"] and row["complete"] and not limited:
                setting = netlab.Resolver(info["guid"], row["ip"], info)
                b = button("Review", lambda s=setting: app.direct_change(s, info["static"]))
                b.setEnabled(info["static"] != setting.target)
                b.setFixedWidth(81)
                h.addWidget(b)
            else:
                space = QFrame()
                space.setFixedWidth(81)
                h.addWidget(space)
        c.addLayout(h)
    c.addWidget(
        label(
            "Review sets this address first and its provider’s other address second. Both must pass every lookup. No changes are automatic.",
            12,
            SUB,
            400,
            True,
        )
    )


def latency(app, info, limited):
    app.card(
        "Latency under load",
        "Compare a quiet connection with a download or upload you start yourself. Each run takes about 10–20 seconds. Use the same network for both runs.",
        "activity",
    )
    idle = None
    for key, title, tip in [
        (
            "idle",
            "1    Idle baseline",
            "Pause large transfers and streaming. A new baseline clears the second run.",
        ),
        (
            "loaded",
            "2    During a transfer",
            "Start a large transfer, then measure while the link is busy.",
        ),
    ]:
        running = key in app.jobs
        b = button(
            "Measuring…" if running else "Measure", lambda k=key: app.start_path(k, info), "primary"
        )
        b.setEnabled(not limited and not app.network_busy() and (key == "idle" or idle is not None))
        w, c = panel(gap=10)
        app.body.addWidget(w)
        section(c, title, b)
        c.addWidget(label(app.errors.get(key, tip), 13, SUB, 400, True))
        data = app.results.get(key)
        if not data or data["connection"] != netlab.connection(info):
            continue
        rows = data["rows"]
        for dest, stats in rows.items():
            rule(c)
            detail = f"{stats['n']}/20 replies"
            if stats["n"]:
                detail += f"    ·    Median {stats['median']:g} ms    ·    P95 {stats['p95']:g} ms    ·    MAD {stats['jitter']:g} ms"
                if idle and min(idle[dest]["n"], stats["n"]) >= 15:
                    delta = stats["median"] - idle[dest]["median"]
                    detail += f"    ·    {delta:+g} ms vs idle"
            c.addWidget(label(dest + "     " + detail, 14, INK, 550, True))
        if key == "idle":
            idle = rows
    app.card(
        "Read the difference",
        "A rise to the router can point to Wi-Fi or local contention. If only Cloudflare rises, check for saturated uploads or router queues. MAD measures typical variation around the median. ICMP can be filtered or delayed. Missing replies alone don’t prove game packet loss.",
        "info",
    )


def export(rows, app):
    path, _ = QFileDialog.getSaveFileName(app, "Export DNS timings", "DNS timings.csv", "CSV (*.csv)")
    if path:
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                out = csv.DictWriter(f, fieldnames=rows[0].keys())
                out.writeheader()
                out.writerows(rows)
        except OSError as exc:
            from PySide6.QtWidgets import QMessageBox

            QMessageBox.warning(app, "Export failed", str(exc))

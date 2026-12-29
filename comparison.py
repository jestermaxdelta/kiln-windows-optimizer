"""Shared A/B statistics and a self-contained, printable local report."""

import math
import statistics
from dataclasses import dataclass
from html import escape

import experiments

UNIT = [
    "CPU (%)",
    "Memory (%)",
    "GPU (%)",
    "Free disk (GiB)",
    "Down (Mbps)",
    "Up (Mbps)",
    "Available RAM (GiB)",
]


@dataclass(frozen=True)
class Reading:
    count: int
    mean: float | None
    p95: float | None


def reading(rows, index):
    values = sorted(
        row[index] for row in rows
        if index < len(row) and type(row[index]) in (int, float) and math.isfinite(row[index])
    )
    if not values:
        return Reading(0, None, None)
    return Reading(len(values), statistics.mean(values), values[math.ceil(0.95 * len(values)) - 1])


def summary(recordings):
    for i, title in enumerate(UNIT):
        a, b = (reading(recordings.get(key, {}).get("rows", []), i) for key in "AB")
        delta = "—"
        if a.mean is not None and b.mean is not None and not experiments.unpaired(recordings) and not any(r.get("note") for r in recordings.values()):
            delta = f"{b.mean - a.mean:+.2f}" + (" pp" if i < 3 else "")
        yield title, a, b, delta


def number(n):
    return "—" if n is None else f"{n:.2f}"


def report(recordings):
    # Only render selected numeric readings and dates. Never embed local state or executable paths.
    def caption(key):
        run = recordings.get(key, {})
        return escape(str(run.get("date", "No recording")))

    rows = []
    for title, a, b, delta in summary(recordings):
        rows.append(
            f"<tr><th scope='row'>{title}</th><td>{number(a.mean)}</td><td>{number(b.mean)}</td>"
            f"<td><b>{delta}</b></td><td>{number(a.p95)}</td><td>{number(b.p95)}</td>"
            f"<td>{a.count} / {b.count}</td></tr>"
        )
    return f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>Kiln | Workload comparison</title>
<style>
body{{margin:5vw auto;padding:0 5vw;max-width:62rem;color:#142c3c;font:1rem/1.6 system-ui}}
h1{{line-height:1.2;margin-top:.2em}} b,strong{{color:#006651}} div{{overflow:auto}}
table{{width:100%;border-collapse:collapse;white-space:nowrap;font-variant-numeric:tabular-nums}}
th,td{{text-align:right;padding:.7em;border-bottom:1px solid #d8e1e3}}
th:first-child{{text-align:left;padding-left:0}}thead{{background:#edf7f5}}
footer{{font-size:.9em;color:#405465;margin-top:2em}}
@media print{{body{{margin:0;padding:0;font-size:10pt}}th,td{{padding:.4em}}}}
</style><body>
<strong>KILN &nbsp; / &nbsp; COMPARE</strong><h1>Workload comparison</h1>
<p><b>A</b> &nbsp;{caption("A")} &emsp; <b>B</b> &nbsp;{caption("B")}</p>
<p>{escape(experiments.status(recordings))}</p>
<div><table><thead><tr><th>Metric</th><th>A mean</th><th>B mean</th><th>B − A</th>
<th>A p95</th><th>B p95</th><th>Samples A / B</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table></div>
<footer>Each run captures 30 readings about a second apart. Counts exclude missing readings.
A dash indicates unavailable data. The change compares means in the listed unit, with percentages
shown in percentage points (pp). The 95th percentile uses the nearest rank.
<p>GPU tracks the busiest measured engine across adapters. Repeat the same workload for both runs.
Resource use alone cannot establish an improvement in FPS or latency.</p></footer></body></html>"""

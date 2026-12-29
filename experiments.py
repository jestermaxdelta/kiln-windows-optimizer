"""Local workload pairing. Journal references are evidence, never restore instructions."""

import hashlib
import json
import math
import time
import uuid
from datetime import datetime

OUTCOMES = ("Not rated", "Better", "About the same", "Worse", "Unsure")


def load_runs(path):
    if path.stat().st_size > 1024 * 1024:
        raise ValueError("Recording file exceeds 1 MiB.")
    try:
        data = json.loads(path.read_text("utf-8-sig"))
    except RecursionError as exc:
        raise ValueError("Unknown recording format.") from exc
    if not isinstance(data, dict) or not data.keys() <= {"A", "B"}:
        raise ValueError("Unknown recording format.")
    for run in data.values():
        if not isinstance(run, dict) or not isinstance(run.get("date"), str):
            raise ValueError("Invalid run.")
        rows = run.get("rows")
        if not isinstance(rows, list) or not 1 <= len(rows) <= 30:
            raise ValueError("Invalid recording length.")
        for row in rows:
            if (
                not isinstance(row, list)
                or not 1 <= len(row) <= 7
                or any(
                    n is not None and (type(n) not in (float, int) or not math.isfinite(n)) for n in row
                )
            ):
                raise ValueError("Invalid sample.")
        for field in ("pair", "label", "anchor", "batch", "note", "date"):
            if not isinstance(run.get(field, ""), str) or len(run.get(field, "")) > 300:
                raise ValueError("Invalid recording metadata.")
        if run.get("outcome", OUTCOMES[0]) not in OUTCOMES:
            raise ValueError("Unknown workload rating.")
    return data


def anchor(rows):
    # A restore updates an older row in place. Check the full sequence, not just the last edit.
    states = [(r.get("uid"), r.get("state")) for r in rows if isinstance(r, dict)]
    return hashlib.sha256(json.dumps(states).encode()).hexdigest()


def in_force(rows, waiting=()):
    """Names the set of changes that work now. Undoing a change leads back to the earlier name.

    `waiting` holds the uids that need a restart: applied but not working yet, or undone but still
    working. Unconfirmed and outside changes are left out, because their value is not known.
    """
    on = [
        (r.get("id"), r.get("after"))
        for r in rows
        if isinstance(r, dict)
        and r.get("state") in ("applied", "restored")
        and r.get("verification") not in ("externally changed", "failed")
        and (r["state"] == "applied") != (r.get("uid") in waiting)
    ]
    return hashlib.sha256(json.dumps(sorted(on, key=repr)).encode()).hexdigest()


def unconfirmed(rows):
    """True when a change may or may not have been written, so nobody knows what is on."""
    return any(
        r["state"] == "pending" and r.get("verification") != "externally changed" for r in rows
    )


def begin(key, label, runs, journal):
    baseline = runs.get("A", {})
    run = {"anchor": anchor(journal), "label": label.strip()[:80]}
    if key == "A":
        run["pair"] = uuid.uuid4().hex
    elif run["label"] and baseline.get("pair") and run["label"] == baseline.get("label"):
        run["pair"] = baseline["pair"]
        if baseline.get("note"):
            run["note"] = baseline["note"]
        elif baseline.get("anchor") != run["anchor"]:
            newest = journal[0] if journal else {}
            batch = newest.get("batch")
            changes = [r for r in journal if batch and r.get("batch") == batch]
            # The next setting could have failed before it wrote a journal entry.
            # Only link batches that account for every originally reviewed item.
            if (
                changes
                and all(r["state"] == "applied" and r.get("batch_size") == len(changes) for r in changes)
                and anchor(journal[len(changes) :]) == baseline.get("anchor")
            ):
                run["batch"] = batch
            else:
                run["note"] = (
                    "Multiple, incomplete or untracked edits. Check History before drawing conclusions."
                )
    return run


def sample_time(run):
    now = time.monotonic()
    start = run.setdefault("_start", now)
    run.setdefault("seconds", []).append(round(now - start, 3))


def finish(run, rows, journal):
    run.pop("_start", None)
    seconds = run.get("seconds", [])
    if seconds:
        run.update(elapsed=seconds[-1], source="Windows process and system counters")
        if any(b - a > 2.5 for a, b in zip(seconds, seconds[1:])):
            run.pop("batch", None)
            run["note"] = "Sampling paused during recording. Repeat the run."
    if run["anchor"] != anchor(journal):
        run.pop("batch", None)
        run["note"] = "History changed during recording. Repeat the run under steady conditions."
    return {**run, "date": datetime.now().strftime("%d %b %Y · %H:%M"), "rows": rows}


def unpaired(runs):
    a, b = runs.get("A"), runs.get("B")
    return bool(
        a
        and b
        and (a.get("pair") or b.get("pair"))
        and (a.get("pair") != b.get("pair") or a.get("label") != b.get("label"))
    )


def status(runs):
    a, b = runs.get("A"), runs.get("B")
    if not a:
        return "Record A to start a workload comparison."
    if not b:
        return a.get("note") or "Review one batch of changes, then repeat the same workload for B."
    if unpaired(runs):
        return "Unpaired readings. Record B again for this baseline. Raw samples remain available."
    if not a.get("pair"):
        return "Legacy recordings. Check that the workloads match before comparing."
    if b.get("note"):
        return b["note"]
    if b.get("batch"):
        return "One verified batch between runs. Open History to inspect or restore it."
    return "Same workload label. No verified batch recorded between runs."


def frame_summary(path):
    if path.stat().st_size > 65536:
        raise ValueError("Choose an exported Illusion frame summary.")
    try:
        doc = json.loads(path.read_text("utf-8-sig"))
    except RecursionError as exc:
        raise ValueError("Expected an Illusion frame comparison.") from exc
    if not isinstance(doc, dict) or doc.get("Schema") != "illusion.frames.v1":
        raise ValueError("Expected an Illusion frame comparison.")
    lines = []
    for key in "AB":
        run = doc.get(key)
        if not isinstance(run, dict):
            raise ValueError("Missing capture.")
        for name in ("Frames", "DurationSeconds", "OnePercentLowFPS", "P99Ms", "InvalidRows"):
            n = run.get(name)
            if type(n) not in (float, int) or not math.isfinite(n) or n < 0:
                raise ValueError("Invalid frame measurement.")
            if name in ("Frames", "InvalidRows") and type(n) is not int:
                raise ValueError("Frame counts must be integers.")
            if name in ("Frames", "DurationSeconds") and n == 0:
                raise ValueError("Invalid frame measurement.")
        lines.append(
            f"{key}   ·   {run['DurationSeconds']:.1f} s   ·   {run['Frames']:,} frames   ·   "
            f"1% low {run['OnePercentLowFPS']:.1f} FPS   ·   p99 {run['P99Ms']:.2f} ms   ·   "
            f"{run['InvalidRows']} invalid"
        )
    warnings = doc.get("Warnings", [])
    if not isinstance(warnings, list) or not all(isinstance(w, str) for w in warnings):
        raise ValueError("Invalid capture warnings.")
    return "\n".join(lines + warnings)

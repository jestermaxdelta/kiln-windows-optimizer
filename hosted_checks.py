"""Disposable GitHub runner tests. No live entry point in a shipping build."""

import os
import sys

if not (
    os.getenv("GITHUB_ACTIONS") == "true"
    and os.getenv("RUNNER_ENVIRONMENT") == "github-hosted"
    and os.getenv("GITHUB_REPOSITORY") == "jestermaxdelta/kiln-windows-optimizer"
    and os.getenv("GITHUB_REF") == "refs/heads/real-windows-test"
    and os.getenv("GITHUB_EVENT_NAME") == "push"
    and os.getenv("RUNNER_OS") == "Windows"
    and os.getenv("GITHUB_RUN_ID", "").isdigit()
    and getattr(sys, "frozen", False)
):
    raise SystemExit("Refused outside the hosted Windows test branch.")

import ctypes as ct
import json
import re
import traceback
from pathlib import Path

import elevation
import engine
import workflows

ROOT = Path(os.environ["GITHUB_WORKSPACE"])
LOG = ROOT / "results.jsonl"
SUITE = os.environ["KILN_SUITE"]
counts = {}


def report(state, key, reason=""):
    counts[state] = counts.get(state, 0) + 1
    clean = re.sub(r"(?i)[a-z]:[\\/][^\r\n]*", "<path>", str(reason))[:300]
    with LOG.open("a", encoding="utf8") as f:
        print(json.dumps([state, key, clean]), file=f)


def check(ok, message):
    if not ok:
        raise AssertionError(message)


def error(exc):
    parts = traceback.extract_tb(exc.__traceback__)
    return f"{type(exc).__name__} {exc} " + " ".join(f"{Path(x.filename).name}:{x.lineno}" for x in parts[-4:])


def probe():
    reply, = elevation.exchange(dict(verb="scan", items=[]))
    check(isinstance(reply["settings"], list) and reply["settings"], "empty protected inventory")
    report("PASS", "packaged helper scan", len(reply["settings"]))
    plan = workflows.scan_plan(privileged=True)
    check("administrator" not in plan.blocked, plan.blocked.get("administrator"))
    candidates = [c for c in plan.choices if c.setting.mode == "hklm" and c.setting.tier != "manual"]
    check(candidates, "No testable machine controls")
    report("INFO", "machine choices", len(candidates))
    for k in ("policy", "services", "feature", "mma", "power", "administrator"):
        if k in plan.blocked:
            report("INFO", k, plan.blocked[k])


def main():
    try:
        check(ct.windll.shell32.IsUserAnAdmin(), "administrator token unavailable")
        check(not LOG.exists(), "runner must start clean")
        report("INFO", "build", str(sys.getwindowsversion().build))
        {"probe": probe}[SUITE]()
    except Exception as exc:
        report("FAIL", "harness", error(exc))
    report("SUMMARY", SUITE, dict(counts))
    return int(bool(counts.get("FAIL")) or not counts.get("PASS"))

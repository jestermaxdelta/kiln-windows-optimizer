"""Installed software browser. No uninstall command strings enter this module."""

import json
from datetime import datetime
from uuid import uuid4

from engine import HOME, atomic

FIELDS = ("id", "name", "package", "version", "category", "tier", "reason", "kind", "removable")


def eligible(entry):
    return (
        entry["kind"] == "store" and entry["tier"] in ("light", "review") and entry["removable"] is True
    )


def safe_copy(entry):
    return {k: entry.get(k) for k in (*FIELDS, "size_mb", "consequence", "required_by")}


def visible(entries, query, kind, category, selected):
    checks = {
        "All": lambda e: True,
        "Removable": eligible,
        "Desktop": lambda e: e["kind"] == "desktop",
        "Protected": lambda e: e["kind"] == "store" and not eligible(e),
        "Selected": lambda e: e["id"] in selected,
    }
    words = query.casefold().split()
    return [
        e
        for e in entries
        if checks[kind](e)
        and (not category or e["category"] == category)
        and all(
            w
            in " ".join(
                (e["name"], e["package"], e["category"], e["tier"], e.get("publisher", ""))
            ).casefold()
            for w in words
        )
    ]


def remove_batch(entries, remove, folder=HOME / "removals"):
    if not entries or len({e["id"] for e in entries}) != len(entries) or not all(map(eligible, entries)):
        raise ValueError("Select distinct removable Store apps.")
    folder.mkdir(parents=True, exist_ok=True)
    receipt = folder / (datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:8] + ".json")
    report = [dict(safe_copy(e), status="not attempted") for e in entries]

    def record():
        atomic(receipt, json.dumps(report, indent=2, ensure_ascii=False).encode())

    record()
    completed = 0
    detail = ""
    for item, line in zip(entries, report):
        line["status"] = "pending verification"
        record()
        try:
            remove(item)
        except Exception as exc:
            line.update(status="unverified", error=str(exc))
            detail = f"\n\nStopped at {item['name']}. Refresh the inventory before retrying.\n{exc}"
            record()
            break
        line["status"] = "removed"
        completed += 1
        record()
    return f"{completed} of {len(entries)} removals verified.{detail}\n\nLocal receipt\n{receipt}"

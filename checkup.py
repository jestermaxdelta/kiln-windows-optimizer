"""Local observations for the checkup view. Thresholds are review prompts only."""

from dataclasses import dataclass
from statistics import mean


@dataclass(frozen=True)
class Finding:
    title: str
    detail: str
    group: str


def assess(samples, inventory, machine, processes):
    findings = []

    def add(title, detail, group):
        findings.append(Finding(title, detail, group))

    if len(samples) >= 10:
        tail = list(samples)[-30:]
        cpu = mean(v[0] for v in tail)
        mem = mean(v[1] for v in tail)
        gpu = [v[2] for v in tail if v[2] is not None]
        if mem >= 80:
            major = ""
            if processes:
                size, name, _ = processes[0]
                major = f" The largest measured private commit was {name} ({size:,.0f} MiB)."
            add(
                f"RAM averaged {mem:.0f}%",
                "Check available memory and repeated hard faults. Close unused projects normally."
                + major,
                "Running apps",
            )
        if cpu >= 75:
            add(
                f"CPU averaged {cpu:.0f}%",
                "Sort by CPU and repeat during a slowdown. High utilisation can be expected during a render or game.",
                "Running apps",
            )
        if len(gpu) >= 10 and mean(gpu) >= 90:
            add(
                f"Busiest GPU engine averaged {mean(gpu):.0f}%",
                "Check for duplicate recorders and test a frame cap if you want more headroom. Rendering and encoding may be on different engines.",
                "Graphics",
            )
    if samples and samples[-1][3] < 20:
        add(
            f"{samples[-1][3]:.1f} GiB left on the system drive",
            "Check large folders and temporary files before removing applications.",
            "Storage",
        )
    if machine.get("page") is False:
        add(
            "Custom page file configuration",
            "Automatic management is off. Check the commit limit under load before making further memory changes.",
            "Processor & RAM",
        )
    if machine.get("modules") == 1:
        add(
            "One memory module reported",
            "Check the board manual and installed memory layout. Module count alone cannot establish channel mode.",
            "Processor & RAM",
        )
    unavailable = 0
    startup = 0
    seen = set()
    for s in inventory:
        try:
            if s.mode == "power":
                if s.where in seen or s.where[1] != "min":
                    continue
                seen.add(s.where)
                floor = s.read()
                if floor >= 80:
                    add(
                        f"{s.effect} minimum CPU state is {floor}%",
                        "This is a power request, not CPU utilisation. Test a lower minimum under Active plan settings if idle heat or battery use matters.",
                        "Processor & RAM",
                    )
            elif s.mode == "startup":
                current = s.read()
                if s.wanted(current)[1].startswith(("03", "07")):
                    startup += 1
            elif s.id == "HistoricalCaptureEnabled" and s.read() == [4, 1]:
                add(
                    "Background replay requested",
                    "If you do not save replays, check Game DVR and any other active recorder. Additional capture settings may override this flag.",
                    "Graphics",
                )
            elif s.id == "extra:apps-restart-on-signin-off" and s.read() == [4, 1]:
                add(
                    "Windows may reopen apps",
                    "Check the restartable apps preference if you see old workspaces return after sign-in.",
                    "Apps",
                )
        except (OSError, ValueError, RuntimeError):
            unavailable += 1
    if unavailable:
        add(f"{unavailable} checks unavailable", "Windows did not return reliable values. Refresh before changing these settings.", "History")
    if startup:
        add(
            f"{startup} possible sign-in launches",
            "Review current-user Run entries. A missing approval flag usually permits launch. Check Task Manager for measured impact.",
            "Startup",
        )
    return findings

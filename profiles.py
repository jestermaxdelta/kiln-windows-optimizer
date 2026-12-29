"""Portable profiles contain catalog IDs only. Never evaluate instructions from a file."""

import json
from dataclasses import dataclass

from engine import atomic, control_key
from upgrade import PROFILE_FORMAT, valid_format


@dataclass(frozen=True)
class Preset:
    title: str
    why: str
    icon: str
    keys: tuple


PRESETS = [
    Preset(
        "Game session",
        "Enable Game Mode and turn off background replay and Game Bar tips. Skip this if you save the last moments of a game.",
        "gamepad-2",
        ("AutoGameModeEnabled", "HistoricalCaptureEnabled", "extra:gaming-gamebar-tips-off"),
    ),
    Preset(
        "Single recorder",
        "Use a separate recorder such as OBS. Disable Windows background replay and Game Bar capture shortcuts.",
        "circle-play",
        ("HistoricalCaptureEnabled", "AppCaptureEnabled", "extra:gaming-gamedvr-store-off"),
    ),
    Preset(
        "Reduced motion",
        "Use opaque surfaces and fewer transitions. Classic menus open sooner. Useful over remote desktop.",
        "wind",
        ("EnableTransparency", "MinAnimate", "TaskbarAnimations", "MenuShowDelay", "DragFullWindows"),
    ),
    Preset(
        "Quiet desktop",
        "Limit tips, post-update prompts, Explorer promotions and suggested app delivery. Some helpful notices will disappear.",
        "moon",
        (
            "ShowSyncProviderNotifications",
            "SubscribedContent-338389Enabled",
            "SubscribedContent-310093Enabled",
            "SilentInstalledAppsEnabled",
        ),
    ),
    Preset(
        "Private workspace",
        "Reduce recommendations and recent Explorer suggestions without changing camera, microphone or location access.",
        "shield-check",
        (
            "Enabled",
            "TailoredExperiencesWithDiagnosticDataEnabled",
            "Start_TrackProgs",
            "ShowRecent",
            "ShowFrequent",
        ),
    ),
    Preset(
        "Clean sign-in",
        "Skip reopening restartable apps and reduce sign-in setup prompts. Unsaved workspaces may need to be reopened manually.",
        "rocket",
        (
            "extra:apps-restart-on-signin-off",
            "extra:focus-finish-setup-prompt-off",
            "SubscribedContent-310093Enabled",
        ),
    ),
    Preset(
        "Fewer promotions",
        "Limit suggested app delivery and consumer offers from Windows and the device manufacturer. Does not remove installed programs.",
        "package-minus",
        (
            "SilentInstalledAppsEnabled",
            "extra:apps-preinstalled-offers-off",
            "extra:apps-oem-preinstalled-offers-off",
            "extra:focus-settings-suggestions-off",
        ),
    ),
    Preset(
        "Local search",
        "Remove cloud results for personal and work accounts and reduce search suggestions. Cloud files can be harder to find.",
        "search",
        (
            "extra:privacy-msa-cloud-search-off",
            "extra:privacy-work-cloud-search-off",
            "extra:windows-search-highlights-off",
        ),
    ),
    Preset(
        "Shared screen",
        "Limit lock screen alerts and notification noises while presenting. You may miss calls and notifications.",
        "monitor",
        (
            "extra:focus-notification-sounds-off",
            "extra:focus-lock-screen-toasts-off",
            "extra:focus-lock-screen-calls-off",
            "extra:focus-taskbar-badges-off",
        ),
    ),
    Preset(
        "Local devices only",
        "Disable nearby sharing, shared experiences and cloud clipboard sync. Handoffs to your other devices will stop.",
        "laptop",
        (
            "extra:apps-nearby-sharing-off",
            "extra:apps-cross-device-off",
            "extra:privacy-clipboard-cloud-sync-off",
        ),
    ),
    Preset(
        "Fast keyboard repeat",
        "Use short repeat delay and rapid key repeats. Holding keys can insert or delete more characters than intended.",
        "keyboard",
        ("extra:input-keyboard-repeat-delay", "extra:input-keyboard-repeat-rate"),
    ),
    Preset(
        "Media folders",
        "Skip thumbnail generation and hide frequent folders and recent files. Explorer shows file icons instead of previews.",
        "folder",
        ("IconsOnly", "ShowRecent", "ShowFrequent"),
    ),
]


# Keep changes to recording, input, search, notifications and sharing opt-in.
RECOMMENDED = frozenset({
    "AutoGameModeEnabled",
    "EnableTransparency",
    "MinAnimate",
    "TaskbarAnimations",
    "MenuShowDelay",
    "SubscribedContent-338389Enabled",
    "SubscribedContent-310093Enabled",
    "SilentInstalledAppsEnabled",
    "extra:gaming-gamebar-tips-off",
    "extra:apps-preinstalled-offers-off",
    "extra:apps-oem-preinstalled-offers-off",
    "extra:focus-settings-suggestions-off",
})


def optimizations(items, staged):
    """Combine built-in presets once, without touching existing selections."""
    keys = dict.fromkeys(key for preset in PRESETS for key in preset.keys)
    changes, notes = prepare(keys, [s for s in items if s.mode == "registry"])
    reserved = {control_key(s) for s, _ in staged}
    available = []
    for s, before in changes:
        if control_key(s) in reserved:
            notes.append("Already selected separately • " + s.title)
        else:
            available.append((s, before))
    available.sort(key=lambda pair: pair[0].id not in RECOMMENDED)
    return available, notes


def portable(item):
    return item.scope == "user" and item.tier != "manual" and item.mode in ("registry", "pref") and not item.id.startswith("toast:")


def export_profile(path, selection):
    keys = [s.id for s, _ in selection if portable(s)]
    if not keys:
        raise ValueError(
            "Select Windows or desktop app preferences first. Machine-specific entries cannot be exported."
        )
    atomic(path, json.dumps({"format": PROFILE_FORMAT, "settings": keys}, indent=2).encode())
    return len(keys)


def import_profile(path):
    with path.open("rb") as file:
        raw = file.read(65537)
    if len(raw) > 65536:
        raise ValueError("Profile is too large.")
    obj = json.loads(raw)
    if (
        not isinstance(obj, dict)
        or set(obj) != {"format", "settings"}
        or not valid_format(obj["format"])
        or not isinstance(obj["settings"], list)
        or not 1 <= len(obj["settings"]) <= 256
        or any(
            type(k) is not str or not k or len(k) > 150 or not k.isprintable() for k in obj["settings"]
        )
        or len(set(obj["settings"])) != len(obj["settings"])
    ):
        raise ValueError("Expected a Kiln settings profile with distinct setting IDs.")
    return obj["settings"]


def prepare(keys, items):
    allowed = {s.id: s for s in items if portable(s)}
    result = []
    notes = []
    locations = set()
    for key in keys:
        s = allowed.get(key)
        if not s:
            notes.append("Unknown or unavailable on this PC • " + key)
            continue
        loc = (s.mode, str(s.where).casefold())
        if loc in locations:
            raise ValueError(f"Profile contains conflicting settings for {s.title}.")
        locations.add(loc)
        try:
            current = s.read()
            if current == s.wanted(current):
                notes.append("Already set • " + s.title)
            else:
                result.append((s, current))
        except (OSError, ValueError) as exc:
            notes.append(f"Unavailable • {s.title} ({exc})")
    return result, notes

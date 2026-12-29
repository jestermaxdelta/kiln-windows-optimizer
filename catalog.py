"""Reviewed setting definitions and guided workflows, independent of presentation."""

import sys

import extras
import senders
from engine import CV, LOCAL, ROAM, Setting, reg, startup, startup_item

WIN11 = sys.getwindowsversion().build >= 22000
EX = CV + r"\Explorer"
ADV = EX + r"\Advanced"
CD = CV + r"\ContentDeliveryManager"
DESK = r"Control Panel\Desktop"
CAP = CV + r"\CapabilityAccessManager\ConsentStore"
GROUPS = {
    "Overview": ("layout-dashboard", "Live activity and opportunities on this PC"),
    "Running apps": ("activity", "Find heavy workloads and close individual desktop windows"),
    "Profiles": ("layers", "Stage a starting point or load your own selection"),
    "Processor & RAM": ("cpu", "Power plans, memory configuration and background load"),
    "Graphics": ("gpu", "Driver tuning, capture and per-app GPU preferences"),
    "Apps": ("blocks", "Desktop clients, browsers, streaming and overlays"),
    "Startup": ("rocket", "Review what launches when you sign in"),
    "Windows": ("panels-top-left", "Desktop effects, Explorer and distractions"),
    "Input": ("mouse-pointer-2", "Mouse, typing and keyboard preferences"),
    "Focus": ("moon", "Notifications and distractions by app"),
    "Privacy": ("shield-check", "Personalisation, tracking and access permissions"),
    "Storage": ("hard-drive", "Space, temporary files and drive maintenance"),
    "Debloat": ("package-minus", "Inspect installed software and review optional Store apps"),
    "Network": ("network", "Resolver timings, link health and transport settings"),
    "Compare": ("chart-no-axes-combined", "Measure the same workload before and after a change"),
    "History": ("history", "Review changes and restore saved values"),
    "Search": ("search", "Search settings, applications and guides"),
}


def catalog(schemes, *, historical=False):
    items = []

    def add(group, title, why, effect, key, name, data=0):
        items.append(
            Setting(
                name,
                group,
                title,
                why,
                effect,
                GROUPS[group][0],
                "registry",
                (key, name),
                [reg.REG_SZ if isinstance(data, str) else reg.REG_DWORD, data],
            )
        )

    for guid, name in schemes.items():
        items.append(
            Setting(
                "plan:" + guid,
                "Processor & RAM",
                name,
                "Activate this installed power plan. Aggressive policies can increase heat, idle power and fan noise.",
                "Power",
                "zap",
                "plan",
                guid,
                guid,
                "Applies immediately. Check the plan settings before using custom schemes.",
            )
        )
    g = "Graphics"
    add(
        g,
        "Enable Game Mode",
        "Ask Windows to prioritise play while a game is running. Compare frame times in the same scene.",
        "Gaming",
        r"Software\Microsoft\GameBar",
        "AutoGameModeEnabled",
        1,
    )
    add(
        g,
        "Stop background recording",
        "Turn off historical capture for Game DVR. You lose the instant replay buffer.",
        "GPU / I/O",
        CV + r"\GameDVR",
        "HistoricalCaptureEnabled",
    )
    add(
        g,
        "Disable Game DVR capture",
        "Turn off Game Bar app capture if you record elsewhere. Built-in clip shortcuts may stop working.",
        "Capture",
        CV + r"\GameDVR",
        "AppCaptureEnabled",
    )
    w = "Windows"
    add(
        w,
        "Reduce transparency",
        "Use opaque system surfaces. Test on low-power integrated graphics.",
        "Graphics",
        CV + r"\Themes\Personalize",
        "EnableTransparency",
    )
    add(
        w,
        "Disable minimise animations",
        "Show windows immediately when minimising or restoring them.",
        "Motion",
        DESK + r"\WindowMetrics",
        "MinAnimate",
        "0",
    )
    add(
        w,
        "Shorten menu delay",
        "Open classic cascading menus after 120 ms. Menus may open unintentionally.",
        "Input",
        DESK,
        "MenuShowDelay",
        "120",
    )
    add(
        w,
        "Simplify window dragging",
        "Draw just an outline while dragging classic windows. Useful in remote sessions.",
        "Motion",
        DESK,
        "DragFullWindows",
        "0",
    )
    add(
        w,
        "Turn off taskbar animations",
        "Reduce taskbar transitions where supported by Explorer.",
        "Motion",
        ADV,
        "TaskbarAnimations",
    )
    add(
        w,
        "Use icons instead of thumbnails",
        "Skip thumbnail generation in media-heavy folders. File previews disappear.",
        "Disk I/O",
        ADV,
        "IconsOnly",
        1,
    )
    add(
        w,
        "Hide Explorer promotions",
        "Suppress sync-provider notifications inside File Explorer. Some useful prompts may also disappear.",
        "Focus",
        ADV,
        "ShowSyncProviderNotifications",
    )
    add(
        w,
        "Reduce Windows tips",
        "Suppress occasional tips and suggested actions after sign-in on supported builds.",
        "Focus",
        CD,
        "SubscribedContent-338389Enabled",
    )
    add(
        w,
        "Hide welcome experiences",
        "Skip the suggestions shown after some Windows updates.",
        "Focus",
        CD,
        "SubscribedContent-310093Enabled",
    )
    add(
        w,
        "Limit suggested app installs",
        "Opt out of silent promoted app delivery where supported. Existing apps stay installed.",
        "Apps",
        CD,
        "SilentInstalledAppsEnabled",
    )
    if WIN11:
        add(
            w,
            "Hide the Widgets button",
            "Remove Widgets from the taskbar. This only changes visibility.",
            "Taskbar",
            ADV,
            "TaskbarDa",
        )
        add(
            w,
            "Hide Task View",
            "Free up taskbar space. Win + Tab still works.",
            "Taskbar",
            ADV,
            "ShowTaskViewButton",
        )
    else:
        add(
            w,
            "Hide People on the taskbar",
            "Remove the People shortcut on supported Windows 10 builds.",
            "Taskbar",
            ADV + r"\People",
            "PeopleBand",
        )
    p = "Privacy"
    add(
        p,
        "Disable advertising ID",
        "Limit app personalisation across this Windows account. Ads may still appear.",
        "Ads",
        CV + r"\AdvertisingInfo",
        "Enabled",
    )
    add(
        p,
        "Turn off tailored experiences",
        "Opt out of suggestions based on diagnostic data where supported. Diagnostic collection is separate.",
        "Data",
        CV + r"\Privacy",
        "TailoredExperiencesWithDiagnosticDataEnabled",
    )
    add(
        p,
        "Stop tracking app launches",
        "Limit Explorer’s app launch tracking. Start recommendations may become less relevant.",
        "Activity",
        ADV,
        "Start_TrackProgs",
    )
    add(
        p,
        "Hide recent documents",
        "Stop adding recent files to Start and jump lists. Restoring the switch cannot reconstruct old history.",
        "Activity",
        ADV,
        "Start_TrackDocs",
    )
    add(
        p,
        "Hide recent Explorer files",
        "Remove the recently used section from Explorer Home.",
        "Explorer",
        EX,
        "ShowRecent",
    )
    add(
        p,
        "Hide frequent folders",
        "Hide frequently used folders from Quick access.",
        "Explorer",
        EX,
        "ShowFrequent",
    )
    add(
        p,
        "Disable online speech recognition",
        "Withdraw online speech consent. Cloud-based dictation may stop working.",
        "Speech",
        r"Software\Microsoft\Speech_OneCore\Settings\OnlineSpeechPrivacy",
        "HasAccepted",
    )
    for key, label, caution in [
        ("location", "location", "Maps and weather may lose local results."),
        ("webcam", "camera", "Video calls may lose access."),
        ("microphone", "microphone", "Voice calls and recording may stop working."),
        ("contacts", "contacts", "People suggestions may stop working."),
        ("appointments", "calendar", "Calendar apps may stop syncing."),
        ("userAccountInformation", "account info", "Apps may lose access to your name or picture."),
        ("appDiagnostics", "app diagnostics", "Apps may lose visibility into other apps."),
    ]:
        add(
            p,
            "Restrict " + label + " access",
            "Deny access for apps governed by this Windows permission. " + caution,
            "Permission",
            CAP + "\\" + key,
            "Value",
            "Deny",
        )
        items[-1].id = "consent:" + key

    for app, path in [
        ("Discord", ROAM / "discord/settings.json"),
        ("Spotify", ROAM / "Spotify/prefs"),
        (
            "Spotify Store",
            LOCAL / "Packages/SpotifyAB.SpotifyMusic_zpdnekdrzrea0/LocalState/Spotify/prefs",
        ),
    ]:
        if app == "Spotify Store" and not historical and not path.exists():
            continue
        for state in [False, True]:
            items.append(
                Setting(
                    app + str(state),
                    "Apps",
                    app + " acceleration " + ("on" if state else "off"),
                    "Use GPU rendering to ease CPU load. Check for playback or driver issues."
                    if state
                    else "Test software rendering for stutters or GPU contention. CPU usage and battery drain can rise.",
                    "App file",
                    "app-window",
                    "pref",
                    path,
                    state,
                    "Experimental local preference. Quit the client first. Relaunch and verify in "
                    + (
                        "User Settings → Advanced → Hardware Acceleration."
                        if app == "Discord"
                        else "Settings → Compatibility → Enable hardware acceleration."
                    ),
                )
            )
    if historical:
        for build in (19045, 22000, 22621, 22631, 26100):
            items.extend(extras.settings(build))
        return items
    items.extend(startup_item(k, v) for k, v in sorted(startup().items(), key=lambda p: p[0].lower()))
    items.extend(extras.settings(sys.getwindowsversion().build))
    items.extend(senders.settings())
    return items


# A destination is a Windows Settings page, a named built-in tool, or a manual step.
GUIDES = {
    "Focus": [
        (
            "Notification centre",
            "Review the operating system’s sender list, Do not disturb schedule and priority contacts. Kiln limits direct mute controls to recognised apps registered on this PC.",
            "notifications",
        )
    ],
    "Input": [
        (
            "Pointer and scroll settings",
            "Set pointer speed and review scroll behaviour. In games with raw input enabled, desktop pointer settings may have no effect.",
            "mousetouchpad",
        ),
        (
            "Keyboard accessibility",
            "Review Sticky Keys and Filter Keys shortcuts if they interrupt games. Keep the accessibility features you depend on.",
            "easeofaccess-keyboard",
        ),
    ],
    "Processor & RAM": [
        (
            "Review power and sleep",
            "On AC power, compare Best performance with Balanced. Check temperatures and sustained clocks. Custom plans can hide the power mode selector.",
            "powersleep",
        ),
        (
            "Check memory speed and channels",
            "Compare Task Manager → Performance → Memory with your kit and board specifications. Check paired slots against the manual. XMP and EXPO are firmware overclock profiles. Check compatibility, stability and warranty before using them.",
            "Taskmgr.exe",
        ),
        (
            "Find memory pressure",
            "Open Memory and sort by Commit. Repeated hard faults during slowdowns matter more than free RAM alone. Close inactive apps normally. Leave the page file system-managed for ordinary workloads.",
            "resmon.exe",
        ),
        (
            "Inspect CPU contention",
            "In the CPU tab, sort by Average CPU during a repeatable workload. Pause optional launchers, indexing or sync in the owning app. Avoid changing system process priorities.",
            "resmon.exe",
        ),
        (
            "Check battery and background use",
            "Review battery usage by app on supported laptops. Limit unnecessary background activity. Delayed notification delivery is possible.",
            "batterysaver",
        ),
        (
            "Advanced power options",
            "Inspect sleep, cooling and processor policy on the active plan. Avoid forcing 100% minimum CPU state, especially on laptops.",
            "powercfg.cpl",
        ),
    ],
    "Graphics": [
        (
            "Windowed game optimisations",
            "On Windows 11, test flip presentation for compatible DX10/11 borderless games under Graphics. Restart the game, then compare frame times.",
            "display-advancedgraphics",
        ),
        (
            "Hardware-accelerated GPU scheduling",
            "Under default graphics settings, compare both states on supported drivers. Restart after switching. Check capture and overlay compatibility.",
            "display-advancedgraphics",
        ),
        (
            "Check refresh rate",
            "Select the intended display and confirm its refresh rate. Higher rates may increase energy use. Check the cable and monitor if a mode is missing.",
            "display-advanced",
        ),
        (
            "Review game capture quality",
            "Keep recording if needed. Reduce capture length, frame rate or quality to reduce encoder load and disk writes.",
            "gaming-gamedvr",
        ),
        (
            "Frame pacing and thermals",
            "In a game with a frame limiter, test a sustainable cap and replay a busy scene. Compare frame times, noise, input feel and GPU utilisation. A lower cap trades peak FPS for headroom.",
            "",
        ),
        (
            "Graphics driver checks",
            "Check your GPU vendor’s stable driver release notes for your specific issue. Compare the same game after shaders have warmed up. Avoid generic driver updater tools.",
            "devmgmt.msc",
        ),
    ],
    "Apps": [
        (
            "Discord game overlay",
            "User Settings → Overlay. Turn off the overlay only for affected games and retest. You lose in-game controls.",
            "",
        ),
        (
            "Discord stream acceleration",
            "User Settings → Voice & Video → Video. Test Hardware Acceleration for call or streaming lag. This is separate from desktop rendering. Check CPU load and dropped frames.",
            "",
        ),
        (
            "Spotify at sign-in",
            "Settings → Startup and Windows behavior. Choose No for opening Spotify automatically. Check the tray after closing the main window.",
            "",
        ),
        (
            "Chrome Memory Saver",
            "Settings → Performance → Memory Saver → Balanced. Add important web apps to Always keep these sites active. Sleeping tabs may reload.",
            "",
        ),
        (
            "Edge sleeping tabs",
            "Settings → System and performance → Performance. Enable sleeping tabs, exclude critical sites and use Shift + Esc to locate expensive extensions.",
            "",
        ),
        (
            "Edge background activity",
            "Under System and performance, review Startup boost and continuing to run extensions after close. Disabling these trades faster launch and background notifications for less idle use.",
            "",
        ),
        (
            "Steam game recording",
            "Steam → Settings → Game Recording. Choose on-demand recording or reduce quality and buffer length. Verify your highlights still work.",
            "",
        ),
        (
            "Steam per-game overlay",
            "Library → game → Properties → General. Disable the overlay for a problematic title. Some purchases and invites depend on it.",
            "",
        ),
        (
            "Cloud sync during games",
            "In the OneDrive tray menu, pause syncing temporarily during disk-heavy play. Resume afterwards to protect work and prevent sync conflicts.",
            "",
        ),
        (
            "Background app permissions",
            "On Windows 11 open an app’s Advanced options and restrict background activity if supported. On Windows 10 use Privacy → Background apps. Notifications can arrive late.",
            "appsfeatures" if WIN11 else "privacy-backgroundapps",
        ),
    ],
    "Startup": [
        (
            "All startup sources",
            "Review machine-wide entries and packaged apps too. Task Manager → Startup apps shows estimated sign-in impact. The switches below cover only current-user Run entries.",
            "startupapps",
        )
    ],
    "Windows": [
        (
            "System animation controls",
            "Reduce animation effects or transparency using the Windows accessibility page. Changes affect appearance, not game FPS.",
            "easeofaccess-visualeffects" if WIN11 else "easeofaccess-display",
        ),
        (
            "Quiet notifications",
            "Limit banners and sounds from apps that interrupt full-screen work. Leave important alerts enabled.",
            "notifications",
        ),
        (
            "Search indexing scope",
            "Review indexed folders. Exclude high-churn build output or caches only if you do not rely on instant search there.",
            "search-windows",
        ),
    ],
    "Privacy": [
        (
            "Diagnostic data",
            "Review optional diagnostic data and feedback. Required collection varies by edition and organisation policy.",
            "privacy-feedback",
        ),
        (
            "App permissions",
            "Review individual app exceptions first. Per-account permissions do not cover every desktop application.",
            "privacy",
        ),
        (
            "Location services",
            "Check which apps actually need location, including maps and automatic time zone. Prefer targeted exceptions.",
            "privacy-location",
        ),
    ],
    "Storage": [
        (
            "Temporary files",
            "Review every selection in Temporary files, especially Downloads and previous Windows installations. Removal can prevent a rollback.",
            "storagesense",
        ),
        (
            "Storage Sense",
            "Configure automatic cleanup. Review Recycle Bin, Downloads and cloud file retention before enabling it.",
            "storagepolicies",
        ),
        (
            "Optimise drives",
            "Check media type, last optimisation and schedule. Use Windows maintenance appropriate to each drive. Avoid repeated manual SSD defragmentation.",
            "dfrgui.exe",
        ),
        (
            "Find heavy writers",
            "Open Disk, sort by Write and check the paths being touched. Pause optional downloads or sync during intensive workloads.",
            "resmon.exe",
        ),
        (
            "App sizes",
            "Sort installed apps by size. Back up saves and project data before uninstalling large unused titles.",
            "appsfeatures",
        ),
    ],
    "Network": [
        (
            "Limit update traffic",
            "Delivery Optimisation → Advanced options. Set download limits for automatic transfers if updates disrupt calls or games. Manual downloads may ignore them.",
            "delivery-optimization",
        ),
        (
            "Review peer uploads",
            "Restrict update sharing to the local network or disable peer downloads on a capped connection. This can increase repeat internet downloads across PCs.",
            "delivery-optimization",
        ),
        (
            "Find bandwidth users",
            "Open Network and sort by Total. Pause competing game downloads, backups or streaming before blaming latency on DNS.",
            "resmon.exe",
        ),
        (
            "Metered connections",
            "Review data use by app. On a capped plan, consider a metered connection. Some updates and synchronisation may be delayed.",
            "datausage",
        ),
        (
            "Check wireless congestion",
            "Compare Ethernet with Wi-Fi on the same workload. Try a nearby 5 or 6 GHz access point if supported. Long distances and walls can make lower frequencies more reliable.",
            "network-status",
        ),
    ],
    "Debloat": [
        (
            "Installed apps",
            "Use Windows to manage traditional desktop programs and apps outside the optional package list. Back up application data before removal.",
            "appsfeatures",
        )
    ],
}

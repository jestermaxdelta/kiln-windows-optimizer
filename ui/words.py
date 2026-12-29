"""Plain English for engine settings: a title, what it does and what it costs.

Settings from the catalogue already explain themselves. This file covers the machine, power, network
adapter and driver settings, whose engine text is written for developers.
"""

import oem


class Note(str):
    """A tip or a limit. It is shown, but never called a cost."""


EVIDENCE = {
    "documented feature": "Documented by Microsoft",
    "undocumented API": "Works, but not documented",
    "mechanism": "Makes sense, gain not measured",
    "unproven": "No proof that it helps",
    "driver": "Driver option, depends on the game",
    "preference": "Personal preference",
}
TIERS = {
    "core": "Recommended",
    "max": "Situational",
    "experimental": "Experimental",
    "preference": "Preference",
    "manual": "Manual",
}
TIER_HELP = {
    "core": "Safe for this PC and worth having. These start ticked.",
    "max": "Can help, but costs heat, power or a feature. Ticked by Maximum performance.",
    "experimental": "Worth testing one at a time. Nobody has shown a reliable gain.",
    "preference": "Changes how Windows looks or behaves. Not a speed tweak.",
    "manual": "Can break something you use. Opened and applied one at a time.",
}

# How sure Kiln is depends on the control, never on the value it has now or the page that shows it.
REPAIR = "Repair: puts back the Windows default"
UNMEASURED = "Windows setting, gain not measured"
REPAIRS = {"stack:tcp", "stack:rss", "hklm:repair-paging"}
MEANT_FOR_SPEED = {  # The engine calls these preferences. People change them to make the PC quicker.
    "AutoGameModeEnabled", "HistoricalCaptureEnabled", "AppCaptureEnabled", "extra:gaming-gamedvr-store-off", "EnableTransparency",
    "MinAnimate", "TaskbarAnimations", "MenuShowDelay", "extra:apps-restart-on-signin-off", "DiscordFalse", "DiscordTrue", "SpotifyFalse",
    "SpotifyTrue",
}  # fmt: skip


def evidence(setting):
    if setting.id in REPAIRS:
        return REPAIR
    kind = setting.evidence[0]
    if kind == "preference" and (
        setting.mode == "plan" or setting.mode == "power" and setting.where[1] in ("epp", "min") or setting.id in MEANT_FOR_SPEED
        or setting.id.startswith("shell:")
    ):  # fmt: skip
        return UNMEASURED
    return EVIDENCE.get(kind, kind)


# id: (title, what it does, what it costs). A Note is a tip instead of a cost.
SETTINGS = {
    "dx:windowed": (
        "Optimize games that run in a window",
        "Gives older DirectX 10 and 11 games in a window the faster path that newer games already use.",
        "A few games or overlays may misbehave. You can turn it off per game in Windows.",
    ),
    "dx:windowed-vrr": (
        "Optimize windowed games and allow variable refresh",
        "Gives windowed DirectX 10 and 11 games the faster path and lets the screen follow their frame rate.",
        "A few games or overlays may misbehave. You can turn it off per game in Windows.",
    ),
    "shell:StartupDelayInMSec": (
        "Start your sign-in apps straight away",
        "Windows waits a few seconds before it opens your startup apps. This removes the wait.",
        "Everything opens at once, so signing in can feel slower.",
    ),
    "shell:WaitForIdleState": (
        "Do not wait for a quiet moment at sign-in",
        "Windows holds startup apps back until the PC is idle. This stops that.",
        "Apps compete with each other while you sign in.",
    ),
    "shell:ShouldPrelaunchFileExplorer": (
        "Do not keep File Explorer loaded",
        "Saves a little memory by not preparing a hidden File Explorer window.",
        "The first folder you open takes longer.",
    ),
    "overlay:ac": (
        "Best performance while plugged in",
        "Sets the Windows power mode to Best performance when the PC has mains power.",
        "More heat and fan noise. Windows then stops saving power for background apps, so Game Boost slows them less.",
    ),
    "hklm:fastboot": (
        "Turn off Fast Startup",
        "Makes Shut down a real shutdown, which clears driver problems that survive a normal shutdown.",
        "Starting the PC takes longer.",
    ),
    "hklm:executive": (
        "Keep Windows core code in memory",
        "Stops Windows from moving parts of itself to disk.",
        "Uses memory your games could have. No gain has been measured.",
    ),
    "hklm:timer": (
        "Let one app speed up the timer for all apps",
        "Brings back the old behavior where a precise timer request from one app affects every app.",
        "The PC uses more power when idle.",
    ),
    "hklm:prefer4": (
        "Prefer IPv4 over IPv6",
        "Helps only when your provider's IPv6 route is broken. IPv6 stays on.",
        Note("Nothing to gain on a healthy connection."),
    ),
    "hklm:split": (
        "Group more Windows services together",
        "Runs several services in one process, which saves memory on a PC with little of it.",
        "If one service crashes, the others in its group stop too.",
    ),
    "hklm:power": (
        "Do not slow down background apps",
        "Turns off Windows' power saving mode for background work, for the whole PC.",
        "Works against Game Boost, which uses that same mode to slow your background apps. More heat, and background apps compete harder with your game.",
    ),
    "hklm:presence": (
        "Keep full speed when you walk away",
        "Stops Windows from slowing down when it thinks nobody is there. Useful for long unattended jobs.",
        "Higher idle power.",
    ),
    "hklm:mmcss": (
        "Leave less CPU time for background work",
        "Lowers the CPU share Windows keeps free for other work while audio or a game has priority, from 20% to 10%.",
        "Audio and streaming can crackle.",
    ),
    "hklm:throttle": (
        "Do not limit network traffic during audio and video",
        "Windows slows network processing while media plays. This removes that limit.",
        "More CPU use and possible audio glitches.",
    ),
    "hklm:mpo": (
        "Turn off display overlay planes",
        "Can stop flicker on PCs whose screens run at different refresh rates.",
        "It can raise power use. Only worth a try when you see flicker.",
    ),
    "hklm:hags": (
        "Turn on hardware GPU scheduling",
        "Lets the graphics card manage its own memory queue. Frame generation needs it.",
        Note("Average FPS stays about the same. Turn it back off if games stutter."),
    ),
    "hklm:maintenance": (
        "Turn off automatic maintenance",
        "Stops the updates, scans and drive care Windows runs when the PC is idle.",
        "That care then has to be done by hand.",
    ),
    "hklm:telemetry": (
        "Send only the required diagnostic data",
        "Asks Windows to stop sending optional usage data to Microsoft.",
        Note("A privacy choice. It does not make the PC faster."),
    ),
    "hklm:report": (
        "Turn off Windows error reports",
        "Stops Windows from collecting and sending crash reports.",
        "Crashes get harder to diagnose. It does not make the PC faster.",
    ),
    "hklm:background": (
        "Block Store apps in the background",
        "Stops every Store app from doing anything while it is closed.",
        "Mail, alarms and notifications from those apps can stop.",
    ),
    "hklm:DODownloadMode": (
        "Do not share Windows updates with other PCs",
        "Stops this PC from uploading update files to others. Helps on a slow connection.",
        "Several PCs at home each download their own copy.",
    ),
    "hklm:DOPercentageMaxBackgroundBandwidth": (
        "Limit background updates to a quarter of your connection",
        "Keeps update downloads from filling a slow connection while you play.",
        "Updates take longer to arrive.",
    ),
    "hibernate:off": (
        "Turn off hibernation",
        "Removes the hibernation file, which frees several GB on the Windows drive.",
        "Hibernate and Fast Startup go away. A laptop that runs flat in sleep loses open work.",
    ),
    "ntfs:lastaccess": (
        "Do not record when files were last opened",
        "Saves a small write each time a file is read.",
        "Some backup and archive tools rely on that date.",
    ),
    "tcp:restricted": (
        "Limit how far downloads can grow",
        "Can lower delay while something downloads on a connection with a poor router.",
        "Can make downloads much slower. A router with smart queue management works better.",
    ),
    "stack:tcp": (
        "Let Windows size the download window again",
        "Restores the normal setting, so one download can use a fast connection fully.",
        Note("It affects downloads, not the traffic most games use."),
    ),
    "stack:rss": (
        "Spread network work over several CPU cores",
        "Turns receive-side scaling back on, the Windows default.",
        Note("Only undo it if your network adapter has trouble with it."),
    ),
    "hklm:repair-paging": (
        "Let Windows move idle core code to disk again",
        "Removes a test setting that keeps Windows' own code in memory. That gives memory back on a PC with little of it.",
        Note("Keep the setting if you record detailed performance traces of Windows."),
    ),
    "service:SysMain": (
        "Turn off SysMain",
        "Windows uses this service to load apps you often open ahead of time. Only worth a test when it keeps a hard disk busy.",
        "Apps can start slower. Leave it on when the PC has little memory.",
    ),
    "extra:apps-restart-on-signin-off": (
        "Stop reopening apps after sign-in",
        "Windows no longer starts the apps that were open before a restart, so signing in has less to do.",
        "You open your apps yourself after a restart.",
    ),
    "extra:gaming-gamedvr-store-off": (
        "Turn off the second Game Bar recording switch",
        "Windows keeps two switches for game recording. Some games only look at this one.",
        "Game Bar clips stop working.",
    ),
    "AppCaptureEnabled": (
        "Turn off Game Bar recording",
        "Stops Windows from recording games. Choose this if you record with another app.",
        "Game Bar clip shortcuts stop working.",
    ),
    "HistoricalCaptureEnabled": (
        "Stop recording in the background",
        "Windows is recording your games all the time so you can save the last moments. This stops it.",
        "You can no longer save what just happened.",
    ),
    "AutoGameModeEnabled": (
        "Turn on Game Mode",
        "Windows holds back updates and background work while you play.",
        Note("The gain is usually small."),
    ),
    "extra:windows-aero-peek-off": (
        "Turn off desktop Peek",
        "Windows no longer fades your open windows when you point at the corner of the taskbar.",
        "You lose the quick look at the desktop.",
    ),
    "extra:privacy-typing-insights-off": (
        "Do not send typing data",
        "Turns off “Improve inking and typing” for your account.",
        Note("A privacy choice. It does not make the PC faster."),
    ),
    "mma:MemoryCompression": (
        "Turn off memory compression",
        "Windows squeezes idle memory instead of writing it to disk. Turning it off saves a little CPU time.",
        "When memory fills up, games can stutter or crash sooner. The less RAM, the bigger the risk.",
    ),
    "mma:PageCombining": (
        "Do not merge identical memory pages",
        "Stops a small background job that finds duplicate memory.",
        "Uses slightly more memory.",
    ),
}
PREFIXES = {
    "hklm:pstate-": (
        "Hold the NVIDIA card at full clock",
        "Stops the graphics card from slowing down when it has little to do.",
        "The card runs hot and draws full power all day, also on the desktop.",
    ),
    "hklm:ulps-": (
        "Turn off AMD ultra low power mode",
        "Keeps a second AMD card awake.",
        "Higher idle power. It only matters with two AMD cards.",
    ),
    "bcd:": (
        "Turn off dynamic tick",
        "Makes the Windows timer tick all the time, a boot option meant for debugging.",
        "Higher idle power. No gain has been measured.",
    ),
}
INDEX = {
    "parking": ("Keep all CPU cores awake", "Stops Windows from parking cores that have nothing to do."),
    "parking1": ("Keep the second group of cores awake", "The same, for CPUs with two kinds of cores."),
    "idle": ("Never let the CPU rest", "Turns off the CPU's idle states. The CPU runs hot all the time."),
    "boost": ("Boost the CPU more eagerly", "Asks for the highest boost clocks sooner."),
    "aspm": ("Keep PCI Express links awake", "Stops power saving on the links to the graphics card and SSD."),
    "usb": ("Keep USB devices awake", "Stops Windows from suspending idle USB devices."),
}
INDEX_COST = "More heat and power, also when idle. Only while plugged in. No FPS gain measured."
USB_COST = "The PC and its USB devices use more power. Microsoft advises leaving this on. Only worth a try when a device keeps dropping out."

OFFLOAD = "Makes the CPU do work the network adapter normally does. Some people report lower delay."
OFFLOAD_COST = "More CPU use and slower downloads. Test one at a time."
SLEEPY = "Keeps the network adapter fully awake."
SLEEPY_COST = "Uses a little more power."
WAKE = "Stops other devices from waking this PC over the network."
WAKE_COST = "Remote wake-up no longer works."
NIC = {
    "*InterruptModeration": ("Handle every network packet at once", "The adapter normally groups packets to save CPU time. This turns grouping off.", OFFLOAD_COST),
    "*RSS": ("Handle network traffic on one CPU core", "Stops spreading network work over several cores.", OFFLOAD_COST),
    "*LsoV2IPv4": ("Split large sends on the CPU (IPv4)", OFFLOAD, OFFLOAD_COST),
    "*LsoV2IPv6": ("Split large sends on the CPU (IPv6)", OFFLOAD, OFFLOAD_COST),
    "*TCPChecksumOffloadIPv4": ("Check TCP packets on the CPU (IPv4)", OFFLOAD, OFFLOAD_COST),
    "*TCPChecksumOffloadIPv6": ("Check TCP packets on the CPU (IPv6)", OFFLOAD, OFFLOAD_COST),
    "*UDPChecksumOffloadIPv4": ("Check UDP packets on the CPU (IPv4)", OFFLOAD, OFFLOAD_COST),
    "*UDPChecksumOffloadIPv6": ("Check UDP packets on the CPU (IPv6)", OFFLOAD, OFFLOAD_COST),
    "*IPChecksumOffloadIPv4": ("Check IPv4 headers on the CPU", OFFLOAD, OFFLOAD_COST),
    "*ReceiveBuffers": ("Use the largest receive buffer", "Gives the adapter more room for incoming packets, so bursts are not dropped.", "Uses more memory and can add delay."),
    "*TransmitBuffers": ("Use the largest send buffer", "Gives the adapter more room for outgoing packets.", "Uses more memory and can add delay."),
    "*EEE": ("Turn off Energy Efficient Ethernet", "Stops the network link from napping between packets. Fixes dropouts on some routers.", SLEEPY_COST),
    "*WakeOnMagicPacket": ("Turn off Wake-on-LAN", WAKE, WAKE_COST),
    "*WakeOnPattern": ("Turn off wake on network traffic", WAKE, WAKE_COST),
    "S5WakeOnLan": ("Turn off wake from shutdown", WAKE, WAKE_COST),
}  # fmt: skip

DRIVER = {
    "cache": ("Shader cache size", "More room for compiled shaders. Helps when you play many games and see stutter return.", "Takes that much space on the Windows drive."),
    "limit": ("Frame rate limit for every game", "Caps frames to cut heat and noise and leave the card some headroom.", "Lower peak FPS. Do not combine it with a limiter inside the game."),
    "background": ("Limit the frame rate when you step away", "The driver slows a game down after you have not touched the PC for a while. It does not react to switching windows.", "Watching a replay or a cutscene can look choppy."),
    "power": ("Graphics card power mode", "Prefer maximum performance keeps clocks high while a game runs.", "More heat, noise and power. No FPS gain measured."),
    "texture": ("Texture quality", "Performance modes trade sharpness for a little speed.", "Distant surfaces can shimmer."),
    "refresh": ("Refresh rate games may use", "Highest available lets games use the full refresh rate of your screen.", Note("The cable and the screen must support it.")),
    "threads": ("OpenGL threading", "Only for OpenGL games. The driver usually picks well.", "Some older games stutter when it is forced."),
    "vsync": ("Vertical sync", "Application controlled lets each game decide.", "Forced on adds delay. Off can show tearing."),
}  # fmt: skip

BLOCKED = {
    "This setting changed during review. Refresh and try again.": "Something changed it while you were looking, so Kiln left it alone. Check again to see the new value.",
    "Already set.": "",
    "Already effective or faster.": "",
    "Already effective or inherited.": "",
    "Already disabled.": "",
    "Hardware or workload requirement not confirmed.": "Not needed on this PC, or not supported by it.",
    "Requires confirmed hardware or workload support.": "Not needed on this PC, or not supported by it.",
    "No recognized preference in this version.": "The app is not installed, or this version stores the setting elsewhere.",
    "Windows now handles approval differently than Kiln said. The administrator part was not started.": "Windows started to handle approval differently while Kiln was working, so it did not start this one. Go through the plan again if you still want it.",
    "Existing policy or management status prevents edits.": "A policy already controls this, so Kiln leaves it alone.",
    "Requires Balanced on AC power.": "Only works with the Balanced power plan while the PC is plugged in.",
    "Windows does not expose the chosen AC power mode.": "This version of Windows does not say which power mode is on.",
    "No explicit request to restart apps.": "Windows is not set to reopen your apps.",
    "No explicit kernel paging override to repair.": "",
    "Per-user service. Review the owning app instead of editing a temporary instance.": "Windows makes a fresh copy of this service for every user, so a change would not last. Turn it off in the app it belongs to.",
    "Exact delayed-start restore requires registry writes that administrators may lack.": "Windows may refuse to put this one back exactly, so Kiln does not offer it.",
    "Dependencies cannot be restored individually.": "Other parts of Windows depend on this one, and Kiln could not undo it cleanly.",
    "Keep on for low memory unless busy on a hard drive.": "Leave it on. It helps a PC with this much memory.",
    "RSS experiment requires a wired link at 1 Gbps or below.": "Only makes sense on a cable at 1 Gbps or slower.",
    "Machine state changed during review.": "Something changed it while you were looking, so Kiln left it alone. Check again to see the new value.",
    "The display device moved. Rescan before changing it.": "The graphics card moved to another slot since the check. Press Check again on Home.",
    "The display driver changed since review.": "The graphics driver was updated since the check. Press Check again on Home.",
    "Adapter or driver changed.": "The network adapter or its driver changed since the check. Press Check again on Home.",
    "Supported range changed.": "The network driver now offers other values. Press Check again on Home.",
    "The driver changed since review.": "The graphics driver was updated since the check. Press Check again on Home.",
    "Power source changed. Review again while plugged in.": "The PC is on battery now. Plug it in and try again.",
    "Choice changed. Review again.": "Something changed it while you were looking, so Kiln left it alone. Check again to see the new value.",
    "No explicit background capture request.": "Background recording is not on.",
    "Default unknown.": "Windows has not stored a value, so Kiln cannot tell what it is now.",
    "Windows default. No evidence that Game Mode is off.": "Game Mode is on by default.",
    "Preserve existing IPv6 policy.": "This PC already has its own IPv6 setting, so Kiln leaves it alone.",
    "Leave default hardware scheduling alone.": "Your driver already decides this.",
    "Power source, driver or available disk space prevents this choice.": "Needs mains power, more free disk space or a different driver.",
}
LEFT_OUT = {
    "Defender scan scheduling": "Moving or delaying virus scans can mean they never run. Only worth a look if a scan really slows you down.",
    "Security removal": "Kiln never touches Defender, Windows Update, SmartScreen, UAC, encryption or CPU protections. The risk is real and the gain is small.",
    "Forced MSI mode": "Current drivers already pick the right interrupt mode. Forcing it showed no gain.",
    "High game or service priority": "Raising a game's priority can starve audio and input. Nobody has shown a repeatable gain.",
    "SystemResponsiveness 0": "Windows treats anything below 10 as 20, so the popular value 0 does the opposite of what is promised.",
    "MMCSS GPU and SFIO priorities": "Windows does not use these two values.",
    "Platform clock and platform tick": "Boot options for debugging. They can make timing worse.",
    "Disable prefetch or the pagefile": "Apps start slower, and games crash when memory runs out.",
    "Global Resizable BAR": "Some games get slower. Use a profile for one game and compare.",
    "Native NVMe override": "An unsupported driver switch that can stop Windows from starting.",
    "Core parking on X3D": "Upsets how Windows places games on the cores with the large cache.",
    "Global network resets": "Would wipe settings that belong to other adapters.",
    "Mouse queues and IRQ priorities": "No reliable gain, and small queues can drop mouse input.",
    "QoS reserved bandwidth": "The 20% is a limit for special traffic, not bandwidth you lose.",
    "TaskbarDa": "Windows can protect this value. Use Taskbar settings to hide Widgets.",
    "Blanket vendor service matches": "Letters like “hp” also appear in the names of Windows services. Kiln matches HP and Intel as whole words and locks the ones this PC needs.",
    "LargeSystemCache": "A server setting that pushes your apps out of memory.",
    "Global Win32PrioritySeparation 38": "Windows already behaves this way on a desktop PC.",
    "Disable IPv6": "Can break Windows networking. Prefer IPv4 if a route is broken.",
    "Security-sensitive optional components": "Kiln leaves sign-in, filtering and file sharing protections alone.",
}


ADVICE = {  # Engine advice by topic: title, text, where to go
    "background": ("Little memory: check what runs in the background", "See which apps use the most memory, then close or restrict the ones you do not need.", "Apps", "running"),
    "storage": ("Windows runs from a hard disk", "An SSD makes sign-in and app launches much quicker.", "", ""),
    "delivery": ("Slow network link", "If updates get in the way of games, limit them in Tweaks, Network.", "Tweaks", "network"),
    "startup": ("Game launchers start with Windows", "They can wait until you open them.", "Apps", "startup"),
    "restart": ("Windows reopens your apps after a restart", "Handy for work, but it makes signing in slower. You can switch it off in Tweaks, Apps.", "Tweaks", "apps"),
}


US = (  # The engine's own texts use British spelling. The interface uses the spelling Windows uses in English (US).
    ("isation", "ization"), ("Optimis", "Optimiz"), ("optimis", "optimiz"), ("minimis", "minimiz"), ("maximis", "maximiz"),
    ("prioritis", "prioritiz"), ("rganis", "rganiz"), ("utilis", "utiliz"), ("synchronis", "synchroniz"), ("personalis", "personaliz"),
    ("recognis", "recogniz"), ("labelled", "labeled"), ("centre", "center"), ("colour", "color"), ("behaviour", "behavior"),
    ("favour", "favor"), ("licence", "license"),
)  # fmt: skip
POWER = {
    "CPU energy preference": ("CPU speed or saving", "Tells the CPU what to aim for. 0 is full speed, 100 is saving power.", "Lower values mean more heat and power use."),
    "Minimum CPU state": ("Lowest CPU speed", "How far the CPU may slow down when there is little to do.", "A high value uses more power while the PC is idle. No FPS gain measured."),
    "Maximum CPU state": ("Highest CPU speed", "The most speed the CPU may use. 100% is the Windows default.", "Below 100% the CPU is slower, because boost usually turns off too. At 100% it can run hotter."),
    "Turn off display after": ("Turn off the screen after", "How long the PC waits before it turns the screen off.", Note("The PC keeps working while the screen is off.")),
    "Sleep after": ("Sleep after", "How long the PC waits before it goes to sleep.", "Downloads and other background work pause during sleep."),
}  # fmt: skip


def plain(text):
    """An engine text in the interface's own voice: US spelling, and "Turn off" where the engine says "Disable"."""
    text = str(text)
    for old, new in US:
        text = text.replace(old, new)
    return "Turn off " + text[8:] if text.startswith("Disable ") else text


def explain(setting):
    """Title, what it does and what it costs for one engine setting."""
    key = setting.id
    if key in SETTINGS:
        return SETTINGS[key]
    for prefix, words in PREFIXES.items():
        if key.startswith(prefix):
            return words
    mode = setting.mode
    if mode == "index":
        title, what = INDEX[setting.key]
        return title, what, USB_COST if setting.key == "usb" else INDEX_COST
    if mode == "driver":
        title, what, cost = DRIVER.get(setting.key, (setting.title.split(" · ")[-1], *halves(setting.why)))
        return title, what, cost
    if mode == "nic":
        name = key.split(":", 2)[2]
        title, what, cost = NIC.get(
            name,
            (setting.title, WAKE, WAKE_COST) if "ake" in name or "PME" in name or "WoL" in name
            else ("Turn off adapter power saving: " + name.lstrip("*"), SLEEPY, SLEEPY_COST),
        )  # fmt: skip
        return title, what, cost
    if mode == "service":
        name, title = key.partition(":")[2], "Turn off " + setting.title.removeprefix("Disable ")
        if name in oem.KNOWN:
            return title, *oem.KNOWN[name]
        if name.startswith("oem-"):
            about = getattr(setting, "about", "")
            return title, oem.UNKNOWN + "." + (f" Its maker says: “{about.rstrip('.')}.”" if about else ""), oem.RISK
        cost = XBOX.get(name) or setting.cost.replace(" Changes next start only. No FPS gain measured.", "")
        return title, "Keeps this Windows service from starting. Little to gain unless it is busy.", cost
    if mode == "feature":
        cost = setting.cost.replace(" Check dependencies before proceeding.", "")
        return ("Turn off " + setting.title.removeprefix("Disable ").replace("-", " "),
                "Turns off an optional Windows feature.", cost)  # fmt: skip
    if mode == "power":
        name = setting.title.split(" · ")[0]
        return POWER.get(name) or (plain(name), *halves(setting.why))
    if mode == "startup":
        return setting.title, "Starts when you sign in.", ""
    what, cost = halves(setting.why)
    return plain(setting.title), what, LOOKS.get(key) or (Note(cost) if cost and key in TIPS else cost)


LOOKS = {  # Catalogue settings whose only cost is how Windows looks. The engine does not say so.
    "EnableTransparency": "The taskbar and Start lose their see-through look.",
    "MenuShowDelay": "A menu can open when you only pass over it.",
    "MinAnimate": "Windows appear and vanish without the short animation.",
    "TaskbarAnimations": "The taskbar no longer slides or fades.",
}


TIPS = {  # Catalogue texts whose second sentence is a tip or a limit, not something you lose.
    "DragFullWindows", "Enabled", "ShowTaskViewButton", "SilentInstalledAppsEnabled", "TailoredExperiencesWithDiagnosticDataEnabled", "TaskbarDa",
    "extra:apps-oem-preinstalled-offers-off", "extra:apps-preinstalled-offers-off", "extra:focus-feedback-prompts-off",
    "extra:focus-win11-start-promotions-off", "extra:gaming-gamebar-controller-off", "extra:gaming-gamebar-tips-off",
    "extra:input-filter-keys-shortcut", "extra:input-sticky-keys-shortcut", "extra:input-toggle-keys-shortcut",
    "extra:windows-alttab-windows-only", "extra:windows-listview-alpha-select-off", "extra:windows-search-highlights-off",
    "extra:windows-show-file-extensions", "extra:windows-taskbar-search-hide", "extra:windows-win11-snap-hover-off",
    "extra:windows-win11-snap-top-bar-off",
}  # fmt: skip
XBOX = {
    "XblAuthManager": "You may be signed out of Xbox. Game Pass games, Minecraft and Xbox friends can stop working.",
    "XblGameSave": "Cloud saves stop syncing for Xbox and Game Pass games. You could lose progress when you switch PC.",
    "XboxNetApiSvc": "Xbox multiplayer, party chat and invites can stop working.",
    "XboxGipSvc": "Xbox controllers, headsets and the wireless adapter can stop working.",
}


def caution(cost):
    """The line about what a setting costs. A tip is not called a cost."""
    return f"\n{'Note' if isinstance(cost, Note) else 'Cost'}: {cost}" if cost else ""


def halves(text):
    """The first sentence says what a catalogue setting does. The rest says what to watch for."""
    first, dot, rest = plain(text).partition(". ")
    return first + (dot.strip() if dot else ""), rest


REFUSED = (  # Part of the engine's reason: what happened, and what to do next.
    ("Interrupted change", "Windows stopped halfway through this change. Press Undo again to finish putting it back."),
    ("2.3.1 changed", "Kiln 2.3.1 changed every network profile but saved only one of them, so an exact undo is not possible. The Windows default is Normal. If Home says your download speed is limited, its Fix button sets that."),
    ("no longer supports the original", "A newer network driver no longer offers the old value. Pick the closest one in the adapter's own properties in Device Manager."),
    ("Game Boost is using", "Game Boost is using the power mode right now. Stop the boost, then press Undo again."),
    ("Adapter changed during restore", "The network adapter changed while Kiln was working. Press Undo again."),
    ("Adapter or driver changed", "The network adapter this was set on is gone or was replaced. Connect it again, then press Undo."),
    ("display device moved", "The graphics card this was set on moved or was replaced. If it is back in its old slot, press Undo again."),
    ("Restore newer changes", "You changed this setting again later. Undo the newer change first, then this one."),
    ("Another change", "You changed this setting again later. Undo the newer change first, then this one."),
    ("session still differs", "The old value is saved again, but Windows may not be using it yet. Press Undo to finish. If that does not help, sign out and back in, then press Undo once more."),
    ("desktop preference", "The old value is saved again, but Windows did not start using it. Press Undo again. If that does not help, sign out and back in, then press Undo once more."),
    ("Windows preference did not change", "The old value is saved again, but Windows did not start using it. Press Undo again. If that does not help, sign out and back in, then press Undo once more."),
    ("outside this edit", "Another program or Windows changed it since, so Kiln left the newer value alone. If you want the old value, set it by hand, then press Check again."),
    ("changed before restore", "Another program or Windows changed it since, so Kiln left the newer value alone. Set it by hand if you want the old value back."),
    ("changed before the write", "The value changed while Kiln was working. Press Undo again."),
    ("is inactive", "This belongs to another power plan. Switch back to that plan in Tweaks, Power & CPU, then undo it."),
    ("packaged Kiln.exe", "This needs the packaged Kiln.exe. Open that one and undo it there."),
    ("approval differently", "Windows now handles approval differently than a moment ago, so Kiln did not start it. Press Undo again and read what Windows will do."),
    ("Administrator", "Windows did not give Kiln permission. Press Undo again, and approve it if Windows asks."),
    ("cancel", "The Windows prompt was closed. Press Undo again and approve it."),
    ("launch command changed", "This app was removed or updated, so its startup entry is gone. There is nothing left to undo."),
    ("protected history entry", "Kiln has no protected record of the old value, so it will not guess. Press Check again. If the change turns out to be on, set it by hand."),
    ("Requires Balanced", "Switch to the Balanced power plan with the PC plugged in, then undo it."),
    ("driver changed", "The graphics driver was updated since, and its settings may have been reset. Check the value in the NVIDIA or AMD app."),
    ("Reconnect the original", "Connect the network adapter this was set on, then press Undo again."),
    ("unavailable", "This setting is not available on the PC right now. Reconnect the device or reopen the app, then press Undo again."),
)


def refused(reason):
    """Why an undo did not happen and what the person can do about it."""
    reason = str(reason)
    return next((text for part, text in REFUSED if part.casefold() in reason.casefold()), f"{reason} Restart the PC and press Undo again. If it still fails, set it by hand.".strip())


def approval(state, button, many=False):
    """Before the button: what Windows does when an administrator change starts. True for every state."""
    it, start = ("admin changes", "start") if many else ("admin change", "starts")
    return {
        "asks": "Windows will ask for your approval.",
        "silent": f"The {it} {start} as soon as you press {button}. This PC shows no Windows prompt first.",
        "refuses": f"Windows is set to refuse the {it} from this account, and it will not ask.",
    }.get(state, f"Windows may ask for your approval. If it does not, the {it} can start as soon as you press {button}.")


def retried(state):
    """NVIDIA settings only run as administrator when the driver refuses the normal way."""
    return {
        "asks": "Windows may ask for approval for the NVIDIA settings",
        "silent": "If the NVIDIA driver refuses, Kiln tries again as administrator, with no Windows prompt",
    }.get(state, "If the NVIDIA driver refuses, Kiln tries again as administrator")


def started(state):
    """The same, right after the button was pressed."""
    return {
        "asks": "Windows will ask for your approval.",
        "silent": "This PC shows no Windows prompt, so it has started.",
        "refuses": "Windows is set to refuse this from your account, and it will not ask.",
    }.get(state, "Windows may ask for your approval.")


def undone(message):
    """What is still left to do after a value went back."""
    message = str(message or "")
    return "Windows takes it back at the next restart." if "restart" in message.casefold() else plain(message)


def blocked(reason):
    """An empty answer means the setting is already where the plan would put it."""
    reason = str(reason)
    if reason in BLOCKED:
        return BLOCKED[reason]
    # Manual entries carry their warning after the reason. The page already shows that warning.
    return next((BLOCKED[k] for k in BLOCKED if reason.startswith(k)), reason)

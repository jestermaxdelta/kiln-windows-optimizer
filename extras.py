"""Additional reviewed, reversible per-user (HKCU) Windows tweaks for Kiln v2.

Pure definitions only: importing this module or calling ``settings(build)`` makes no
registry, filesystem or system changes. Every entry targets a direct HKCU user setting
(no HKLM, no Software\\Policies overrides, no boot/timer/driver/network-stack edits,
no security reductions and no destructive deletions) and is cleanly reversible through
``engine.Journal`` (restore prior value or delete the value if originally unset).
"""

from engine import CV, Setting, reg

# Windows version build gates used by settings(build).
# Reference: https://learn.microsoft.com/en-us/windows/release-health/release-information
# Reference: https://learn.microsoft.com/en-us/windows/release-health/windows11-release-information
WIN10_1903 = 18362
WIN10_2004 = 19041
WIN10_20H2 = 19042
WIN11 = 22000
WIN11_22H2 = 22621
WIN11_23H2 = 22631

# Suggested group metadata matching catalog.GROUPS for the two new groups.
EXTRA_GROUPS = {
    "Input": ("mouse-pointer-2", "Pointer feel, keyboard repeat, touchpad and shortcuts"),
    "Focus": ("moon", "Notifications, lock screen alerts and Windows prompts"),
}

EX = CV + r"\Explorer"
ADV = EX + r"\Advanced"
CD = CV + r"\ContentDeliveryManager"
DESK = r"Control Panel\Desktop"
DWM = r"Software\Microsoft\Windows\DWM"
CAP = CV + r"\CapabilityAccessManager\ConsentStore"
NOTIF = CV + r"\Notifications\Settings"
SEARCH = CV + r"\Search"
SEARCH_SETTINGS = CV + r"\SearchSettings"
GAMEBAR = r"Software\Microsoft\GameBar"
GAMEDVR = CV + r"\GameDVR"
CLIPBOARD = r"Software\Microsoft\Clipboard"
INPUT_PERS = r"Software\Microsoft\InputPersonalization"
CDP = CV + r"\CDP"
TOUCHPAD = CV + r"\PrecisionTouchPad"

NOTE_SIGN_OUT = "Sign out and back in if Windows does not refresh immediately."
NOTE_EXPLORER = "Restart File Explorer or sign out and back in to apply."
NOTE_APP_RESTART = "Reopen affected apps or sign out if the change does not take effect immediately."
NOTE_GAME_RESTART = "Restart running games for the updated gaming setting to apply."


def settings(build: int) -> list[Setting]:
    """Return build-gated direct HKCU registry Settings for the given Windows build."""
    items: list[Setting] = []

    def add(
        slug: str,
        group: str,
        title: str,
        why: str,
        effect: str,
        icon: str,
        key: str,
        name: str,
        data: int | str,
        note: str = NOTE_SIGN_OUT,
    ) -> None:
        kind = reg.REG_SZ if isinstance(data, str) else reg.REG_DWORD
        items.append(
            Setting(
                f"extra:{slug}",
                group,
                title,
                why,
                effect,
                icon,
                "registry",
                (key, name),
                [kind, data],
                note,
            )
        )

    # ------------------------------------------------------------------
    # Input: mouse feel, keyboard repeat, touchpad and shortcut guards
    # Sources:
    # - SystemParametersInfo (SPI_SETMOUSE, SPI_SETKEYBOARDSPEED, SPI_SETKEYBOARDDELAY):
    #   https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-systemparametersinfow
    # - Accessibility structures (STICKYKEYS, FILTERKEYS, TOGGLEKEYS):
    #   https://learn.microsoft.com/en-us/windows/win32/api/winuser/ns-winuser-stickykeys
    #   https://learn.microsoft.com/en-us/windows/win32/api/winuser/ns-winuser-filterkeys
    # - Precision Touchpad Accidental Activation Prevention (AAP):
    #   https://learn.microsoft.com/en-us/windows-hardware/design/component-guidelines/touchpad-tuning-guidelines
    # ------------------------------------------------------------------
    add(
        "input-mouse-acceleration-off",
        "Input",
        "Disable pointer acceleration",
        "Turn off Enhance pointer precision so cursor distance matches physical mouse movement. "
        "Small desks or touchpads can feel slower until you adjust pointer speed.",
        "Mouse",
        "mouse-pointer-2",
        r"Control Panel\Mouse",
        "MouseSpeed",
        "0",
    )
    add(
        "input-sticky-keys-shortcut",
        "Input",
        "Disable Sticky Keys shortcut",
        "Stop five rapid Shift presses from interrupting games or typing with the Sticky Keys "
        "prompt. Keeps your other accessibility preferences intact.",
        "Shortcut",
        "keyboard",
        r"Control Panel\Accessibility\StickyKeys",
        "Flags",
        "506",
    )
    add(
        "input-filter-keys-shortcut",
        "Input",
        "Disable Filter Keys shortcut",
        "Stop holding Right Shift for eight seconds from turning on Filter Keys. "
        "Keeps your other accessibility preferences intact.",
        "Shortcut",
        "keyboard",
        r"Control Panel\Accessibility\Keyboard Response",
        "Flags",
        "122",
    )
    add(
        "input-toggle-keys-shortcut",
        "Input",
        "Disable Toggle Keys shortcut",
        "Stop holding Num Lock for five seconds from enabling Toggle Keys beeps. "
        "Keeps your other accessibility preferences intact.",
        "Shortcut",
        "keyboard",
        r"Control Panel\Accessibility\ToggleKeys",
        "Flags",
        "58",
    )
    add(
        "input-keyboard-repeat-delay",
        "Input",
        "Use shortest key repeat delay",
        "Begin repeating held keys after roughly 250 ms for faster editing and cursor navigation. "
        "Brief key holds can produce extra characters.",
        "Typing",
        "keyboard",
        r"Control Panel\Keyboard",
        "KeyboardDelay",
        "0",
    )
    add(
        "input-keyboard-repeat-rate",
        "Input",
        "Set fastest key repeat rate",
        "Repeat held arrow and delete keys at the maximum Windows rate (~30 chars/sec). "
        "Overshooting while holding Backspace or arrow keys becomes easier.",
        "Typing",
        "keyboard",
        r"Control Panel\Keyboard",
        "KeyboardSpeed",
        "31",
    )
    add(
        "input-inactive-window-scroll-off",
        "Input",
        "Disable inactive window scrolling",
        "Send scroll-wheel input only to the focused window instead of whatever pane sits under "
        "the pointer. You must click a background window before scrolling it.",
        "Scrolling",
        "mouse-pointer-2",
        DESK,
        "MouseWheelRouting",
        0,
    )
    add(
        "input-touchpad-typing-delay-off",
        "Input",
        "Remove touchpad typing delay",
        "Set Precision Touchpad sensitivity to Most sensitive so cursor movement stays active "
        "while holding keyboard keys. Accidental palm brushes while typing are more likely.",
        "Touchpad",
        "laptop",
        TOUCHPAD,
        "AAPThreshold",
        0,
    )
    add(
        "input-touchpad-off-with-mouse",
        "Input",
        "Disable touchpad when mouse connects",
        "Turn off the built-in Precision Touchpad automatically while an external mouse is "
        "attached. Two-finger touchpad gestures stay unavailable until the mouse disconnects.",
        "Touchpad",
        "laptop",
        TOUCHPAD,
        "LeaveOnWithMouse",
        0,
    )
    add(
        "input-cursor-blink-off",
        "Input",
        "Stop text cursor blinking",
        "Keep the classic text caret steady instead of blinking. Locating the insertion point "
        "inside dense text can take a moment longer.",
        "Caret",
        "keyboard",
        DESK,
        "CursorBlinkRate",
        "-1",
    )

    # ------------------------------------------------------------------
    # Focus: notifications, lock screen alerts, feedback and promotions
    # Sources:
    # - Notifications and Do Not Disturb:
    #   https://support.microsoft.com/en-us/windows/notifications-and-do-not-disturb-in-windows-87e954ea-fed4-44a6-acc5-ec581ae39b85
    # - Privacy settings for recommendations and offers in Windows:
    #   https://support.microsoft.com/en-us/windows/privacy-settings-for-recommendations-offers-in-windows-11
    # ------------------------------------------------------------------
    add(
        "focus-toast-notifications-off",
        "Focus",
        "Turn off Windows notifications",
        "Suppress system and app toast banners across this account. Calendar reminders, chat "
        "alerts and app notices will not pop up.",
        "Alerts",
        "moon",
        CV + r"\PushNotifications",
        "ToastEnabled",
        0,
    )
    add(
        "focus-notification-sounds-off",
        "Focus",
        "Mute notification sounds",
        "Keep visual toast banners while silencing Windows notification chimes. Time-sensitive "
        "alerts are easier to miss when looking away from the screen.",
        "Audio",
        "audio-lines",
        NOTIF,
        "NOC_GLOBAL_SETTING_ALLOW_NOTIFICATION_SOUND",
        0,
    )
    add(
        "focus-lock-screen-toasts-off",
        "Focus",
        "Hide lock screen notifications",
        "Prevent app notification banners from appearing before you sign in. Incoming alerts "
        "remain hidden until the desktop is unlocked.",
        "Lock screen",
        "lock-keyhole",
        NOTIF,
        "NOC_GLOBAL_SETTING_ALLOW_TOASTS_ABOVE_LOCK",
        0,
    )
    add(
        "focus-lock-screen-calls-off",
        "Focus",
        "Hide lock screen calls and reminders",
        "Stop calendar reminders and VoIP call popups from showing on the lock screen. Urgent "
        "calls or reminders will not alert you while the PC is locked.",
        "Lock screen",
        "lock-keyhole",
        NOTIF,
        "NOC_GLOBAL_SETTING_ALLOW_CRITICAL_TOASTS_ABOVE_LOCK",
        0,
    )
    add(
        "focus-finish-setup-prompt-off",
        "Focus",
        "Disable finish-setup suggestions",
        "Stop the full-screen prompt suggesting Microsoft services after sign-in or Windows "
        "updates. Guided device setup reminders will no longer appear.",
        "Prompts",
        "moon",
        CV + r"\UserProfileEngagement",
        "ScoobeSystemSettingEnabled",
        0,
    )
    add(
        "focus-settings-suggestions-off",
        "Focus",
        "Hide suggested content in Settings",
        "Suppress promotional suggestions inside the Windows Settings app. Feature tips shown "
        "alongside Settings pages will disappear.",
        "Prompts",
        "settings-2",
        CD,
        "SubscribedContent-338393Enabled",
        0,
    )
    add(
        "focus-lock-screen-facts-off",
        "Focus",
        "Hide lock screen fun facts and tips",
        "Remove Spotlight trivia and tip overlays from the lock screen. Background photo "
        "captions and tips will no longer display.",
        "Lock screen",
        "eye",
        CD,
        "RotatingLockScreenOverlayEnabled",
        0,
    )
    add(
        "focus-feedback-prompts-off",
        "Focus",
        "Set Windows feedback frequency to Never",
        "Stop periodic Windows rating and feedback prompts. You can still submit reports "
        "manually in Feedback Hub.",
        "Prompts",
        "moon",
        r"Software\Microsoft\Siuf\Rules",
        "NumberOfSIUFInPeriod",
        0,
    )
    add(
        "focus-taskbar-badges-off",
        "Focus",
        "Hide taskbar notification badges",
        "Remove unread counter badges from taskbar icons. Unread mail or chat counts will no "
        "longer show on the taskbar.",
        "Taskbar",
        "panels-top-left",
        ADV,
        "TaskbarBadges",
        0,
        NOTE_EXPLORER,
    )
    if build < WIN11:
        add(
            "focus-win10-start-suggestions-off",
            "Focus",
            "Hide Start menu app suggestions",
            "Turn off occasional promoted Store app suggestions in the Windows 10 Start menu. "
            "Recommended Store titles will stop appearing in Start.",
            "Start",
            "moon",
            CD,
            "SubscribedContent-338388Enabled",
            0,
            NOTE_EXPLORER,
        )
    if build >= WIN11:
        add(
            "focus-win11-taskbar-flashing-off",
            "Focus",
            "Disable taskbar app flashing",
            "Stop background apps from flashing orange on the Windows 11 taskbar. Background "
            "windows waiting for attention are easier to overlook.",
            "Taskbar",
            "panels-top-left",
            ADV,
            "TaskbarFlashing",
            0,
            NOTE_EXPLORER,
        )
    if build >= WIN11_22H2:
        add(
            "focus-win11-start-account-notices-off",
            "Focus",
            "Hide Start account notifications",
            "Suppress Microsoft account and OneDrive backup notices on the Start profile icon. "
            "Genuine account warnings may be less visible.",
            "Start",
            "moon",
            ADV,
            "Start_AccountNotifications",
            0,
            NOTE_EXPLORER,
        )
    if build >= WIN11_23H2:
        add(
            "focus-win11-start-promotions-off",
            "Focus",
            "Hide Start tips and promotions",
            "Remove promoted apps, tips and website shortcuts from the Windows 11 Start "
            "Recommended feed. Local recent files are controlled separately.",
            "Start",
            "moon",
            ADV,
            "Start_IrisRecommendations",
            0,
            NOTE_EXPLORER,
        )

    # ------------------------------------------------------------------
    # Windows: Explorer ergonomics, DWM responsiveness, Snap and Taskbar
    # Sources:
    # - Snap your windows:
    #   https://support.microsoft.com/en-us/windows/snap-your-windows-b8c365c7-646b-00a7-16fa-8663fdf57fce
    # - Multitasking in Windows:
    #   https://support.microsoft.com/en-us/windows/how-to-multitask-in-windows-e0a5bb86-d249-43c3-88bc-7ddb22b64a27
    # - Windows 11 Taskbar developer settings (End task):
    #   https://learn.microsoft.com/en-us/windows/apps/get-started/developer-mode-features-and-debugging
    # ------------------------------------------------------------------
    add(
        "windows-explorer-open-this-pc",
        "Windows",
        "Open File Explorer to This PC",
        "Launch new Explorer windows on This PC instead of Home or Quick access, skipping "
        "recent and cloud-file lookups on open. Opening Home takes one extra click.",
        "Explorer",
        "folder-open",
        ADV,
        "LaunchTo",
        1,
        NOTE_EXPLORER,
    )
    add(
        "windows-show-file-extensions",
        "Windows",
        "Show file name extensions",
        "Display full suffixes such as .exe and .txt in File Explorer for clarity. Renaming "
        "files requires preserving the extension.",
        "Explorer",
        "folder",
        ADV,
        "HideFileExt",
        0,
        NOTE_EXPLORER,
    )
    add(
        "windows-show-hidden-files",
        "Windows",
        "Show hidden files and folders",
        "Reveal hidden user folders such as AppData in File Explorer. Ordinary directories "
        "display more configuration files.",
        "Explorer",
        "eye",
        ADV,
        "Hidden",
        1,
        NOTE_EXPLORER,
    )
    add(
        "windows-explorer-separate-process",
        "Windows",
        "Launch folder windows in separate process",
        "Isolate File Explorer windows from the desktop shell so a stalled folder is less "
        "likely to freeze the taskbar. Uses a small amount of extra RAM.",
        "Stability",
        "layers",
        ADV,
        "SeparateProcess",
        1,
        NOTE_EXPLORER,
    )
    add(
        "windows-explorer-info-tips-off",
        "Windows",
        "Disable Explorer hover info tips",
        "Stop File Explorer reading metadata to show hover popups over files and folders. "
        "Quick size and date tooltips disappear on hover.",
        "Explorer",
        "folder",
        ADV,
        "ShowInfoTip",
        0,
        NOTE_EXPLORER,
    )
    add(
        "windows-listview-alpha-select-off",
        "Windows",
        "Disable translucent selection rectangle",
        "Draw a plain outline instead of a shaded translucent box when drag-selecting items "
        "in Explorer. Purely a visual simplification.",
        "Visuals",
        "panels-top-left",
        ADV,
        "ListviewAlphaSelect",
        0,
        NOTE_EXPLORER,
    )
    add(
        "windows-listview-shadow-off",
        "Windows",
        "Disable desktop icon label shadows",
        "Remove drop shadows behind desktop icon labels. Text over bright or detailed "
        "wallpapers can become harder to read.",
        "Visuals",
        "panels-top-left",
        ADV,
        "ListviewShadow",
        0,
        NOTE_EXPLORER,
    )
    add(
        "windows-aero-peek-off",
        "Windows",
        "Disable desktop Peek preview",
        "Stop DWM fading windows transparent when hovering the taskbar corner or pressing "
        "Win + comma. Instant desktop peeking is turned off.",
        "Motion",
        "monitor",
        DWM,
        "EnableAeroPeek",
        0,
    )
    add(
        "windows-thumbnail-hibernate-off",
        "Windows",
        "Stop caching minimised thumbnails",
        "Release taskbar preview surfaces when windows minimise instead of holding them in "
        "memory. Hover previews refresh after restoring the window.",
        "Memory",
        "layers",
        DWM,
        "AlwaysHibernateThumbnails",
        0,
    )
    add(
        "windows-always-show-scrollbars",
        "Windows",
        "Always show Windows scrollbars",
        "Keep scrollbars permanently visible in Settings and modern apps instead of "
        "auto-hiding them. Uses a few pixels of horizontal space.",
        "UI",
        "sliders-horizontal",
        r"Control Panel\Accessibility",
        "DynamicScrollbars",
        0,
        NOTE_APP_RESTART,
    )
    add(
        "windows-aero-shake-off",
        "Windows",
        "Disable title bar window shake",
        "Prevent shaking a dragged window from minimising all other open windows. Turns off "
        "the Aero Shake gesture.",
        "Windowing",
        "app-window",
        ADV,
        "DisallowShaking",
        1,
        NOTE_EXPLORER,
    )
    add(
        "windows-snap-assist-off",
        "Windows",
        "Disable Snap Assist suggestions",
        "Keep window snapping enabled while stopping the thumbnail picker that appears after "
        "snapping a window. Filling the opposite half takes a manual selection.",
        "Windowing",
        "panels-top-left",
        ADV,
        "SnapAssist",
        0,
        NOTE_EXPLORER,
    )
    add(
        "windows-taskbar-search-hide",
        "Windows",
        "Hide taskbar Search box",
        "Remove the Search bar and icon from the taskbar to reclaim space. Pressing Win and "
        "typing or Win + S still searches normally.",
        "Taskbar",
        "search",
        SEARCH,
        "SearchboxTaskbarMode",
        0,
        NOTE_EXPLORER,
    )
    if build >= WIN10_20H2:
        add(
            "windows-search-highlights-off",
            "Windows",
            "Disable Search Highlights",
            "Turn off daily illustrations and curated trending cards in the taskbar Search box "
            "and Search home. Search stays plain without daily highlights.",
            "Taskbar",
            "search",
            SEARCH_SETTINGS,
            "IsDynamicSearchBoxEnabled",
            0,
            NOTE_EXPLORER,
        )
        add(
            "windows-alttab-windows-only",
            "Windows",
            "Show open windows only in Alt + Tab",
            "Exclude Microsoft Edge tabs from Alt + Tab so window switching stays predictable "
            "and uncluttered. Switch browser tabs inside the browser instead.",
            "Windowing",
            "layers",
            ADV,
            "MultiTaskingAltTabFilter",
            3,
            NOTE_EXPLORER,
        )
    if build < WIN11 or build >= WIN11_23H2:
        add(
            "windows-taskbar-never-combine",
            "Windows",
            "Never combine taskbar buttons",
            "Show separate labelled buttons for every open window instead of stacking them "
            "under one icon. The taskbar fills up faster when many windows are open.",
            "Taskbar",
            "panels-top-left",
            ADV,
            "TaskbarGlomLevel",
            2,
            NOTE_EXPLORER,
        )
    if build < WIN11:
        add(
            "windows-win10-news-interests-off",
            "Windows",
            "Turn off News and interests",
            "Disable the Windows 10 taskbar weather and news widget along with its hover feed. "
            "Taskbar weather and news cards disappear.",
            "Taskbar",
            "panels-top-left",
            CV + r"\Feeds",
            "ShellFeedsTaskbarViewMode",
            2,
            NOTE_EXPLORER,
        )
        add(
            "windows-win10-hide-cortana",
            "Windows",
            "Hide Cortana on the taskbar",
            "Remove the Cortana button from the Windows 10 taskbar to free space. Only changes "
            "taskbar visibility.",
            "Taskbar",
            "panels-top-left",
            ADV,
            "ShowCortanaButton",
            0,
            NOTE_EXPLORER,
        )
    if build >= WIN11:
        add(
            "windows-win11-explorer-compact",
            "Windows",
            "Use compact view in File Explorer",
            "Tighten vertical row spacing in Windows 11 File Explorer so more items fit on "
            "screen. Targets are slightly smaller for touchscreens.",
            "Explorer",
            "folder",
            ADV,
            "UseCompactMode",
            1,
            NOTE_EXPLORER,
        )
        add(
            "windows-win11-taskbar-left",
            "Windows",
            "Align Windows 11 taskbar to the left",
            "Anchor Start and pinned apps to the left edge so the Start target stays fixed as "
            "windows open and close. Moves icons away from centre on ultrawide monitors.",
            "Taskbar",
            "panels-top-left",
            ADV,
            "TaskbarAl",
            0,
            NOTE_EXPLORER,
        )
        add(
            "windows-win11-snap-hover-off",
            "Windows",
            "Disable Snap layouts on maximise hover",
            "Stop the Snap layout overlay from popping up when hovering a window maximise "
            "button. Win + Z still opens Snap layouts on demand.",
            "Windowing",
            "panels-top-left",
            ADV,
            "EnableSnapAssistFlyout",
            0,
            NOTE_EXPLORER,
        )
        add(
            "windows-win11-explorer-cloud-off",
            "Windows",
            "Hide Office and cloud files in Explorer",
            "Stop File Explorer Home from listing remote Office.com and cloud suggestions. "
            "Cloud-only files must be opened from OneDrive or the web.",
            "Explorer",
            "cloud",
            EX,
            "ShowCloudFilesInQuickAccess",
            0,
            NOTE_EXPLORER,
        )
    if WIN11 <= build < WIN11_23H2:
        add(
            "windows-win11-hide-chat",
            "Windows",
            "Hide Chat on the taskbar",
            "Remove the Teams Chat icon from the Windows 11 21H2/22H2 taskbar. Only changes "
            "taskbar visibility.",
            "Taskbar",
            "panels-top-left",
            ADV,
            "TaskbarMn",
            0,
            NOTE_EXPLORER,
        )
    if build >= WIN11_22H2:
        add(
            "windows-win11-snap-top-bar-off",
            "Windows",
            "Disable Snap bar at top of screen",
            "Stop the Snap layout bar sliding down when dragging a window near the top screen "
            "edge. Dragging to the top edge still maximises normally.",
            "Windowing",
            "panels-top-left",
            ADV,
            "EnableSnapBar",
            0,
            NOTE_EXPLORER,
        )
        add(
            "windows-win11-start-more-pins",
            "Windows",
            "Show more pins in Start menu",
            "Switch the Windows 11 Start layout to prioritise pinned apps over the Recommended "
            "section. Fewer recent files appear in Start.",
            "Start",
            "panels-top-left",
            ADV,
            "Start_Layout",
            1,
            NOTE_EXPLORER,
        )
        add(
            "windows-win11-explorer-recommended-off",
            "Windows",
            "Hide Recommended section in Explorer",
            "Remove the Recommended strip from Windows 11 File Explorer Home. Suggested recent "
            "files will not appear at the top of Home.",
            "Explorer",
            "folder",
            EX,
            "ShowRecommendations",
            0,
            NOTE_EXPLORER,
        )
    if build >= WIN11_23H2:
        add(
            "windows-win11-taskbar-end-task",
            "Windows",
            "Add End task to taskbar right-click",
            "Expose the End task option directly in taskbar right-click menus for hung apps. "
            "Ending a task immediately discards unsaved work.",
            "Responsiveness",
            "zap",
            ADV + r"\TaskbarDeveloperSettings",
            "TaskbarEndTask",
            1,
            NOTE_EXPLORER,
        )
    if WIN11_23H2 <= build < 26100:
        add(
            "windows-win11-hide-copilot",
            "Windows",
            "Hide Copilot on the taskbar",
            "Remove the Copilot button from the taskbar on supported Windows 11 builds. "
            "Does not uninstall Copilot.",
            "Taskbar",
            "panels-top-left",
            ADV,
            "ShowCopilotButton",
            0,
            NOTE_EXPLORER,
        )

    # ------------------------------------------------------------------
    # Graphics: Gaming, Game Bar and capture refinements
    # Sources:
    # - Game Bar and Captures settings:
    #   https://support.microsoft.com/en-us/windows/record-a-game-clip-with-xbox-game-bar-2f477001-54d4-1276-9144-b0416a307f3c
    # ------------------------------------------------------------------
    add(
        "gaming-gamebar-controller-off",
        "Graphics",
        "Disable controller shortcut for Game Bar",
        "Stop pressing the Xbox or Guide controller button from opening Game Bar or clashing "
        "with Steam Big Picture. Win + G still opens Game Bar.",
        "Gaming",
        "gamepad-2",
        GAMEBAR,
        "UseNexusForGameBarEnabled",
        0,
        NOTE_GAME_RESTART,
    )
    add(
        "gaming-gamebar-tips-off",
        "Graphics",
        "Hide Game Bar launch tips",
        "Suppress the reminder banner shown when starting games. Built-in Game Bar shortcuts "
        "remain available.",
        "Gaming",
        "gamepad-2",
        GAMEBAR,
        "ShowStartupPanel",
        0,
        NOTE_GAME_RESTART,
    )
    add(
        "gaming-gamedvr-store-off",
        "Graphics",
        "Disable GameConfigStore DVR hook",
        "Turn off the companion per-user Game DVR flag read by Windows gaming components. "
        "Built-in Game Bar clips will stop working.",
        "Capture",
        "gpu",
        r"System\GameConfigStore",
        "GameDVR_Enabled",
        0,
        NOTE_GAME_RESTART,
    )
    add(
        "gaming-gamedvr-audio-off",
        "Graphics",
        "Disable Game DVR audio recording",
        "Stop Game DVR mixing and encoding audio alongside clips if capture stays enabled. "
        "Recorded clips will have no sound.",
        "Capture",
        "audio-lines",
        GAMEDVR,
        "AudioCaptureEnabled",
        0,
        NOTE_GAME_RESTART,
    )
    add(
        "gaming-gamedvr-battery-off",
        "Graphics",
        "Disable background capture on battery",
        "Prevent Game DVR background replay recording while unplugged on a laptop. Instant "
        "replay pauses until AC power is connected.",
        "Power",
        "laptop",
        GAMEDVR,
        "HistoricalCaptureOnBatteryAllowed",
        0,
        NOTE_GAME_RESTART,
    )

    # ------------------------------------------------------------------
    # Privacy: search, clipboard, typing personalisation and permissions
    # Sources:
    # - Windows privacy settings and app permissions:
    #   https://support.microsoft.com/en-us/windows/windows-privacy-settings-and-app-permissions
    # - AppCapability / ConsentStore:
    #   https://learn.microsoft.com/en-us/uwp/api/windows.security.authorization.appcapabilityaccess.appcapability
    # - Clipboard in Windows:
    #   https://support.microsoft.com/en-us/windows/clipboard-in-windows-c436501e-985d-1c8d-97ea-fe46ddf338c6
    # ------------------------------------------------------------------
    if build >= WIN10_1903:
        add(
            "privacy-msa-cloud-search-off",
            "Privacy",
            "Disable Microsoft account cloud search",
            "Stop Windows Search querying personal OneDrive and Outlook cloud content. "
            "Cloud-only files will no longer appear in taskbar search.",
            "Search",
            "cloud",
            SEARCH_SETTINGS,
            "IsMSACloudSearchEnabled",
            0,
        )
        add(
            "privacy-work-cloud-search-off",
            "Privacy",
            "Disable work or school cloud search",
            "Stop Windows Search querying work or school Microsoft 365 cloud content. "
            "Organisation cloud files must be searched inside their apps.",
            "Search",
            "cloud",
            SEARCH_SETTINGS,
            "IsAADCloudSearchEnabled",
            0,
        )
        add(
            "privacy-device-search-history-off",
            "Privacy",
            "Disable on-device search history",
            "Stop Windows Search storing recent queries for local autocomplete. Previously "
            "typed searches will not be suggested.",
            "History",
            "search",
            SEARCH_SETTINGS,
            "IsDeviceSearchHistoryEnabled",
            0,
        )
    if build < WIN10_2004:
        add(
            "privacy-win10-bing-search-off",
            "Privacy",
            "Disable Bing web results in Search",
            "Stop Windows 10 Search sending taskbar queries to Bing on supported builds. "
            "Web answers will no longer appear inside Start search.",
            "Search",
            "globe",
            SEARCH,
            "BingSearchEnabled",
            0,
            NOTE_EXPLORER,
        )
    add(
        "privacy-language-list-optout",
        "Privacy",
        "Block website access to language list",
        "Opt out of sharing your Windows language list for locally tailored web content. "
        "Some sites may fall back to a default region or language.",
        "Web",
        "globe",
        r"Control Panel\International\User Profile",
        "HttpAcceptLanguageOptOut",
        1,
    )
    add(
        "privacy-clipboard-history-off",
        "Privacy",
        "Disable Clipboard history",
        "Keep only the latest copied item instead of retaining a multi-item Win + V history. "
        "Pasting earlier clipboard entries is unavailable.",
        "Clipboard",
        "copy",
        CLIPBOARD,
        "EnableClipboardHistory",
        0,
    )
    add(
        "privacy-clipboard-cloud-sync-off",
        "Privacy",
        "Disable Clipboard cloud sync",
        "Stop copied items syncing across devices signed into your Microsoft account. "
        "Cross-device paste stops working.",
        "Clipboard",
        "cloud",
        CLIPBOARD,
        "EnableCloudClipboard",
        0,
    )
    add(
        "privacy-ink-collection-off",
        "Privacy",
        "Disable implicit ink personalisation",
        "Stop Windows building a local handwriting dictionary. Pen recognition will not "
        "adapt to your writing style.",
        "Typing",
        "shield-check",
        INPUT_PERS,
        "RestrictImplicitInkCollection",
        1,
    )
    add(
        "privacy-text-collection-off",
        "Privacy",
        "Disable implicit typing personalisation",
        "Stop Windows learning custom words from what you type. Autocorrect and text "
        "prediction will rely only on the standard dictionary.",
        "Typing",
        "shield-check",
        INPUT_PERS,
        "RestrictImplicitTextCollection",
        1,
    )
    add(
        "privacy-typing-insights-off",
        "Privacy",
        "Disable typing diagnostic insights",
        "Turn off the Improve inking and typing diagnostic toggle for this account. Typing "
        "data will not be used for Windows input improvements.",
        "Data",
        "shield-check",
        r"Software\Microsoft\Input\TIPC",
        "Enabled",
        0,
    )
    for slug, cap_key, label, icon, caution in [
        (
            "privacy-consent-notifications",
            "userNotificationListener",
            "notification reader",
            "shield-check",
            "Companion apps such as smartwatches or Phone Link may stop mirroring alerts.",
        ),
        (
            "privacy-consent-documents",
            "documentsLibrary",
            "Documents library",
            "folder",
            "Packaged Store editors or viewers may require opening files manually.",
        ),
        (
            "privacy-consent-filesystem",
            "broadFileSystemAccess",
            "broad file system",
            "hard-drive",
            "Packaged file managers or backup apps may lose access across drives.",
        ),
        (
            "privacy-consent-radios",
            "radios",
            "wireless radio control",
            "bluetooth",
            "Accessory apps may no longer toggle Bluetooth or wireless radios automatically.",
        ),
    ]:
        add(
            slug,
            "Privacy",
            f"Restrict {label} access",
            f"Deny access for apps governed by this Windows permission. {caution}",
            "Permission",
            icon,
            CAP + "\\" + cap_key,
            "Value",
            "Deny",
            NOTE_APP_RESTART,
        )
    if build >= WIN11:
        add(
            "privacy-win11-consent-borderless-capture",
            "Privacy",
            "Restrict borderless screen capture",
            "Prevent apps from hiding the yellow capture border during screen recording on "
            "Windows 11. Screen recorders will keep showing the capture outline.",
            "Permission",
            "shield-check",
            CAP + r"\graphicsCaptureWithoutBorder",
            "Value",
            "Deny",
            NOTE_APP_RESTART,
        )

    # ------------------------------------------------------------------
    # Apps: sign-in relaunch, cross-device sharing and background activity
    # Sources:
    # - Manage background activity for apps in Windows:
    #   https://support.microsoft.com/en-us/windows/manage-background-activity-for-apps-in-windows-97491e77-ca39-44fb-a567-d1ff04d88e6e
    # - Share things with nearby devices in Windows:
    #   https://support.microsoft.com/en-us/windows/share-things-with-nearby-devices-in-windows-0efbfe40-e3e2-581b-13f4-1a0e9936c2d9
    # ------------------------------------------------------------------
    if build >= WIN10_2004:
        add(
            "apps-restart-on-signin-off",
            "Apps",
            "Stop reopening apps after sign-in",
            "Prevent Windows automatically relaunching restartable apps after a reboot or "
            "sign-in. This may reduce sign-in load, but open workspaces are not restored.",
            "Sign-in",
            "rocket",
            r"Software\Microsoft\Windows NT\CurrentVersion\Winlogon",
            "RestartApps",
            0,
        )
    add(
        "apps-nearby-sharing-off",
        "Apps",
        "Turn off Nearby sharing",
        "Disable peer-to-peer Nearby sharing discovery over Bluetooth and Wi-Fi. Sending "
        "files or links directly to nearby Windows PCs will stop working.",
        "Background",
        "wifi",
        CDP,
        "NearShareChannelUserAuthzPolicy",
        0,
    )
    add(
        "apps-cross-device-off",
        "Apps",
        "Disable Share across devices",
        "Stop apps continuing sessions and experiences across other Windows PCs on your "
        "account. Cross-device resume stops working.",
        "Background",
        "blocks",
        CDP,
        "CdpSessionUserAuthzPolicy",
        0,
    )
    add(
        "apps-preinstalled-offers-off",
        "Apps",
        "Disable pre-installed app offers",
        "Opt out of promotional pre-installed Store app offers for this account. Existing "
        "installed apps stay untouched.",
        "Apps",
        "package-minus",
        CD,
        "PreInstalledAppsEnabled",
        0,
    )
    add(
        "apps-oem-preinstalled-offers-off",
        "Apps",
        "Disable OEM promotional app offers",
        "Opt out of manufacturer-bundled promotional Store app delivery for this account. "
        "Existing installed apps stay untouched.",
        "Apps",
        "package-minus",
        CD,
        "OemPreInstalledAppsEnabled",
        0,
    )
    if build < WIN11:
        add(
            "apps-win10-background-apps-off",
            "Apps",
            "Disable background Store apps globally",
            "Stop Windows 10 Store apps running background tasks, sync and live tiles. "
            "Store app notifications and alarms may arrive late or stop.",
            "Background",
            "blocks",
            CV + r"\BackgroundAccessApplications",
            "GlobalUserDisabled",
            1,
            NOTE_APP_RESTART,
        )

    return items

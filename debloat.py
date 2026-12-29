"""Read-only inventory of the current user's apps and guarded removal of curated Store apps.

inventory() lists Store (Appx/MSIX) packages for the current user, including protected
system packages, frameworks, shared dependencies and unknown apps, plus classic desktop
software read from the Uninstall registry keys. Nothing is changed while listing.

remove(entry) removes one Store package for the current user only, and only when its exact
package name is in CATALOG. It re-reads a fresh inventory first and refuses on any identity
drift (version, full name, publisher, signature, dependents), then verifies the package is gone.
Manage classic desktop apps through Windows
Settings > Apps > Installed apps (ms-settings:appsfeatures).
"""

import json
import re
import winreg as reg

from engine import powershell

MS = "8wekyb3d8bbwe"  # Microsoft Corporation Store publisher id
WIN = "cw5n1h2txyewy"  # Microsoft Windows publisher id
LIGHT, REVIEW, PROTECTED = "light", "review", "protected"
SETTINGS = "ms-settings:appsfeatures"

# name, display, tier, category, what it is, what removal costs
_ROWS = """
Microsoft.BingNews|Microsoft News|light|News & info|Headlines and news feed app.|News live tile and app go away; news in the browser is unaffected.
Microsoft.BingWeather|Weather|light|News & info|MSN Weather forecasts.|Weather app goes away; the taskbar weather widget is part of Widgets.
Microsoft.BingFinance|Money|light|News & info|MSN Money stock and market app (retired).|Back up any local app data before removal.
Microsoft.BingSports|Sports|light|News & info|MSN Sports scores app (retired).|Back up any local app data before removal.
Microsoft.BingTravel|Travel|light|News & info|MSN Travel guide app (retired).|Back up any local app data before removal.
Microsoft.BingFoodAndDrink|Food & Drink|light|News & info|MSN recipe app (retired).|Back up any local app data before removal.
Microsoft.BingHealthAndFitness|Health & Fitness|light|News & info|MSN health app (retired).|Back up any local app data before removal.
Microsoft.BingTranslator|Translator|light|News & info|Bing translation app.|Translation stays available on the web.
Microsoft.BingSearch|Bing Search|light|Promoted|Standalone Bing search app.|Windows Search keeps working; Bing app shortcuts go away.
Microsoft.News|Microsoft News (legacy)|light|News & info|Older Microsoft News app.|Back up any local app data before removal.
Microsoft.549981C3F5F10|Cortana|light|Assistants|Retired Cortana assistant app.|Voice assistant app goes away; Windows Search is unaffected.
Microsoft.Copilot|Microsoft Copilot|review|Assistants|Copilot chat app.|Copilot app and its taskbar key action go away; copilot.microsoft.com still works.
Microsoft.GetHelp|Get Help|review|Microsoft extras|Support chat and the newer Windows troubleshooters.|Some Settings troubleshooters open nothing until it is reinstalled.
Microsoft.Getstarted|Tips|light|Microsoft extras|Windows tips and onboarding.|No tips app; Windows works the same.
Microsoft.WindowsFeedbackHub|Feedback Hub|light|Microsoft extras|Sends feedback to Microsoft; needed for Insider bug reports.|You cannot file Windows feedback until reinstalled.
Microsoft.MicrosoftOfficeHub|Microsoft 365 (Office) hub|light|Productivity|Launcher and upsell for Microsoft 365.|Installed Office apps keep working.
Microsoft.Office.OneNote|OneNote for Windows 10|review|Productivity|Store edition of OneNote.|Unsynced local notebooks in this app could be lost; sync first.
Microsoft.Office.Sway|Sway|light|Productivity|Interactive report app.|Sway stays available on the web.
Microsoft.Office.Lens|Office Lens|light|Productivity|Document scanning app (retired).|Back up any local app data before removal.
Microsoft.Office.Desktop|Office (Store bridge)|review|Productivity|Store-delivered Office desktop.|Office apps from this package stop working.
Microsoft.OutlookForWindows|Outlook (new)|review|Communication|New Outlook mail and calendar.|Mail and calendar in this app go away; accounts stay online.
microsoft.windowscommunicationsapps|Mail and Calendar|review|Communication|Classic Windows Mail and Calendar.|Local mail cache and the Calendar app go away.
Microsoft.People|People|light|Communication|Contacts app.|Contacts stay in your online accounts.
Microsoft.Messaging|Messaging|light|Communication|Retired SMS/Skype messaging app.|Back up any local app data before removal.
Microsoft.SkypeApp|Skype|light|Communication|Skype (service retired in 2025).|Back up any local app data before removal.
Microsoft.CommsPhone|Phone|light|Communication|Retired Windows phone dialer app.|Back up any local app data before removal.
MicrosoftTeams|Teams (personal, classic)|light|Communication|Consumer Teams chat preinstalled on Windows 11.|Personal Teams chat app goes away.
MSTeams|Microsoft Teams|review|Communication|Teams for work, school and home.|Teams meetings need the web app until reinstalled.
Microsoft.YourPhone|Phone Link|review|Communication|Links an Android phone or iPhone.|Phone notifications, texts and calls on the PC stop.
Microsoft.WindowsMaps|Maps|light|Utilities|Offline-capable maps app.|Downloaded offline maps stop being used.
Microsoft.WindowsAlarms|Clock|review|Utilities|Alarms, timers and Focus sessions.|Alarms, timers and Focus sessions go away.
Microsoft.WindowsCamera|Camera|review|Media|Built-in webcam app.|Other apps can still use the camera; this app goes away.
Microsoft.WindowsSoundRecorder|Sound Recorder|review|Media|Voice recording app.|Recordings already saved remain in Documents.
Microsoft.ZuneMusic|Media Player|review|Media|Default music and video player on Windows 11.|Audio files need another default player.
Microsoft.ZuneVideo|Movies & TV|light|Media|Video player and old video store.|Purchased videos need another player or the web.
Microsoft.Windows.Photos|Photos|review|Media|Default photo viewer and basic editor.|Images need another default viewer.
Microsoft.Paint|Paint|review|Media|Classic image editor.|Paint goes away until reinstalled from the Store.
Microsoft.MSPaint|Paint 3D|light|Media|3D drawing app (retired).|Back up any local app data before removal.
Microsoft.Microsoft3DViewer|3D Viewer|light|Media|Viewer for 3D models.|3D files need another viewer.
Microsoft.Print3D|Print 3D|light|Media|3D printing helper (retired).|Back up any local app data before removal.
Microsoft.MixedReality.Portal|Mixed Reality Portal|light|Media|Windows Mixed Reality headset setup.|WMR headsets stop working (WMR itself is retired).
Clipchamp.Clipchamp|Clipchamp|light|Media|Video editor and upsell.|Projects saved online stay in your account.
Microsoft.ScreenSketch|Snipping Tool|review|Utilities|Screenshots and screen recording.|Win+Shift+S stops working until reinstalled.
Microsoft.WindowsNotepad|Notepad|review|Utilities|Store version of Notepad.|Text files need another editor until reinstalled.
Microsoft.WindowsCalculator|Calculator|review|Utilities|Built-in calculator.|Calculator goes away until reinstalled.
Microsoft.WindowsScan|Windows Scan|review|Utilities|Scanner app.|Scanning needs another app.
Microsoft.MicrosoftStickyNotes|Sticky Notes|review|Productivity|Desktop sticky notes.|Notes stay synced online; unsynced notes are lost.
Microsoft.Todos|Microsoft To Do|review|Productivity|Task lists.|Tasks stay in your Microsoft account.
Microsoft.MicrosoftJournal|Journal|light|Productivity|Ink journaling app.|Unsynced journals could be lost.
Microsoft.Whiteboard|Whiteboard|light|Productivity|Collaborative canvas.|Boards stay in your account.
Microsoft.PowerAutomateDesktop|Power Automate|light|Productivity|Desktop automation flows.|Local flows stop running.
Microsoft.MicrosoftPowerBIForWindows|Power BI|light|Productivity|Power BI reports viewer.|Reports stay available on the web.
Microsoft.RemoteDesktop|Remote Desktop (Store)|review|Utilities|Store Remote Desktop client.|mstsc remains for remote connections.
Microsoft.NetworkSpeedTest|Network Speed Test|light|Utilities|Connection speed tester.|Back up any local app data before removal.
Microsoft.Windows.DevHome|Dev Home|light|Developer|Developer dashboard (retired).|Back up any local app data before removal.
Microsoft.Edge.GameAssist|Game Assist|light|Gaming|In-game Edge overlay.|In-game browser overlay goes away.
MicrosoftCorporationII.MicrosoftFamily|Microsoft Family Safety|light|Microsoft extras|Parental controls companion.|Family settings stay online at account.microsoft.com.
MicrosoftCorporationII.QuickAssist|Quick Assist|review|Utilities|Remote help app.|You cannot give or get Quick Assist help until reinstalled.
MicrosoftWindows.Client.WebExperience|Widgets (Web Experience Pack)|review|Microsoft extras|Widgets board and taskbar weather.|Widgets board and taskbar weather go away.
Microsoft.Wallet|Wallet|light|Microsoft extras|Retired payment wallet.|Back up any local app data before removal.
Microsoft.OneConnect|Mobile Plans|light|Microsoft extras|Cellular plan purchase app.|Buying data plans in Windows goes away.
Microsoft.WindowsReadingList|Reading List|light|Microsoft extras|Retired reading list app.|Back up any local app data before removal.
Microsoft.ConnectivityStore|Connectivity Store|light|Microsoft extras|Retired Wi-Fi purchase app.|Back up any local app data before removal.
Microsoft.MicrosoftSolitaireCollection|Solitaire & Casual Games|light|Gaming|Card games with ads.|Saved progress stays in Xbox cloud if signed in.
Microsoft.MinecraftEducationEdition|Minecraft Education|light|Gaming|Minecraft for schools.|School worlds stored locally could be lost.
Microsoft.MinecraftUWP|Minecraft for Windows|review|Gaming|Minecraft Bedrock (purchased game).|Local worlds are deleted; back them up first.
Microsoft.GamingApp|Xbox|review|Gaming|Xbox app for PC Game Pass.|Game Pass games cannot be installed or launched.
Microsoft.XboxApp|Xbox Console Companion|light|Gaming|Retired Xbox companion.|Back up any local app data before removal.
Microsoft.XboxGamingOverlay|Xbox Game Bar|review|Gaming|Win+G overlay, captures and performance.|Win+G, game clips and screenshots stop.
Microsoft.XboxGameOverlay|Xbox Game Bar plugin|review|Gaming|Older Game Bar component.|Some games lose the overlay.
Microsoft.XboxSpeechToTextOverlay|Xbox speech-to-text|light|Gaming|Party chat transcription.|Party chat transcription goes away.
SpotifyAB.SpotifyMusic|Spotify|light|Promoted|Music streaming.|Downloaded songs are removed.
4DF9E0F8.Netflix|Netflix|light|Promoted|Video streaming.|Downloads are removed; Netflix works in a browser.
Disney.37853FC22B2CE|Disney+|light|Promoted|Video streaming.|Downloads are removed.
AmazonVideo.PrimeVideo|Prime Video|light|Promoted|Video streaming.|Downloads are removed.
SlingTVLLC.SlingTV|Sling TV|light|Promoted|Live TV streaming.|Back up any local app data before removal.
ClearChannelRadioDigital.iHeartRadio|iHeartRadio|light|Promoted|Radio streaming.|Back up any local app data before removal.
PandoraMediaInc.29680B314EFC2|Pandora|light|Promoted|Music streaming.|Back up any local app data before removal.
ShazamEntertainmentLtd.Shazam|Shazam|light|Promoted|Song recognition.|Back up any local app data before removal.
Flipboard.Flipboard|Flipboard|light|Promoted|News magazine.|Back up any local app data before removal.
TheNewYorkTimes.NYTCrossword|NYT Crossword|light|Promoted|Crossword puzzles.|Back up any local app data before removal.
5319275A.WhatsAppDesktop|WhatsApp|review|Communication|Messaging app.|Chat history on this PC is removed; the phone keeps it.
5319275A.51895FA4EA97F|WhatsApp Beta|review|Communication|WhatsApp beta.|Chat history on this PC is removed.
FACEBOOK.FACEBOOK|Facebook|light|Promoted|Social network.|Back up any local app data before removal.
FACEBOOK.317180B0BB486|Messenger|light|Promoted|Facebook Messenger.|Chats stay in your account.
Facebook.InstagramBeta|Instagram|light|Promoted|Photo sharing.|Back up any local app data before removal.
BytedancePte.Ltd.TikTok|TikTok|light|Promoted|Short video app.|Back up any local app data before removal.
9E2F88E3.Twitter|X (Twitter)|light|Promoted|Social network.|Back up any local app data before removal.
7EE7776C.LinkedInforWindows|LinkedIn|light|Promoted|Professional network.|Back up any local app data before removal.
D5EA27B7.Duolingo-LearnLanguagesforFree|Duolingo|light|Promoted|Language lessons.|Progress stays in your account.
AdobeSystemsIncorporated.AdobePhotoshopExpress|Photoshop Express|light|Promoted|Photo editor.|Back up any local app data before removal.
2FE3CB00.PicsArt-PhotoStudio|Picsart|light|Promoted|Photo editor.|Back up any local app data before removal.
89006A2E.AutodeskSketchBook|SketchBook|light|Promoted|Drawing app.|Local sketches could be lost; export first.
46928bounde.EclipseManager|Eclipse Manager|light|Promoted|Notes and finance trial app.|Back up any local app data before removal.
ActiproSoftwareLLC.562882FEEB491|Code Writer|light|Promoted|Text editor trial.|Back up any local app data before removal.
WinZipComputing.WinZipUniversal|WinZip Universal|light|Promoted|Archive trial.|Windows still opens zip files.
XINGAG.XING|XING|light|Promoted|Professional network.|Back up any local app data before removal.
Fitbit.FitbitCoach|Fitbit Coach|light|Promoted|Workout videos (retired).|Back up any local app data before removal.
PricelinePartnerNetwork.Booking.comBigsavingsonhot|Booking.com|light|Promoted|Hotel booking promo.|Back up any local app data before removal.
king.com.CandyCrushSaga|Candy Crush Saga|light|Games|Promoted mobile game.|Verify your progress is synced before removal.
king.com.CandyCrushSodaSaga|Candy Crush Soda Saga|light|Games|Promoted mobile game.|Verify your progress is synced before removal.
king.com.CandyCrushFriends|Candy Crush Friends|light|Games|Promoted mobile game.|Verify your progress is synced before removal.
king.com.FarmHeroesSaga|Farm Heroes Saga|light|Games|Promoted mobile game.|Verify your progress is synced before removal.
king.com.BubbleWitch3Saga|Bubble Witch 3 Saga|light|Games|Promoted mobile game.|Verify your progress is synced before removal.
A278AB0D.MarchofEmpires|March of Empires|light|Games|Promoted Gameloft game.|Back up local game saves before removal.
A278AB0D.DisneyMagicKingdoms|Disney Magic Kingdoms|light|Games|Promoted Gameloft game.|Back up local game saves before removal.
A278AB0D.DragonManiaLegends|Dragon Mania Legends|light|Games|Promoted Gameloft game.|Back up local game saves before removal.
GAMELOFTSA.Asphalt8Airborne|Asphalt 8|light|Games|Promoted racing game.|Back up local game saves before removal.
Nordcurrent.CookingFever|Cooking Fever|light|Games|Promoted game.|Back up local game saves before removal.
Playtika.CaesarsSlotsFreeCasino|Caesars Slots|light|Games|Promoted casino game.|Back up local game saves before removal.
828B5831.HiddenCityMysteryofShadows|Hidden City|light|Games|Promoted hidden object game.|Back up local game saves before removal.
RoyalRevolt2.RoyalRevolt2|Royal Revolt 2|light|Games|Promoted game.|Back up local game saves before removal.
DellInc.DellSupportAssistforPCs|Dell SupportAssist|review|OEM|Dell diagnostics, drivers and warranty.|Dell driver alerts and diagnostics stop.
DellInc.DellDigitalDelivery|Dell Digital Delivery|light|OEM|Delivers software bought with the PC.|Purchased Dell software cannot be redownloaded here.
DellInc.PartnerPromo|Dell partner offers|light|OEM|Dell promotional tiles.|Back up any local app data before removal.
DellInc.DellCustomerConnect|Dell Customer Connect|light|OEM|Dell surveys and offers.|Back up any local app data before removal.
DellInc.MyDell|My Dell|review|OEM|Dell settings hub (audio, power, display).|Dell-specific power and audio presets stop applying.
DellInc.DellCommandUpdate|Dell Command Update|review|OEM|Dell BIOS and driver updater.|Dell BIOS and driver updates must be done manually.
DellInc.DellPowerManager|Dell Power Manager|review|OEM|Battery charge and thermal modes.|Custom battery and thermal modes revert to defaults.
WavesAudio.MaxxAudioProforDell2019|Waves MaxxAudio|review|OEM|Dell audio tuning.|Speaker tuning and mic presets stop applying.
E046963F.LenovoCompanion|Lenovo Vantage|review|OEM|Lenovo updates, battery and hardware settings.|Lenovo battery conservation and driver updates stop.
E046963F.LenovoSettingsforEnterprise|Lenovo Settings|review|OEM|Lenovo hardware settings.|Lenovo hardware toggles go away.
E0469640.LenovoUtility|Lenovo Utility|review|OEM|Lenovo hotkey helper.|Some Fn hotkeys may stop working.
AD2F1837.myHP|myHP|review|OEM|HP settings and support hub.|HP-specific display and audio settings go away.
AD2F1837.HPSupportAssistant|HP Support Assistant|review|OEM|HP drivers, diagnostics and warranty.|HP driver alerts stop; use Windows Update or hp.com.
AD2F1837.HPJumpStarts|HP JumpStart|light|OEM|HP onboarding and offers.|Back up any local app data before removal.
AD2F1837.HPPCHardwareDiagnosticsWindows|HP Hardware Diagnostics|review|OEM|HP hardware tests.|HP hardware tests need the UEFI tool instead.
AD2F1837.HPPowerManager|HP Power Manager|review|OEM|HP battery and power settings.|HP battery health modes revert to defaults.
AD2F1837.HPPrivacySettings|HP Privacy Settings|review|OEM|HP data collection choices.|HP privacy choices stay as last set.
AD2F1837.HPQuickDrop|HP QuickDrop|light|OEM|Phone to PC file transfer.|QuickDrop transfers stop.
AD2F1837.HPSystemInformation|HP System Information|review|OEM|HP system details for support.|Back up any local app data before removal.
AD2F1837.HPWorkWell|HP WorkWell|light|OEM|Wellbeing reminders.|Back up any local app data before removal.
AD2F1837.HPEasyClean|HP Easy Clean|light|OEM|Locks input while cleaning.|Back up any local app data before removal.
AD2F1837.HPQuickTouch|HP QuickTouch|light|OEM|Quick settings overlay.|Back up any local app data before removal.
AD2F1837.HPDesktopSupportUtilities|HP Desktop Support Utilities|review|OEM|HP support tools.|Back up any local app data before removal.
B9ECED6F.ASUSPCAssistant|MyASUS|review|OEM|ASUS updates, battery care and support.|ASUS battery care modes and driver alerts stop.
B9ECED6F.ArmouryCrate|Armoury Crate|review|OEM|ASUS fan, RGB and performance modes.|Fan profiles and RGB control stop.
AcerIncorporated.AcerCareCenterS|Acer Care Center|review|OEM|Acer updates and diagnostics.|Acer driver alerts stop.
AcerIncorporated.QuickAccess|Acer Quick Access|review|OEM|Acer hardware toggles.|Acer hardware toggles go away.
AcerIncorporated.AcerCollectionS|Acer Collection|light|OEM|Acer app offers.|Back up any local app data before removal.
AcerIncorporated.AcerRegistration|Acer Registration|light|OEM|Product registration prompts.|Back up any local app data before removal.
AcerIncorporated.UserExperienceImprovementProgram|Acer UEIP|light|OEM|Acer usage data collection.|Acer stops receiving usage data.
DolbyLaboratories.DolbyAccess|Dolby Access|review|OEM|Dolby Atmos setup.|Dolby Atmos for headphones stops working.
RealtekSemiconductorCorp.RealtekAudioControl|Realtek Audio Console|review|OEM|Realtek jack and effect settings.|Jack retasking and audio effects go away.
NVIDIACorp.NVIDIAControlPanel|NVIDIA Control Panel|review|OEM|NVIDIA display and 3D settings.|NVIDIA settings cannot be changed until reinstalled.
AppUp.IntelGraphicsExperience|Intel Graphics Command Center|review|OEM|Intel display settings.|Intel display settings go away.
"""

CATALOG = {}
for _line in _ROWS.strip().splitlines():
    _name, _display, _tier, _category, _description, _consequence = _line.split("|")
    _lower = _name.lower()
    if _lower.startswith("microsoftwindows."):
        _publisher = WIN
    elif _lower.startswith(("microsoft.", "microsoftcorporationii.", "msteams", "microsoftteams")):
        _publisher = MS
    else:
        _publisher = None  # third party: the Store signature check still applies
    CATALOG[_name] = {
        "display": _display,
        "tier": _tier,
        "category": _category,
        "description": _description,
        "consequence": _consequence,
        "publisher_id": _publisher,
    }

PROTECTED_APPS = {
    "Microsoft.WindowsStore": ("Microsoft Store", "Needed to install and update Store apps."),
    "Microsoft.StorePurchaseApp": ("Store Purchase", "Needed for Store purchases."),
    "Microsoft.DesktopAppInstaller": (
        "App Installer (winget)",
        "Needed for winget and installing apps.",
    ),
    "Microsoft.Winget.Source": ("winget source", "Package source for winget."),
    "Microsoft.SecHealthUI": ("Windows Security", "Security dashboard for Defender."),
    "Microsoft.WindowsTerminal": ("Windows Terminal", "Default console host on Windows 11."),
    "Microsoft.MicrosoftEdge.Stable": ("Microsoft Edge", "Edge is serviced by its own installer."),
    "Microsoft.OneDriveSync": ("OneDrive sync", "Remove OneDrive from Installed apps instead."),
    "Microsoft.Xbox.TCUI": ("Xbox TCUI", "Sign-in and friends UI used by PC games."),
    "Microsoft.XboxIdentityProvider": ("Xbox Identity Provider", "Xbox sign-in used by PC games."),
    "Microsoft.GamingServices": ("Gaming Services", "Needed by Game Pass and Store games."),
    "Microsoft.StartExperiencesApp": ("Start experiences", "Part of the Start menu."),
    "MicrosoftWindows.CrossDevice": ("Cross Device Experience Host", "Used by Phone Link and Start."),
    "Microsoft.ApplicationCompatibilityEnhancements": ("App compatibility", "Shared runtime component."),
}
PROTECTED_PREFIXES = (
    "Microsoft.VCLibs",
    "Microsoft.UI.Xaml",
    "Microsoft.NET.",
    "Microsoft.WindowsAppRuntime",
    "Microsoft.Services.Store.Engagement",
    "Microsoft.DirectXRuntime",
    "Microsoft.Advertising.Xaml",
    "Microsoft.LanguageExperiencePack",
    "MicrosoftCorporationII.WindowsSubsystemFor",
    "MicrosoftCorporationII.WinAppRuntime",
)

FULL_NAME = re.compile(r"[A-Za-z0-9.\-]{3,50}_[0-9.]{7,23}_[a-z0-9]*_[A-Za-z0-9.\-~]*_[a-z0-9]{13}")
IDENTITY = ("package", "full_name", "family", "publisher_id", "version", "signature", "architecture")
TIERS = {LIGHT: 0, REVIEW: 1, PROTECTED: 2}

QUERY = r"""
$all = @(Get-AppxPackage | Where-Object { -not $_.IsResourcePackage } | ForEach-Object {
  [pscustomobject]@{
    Name = $_.Name; FullName = $_.PackageFullName; Family = $_.PackageFamilyName
    Version = "$($_.Version)"; Publisher = $_.Publisher; PublisherId = $_.PublisherId
    Architecture = "$($_.Architecture)"; Signature = "$($_.SignatureKind)"
    NonRemovable = [bool]$_.NonRemovable; Framework = [bool]$_.IsFramework
    Location = $_.InstallLocation; Dependencies = @($_.Dependencies | ForEach-Object { $_.PackageFullName })
  }
})
ConvertTo-Json -InputObject $all -Depth 3 -Compress
"""


class DebloatError(ValueError):
    """Removal refused or not verified. The message is safe to show to the user."""


def _store_rows():
    text = powershell(QUERY, timeout=90).strip()
    if not text:
        raise DebloatError("Windows returned no package inventory. Removal is unverified.")
    rows = json.loads(text)
    if not isinstance(rows, (dict, list)) or not rows:
        raise DebloatError("Incomplete package inventory.")
    return [rows] if isinstance(rows, dict) else rows


def _classify(row, required_by):
    name = row.get("Name") or ""
    spec = CATALOG.get(name)
    entry = {
        "id": "store:" + (row.get("FullName") or name),
        "name": spec["display"] if spec else PROTECTED_APPS.get(name, (name,))[0],
        "package": name,
        "version": str(row.get("Version") or ""),
        "kind": "store",
        "full_name": row.get("FullName") or "",
        "family": row.get("Family") or "",
        "publisher": row.get("Publisher") or "",
        "publisher_id": row.get("PublisherId") or "",
        "architecture": str(row.get("Architecture") or ""),
        "signature": str(row.get("Signature") or ""),
        "framework": bool(row.get("Framework")),
        "location": row.get("Location") or "",
        "dependencies": sorted(d for d in (row.get("Dependencies") or []) if d),
        "required_by": sorted(required_by),
        "known": bool(spec),
        "description": spec["description"] if spec else "",
        "consequence": spec["consequence"] if spec else "",
        "category": spec["category"] if spec else "Other",
        "action": SETTINGS,
    }
    tier, removable = PROTECTED, False
    if row.get("NonRemovable") or entry["signature"] == "System":
        entry["category"], reason = "System", "Windows system component. It cannot be removed."
    elif entry["framework"]:
        entry["category"], reason = "Framework", "Shared framework used by other apps."
    elif required_by:
        reason = "Required by " + ", ".join(sorted(required_by)[:3]) + "."
    elif name in PROTECTED_APPS:
        entry["category"], reason = "Windows", PROTECTED_APPS[name][1]
    elif name.startswith(PROTECTED_PREFIXES) or (
        name.startswith("Microsoft.") and name.endswith(("Extension", "Extensions"))
    ):
        entry["category"], reason = "Framework", "Shared runtime, codec or language component."
    elif not spec:
        tier, reason = REVIEW, "Not on the curated list. Remove it from Installed apps if you are sure."
    elif entry["signature"] != "Store":
        tier = REVIEW
        reason = (
            f"Installed outside the Microsoft Store ({entry['signature'] or 'unsigned'}). Not touched."
        )
    elif spec["publisher_id"] and entry["publisher_id"] != spec["publisher_id"]:
        tier, reason = REVIEW, "Publisher does not match the curated package. Not touched."
    elif not FULL_NAME.fullmatch(entry["full_name"]) or not entry["full_name"].startswith(name + "_"):
        tier, reason = REVIEW, "Unexpected package identity. Not touched."
    else:
        tier, removable, reason = spec["tier"], True, spec["description"]
    if removable and (
        entry["family"] != name + "_" + entry["publisher_id"]
        or not entry["full_name"].endswith("_" + entry["publisher_id"])
        or not entry["full_name"].startswith(name + "_" + entry["version"] + "_")
    ):
        tier, removable, reason = PROTECTED, False, "Windows returned an inconsistent package identity."
    entry.update(tier=tier, removable=removable, reason=reason)
    return entry


def store_apps():
    """Current user's Store packages, classified. Read-only."""
    rows = _store_rows()
    if not isinstance(rows, list) or not all(
        isinstance(r, dict) and r.get("Name") and r.get("FullName") for r in rows
    ):
        raise DebloatError("Incomplete package identity. Removal cannot be verified.")
    users = {}
    for row in rows:
        for dep in row.get("Dependencies") or []:
            if dep and dep != row.get("FullName"):
                users.setdefault(dep, set()).add(row["Name"])
    return [_classify(r, users.get(r.get("FullName"), set())) for r in rows]


UNINSTALL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
SOURCES = (
    (reg.HKEY_LOCAL_MACHINE, reg.KEY_WOW64_64KEY, "machine"),
    (reg.HKEY_LOCAL_MACHINE, reg.KEY_WOW64_32KEY, "machine (32-bit)"),
    (reg.HKEY_CURRENT_USER, 0, "user"),
)
FIELDS = (
    "DisplayName",
    "DisplayVersion",
    "Publisher",
    "SystemComponent",
    "ParentKeyName",
    "ReleaseType",
    "EstimatedSize",
    "InstallDate",
    "InstallLocation",
    "WindowsInstaller",
)


def _registry_rows():
    """Raw Uninstall entries from both registry views and the current user. Read-only."""
    rows = []
    for hive, view, scope in SOURCES:
        try:
            root = reg.OpenKey(hive, UNINSTALL, 0, reg.KEY_READ | view)
        except OSError:
            continue
        with root:
            for i in range(reg.QueryInfoKey(root)[0]):
                try:
                    key = reg.EnumKey(root, i)
                    with reg.OpenKey(root, key) as handle:
                        row = {"Key": key, "Scope": scope}
                        for field in FIELDS:
                            try:
                                row[field] = reg.QueryValueEx(handle, field)[0]
                            except OSError:
                                pass
                        rows.append(row)
                except OSError:
                    continue
    return rows


def desktop_apps(rows=None):
    """Classic installed software. Listed for review only; never removed here."""
    seen, apps = set(), []
    for row in _registry_rows() if rows is None else rows:
        name = str(row.get("DisplayName") or "").strip()
        if (
            not name
            or row.get("SystemComponent") == 1
            or row.get("ParentKeyName")
            or str(row.get("ReleaseType") or "") in ("Update", "Hotfix", "Security Update")
            or re.fullmatch(r"KB\d+", str(row.get("Key") or ""))
        ):
            continue
        version = str(row.get("DisplayVersion") or "").strip()
        publisher = str(row.get("Publisher") or "").strip()
        mark = (name.lower(), version, publisher.lower(), row.get("Scope"), row.get("Key"))
        if mark in seen:
            continue
        seen.add(mark)
        size = row.get("EstimatedSize")
        apps.append(
            {
                "id": f"desktop:{row.get('Scope', '')}:{row.get('Key', name)}",
                "name": name,
                "package": publisher,
                "version": version,
                "category": "Desktop app",
                "tier": REVIEW,
                "reason": "Manage this program from Windows Installed apps.",
                "kind": "desktop",
                "removable": False,
                "scope": row.get("Scope", ""),
                "size_mb": round(size / 1024, 1) if isinstance(size, int) and size > 0 else None,
                "install_date": str(row.get("InstallDate") or ""),
                "location": str(row.get("InstallLocation") or ""),
                "msi": row.get("WindowsInstaller") == 1,
                "action": SETTINGS,
            }
        )
    return apps


def inventory(desktop=True):
    """All Store packages for the current user, then classic apps. Plain dicts, read-only."""
    store = sorted(
        store_apps(),
        key=lambda e: (TIERS[e["tier"]], not e["removable"], e["category"], e["name"].lower()),
    )
    classic = sorted(desktop_apps(), key=lambda e: e["name"].lower()) if desktop else []
    return store + classic


def remove(entry):
    """Remove one curated Store package for the current user. Raises DebloatError on refusal."""
    if not isinstance(entry, dict) or entry.get("kind") != "store":
        raise DebloatError("Classic apps are removed from Settings > Apps > Installed apps.")
    name, full = entry.get("package"), entry.get("full_name") or ""
    if name not in CATALOG:
        raise DebloatError("This package is not on the curated removal list.")
    if (
        not FULL_NAME.fullmatch(full)
        or not full.startswith(name + "_")
        or entry.get("id") != "store:" + full
    ):
        raise DebloatError("Package identity is malformed. Refresh and try again.")
    live = next((e for e in store_apps() if e["id"] == entry["id"]), None)
    if live is None:
        raise DebloatError("Package is no longer installed in this version. Refresh and try again.")
    for key in IDENTITY:
        if live[key] != entry.get(key):
            raise DebloatError(f"Package changed since the scan ({key}). Refresh and try again.")
    if not live["removable"]:
        raise DebloatError(live["reason"])
    powershell(f"Remove-AppxPackage -Package '{full}'", timeout=180)
    if any(e["family"] == live["family"] for e in store_apps()):
        raise DebloatError("Windows still reports the package installed. Check Installed apps.")

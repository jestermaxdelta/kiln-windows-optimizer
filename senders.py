"""Windows notification preferences for recognised, already-registered application senders."""

import re
import winreg as reg

from engine import CV, Setting

ROOT = CV + r"\Notifications\Settings"
# Deliberately no system components, account prompts or security software.
NAMES = {
    "com.squirrel.discord.discord": "Discord",
    "com.squirrel.medal.medal": "Medal",
    "com.squirrel.slack.slack": "Slack",
    "com.squirrel.teams.teams": "Teams",
    "com.roblox.player": "Roblox",
    "com.t3tools.t3code": "T3 Code",
    "brave": "Brave",
    "ai.opencode.desktop": "OpenCode",
    "spotify": "Spotify",
    "chrome": "Google Chrome",
    "microsoft.screensketch_8wekyb3d8bbwe!app": "Snipping Tool",
    "msteams_8wekyb3d8bbwe!msteams": "Teams",
    "microsoft.windowsstore_8wekyb3d8bbwe!app": "Store",
    "microsoft.windowsphotos_8wekyb3d8bbwe!app": "Photos",
    "spotifyab.spotifymusic_zpdnekdrzrea0!spotify": "Spotify",
    "com.squirrel.whatsapp.whatsapp": "WhatsApp",
    "com.squirrel.signal.signal": "Signal",
    "com.squirrel.discordptb.discordptb": "Discord PTB",
    "com.squirrel.discordcanary.discordcanary": "Discord Canary",
    "microsoft.bingweather_8wekyb3d8bbwe!app": "Weather",
    "microsoft.bingnews_8wekyb3d8bbwe!appexnews": "News",
}


def make_item(sender):
    title = NAMES.get(sender.lower())
    if re.fullmatch(r"FirefoxToast-[a-zA-Z0-9]{8,32}", sender):
        title = "Firefox"
    if not title:
        return None
    return Setting(
        "toast:" + sender,
        "Focus",
        "Mute " + title,
        "Turn off Windows notifications for this sender. In-app overlays and sounds are separate.",
        "Sender",
        "app-window",
        "registry",
        (ROOT + "\\" + sender, "Enabled"),
        [reg.REG_DWORD, 0],
        "May hide messages, calls or reminders. Verify in Settings → System → Notifications after sign-in.",
    )


def settings():
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, ROOT) as key:
            names = [reg.EnumKey(key, i) for i in range(reg.QueryInfoKey(key)[0])]
    except OSError:
        return []
    return [item for name in names if (item := make_item(name))]

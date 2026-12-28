# Kiln

Kiln is a free Windows app that changes settings to cut background activity and distractions. It shows the old and new value before it saves anything, measures your PC before and after, and can put the old values back.

**[Download Kiln 2.3.1 for Windows x64](https://github.com/jestermaxdelta/kiln-windows-optimizer/releases/download/v2.3.1/Kiln-2.3.1-win-x64.zip)** (ZIP, 43 MB) · [Release notes and checksum](https://github.com/jestermaxdelta/kiln-windows-optimizer/releases/tag/v2.3.1) · [Full guide](GUIDE.md)

![Kiln's Overview page: live CPU, RAM and GPU graphs, the apps using the most memory, and the Run all optimizations button](docs/optimizations.png)

<sub>The pictures on this page are the real app, version 2.3.1, filled with sample data.</sub>

## Set it up

You need 64-bit Windows 11 or 10. Windows 10 has not been tested on a real PC yet.

1. **[Download the ZIP](https://github.com/jestermaxdelta/kiln-windows-optimizer/releases/download/v2.3.1/Kiln-2.3.1-win-x64.zip)**, right-click it and choose **Extract All**. Keep `Kiln.exe` next to its `_internal` folder.
2. **Open `Kiln.exe`** normally, not as administrator. It is unsigned, so Windows may show a warning. To check the download first, run the command below in the folder with the ZIP.
3. **Click Run all optimizations** on the Overview page. (To measure the difference later, [record a run](#check-whether-it-helped) first.) A checklist opens with the recommended changes ticked. Nothing has changed yet.
4. **Untick anything you do not want**, then click **Review changes**. You see the old value, the new value and the registry path of each setting.
5. **Click Apply changes.** Kiln saves each value, reads it back and says **Saved and verified**.

```powershell
Get-FileHash .\Kiln-2.3.1-win-x64.zip -Algorithm SHA256
# 7E31124CCF831BFD4AD6A4F9EFC7153287EA4216917447E7A4C445777F2C3ED0
```

## What Run all optimizations changes

Settings that are already right are skipped. These 12 start ticked:

- **Games:** turns Game Mode on and hides Game Bar launch tips.
- **Desktop:** turns off transparency, minimise animations and taskbar animations, and shortens the menu delay to 120 ms.
- **Ads and tips:** turns off Windows tips, the welcome screens after updates, suggestions in Settings, and suggested, pre-installed and manufacturer app offers.

Up to 25 more start unticked because you may miss what they turn off, such as background recording, lock screen alerts, cloud search, nearby sharing and file thumbnails. **Select all** ticks those too.

For less at once, **Profiles** has 12 smaller sets, such as Game session, Reduced motion and Quiet desktop.

## What each page changes

| Page | What you can change | Takes effect |
| --- | --- | --- |
| **Windows, Input, Focus, Privacy** | Explorer, taskbar, mouse, keyboard, notifications, app permissions | Sign out and back in if it does not show |
| **Graphics** | Game Mode, capture, which GPU an app uses, NVIDIA and AMD driver options | Restart the game or app |
| **Processor & RAM** | Power plan, CPU limits, screen and sleep timers | At once |
| **Startup** | Which of your apps start at sign-in | Next sign-in |
| **Apps** | Discord and Spotify hardware acceleration, app offers, sharing between devices | Reopen the app, or sign out and back in |
| **Network** | DNS servers, receive-side scaling, TCP receive window | At once |
| **Debloat** | Removes optional Store apps from your account | At once, permanent |
| **Storage** | Deletes the old `.tmp` files you tick | At once, permanent |

- **Admin rights:** only the Network changes ask for administrator approval, to apply and again to undo.
- **Restarts:** Kiln never restarts your PC. The review tells you when to reopen an app or sign out.
- **Left alone:** Windows security, updates, services and the page file.

## Undo

Open **History** and click **Restore batch**, or **Restore** next to one setting.

![Kiln's History page with 12 changes in one batch, a Restore batch button and a Restore button for each setting](docs/history.png)

Kiln writes the old value to `%LOCALAPPDATA%\Kiln\changes.json` before it changes a setting. If something else has changed that setting since, Kiln stops and leaves it alone.

**History cannot bring back** removed Store apps or deleted files. Back up their data first.

## Check whether it helped

1. Before you change anything, open **Compare**, start something you do often and click **Record A**. Kiln takes 30 readings, about one a second.
2. Apply your changes.
3. Do the same thing again and click **Record B**.

<img src="docs/compare.png" width="620" alt="Kiln's Compare page with run A, run B and the difference for CPU, memory, GPU, disk, network and available RAM">

Sample readings. Small differences like these can be chance, so repeat the runs. Compare shows how busy the PC is, not FPS or input lag. You can save the readings as CSV or as an HTML report.

## If something goes wrong

| Problem | Fix |
| --- | --- |
| A setting looks unchanged | Sign out and back in. A work or school policy can override it. |
| **Could not restore**, "Restore newer changes to the same control first" | In **History**, restore the newest change to that setting first. |
| A power setting will not restore | Switch back to the power plan it belongs to, then try again. |
| No internet after a DNS change | Stay on the same network, restore the DNS entry in **History** and approve the prompt. |
| Hardware details are missing | Click the refresh button at the top right. A busy PC can take longer than the 25 seconds Kiln waits. |

To remove Kiln, restore what you want back in **History**, close the app, then delete its folder and `%LOCALAPPDATA%\Kiln`.

Kiln has no account, telemetry or background service. It goes online only when you start a DNS or latency test, or when it checks a DNS server you just switched to.

## Run it from source

You need Git and 64-bit Python 3.12.

```powershell
git clone https://github.com/jestermaxdelta/kiln-windows-optimizer.git
cd kiln-windows-optimizer
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python app.py
```

The guide covers [tests and building the ZIP](GUIDE.md#build-and-test). See also [why these settings](reports/Windows%20performance%20tuning%20evidence.md), [network and graphics tests](reports/Network%20and%20graphics.md) and [third-party licences](notices).

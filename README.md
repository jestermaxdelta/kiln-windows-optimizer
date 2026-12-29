# Kiln

Kiln is a free Windows app that changes settings to cut background activity and distractions. You see every old and new value first, can measure your PC before and after, and can put the old values back.

**Good to know:** nothing changes until you confirm it, and Kiln never restarts your PC. Settings can be undone. Store apps you remove and files you delete with Kiln cannot, so back up their data first.

**[Download Kiln 2.3.1 for Windows x64](https://github.com/jestermaxdelta/kiln-windows-optimizer/releases/download/v2.3.1/Kiln-2.3.1-win-x64.zip)** (ZIP, 43 MB) · [Release notes](https://github.com/jestermaxdelta/kiln-windows-optimizer/releases/tag/v2.3.1)

![Kiln's Overview page: live CPU, RAM and GPU graphs, the apps using the most memory, and the Run all optimizations button](docs/optimizations.png)

<sub>The pictures show the real app with sample data.</sub>

## Set it up

You need 64-bit Windows 11 or 10. Windows 10 has not been tested on a real PC yet.

1. **Extract the ZIP:** right-click it and choose **Extract All**. Keep `Kiln.exe` next to its `_internal` folder.
2. **Check the download** if you like. Kiln is unsigned, so Windows may show a warning when you open it. Run this in the folder with the ZIP and compare the result:

   ```powershell
   Get-FileHash .\Kiln-2.3.1-win-x64.zip -Algorithm SHA256
   # 7E31124CCF831BFD4AD6A4F9EFC7153287EA4216917447E7A4C445777F2C3ED0
   ```
3. **Open `Kiln.exe`** normally, not as administrator.
4. **Click Run all optimizations.** A checklist opens. Untick anything you do not want. To measure the effect, [record a run](#check-whether-it-helped) before you do this.
5. **Click Review changes, then Apply changes.** Kiln saves each value, reads it back and says **Saved and verified**.

## What gets changed

These 12 changes start ticked. Kiln skips any you already have.

- **Games:** turns Game Mode on and hides Game Bar launch tips.
- **Desktop:** turns off transparency, minimise and taskbar animations, and shortens the menu delay.
- **Ads and tips:** turns off Windows tips, welcome screens after updates, suggestions in Settings, and suggested, pre-installed and manufacturer app offers.

The rest start unticked because you may miss what they turn off, such as background recording, lock screen alerts, cloud search and file thumbnails.

The other pages have more to pick from:

- **Windows, Input, Focus, Privacy:** Explorer, taskbar, mouse, keyboard, notifications, app permissions.
- **Graphics:** capture, which GPU an app uses, NVIDIA and AMD driver options.
- **Processor & RAM:** power plan, CPU limits, screen and sleep timers.
- **Startup, Apps:** what starts at sign-in, Discord and Spotify hardware acceleration.
- **Network:** DNS servers, TCP receive window, receive-side scaling. Only these ask for administrator approval, also to undo.
- **Debloat, Storage:** remove optional Store apps and old `.tmp` files for good.

## Undo

Open **History**. Restore the whole batch or one setting.

<img src="docs/history.png" width="620" alt="Kiln's History page with 12 changes in one batch, a Restore batch button and a Restore button for each setting">

If something else has changed a setting since, Kiln stops and leaves it alone.

## Check whether it helped

1. Before you change anything, open **Compare**, start something you do often and click **Record A**. It takes about 30 seconds.
2. Apply your changes, do the same thing again and click **Record B**.

<img src="docs/compare.png" width="620" alt="Kiln's Compare page with run A, run B and the difference for CPU, memory, GPU, disk, network and available RAM">

Small differences like these can be chance, so repeat the runs. Compare shows how busy the PC is, not FPS or input lag.

## If something goes wrong

- **A setting looks unchanged:** sign out and back in, or reopen the app it belongs to.
- **Could not restore:** restore the newest change to that setting first.
- **No internet after a DNS change:** stay on the same network and restore the DNS entry in **History**.

The [guide](GUIDE.md) has more fixes, every page in detail, how to remove Kiln and how to run it from source.

Kiln has no account, telemetry or background service. [Third-party licences](notices).

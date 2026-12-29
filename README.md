# Kiln

Kiln is a free Windows app that finds what is slowing your PC down and fixes what it safely can. You see every change first, can measure your PC before and after, and can put the old values back.

**Good to know:** nothing changes until you confirm it, and Kiln never restarts your PC. Settings can be undone. Store apps you remove and files you delete with Kiln cannot, so back up their data first.

**[Download Kiln 2.3.1 for Windows x64](https://github.com/jestermaxdelta/kiln-windows-optimizer/releases/download/v2.3.1/Kiln-2.3.1-win-x64.zip)** (ZIP, 43 MB) · [Release notes](https://github.com/jestermaxdelta/kiln-windows-optimizer/releases/tag/v2.3.1)

![Kiln's Home page: "6 things are holding this PC back", an Optimize this PC button and a ranked list of findings, each with a fix or a guide](docs/optimizations.png)

<sub>The pictures show the real app with sample data.</sub>

## Set it up

You need 64-bit Windows 11 or 10. Windows 10 has not been tested on a real PC yet.

1. **Extract the ZIP:** right-click it and choose **Extract All**. Keep `Kiln.exe` together with the other files.
2. **Check the download** if you like. Kiln is unsigned, so Windows may show a warning when you open it. Run this in the folder with the ZIP and compare the result:

   ```powershell
   Get-FileHash .\Kiln-2.3.1-win-x64.zip -Algorithm SHA256
   # 7E31124CCF831BFD4AD6A4F9EFC7153287EA4216917447E7A4C445777F2C3ED0
   ```
3. **Open `Kiln.exe`** normally, not as administrator.
4. **Wait a few seconds.** Kiln checks the PC by itself and lists what it found, biggest first. Checking changes nothing.
5. **Click Optimize this PC.** You get a plan made for your PC. Choose **Recommended** or **Maximum performance**, untick anything you do not want, then click **Apply**. To measure the effect, [record it first](#check-whether-it-helped).

Kiln saves each old value, makes the change and reads it back. Then it shows what was done, what was not and why, and what still needs a restart. If the PC is already in good shape, Kiln says so.

## What gets changed

Every setting shows what it does, what it costs you, how good the evidence is and its value now.

- **Recommended:** safe and useful on your PC. These start ticked. It can be a short list. If it is empty, the basics are already right and Kiln points you to Game Boost and the hardware check.
- **Situational:** can help, but costs heat, power or a feature. **Maximum performance** ticks these too.
- **Experimental:** worth testing one at a time. Never ticked for you.
- **Manual:** can break something you use, such as Intel and HP services, Xbox services or memory compression. Each one has its own warning and is applied alone. No button ticks these for you.

Some findings are not settings, such as memory running below its rated speed or a 165 Hz screen set to 60 Hz. Kiln explains those step by step.

The other pages:

- **Game Boost:** slows the background apps you pick while you play, and puts them back when the game closes. It closes nothing and leaves anti-cheat, security, audio and drivers alone.
- **Tweaks:** every setting, with search. Also DNS and latency tests, saved sets, and popular tweaks that Kiln left out and why.
- **Apps & cleanup:** startup apps, running apps, Store apps and storage. Removing apps and deleting files is permanent.
- **Results:** tests and History.

<img src="docs/boost.png" width="620" alt="A running Game Boost: background CPU use went from 10.6% to 1.9%, with a list of the slowed apps and a Stop boost button">

## Undo

Click **Undo all** right after a change, or open **Results → History** later. Undo a whole batch or one setting.

<img src="docs/history.png" width="620" alt="Kiln's History with 17 changes in one batch, an Undo all button and an Undo button for each setting">

If something else has changed a setting since, Kiln leaves the newer value alone and tells you what to do.

## Check whether it helped

Lower background use does not always mean more FPS, so Kiln never promises a number.

1. Start your game, open **Results → Game FPS** and record the same scene twice.
2. Make your change and record it three times.
3. Undo the change and record it once more. If your PC simply got warmer, this shows it.

<img src="docs/compare.png" width="620" alt="Three runs without the change and three with it, and the answer: no measurable difference">

Kiln only calls it faster when the difference is bigger than the normal ups and downs between your runs. "No measurable difference" is a common answer. **Idle PC** does the same for background load, and **Everyday work** compares two 30-second recordings of any job.

## If something goes wrong

- **A setting looks unchanged:** sign out and back in, or reopen the app it belongs to.
- **Undo was refused:** Kiln says why and what to do. Usually you need to undo a newer change to the same setting first.
- **No internet after a DNS change:** stay on the same network and undo the DNS entry in **Results → History**.

The [guide](GUIDE.md) has more fixes, every page in detail, how to remove Kiln and how to run it from source.

Kiln has no account, telemetry or background service. FPS is measured with [PresentMon](https://github.com/GameTechDev/PresentMon) by Intel, which is included. [Third-party licences](notices).

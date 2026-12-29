# Kiln guide

Kiln is a portable Windows optimizer. It runs on your PC only, with no account, telemetry or background service. New here? Start with the [README](README.md). This guide covers each page in detail, the limits, recovery and how to build Kiln.

**[Download for Windows x64](https://github.com/jestermaxdelta/kiln-windows-optimizer/releases/latest)** · [What you can change](#coverage-and-limits) · [Build from source](#build-and-test)

| You want to | Open |
| --- | --- |
| See what slows this PC down and fix it | **Home** |
| Get background apps out of the way of a game | **Game Boost** |
| Change one thing, or look for a tweak | **Tweaks**, or **Ctrl+K** from any page |
| Stop startup apps, remove Store apps, free up space | **Apps & cleanup** |
| Find out if a change helped, or undo it | **Results** |

## Run

Kiln is built for 64-bit Windows 10 and 11. Windows 10 has not been tested on real hardware yet.

Extract the whole folder and open **Kiln.exe** normally. It is unsigned, so check the SHA-256 against the release. Nothing is installed. Some changes need administrator rights, and so does undoing them. On most PCs Windows asks for your approval each time. If User Account Control on your PC is set to never notify, Windows does not ask: those changes start as soon as you press the button. Kiln reads that setting, never changes it, and tells you before you press which of the two will happen. Those changes need the packaged Kiln.exe. A copy run from source shows them but cannot make them.

**Coming from an earlier version:** close it first and extract Kiln to a new folder. If `%LOCALAPPDATA%\Kiln` does not exist yet, Kiln copies your earlier history, recordings and removal receipts there once. It never overwrites or merges a folder that is already there. Undo changes made with another tool, such as WinTune, in that tool.

## Home

The check starts by itself and only reads. It looks at the screen, memory, graphics card, power settings, drives, startup apps, background load, network tuning, firmware, driver settings and leftovers from old tweak packs. The mark at the top fills as checks finish.

Findings are ranked by how much they usually matter. Each has one of these:

- **Fix** opens a short review of that one change.
- A button to the right Windows page or Kiln page.
- **How to fix** for things software cannot change, such as a memory profile in the firmware.

**Why** explains the finding, what to expect and the source. When there is no reliable figure, Kiln says so. Anything it could not read is listed under **Not checked**, not guessed.

### Optimize this PC

The plan is built from what this PC has. Choose **Recommended** or **Maximum performance** at the top. Each shows how many changes it holds. Untick whatever you want to keep.

If Recommended is empty, the basics are already right on this PC and nothing is ticked. Kiln then points to Game Boost and the hardware check, where a gain is most likely, and to the extras under Maximum performance. **Also worth doing** lists what helps but is not a setting, such as startup apps to review or the memory profile.

| Group | Meaning | Ticked |
| --- | --- | --- |
| Recommended | Safe for this PC and worth having | Always |
| Situational | Can help, but costs heat, power or a feature | By **Maximum performance** |
| Experimental | Worth testing one at a time, no reliable gain shown | Never |
| Manual | Can break something you use | Not in the plan at all |

A new power plan brings its own power settings, so Kiln does not change both in one go. Apply the plan, then open the page again.

The result page uses these words:

- **Applied:** Windows reports that the new value is in use.
- **Saved and read back:** the value is stored. Whether a program uses it is up to that program.
- **Restart to finish** and **Sign out to finish:** stored, but not active yet. Kiln never restarts your PC.
- **Not applied:** with the reason. Nothing was changed there. The rest of the batch carries on.
- **Not confirmed:** something may have been written, but Windows did not confirm it. It keeps its **Check again** and **Undo** buttons.

## Game Boost

Pick a running game. Kiln lists the apps it can slow and the ones it leaves alone, with the reason. While the game runs, the ticked apps get a lower priority and Windows power throttling. When the game closes, or you stop the boost or close Kiln, each app gets its old values back. Closing Kiln waits until that is done. If Kiln is cut off, it repairs this the next time it opens, before a new boost can start. If it cannot tell whether an app is still slowed, it leaves the app alone and names it on Home, so you can close and reopen it.

Two Windows settings weaken a boost. With the policy that turns off power throttling, efficiency mode may have no effect, so a boost may only half work. Best performance mode can do the same. Kiln says so on this page.

It never closes an app, puts an app back as soon as it plays or records sound, and never touches Windows, security, audio, driver or anti-cheat processes. Leave an app unticked if you use it next to the game. Kiln does not touch the game itself unless you tick the experimental CPU option, which gives the game one thread of every core except the first. If the game refuses that, Kiln skips it and does not try again.

The report shows background CPU use before and during the game. That is not an FPS figure. Use **Results** for that.

## Tweaks

Every setting by category. Each row shows what it does, its cost, its group, the value now, how good the evidence is, and whether it needs administrator rights or a restart. Use the search box or the two filters. Greyed rows do not apply to this PC and say why.

Tick what you want, choose **Review changes**, then **Apply**. Some settings have several values, so they show **Choose** instead of a tick box.

**Network.** *DNS test* times 36 lookups per address, for your own DNS servers and for Cloudflare, Quad9 and Google. It sends a fixed list of public names over unencrypted DNS. A faster DNS server can open websites sooner. It does not change ping in a game. *Latency* compares a quiet connection with a download you start yourself, using 20 small pings each to your router and Cloudflare. *Adapter* shows speed and error counters. Use these on networks you control, and skip them on a VPN or a work or school network. See [network and graphics testing](reports/Network%20and%20graphics.md).

**Saved sets.** A set is a list of ordinary Windows and app settings. Twelve are included, and one row combines them all. Save your own as a file and open it on another PC. A file can only hold setting names, never commands or registry paths, and you always review it first. Settings that belong to one PC, such as power, driver, system and manual settings, cannot be saved in a set. A set goes through the same checks as the plan, so anything that does not suit this PC is left out, with the reason.

**Manual.** For changes that can break something you use. Open one, read its warning, tick that you have read it, and apply that one change.

- *Intel and HP services:* every installed service with Intel or HP in its name. For the ones Kiln knows, it says what they do and what stops working. The others carry a warning that Kiln cannot tell whether your PC needs them. Make a restore point before you turn one of those off. Services for storage, startup, network, display or drivers are listed but locked, with the reason.
- *Xbox services:* sign-in, Game Pass, Minecraft, cloud saves and controllers rely on them.
- *Memory compression:* the warning shows how much memory this PC has. Choose **Check now** first, because only an administrator can read it.

These are never part of Optimize, Maximum performance, a set or an import.

**Left out, and why.** Popular tweaks that Kiln does not offer, with the reason.

## Apps & cleanup

- **Startup:** turn the sign-in apps of your own account off and on. This can be undone. Apps that start another way are listed, and Windows switches those.
- **Running now:** live CPU, memory and graphics use, and the busiest apps. **Close** asks the app to close, so it can still save your work. Kiln never forces an app to quit.
- **Store apps:** removes apps from your account for good. Frameworks, system parts, unknown apps and apps that others depend on are locked. Kiln checks each app again right before removing it, stops at the first problem and saves a receipt in `%LOCALAPPDATA%\Kiln\removals`. An app can come back after a Windows update. Desktop programs are listed, but you remove those in Windows.
- **Storage:** deletes only `.tmp` files you tick, directly in your own Temp folder, older than a week and unchanged. They skip the Recycle Bin. **Large files** lists the 20 biggest files in a folder and deletes nothing.

**Removing apps and deleting files cannot be undone.** Back up their data first.

## Results

**Game FPS** records frames with PresentMon, which comes with Kiln. The first time, Windows may need one permission. Kiln shows the command and never runs it for you. You can also open a PresentMon CSV. Record two runs as your PC is now, three with your change, then undo it and record one more, all in the same scene. The last run shows whether the PC itself got slower or faster meanwhile. Kiln compares average FPS, the slowest moments and slow frames. If a setting changes or Game Boost starts or stops during a run, that run is thrown away.

**Idle PC** does the same for background load, with ten-second runs.

Both name a winner only when the difference is bigger than the spread between your own runs. Runs that do not match, for example another screen resolution or driver, get no verdict. The same goes for a file you open yourself when Kiln cannot tell how it was recorded: you see the numbers and judge them.

**Everyday work** is for jobs without a frame rate, such as an export. Record A, make your change, do the same job and record B. Each takes 30 seconds. You can say how it felt, save a report or CSV, and open the changes made in between. It shows how busy the PC was, not FPS or input lag. If the saved recordings cannot be read, Kiln keeps the original file.

**History** lists each change with an **Undo** button, newest first, and **Undo all** for a batch. Each entry shows the old value and the one Kiln set. **Check again** re-reads a change Kiln could not confirm and writes nothing. A change that failed without writing anything has no Undo. History is not a system restore point.

## Coverage and limits

| Area | In Kiln | Left to you |
| --- | --- | --- |
| Processor and memory | Power plan and power settings, memory and page file checks | Firmware settings and memory profiles. Kiln does not overclock or empty memory |
| Graphics | Refresh rate check, NVIDIA and AMD driver options, graphics card per game, Game Mode, capture | Settings inside a game, driver profiles per game |
| Network | DNS, download tuning, adapter options, tests | Your router, data limits |
| Windows, privacy, input | Effects, Explorer, notifications, ads, app permissions, mouse and keyboard | Work or school policies can override these |
| Apps | Startup apps, Store apps, Discord and Spotify graphics option | Other apps' own settings |

Kiln never changes Windows Defender, Windows Update, SmartScreen, account control, encryption or CPU protections.

History and recordings are in `%LOCALAPPDATA%\Kiln`. Old values of administrator changes are also kept in `C:\Program Files\Kiln.MachineHistory`, where only an administrator can change them. These files can contain program paths, app names and network details, so do not share them casually.

## If something goes wrong

- **A setting looks unchanged.** Sign out and back in, restart, or reopen the app it belongs to. A work or school policy can override it.
- **Undo was refused.** Kiln says why. Undo the newest change to the same setting first. A power setting needs its original power plan to be active. If another program changed the value, Kiln leaves it alone and you set it by hand.
- **A change could not be confirmed.** Open **Results → History** and choose **Check again**, then undo it if needed.
- **No internet after a DNS change.** Stay on the same network and undo the DNS entry in History. If that fails, follow [Restoring the connection](reports/Network%20and%20graphics.md#restoring-the-connection).
- **Something is under Not checked.** Windows did not answer in time or does not report it on this PC. Choose **Check again**.
- **Game FPS cannot record.** Follow the permission step on that page, or open a PresentMon CSV.

To remove Kiln, undo the settings you want back, close it, and delete its folder, `%LOCALAPPDATA%\Kiln` and `C:\Program Files\Kiln.MachineHistory` if it exists.

## Evidence and implementation

Read the [Windows performance tuning evidence](reports/Windows%20performance%20tuning%20evidence.md).

- [app.py](app.py) starts Kiln. The pages are in [ui](ui). [words.py](ui/words.py) holds the plain wording.
- [workflows.py](workflows.py) plans, applies and undoes. [engine.py](engine.py) handles value types and the history file. [elevation.py](elevation.py) runs approved administrator changes. See the [engine notes](docs/engine-api.md) and [what the plans pick](docs/core-plans.md).
- Settings come from [catalog.py](catalog.py), [extras.py](extras.py), [senders.py](senders.py), [power_tuning.py](power_tuning.py), [machine.py](machine.py), [oem.py](oem.py) and [tuning.py](tuning.py).
- [hwcheck.py](hwcheck.py) runs the checks on Home, [boost.py](boost.py) the game sessions and [bench.py](bench.py) the FPS and idle tests.
- [debloat.py](debloat.py) and [removals.py](removals.py) handle Store apps. [maintenance.py](maintenance.py) checks files before deletion.
- See [notices](notices) and the [Lucide license](assets/LUCIDE-LICENSE.txt).

## Build and test

Use 64-bit CPython 3.12 on Windows. In PowerShell, from the project folder:

~~~powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m unittest discover -s tests -v
.\.venv\Scripts\python smoke.py
.\.venv\Scripts\python app.py
.\build.ps1
~~~

[demo.py](demo.py) is a pretend PC. The interface tests, `smoke.py` and the pictures run the real window and engine against it, so they change nothing on your computer. The other tests use temporary files, one temporary registry key that is removed again, and simulated hardware. `build.ps1` downloads the pinned PresentMon and checks its SHA-256 before it packs the ZIP into `dist`.

Run the packaged Kiln.exe with `--self-test` for a hidden start, a real read-only check and every page. Add `--lab-test` to also read the network adapter and graphics driver. Exit code 0 means everything answered, 2 that a part did not, 3 that Kiln is already open and 4 that DNS answers cannot be read.

The checks on GitHub run the tests, the build, the smoke run and both self-tests from the extracted ZIP.

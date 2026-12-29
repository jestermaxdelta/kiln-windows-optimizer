# Kiln — AIO Windows Optimizer

See what’s slowing down your PC, change one setting and measure the difference.

Kiln is a portable Windows utility for tracking CPU, memory and GPU use, reviewing system settings and comparing the same workload before and after a change. The app runs locally with no account, telemetry or background service.

**[Download for Windows x64](https://github.com/jestermaxdelta/kiln-windows-optimizer/releases/latest)** · [What you can change](#coverage-and-limits) · [Build from source](#build-and-test)

![Kiln Compare on Windows with two illustrative 30-sample runs](docs/compare.png)

*The figures above are examples. Record the same workload twice on your own PC before drawing conclusions.*

| Start with a question | Open | What to look for |
| --- | --- | --- |
| What is using my PC? | **Overview → Running apps** | Live graphs and the apps using the most CPU and memory |
| Did the change help? | **Compare** | Two 30-sample recordings, CSV export and printable reports |
| What will this profile change? | **Profiles → Review changes** | The original value, proposed value and tradeoffs for each setting |
| How do I undo it? | **History** | Verified settings and their original values. File deletion and uninstalling apps are permanent. |

## Upgrading to Kiln 2.3

Close earlier versions before opening Kiln. Extract the ZIP to a new folder. If `%LOCALAPPDATA%\Kiln` does not exist, Kiln copies the previous journal, saved recordings and JSON removal receipts there on first launch. It leaves the originals intact. An existing Kiln folder is never overwritten or merged. Continue using this version to avoid splitting your history across two folders.

Previous profile files remain readable. New exports use the Kiln profile format. Imported settings always go through review.

## Run

Built for 64-bit Windows 10 and 11. Windows 10 hardware testing is outstanding.

Extract the entire folder and run **Kiln.exe** alongside its _internal folder. The build is unsigned. Check the SHA-256 against the release. No install, admin launch, cloud service or separate Python runtime is needed. Network edits and their restoration request administrator approval through UAC. Some Windows features require Windows PowerShell, management services or GPU performance counters. Missing counters display a dash.

1. Look at **Overview** and **Running apps** during the slowdown. CPU shows a short sample and memory sums working sets by executable name, so shared pages can be counted twice. Refresh to repeat the process snapshot. The Windows button lists detected windows for an app. Save work before requesting a normal close. Kiln never force-kills a process.
2. Record A in **Compare** under a repeatable workload. Change one thing. Relaunch affected software or sign out if prompted. Repeat the same workload for B. Each run stores 30 samples roughly a second apart. Export raw data to CSV before replacing a run. Compare measures utilisation. Measuring FPS or input delay requires separate capture tools.
3. Use **Ctrl K** or the sidebar. Select individual settings, then **Review changes** to inspect exact values, paths and tradeoffs. Cancelling the dialog writes nothing. Settings that conflict in a selection replace each other. Verify the result in the app or Windows.
4. Open **History** to restore reversible edits, newest first. Changes are saved and verified individually, so a failed batch can be partially applied. A pending entry means the operation could not be verified. Restore checks the current value and refuses to overwrite a different value. The journal is not a system restore point.

## Network and graphics

**Network → DNS test** times 36 direct IPv4 lookups per address and reports valid replies, typical latency and the slower end of the distribution. The optional test sends a fixed list of public names over unencrypted DNS to your first two configured IPv4 servers and both servers for Cloudflare, Quad9 and Google. The results can be exported to CSV, including resolver addresses. A provider must pass on both addresses before you can review its settings. Choose the address you want first. The second address comes from the same provider. Restoring automatic DNS removes the manual IPv4 override.

**Network → Latency** compares a quiet link with a transfer you start. It sends 20 small ICMP echoes each to your router and Cloudflare. **Adapter & TCP** shows negotiated speed, MTU, error and discard counts and lets you restore normal TCP receive window auto-tuning and enable receive-side scaling if supported.

Use these tools only on networks you control. Skip direct tests and changes on VPNs, filtered networks and work or school connections. Kiln checks for virtual routes, Windows domain membership and name resolution policies. It cannot detect every restriction. The journal can include DNS addresses and adapter identifiers. A DNS override can interrupt private name resolution and applies across networks that use that adapter.

**Graphics → Driver controls** reads supported settings from the installed NVIDIA and AMD drivers. Every edit has its own review and History entry. Global changes can affect other games and apps. Test one change at a time. **Windows & games** contains the existing per-app preferences, capture controls and Windows guides.

See [network and graphics testing](reports/Network%20and%20graphics.md) for methodology, limitations, sources and recovery. Real Windows 11 testing covered network measurements, discovery and driver reads. Network and GPU writes and undo were tested with simulated settings.

## Checkups, profiles and software

**Overview → Run all optimizations** combines the built-in profiles into one checklist. Kiln skips duplicates, unavailable or already applied settings and controls in your existing selection. Recommended changes start checked. **Select all** includes optional changes to capture, notifications, input and sharing. Read the tradeoffs, uncheck anything you want to keep, then choose **Review changes → Apply changes**.

Kiln saves these reversible Windows preferences together in **History**. Use **Restore batch** to undo them, or **Restore** for a single setting. File deletion, app removal, app preferences, startup entries, power plans, drivers and network changes stay separate.

**Check this PC** on Overview inspects recent CPU, memory and GPU activity along with disk space, startup entries and selected power settings. Resource prompts require at least ten samples. A sustained high utilisation prompt can be normal for a demanding workload. No score or percentage improvement is inferred.

**Profiles** has 12 starting selections. Preview and uncheck unwanted items. The Edit button lets you trim a batch before review. Save profile exports portable catalog IDs to JSON. Import only stages recognised preferences, skipping missing and already-set items. The file cannot supply registry paths, commands, packages or values. **History** can restore an individual setting or all outstanding edits from a batch. Older single entries are still readable. Restoration stops if a control has changed or become unavailable.

**Processor & RAM → Active plan settings** queries supported AC and battery options, power policy and hardware limits. Switch plans separately from editing them. To undo a plan edit, first select its original plan. If your minimum CPU state prevents lowering the maximum, lower the minimum first and refresh. A 100% minimum requests a performance floor. CPU utilisation can still be low. Windows, firmware and drivers can override requests.

**Debloat** combines current-user Store packages with desktop installation records. Filter by category, removal eligibility or selection. Desktop sizes come from installer estimates and can be missing. Export writes a local JSON inventory, excluding install paths. Only explicitly selected Store apps are eligible for direct removal. A 146-name catalog includes legacy and regional variants. Unknowns, dependencies, frameworks, system packages and untrusted variants stay locked. Check the consequences for every selected item. Some optional apps are useful or provide OEM-specific hardware features.

The app rechecks identity and eligibility before each removal. On an error the queue stops, leaving any completed removals in place. Review the receipt under %LOCALAPPDATA%\Kiln\removals. A pending receipt means verification was interrupted. Applications may return after an update or appear in another account. There is no system-wide deprovisioning. Use Windows Installed apps for classic programs.

## Coverage and limits

| Area | In Kiln | Manual or conditional |
| --- | --- | --- |
| Processor and memory | Active power plan switching, module count, configured firmware readings, available RAM and process rankings | Check slots, stability and firmware profiles manually. No automatic overclock or cache flushing |
| Graphics | Per-executable adapter preference, Game Mode and capture preferences, NVIDIA and AMD global driver options, busiest GPU engine across adapters | Scheduling, desktop refresh rate, windowed optimisations and per-game driver profiles |
| Apps | Experimental Discord and Spotify desktop acceleration preferences, sign-in approval for existing per-user Run entries | Quit the client first. Confirm in the app after restart. Other versions, startup sources, browser controls and overlays use guided steps |
| Input and focus | Pointer, touchpad, repeat speed, accessibility shortcuts, notification senders and prompts | Hardware and build dependent. Muting alerts can hide important calls. Shortcut changes preserve other flags |
| Windows and privacy | Effects, menu delay, Explorer, suggested content, advertising ID and individual consent preferences | Build and policy dependent. Readback confirms stored values only. Restricting permissions may break calls, maps or sync |
| Storage and debloat | Read-only folder size scan, individual old temp files and a curated list of removable Store apps for this user | Windows tools for broader cleanup, drive optimisation and traditional uninstallers |
| Network | DNS and latency tests, IPv4 DNS, TCP tuning, RSS, adapter counters and live transfer rates | Delivery Optimisation, metered plans and traffic diagnostics |

**Permanent actions are separate.** Uninstallation can erase app data. Only exact eligible package identities can be selected. Back up local data before removing anything. The Store may no longer offer a reinstall. Temporary cleanup permanently deletes only individually checked, unchanged, top-level .tmp files older than seven days in the local Temp directory. It skips hard links, reparse points and inaccessible files. Close apps first. These actions, window closes and changes made in external tools are outside History.

The settings journal and last two recordings are stored in %LOCALAPPDATA%\Kiln. They can contain executable paths and startup names. Do not share them casually. The app has no telemetry, updater, persistent service or automatic tuning. It leaves Windows security, updates, timers, services and the page file alone. Keep the journal until you have restored any settings you want to reverse.

## If something goes wrong

- **A setting looks unchanged.** Sign out and back in, or reopen the app it belongs to. A work or school policy can override it.
- **Could not restore.** Restore the newest change to the same control first. A power setting needs its original plan to be active again.
- **No internet after a DNS change.** Stay on the same network, restore the DNS entry in **History** and approve the prompt. If that fails, follow [Restoring the connection](reports/Network%20and%20graphics.md#restoring-the-connection).
- **Hardware details are missing on Overview.** Click the refresh button at the top right. Kiln waits 25 seconds for Windows to answer, which can be too short on a busy PC.

To remove Kiln, restore the settings you want back in **History** and close the app. Then delete its folder and `%LOCALAPPDATA%\Kiln`, which holds your history and recordings.

## Evidence and implementation

Read [Windows performance tuning evidence](reports/Windows%20performance%20tuning%20evidence.md) and the [tweak pack review](reports/Pack%20review.md). The research compares six GitHub projects, vendor documentation, independent tests and community claims. Third-party packs and binaries are excluded.

- The catalog spans [catalog.py](catalog.py), [extras.py](extras.py), [senders.py](senders.py) and [power_tuning.py](power_tuning.py). [engine.py](engine.py) handles registry types, app preferences, power plans and the write-ahead journal.
- [monitor.py](monitor.py) handles hardware inventory, process samples, PDH and window requests. [maintenance.py](maintenance.py) contains the file checks. [debloat.py](debloat.py) and [inventory_ui.py](inventory_ui.py) implement package eligibility and removal.
- [app.py](app.py) and [visual.py](visual.py) provide the Qt interface. [art.py](art.py) regenerates the original icon. See [notices](notices) and the [Lucide licence](assets/LUCIDE-LICENSE.txt).

## Build and test

Use 64-bit CPython 3.12 on Windows. From the project directory in PowerShell run

~~~powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m unittest discover -s tests -v
.\.venv\Scripts\python smoke.py
.\.venv\Scripts\python app.py
.\build.ps1
~~~

The unit tests use temporary files, a unique temporary current-user registry key with cleanup, and simulated power plans. The GUI smoke test exercises real read-only inventory, switches pages, cancels a review, applies and restores a simulated batch against memory, records to temporary storage and saves local PNGs. Screenshots can show computer details and are ignored by Git. Run the packaged executable with --self-test for a hidden launch and hardware check. Add --lab-test on a connected machine to probe the network adapter, vendor workers and DNS packet decoding without sending test traffic. The release ZIP is written under dist.


### Saving a workload report

In **Compare**, choose **Save report with percentiles** to save a standalone HTML file. Open it locally or print to PDF. Each metric shows sample counts, means, the change in means and the nearest-rank 95th percentile. A missing reading contributes neither a sample nor a zero. A single run also works. The report contains run dates and resource statistics. It excludes process names, paths and the settings journal. **Export CSV** still saves the raw readings.

Overview links to **History** when an edit remains unverified. Review pending entries before changing the same controls again. When moving from WinTune or Illusion Tweaks, restore any overlapping changes in the original tool first. Kiln cannot apply another utility's recovery journals.

Windows checks run on pull requests, on pushes to main, on the release tag and on manual dispatch. They test the source, build the application, exercise the desktop workflow and run the self-test and lab diagnostics from the extracted ZIP. Manual runs and same-repository pull requests retain a test ZIP and checksum for seven days. The v2.3.1 tag stages a draft release after the same checks pass.

### Test one change

Kiln pairs recordings of the same workload and shows which settings changed between them.

1. In **Check this PC**, enter an optional workload label, such as “Editor export”, and select **Record baseline**. Let the recording finish. You can also start from **Compare**.
2. Review one selection and apply it as a batch. Repeat the same workload and record B with the same label. The comparison links to that batch in **History**. Inspect the entries before restoring. Kiln rechecks current values and stops on conflicts.
3. Record whether the workload felt better. Labels and ratings stay in local sample storage. Raw CSV remains unchanged. The counts show the usable readings for each run. Missing counters display a dash.

Replacing A leaves B available for export and suppresses differences until the pair matches again. Older recordings remain readable without an inferred batch. A pending edit, multiple batches, restoration or a change during recording can prevent a reliable link. Kiln cannot identify unrelated changes made in other tools.

If saved samples cannot be read, use **Compare → Copy original**. A fresh recording also backs up the original in the same directory before replacing it. If backup fails, the new run remains in memory and can still be exported.

**Import summary** displays a local Illusion Tweaks frame comparison separately from Kiln readings. The summary does not modify runs, settings or History. Kiln never infers FPS from utilisation.

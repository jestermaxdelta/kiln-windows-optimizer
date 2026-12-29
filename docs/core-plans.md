# What Optimize selects

Run `.venv\Scripts\python.exe -m tests.test_core_plans` to print both presets. Run `.venv\Scripts\python.exe -m unittest tests.test_core_plans` for the assertions. All devices, policies, drivers and readings are simulated. The restore test uses an in-memory registry and a temporary journal.

These are examples of ordinary installations. OEM power plans, drivers, service startup types and the presence of user preferences vary. The four cases model unmanaged Windows 11 build 26100 on mains power, Balanced, a 100% AC ceiling, default Game Mode and windowed settings left unset, historical recording off, the three visual effects explicitly enabled and a 400 ms menu delay. Only one CPU class has a parking control. NVIDIA reports an inherited 10 GB shader cache and a disabled idle application limit. There is no assumption that each PC has something to change.

| Simulated PC | Optimize | Maximum adds | Advice and review |
| --- | --- | --- | --- |
| 8 GiB laptop, hard disk | AC performance mode, opaque surfaces, fewer minimize and taskbar animations | Common group | Check disk activity at sign-in and background memory use by app |
| 16 GiB NVIDIA gaming desktop | Nothing | Desktop group, disable parking, global maximum GPU performance | Review Steam, Epic, GOG Galaxy, Battle.net and Riot individually. Leave sync alone. |
| 64 GiB AMD X3D desktop | Nothing | Desktop group | No specific advice |
| 16 GiB office desktop | Nothing | Desktop group and disable parking | No specific advice |

That is 4 and 4, 0 and 11, 0 and 9, and 0 and 10 changes. The common group shortens menu delay, disables AC PCIe link power saving and sets two automatic services to Disabled on their next start (DiagTrack and PcaSvc). The desktop group adds the three visual changes, AC energy preference 0 and an AC minimum CPU state of 100%. The tests verify selection only. Maximum can increase temperatures, reduce sustained performance or cost functionality. Never describe the number of changes as a speed gain.

## What stays experimental, and why

- Turning off power throttling (`hklm:power`). Game Boost slows background apps with efficiency mode, which Windows files under power throttling. Microsoft documents that the policy turns power throttling off. It does not say what happens to an app that was tagged on purpose, so Kiln treats the two as working against each other.
- Turning off USB selective suspend. Microsoft advises to leave it on.
- Service host regrouping. It saves a little memory and takes away the separation Windows added on purpose.
- On laptops also energy preference 0, a minimum CPU state of 100% and parking changes. Steady heat lowers the speed a laptop can hold.
- A menu delay that is already as short or shorter is never ticked.

An empty Recommended list ticks nothing and never opens Maximum by itself.

## What changes the recommendation

- A Power saver plan on mains prompts a switch to installed Balanced on an unmanaged PC. This changes battery policies too. Review a deliberate cooling limit before lifting a [maximum CPU state](https://learn.microsoft.com/windows-hardware/customize/power-settings/options-for-perf-state-engine-maxperformance) below 100%. Switching plans takes precedence. Never edit the previous plan in that batch.
- Best performance mode is limited to plugged-in mobile PCs with a readable Balanced overlay. On a desktop there is no evidence that moving every machine away from its existing power policy helps.
- Only a confirmed historical recording request with both capture flags enabled qualifies. The action loses the replay buffer. Leave ordinary manual capture alone. Only explicit off values qualify for Game Mode and [windowed optimizations](https://support.microsoft.com/windows/optimizations-for-windowed-games-in-windows-11-3f006843-2c7e-4ed0-9a5e-f9389e06d0ce). Preserve unrelated DirectX flags.
- An explicit RestartApps DWORD of 1 on a PC with at most 8 GiB qualifies. Warn that the workspace will no longer reopen. On larger PCs this stays a choice. Launchers are identified by direct executable basename for review only. Names do not establish cost or ownership.
- NVIDIA calls 0x10835016 [Idle Application Max FPS Limit](https://github.com/NVIDIA/nvapi/blob/main/NvApiDriverSettings.h). It stays opt-in. The internal background key remains compatible with older journal entries. Automatic shader compilation has been removed pending verified driver support.
- For a known, enabled [NVIDIA shader cache](https://www.nvidia.com/content/Control-Panel-Help/vLatest/en-us/mergedProjects/3D%20Settings/Manage_3D_Settings_%28reference%29.htm) up to 1 GiB, offer 10 GiB with more than 18 GiB free. Between 1 and 10 GiB reserve this for Maximum. These thresholds are Kiln policy. Only eviction can justify the extra space. Leave disabled, unknown and larger caches alone by default.
- On unmanaged Windows clients with at most 8 GiB and DisablePagingExecutive explicitly 1, offer 0 with a reboot and exact undo. [Microsoft documents this tracing override](https://learn.microsoft.com/windows-hardware/test/wpt/wpr-command-line-options). Leave SysMain, file cache policy, boot flags and page file changes for diagnosis. Their values alone cannot identify the original purpose or a safe previous configuration.
- Leave [Defender](https://learn.microsoft.com/defender-endpoint/mdav-scan-best-practices) intact. Scan CPU targets are averages, low priority matters under contention, and an always-busy PC may have no useful idle window. Review only after measuring scan overlap.
- [Delivery Optimization](https://learn.microsoft.com/windows/win32/delivery_optimization/downloadmode) can save WAN traffic by sharing on the LAN. A slow physical adapter does not prove update contention. Keep peering and rate limits unchecked. Restrict Store apps individually to preserve notifications and synchronization.
- Leave disabling Fast Startup and Explorer prelaunch and removing sign-in delays unchecked. They can lengthen boot or cause a launch burst. Leave demand-start services alone by default.

## Joining hardware findings to this plan

Look up a reviewed choice and reuse it. Keep the hardware evidence even if the choice is blocked. Use one control and one undo record per action. The same issue may appear on several screens.

| Hardware finding | Matching choice or guidance |
| --- | --- |
| cpu-cap, power-saver | `power:<active>:max:AC:100`, installed Balanced plan, or `overlay:ac` as applicable. Energy saver is separate. |
| game-mode, windowed-games | `AutoGameModeEnabled`, `dx:windowed` or `dx:windowed-vrr` |
| repair-paging-executive | `hklm:repair-paging` if eligible |
| startup-load, system-hdd | Use Startup review and storage advice once. Keep scheduled tasks and packaged apps separate from HKCU Run. |
| gpu-choice, repair of TCP window growth | Use the existing per-app `gpu:2:<path>` and network `stack:tcp` flows. The opposing restriction `tcp:restricted` shares the control `stack:tcp`, so only one of them can be outstanding. |
| SysMain and cache repairs | Keep the guidance separate from experiments which turn those settings in the opposite direction. |

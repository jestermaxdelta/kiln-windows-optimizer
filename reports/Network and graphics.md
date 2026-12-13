# Network and graphics testing

## Choosing DNS on the current connection

Resolver speed depends on routing, cache state and the queried name. Retest at different times on the same connection. A difference of a millisecond in a short run is weak evidence for switching. A resolver can affect how quickly names resolve and which content server an application discovers. Switching DNS does not reroute packets in a live match.

The IPv4 test compares the first two configured servers with the address pairs published by [Cloudflare](https://developers.cloudflare.com/1.1.1.1/ip-addresses/), [Google](https://developers.google.com/speed/public-dns/docs/using/) and [Quad9](https://docs.quad9.net/services/). The selected Quad9 service includes threat blocking. Consider differences in filtering, privacy and support for local names before switching.

* The test uses 12 fixed public names in three shuffled passes. It sends the same name to all distinct addresses concurrently, binding to the local address of the default IPv4 route. Queries bypass the Windows resolver cache. Repeated queries can hit warm upstream caches. The test does not read browsing history.
* Direct UDP queries expose the names and client network address to the resolver and potentially to intermediaries. A network can intercept these requests. The test does not authenticate provider identity or benchmark DNS over HTTPS, TCP fallback, IPv6 or browser-specific resolution.
* Each address gets 36 opportunities. A successful lookup requires a matching, non-truncated response containing an A answer within 1.3 seconds. Rank complete runs by median, then nearest-rank 95th percentile. The CSV also reports median absolute deviation as jitter. Incomplete samples are shown separately in the ranking. A single failed address disqualifies its public pair for that run. A successful response does not establish that the returned content is safe or correct.
* Results apply to one route snapshot. Repeat the test after changing Wi-Fi, enabling a VPN or moving between networks. Other routes and split tunnels can affect measurements.

### Restoring the connection

Kiln targets the default physical adapter by GUID and passes only its IPv4 instance to [Set-DnsClientServerAddress](https://learn.microsoft.com/en-us/powershell/module/dnsclient/set-dnsclientserveraddress?view=windowsserver2025-ps). A manual list overrides automatic configuration. The previous mode and manual list are recorded before the write. After a public switch Kiln tries to resolve example.com directly through the selected pair. If neither address works, it requests another elevation to restore the previous list. Check History even if verification failed.

If internet access breaks, reopen Kiln offline and restore the newest change on that adapter in History. If the adapter is no longer detected, open Windows Network Connections, select the original adapter's properties, then Internet Protocol Version 4. Restore automatic DNS if that was the previous mode, or re-enter the saved manual addresses in order. Keep a copy of any required custom DNS settings before changing networks.

## Where latency increases

Measure at idle first, then repeat while running a normal download or upload. Repeat both tests to check consistency. Each measurement uses [Windows ICMP echo](https://learn.microsoft.com/en-us/windows/win32/api/icmpapi/nf-icmpapi-icmpsendecho) for 20 rounds with a 900 ms timeout per destination. A zero can mean a sub-millisecond reply rounded by Windows. The two destinations are the default IPv4 gateway and Cloudflare at 1.1.1.1. Missing replies may reflect filtering or rate limiting. Median differences appear with at least 15 replies in each run. The number of replies and P95 help spot outliers.

If the router becomes slower too, compare Ethernet with Wi-Fi. If only the external path slows during transfers, repeat with uploads capped in the application. A sustained improvement can justify reviewing queue management on the router. Verify against the affected game or service because ICMP can be prioritised differently from application traffic.

The Windows controls are global. [TCP auto-tuning](https://learn.microsoft.com/windows-server/administration/windows-commands/netsh-interface) affects TCP receive windows. [Receive-side scaling](https://learn.microsoft.com/en-us/powershell/module/nettcpip/set-netoffloadglobalsetting?view=windowsserver2025-ps) distributes processing where the adapter and driver support it. Compare sustained downloads and CPU use. Avoid changing MTU, offloads or interrupt settings based only on a ping result.

## Driver controls

Kiln uses the vendor libraries installed by the display driver. Each operation runs in a disposable worker. Close games and other profile editors first. Review the global scope and confirm changes in the vendor panel after restarting the application. A successful readback confirms the stored setting. Game-specific overrides and application support determine its effect.

* [NVIDIA DRS](https://docs.nvidia.com/nvapi/group__drsapi.html) provides the base profile. [NVIDIA's settings definitions](https://github.com/NVIDIA/nvapi/blob/main/NvApiDriverSettings.h) supply identifiers and enumerated values. Supported options cover foreground and background frame limits, texture quality, preferred refresh, OpenGL threading, power policy and vertical sync. Missing or unknown driver values are skipped or marked unavailable. For a previous driver default, restore requests the profile default. A driver update can change what that means.
* [AMD ADLX 3D services](https://gpuopen.com/manuals/adlx/adlx-sdk-references/adlx-interfaces/3d-graphics/iadlx3dsettingsservices/) provide per-device support and state for Anti-Lag, Boost, Chill, Image Sharpening and Enhanced Sync. Kiln checks for conflicts between Chill and Anti-Lag or Boost before enabling them. Existing strength, resolution and frame range preferences stay under driver control.

A frame cap can trade peak FPS for GPU headroom. Compare the same replay with one limiter active. For texture filtering and sharpening, inspect moving edges and distant detail. For power policy, let the system reach sustained operating temperature. Check frame times and input feel in the game as well as utilisation in Compare. Restore changes in reverse order if the result is worse. If a driver upgrade invalidates History, use the vendor control panel to check the affected option.

# Assessment of the three supplied tweak packs

All three archives were inspected as data. No batch file, bundled executable or setup utility was run. The nine main batch variants included separate leave, remove and restore Windows Security choices. The same two PowerRun executables appeared across the archives. This review is static and cannot establish which commands ever succeeded on a particular PC.

| Archive | Main script labelled as leaving security alone | Treatment |
| --- | --- | --- |
| $1 v7 | 519 lines, including 305 registry command lines and three boot configuration commands | Retain only individually reviewable ideas. Avoid blanket boot and filesystem edits |
| $2 local account | 1,310 lines, including 488 registry command lines, 67 service-control lines and 80 optional-feature lines | The leave-security variant still attempts changes to exploit mitigations and UAC. It also includes broad vendor service matches. Excluded |
| $2 non-local account | 1,276 lines, including 484 registry command lines and 61 service-control lines | Some local-account changes are omitted. A different filename does not make the remaining blanket changes appropriate |

Counts describe source lines in the labelled variants. Script branches, multiple languages and failed commands can change the actual effect. The security-labelled restore scripts also contain unrelated tuning commands. They do not encode each PC’s prior configuration.

Kiln uses the underlying ideas of inspecting launchers, optional apps, capture, Game Mode, Explorer effects, suggestions and personalisation. It reads current settings, leaves the user in control of each selection and records individual originals. It can switch among plans already on the PC without importing a plan from a pack.

The app deliberately skips global boot timer overrides, forced memory compression changes, broad service shutdowns, driver suppression, security removal, machine-wide optional-feature removal and filesystem or paging changes. It cannot determine which previous tweaks were intentional or reconstruct pre-pack defaults. History only covers changes made by Kiln.

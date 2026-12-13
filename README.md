![Kiln](.github/banner.svg)

Kiln shows which apps are using your PC’s resources and helps you measure the effect of a Windows setting before you decide whether to keep it.

**[Download Kiln 2.3.0 for Windows x64](https://github.com/jestermaxdelta/kiln-windows-optimizer/releases/tag/v2.3.0)** · [Full guide](GUIDE.md) · [Build from source](#build-and-test)

## Run

1. On 64-bit Windows 10 or 11, download the portable ZIP. The build is unsigned. Compare its SHA-256 with the release before opening it.
2. Extract the entire folder. Keep **Kiln.exe** beside `_internal` and launch it as your normal user.
3. Reproduce the slowdown and open **Overview → Running apps**. Check which apps are using the most CPU and memory.

## Upgrading

Close all earlier versions and extract the ZIP into a fresh folder. If the Kiln data folder is new, Kiln copies your existing history, recordings and removal receipts into `%LOCALAPPDATA%\Kiln`. The original files stay in place. Keep using the new version so your history stays together.

![Kiln Compare showing two example runs](docs/compare.png)

## Compare a workload

| Step | In Kiln |
| --- | --- |
| Record a baseline | Open **Compare → Record A** and label a familiar workload. Run it for 30 samples. |
| Try one change | Preview a setting in **Profiles**, then choose **Review changes**. Apply it only if the tradeoff makes sense. |
| Repeat the work | Record B under the same conditions. Check the difference and how many readings were available. |
| Keep the evidence | Export the raw CSV or save a printable HTML report before replacing a run. |
| Undo the change | In **History**, restore the newest overlapping edit first. |

## Coverage and limits

CPU, memory and GPU readings show resource use. Measuring frame rates requires a separate capture. A dash means that a reading was unavailable.

**Back up important files.** History covers reversible settings. It cannot recover deleted files or removed app data. Network edits and their reversal request administrator approval. Windows 10 hardware validation is still pending.

## Build and test

Version 2.3.0 links [paired recordings](GUIDE.md#test-one-change) to a verified batch in History. You can also import an Illusion Tweaks frame summary.

Use 64-bit Python 3.12 on Windows and follow the [build and test steps](GUIDE.md#build-and-test). See the [third-party notices](notices) and [Lucide licence](assets/LUCIDE-LICENSE.txt).

![Kiln](.github/banner.svg)

Kiln is a portable Windows optimizer. Find resource-heavy apps, review settings and compare CPU, memory and GPU use before and after a change. Kiln runs locally without an account or telemetry.

**[Download Kiln 2.3.1 for Windows x64](https://github.com/jestermaxdelta/kiln-windows-optimizer/releases/tag/v2.3.1)** · [Full guide](GUIDE.md) · [Build from source](#build-and-test)

## Get started

1. On Windows 10 or 11 x64, download `Kiln-2.3.1-win-x64.zip` and its `.sha256` file. The build is unsigned. Check the [release instructions](https://github.com/jestermaxdelta/kiln-windows-optimizer/releases/tag/v2.3.1) to verify the download.
2. Close any earlier version. Extract the entire ZIP to a fresh folder and keep **Kiln.exe** beside `_internal`.
3. Open **Kiln.exe** as your normal user. Kiln keeps your history and recordings in `%LOCALAPPDATA%\Kiln` between upgrades.

## New in 2.3.1 · Run all optimizations

Choose **Overview → Run all optimizations** to review all 12 built-in profiles together. Opening the checklist makes no changes. Kiln skips duplicates, unavailable settings and values already set. Your existing selection stays separate.

- Start with **Recommended** or choose **Select all** to include optional settings. Check the tradeoffs first. Some options disable recording, alerts or sharing.
- Uncheck anything you want to keep, then choose **Review changes → Apply changes**.
- To undo the group, open **History → Restore batch**. Use **Restore** for a single setting.

![Kiln optimization checklist with recommended changes selected](docs/optimizations.png)

## Compare a workload

| Step | In Kiln |
| --- | --- |
| Record a baseline | Open **Compare → Record A** and label a familiar workload. Run it for 30 samples. |
| Try one change | Preview a setting in **Profiles**, then choose **Review changes**. Apply it only if the tradeoff makes sense. |
| Repeat the work | Record B under the same conditions. Check the difference and how many readings were available. |
| Keep the evidence | Export the raw CSV or save a printable HTML report before replacing a run. |
| Undo the change | In **History**, restore the newest overlapping edit first. |

![Kiln Compare showing two example runs](docs/compare.png)

## Coverage and limits

CPU, memory and GPU readings show resource use. Measuring frame rates requires a separate capture. A dash means that a reading was unavailable.

**Back up important files.** File deletion and app removal are separate from Run all optimizations. History covers reversible settings. It cannot recover deleted files or removed app data. Network edits and their reversal request administrator approval. Windows 10 hardware validation is still pending.

## Build and test

Use 64-bit Python 3.12 on Windows and follow the [build and test steps](GUIDE.md#build-and-test). See the [third-party notices](notices) and [Lucide licence](assets/LUCIDE-LICENSE.txt).

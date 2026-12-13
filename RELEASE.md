# Kiln 2.3.1 — AIO Windows Optimizer

Open **Overview → Run all optimizations** to review settings from all 12 built-in profiles in one place. Nothing changes until you confirm.

## How it works

- Kiln preselects recommended settings. **Select all** also includes optional changes to recording, alerts, keyboard behaviour and sharing.
- Duplicates, unavailable settings and values already set are skipped. Anything already in your selection stays separate.
- Uncheck anything you want to keep. Choose **Review changes → Apply changes** to save the selected settings as one batch.
- Use **History → Restore batch** to undo the group or **Restore** for a single change.

File deletion, app removal, startup entries, power plans, app preferences, drivers and network changes stay outside this checklist.

## Portable Windows x64 build

Download **Kiln-2.3.1-win-x64.zip** and the matching **.sha256** file. This build is unsigned. Compare the checksum with the result of this PowerShell command.

```powershell
Get-FileHash .\Kiln-2.3.1-win-x64.zip -Algorithm SHA256
```

Close previous versions. Extract the entire ZIP to a fresh folder and open **Kiln.exe** as your normal user. On first use, Kiln copies previous history, recordings and removal receipts into `%LOCALAPPDATA%\Kiln` if that folder does not already exist. It leaves the original files intact.

Tested on a Windows x64 runner. Windows 10 hardware validation is pending. History covers reversible settings. File deletions and app removals require separate backups.

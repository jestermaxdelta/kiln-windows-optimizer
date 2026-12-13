# Kiln 2.3.0 — AIO Windows Optimizer

Record the same workload twice, see which settings changed and decide whether to keep them.

## What changed

- Label the baseline and repeat it for run B. Kiln hides differences when runs no longer match.
- Open the exact verified change batch in History. Restore still checks for later edits.
- See how many readings contributed to each metric. Missing counters stay blank.
- Import an Illusion Tweaks frame summary and record how the workload felt.
- Keep History available when saved readings are damaged. A fresh recording backs up the unreadable file first.

## Portable Windows x64 build

Download **Kiln-2.3.0-win-x64.zip** and the matching **.sha256** file. This build is unsigned. Compare the checksum with the result of this PowerShell command.

```powershell
Get-FileHash .\Kiln-2.3.0-win-x64.zip -Algorithm SHA256
```

Close previous versions. Extract the entire ZIP to a fresh folder and open **Kiln.exe** as your normal user. On first use, Kiln copies previous history, recordings and removal receipts into `%LOCALAPPDATA%\Kiln` if that folder does not already exist. It leaves the original files intact.

Tested on a Windows x64 runner. Windows 10 hardware validation is pending. History covers reversible settings. File deletions and app removals require separate backups.

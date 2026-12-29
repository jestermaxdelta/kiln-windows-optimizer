# Kiln engine API

Import **workflows**. All calls are synchronous. Use one worker thread for scans and mutations. Marshal progress onto the Qt thread. Keep one engine.Journal instance per session, including ordinary settings and History.

```python
from engine import Journal
import workflows as api

history = Journal()
plan = api.scan_plan()
for choice in plan.choices:
    s = choice.setting
    print(s.id, s.title, s.tier, s.scope, s.cost, s.evidence, s.activation,
          s.describe(choice.before), s.describe(choice.after), choice.checked)
print(plan.advice, plan.blocked, plan.left_out)
# Only after review and explicit confirmation
selected = [c for c in plan.choices if c.checked]
if selected:
    results = api.apply_batch(history, selected, progress=on_result)
    print([(r.id, r.state, r.message, r.uid, r.batch) for r in results])
```

- scan_plan(pc=None, *, maximum=False, privileged=False) does read-only discovery. Never auto-request elevation. Passing privileged=True explicitly starts the administrator helper once for protected discovery in the packaged app. That is one UAC prompt, or none where Windows elevates without asking. Keep these results for review. Unknown hardware or unavailable policy data can suppress choices. A scan is a snapshot. Refresh after mutation.
- plan.choices contains all applicable changes, sorted by impact. Core starts checked. Maximum also checks eligible max settings. Experimental and manual start unchecked. A choice is the original object with its reviewed values. Use api.review(setting) for an individual existing catalog choice. Mutually exclusive targets share engine.control_key(setting).
- Use choice.checked as returned by the scan. Rebuilding the selection from tiers can accidentally combine switching plans with edits to the previous plan. When the user selects a plan, deselect all power, overlay and index edits. Rescan after the switch.
- plan.advice maps topics to guidance for this PC. Advice has no apply action and does not count as an optimization. Highlight reviewed launchers in Startup when mode is startup and impact is positive. Their checkboxes start empty in both presets. Pass storage from hardware checks as pc["storage"] to enable disk advice. See [the four simulated plans](core-plans.md).
- plan.blocked maps IDs to reasons. plan.seen holds the settings behind them, so a label never depends on the current value. plan.left_out maps omitted groups to explanations. setting.evidence is a pair of kind and URL. setting.applies(pc) accepts a capability dictionary. setting.needs_reboot, needs_sign_out and activation describe when to verify.
- apply_batch(history, choices, progress=None) rejects manual settings. apply_manual(history, choice, progress=None) accepts one manual operation after its own warning. Both return a list of Result objects. progress(done, total, result) runs on the caller thread. A failed item does not stop unrelated edits. Stop and reconcile on durable storage failure or helper loss. Treat exceptions as a possible partial batch and reload History.
- undo_item(history, uid, progress=None) and undo_batch(history, batch, progress=None) return the same result list. Manual operations must be undone individually. The administrator helper starts again for a machine restore.
- pending_restarts(history) returns outstanding row dictionaries. Journal rows retain the legacy state field (pending, applied, restored) for compatibility. The verification field carries stored, effective, restart pending, failed, externally changed or restored. Stored means readback only. Never infer a performance improvement. A missing verification field on legacy applied rows means stored.
- Admin requests contain bounded typed IDs and review fingerprints. Undo uses the protected original by operation ID. No command, path, registry address or arbitrary target value crosses into the privileged writer. Source launches do not elevate. Do not bundle manual entries into profiles, presets or select-all actions.


## Integration details

Use the IDs from the current scan. Choices are alternate targets, so one driver control can have several rows. Count distinct controls for the headline. Selecting a different target replaces the existing selection for that control. Switch power plans separately and rescan. A plan change and edits to the old plan are mutually exclusive.

Render the three manual groups even when their only entries are blocked. Include unavailable entries from plan.blocked for IDs starting with service:Xbl and service:Xbox. oem.scan lists every installed service with Intel or HP as a word in its name or display name. Known ones and unknown ones become manual choices, unknown ones with oem.UNKNOWN as the warning. The ones that must stay on are in plan.locked with their reason. Include mma:MemoryCompression and show usable RAM. Services are configured for the next start. No running services are stopped. Network adapter edits request no restart. Windows feature edits keep their payload and suppress automatic restarts.

The ordinary scan never starts an administrator process. A privileged scan reads optional-feature, memory-agent and boot state and starts the helper separately from applying that plan. elevation.consent() reads, and never writes, whether Windows will ask, elevate without a prompt, refuse, or cannot be predicted. Show words.approval() for that state before the button that starts the helper. The packaged helper independently checks capabilities and permitted operations at apply time. Driver access is attempted without elevation first. A permission refusal with unchanged state can join the same machine batch. Source-mode launches cannot use the helper. Keep the original scan objects in memory. A serialized profile can carry only portable user setting IDs.

Optional pc inputs include vrr, touchpad, capture, hags_supported, cooling_confirmed and sysmain_busy_hdd. Only supply a positive finding after checking the device or workload. The helper independently gates machine settings, so a caller flag alone cannot authorize them. Unconfirmed machine-only features may remain unavailable. No CPU Sets, session automation, game profiling or benchmark code lives in this API.

If execution stops, reload history. Call reconcile(history, uid) on an outstanding change to re-read it without issuing a setting write. This updates the journal and returns a single Result. An administrator check is required for a machine entry. An absent protected intent can close a pending local receipt as failed. An external change is never overwritten. A failed receipt can have a legacy state of restored when there is no outstanding write. Use verification for presentation. Pending restarts expire at the next boot or, for a sign-out change, a different Windows logon. Expiry alone does not prove runtime effect.

Machine history is stored separately under Program Files in Kiln.MachineHistory. The user journal holds review receipts only. A helper loss after the protected intent was saved can leave a pending entry. Old DNS and RSS entries retain the legacy constrained recovery path. Kiln 2.3.1 changed TCP globally and stored only the Internet profile. The engine reports this limitation and leaves other templates untouched. New network changes through this API use the packaged helper.

This is an unsigned portable build. Peer checks, a one-time channel and a read lock on the executable reduce the risk of mixing sessions. They cannot authenticate an already replaced program or protect every dependency in a user-writable installation. Do not treat this as a trusted install boundary. Test real elevation, interrupted writes, feature dependencies and recovery on disposable Windows hosts before distribution.

## Recovery and packaging changes

The public function signatures stay the same. Show the returned message on a restored item. Windows can accept a feature restore and report EnablePending. The receipt is closed and pending_restarts includes it until reboot using restore_pending. An interrupted service or hibernation transition can report failed with a retry instruction. Leave Undo available for outstanding rows. Never synthesize a write from the intermediate values.

Use fresh IDs from the scan. Network advanced properties use interface GUID, device instance and keyword. Display controls use the hardware and device instance. A driver change still invalidates a forward review. Restoration checks matching device, available values and the stored result. Never infer an old device from a similar name. Keep the blocked explanations for per-user services, TrkWks, optional feature dependency groups and boot protection. Turning on BitLocker or Secure Boot blocks later boot timer restoration.

The internal NVIDIA background key means Idle Application Max FPS Limit. Display the returned label and leave it unchecked. Automatic shader compilation has no control. Power mode stores the configured AC value. Energy Saver can temporarily change the effective mode.

Keep the helper dispatch at the start of app.py, before importing Qt or multiprocessing. Bundle helper_runtime.py with the PyInstaller runtime hook argument from build.ps1. The hook runs after the frozen Python bootstrap and before other runtime hooks. Helper processes use an allowlisted environment, a restricted scratch directory and explicit child environments. The portable distribution still depends on the integrity of the executable, its bundled libraries and the native bootloader before Python runs. Prefer an administrator-protected installation for privileged use.

## Test coverage

The literal matrix in tests/controls.jsonl records control IDs, modes, addresses, types, targets and tiers across the ordered fixtures in tests/test_control_contract.py. A dash marks an inapplicable setting. tests/machine-controls.json fixes the expected service names, feature groups, network properties and resolver lists. The recovery and helper suites use synthetic providers. These checks verify the code contract. They cannot establish a driver performance gain or validate UAC behavior on their own.

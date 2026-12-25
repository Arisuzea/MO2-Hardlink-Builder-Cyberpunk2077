# MO2 Hardlinker [Cyberpunk 2077]

A Mod Organizer 2 plugin that deploys a Cyberpunk 2077 mod profile into the real game folder using NTFS hardlinks. It replaces the normal MO2 launch for deployed profiles. You start the game through the plugin, and close it normally. On game exit the plugin records files created by the game and moves new files to MO2's Overwrite folder.

Version 1.0.0.

## How it works

1. Deploy reads the active MO2 profile's enabled mods and the real game folder. A first deploy records the untouched game as the clean baseline. It backs up baselined game files that a mod will replace.
2. Each mod file is placed in the game folder as an NTFS hardlink where safe. A hardlink is another path to the same file data, so it takes no second copy. A fallback copy is made only when a hardlink fails. Overwrite is the highest-priority source.
3. Deploy records every touched path in the profile's deployment record. Generated `archive/pc/mod/modlist.txt` is written to Overwrite and placed in the game root.
4. While deployed, MO2 launches of the game executable, `REDprelauncher.exe`, and `redMod.exe` are refused. Start the game with `Launch Directly`.
5. When the game or a launched tool exits, the plugin moves new runtime files to Overwrite and ignores noise-filtered files. It reports edited deployed files as desynced files on disk.
6. `Redeploy` reviews changed mods, load order, or runtime files and updates only differences from the current deployment. `Restore` removes deployed links, restores verified backups, captures untracked files, and prunes empty non-baseline folders. `Clean-up Baseline` handles leftover files in a clean game root by moving them to Overwrite, remembering them as kept, or deleting them permanently.

**Terms used in this guide**

- **Game root**: the real Cyberpunk 2077 installation folder, not a virtual folder.
- **Hardlink**: a second path to the same file data on an NTFS volume. Editing through either path edits the same bytes.
- **Overwrite**: the mod folder named `Overwrite` in MO2. The plugin reads it as the highest priority source during Deploy.
- **Clean baseline**: the recorded vanilla game files and game executable fingerprint. Restore uses it to tell original files apart from files created later.
- **Desynced files**: files on disk that no longer match the clean baseline or the active deployment. Review or restore them before returning to a clean state.
- **Deployment**: the links, fallback copies, vanilla backups, and generated archive modlist output recorded for the current profile.

## Requirements

- Windows with NTFS, and Mod Organizer 2 managing Cyberpunk 2077.
- The game folder and MO2 mods folder on the same NTFS volume. Hardlinks do not cross volumes. The plugin refuses deployment during preflight when the volume check fails.
- Close the game and REDmod before every action. Deploy, Redeploy, Dry Run, Clean-up, Refresh, and Restore refuse while `Cyberpunk2077.exe` or `redMod.exe` is running. Close launchers too. The plugin does not check launcher processes.
- No active REDmod mods in the profile. An active mod with `info.json` in its root blocks Deploy. Deactivate it first.
- Active and enabled mods are read from the selected MO2 profile. Disabled mods are ignored. Separators are counted and skipped.
- Free disk space for backup sizes, the generated modlist size, and 1 GiB of headroom. Deploy's check adds backups and generated modlist output to that 1 GiB. Fallback copy sizes are not included. Insufficient space blocks with `Insufficient free space: need <bytes> bytes, have <bytes>.`

## Install

1. Open the MO2 installation's `plugins` folder.
2. Place the `MO2_Hardlink_Builder` folder from the release zip there, keeping its contents.
3. Start or restart MO2.
4. On MO2's main toolbar, find the plugin button normally labeled `Deploy`, with a separate `Redeploy` button beside it. It is not in the Cyberpunk 2077 executable dropdown.
5. If the toolbar cannot load, use the plugin entries under MO2's `Tools` menu for Deploy, Restore, and Settings. When the toolbar loads, its dropdown holds the remaining actions.

The release zip contains the plugin folder, `LICENSE`, and `README.md`. No Python packages are needed.

## First Deploy

**Warning:** While a profile is deployed, do not launch it through normal MO2. Use the plugin's `Launch Directly` menu item or restore the profile first. The plugin blocks MO2 launches of the game executable, `REDprelauncher.exe`, and `redMod.exe` with the message `The profile is currently deployed with hardlinks. Restore first before launching through MO2. Use the toolbar Restore button, or Launch Directly from the toolbar menu while deployed.` Launching a deployed profile outside the plugin skips exit capture and may write into mod source files.

**Warning:** `Deploy` on an already deployed profile first restores the old deployment and then deploys again. The preview warns `An existing deployment is present. Deploy will restore it before deploying again.` Use `Redeploy` for an incremental update. Neither action is an undo history.

1. Close the game and REDmod. Deploy checks running processes and reports blockers such as `Blocked: Running process blocks deployment: Cyberpunk2077.exe`.
2. Select your profile in MO2. Enable only the mods you want. Deactivate every REDmod mod as described above.
3. Remove old mod files left in the game root by another tool. If files remain at mod-only paths, the preview reports `Unclean baseline:` and disables its `Deploy` button. Use `Clean up...` in that preview or the `Clean-up Baseline...` menu item.
4. Click `Deploy`. A `Deploy Preview` opens with a read-only `File`, `Mod`, `Action`, `Size` table and a count footer. Review the planned hardlinks, copies, vanilla backups, archive modlist output, and blocked rows.
5. Click `Deploy` in the preview to apply the plan, or `Cancel` to change nothing. If the game is running, the preview blocks confirmation.
6. Start the game with the toolbar's dropdown arrow and `Launch Directly`. The plugin starts the real executable with `--launcher-skip -modded`. Do not use MO2's normal Run button.
7. Close the game normally. The plugin detects the process exit and captures new runtime files into MO2's Overwrite folder. Other tools launched through MO2 create a run session, and their finished-run notification triggers an exit sweep while the profile is deployed.
8. Later, click `Redeploy` after changing the mod list, files, or load order. It updates only differences from the current deployment.

**What Deploy does**

- If the clean baseline is missing and no deployment record exists, Deploy captures the current game as the clean baseline before writing.
- Captures the game executable fingerprint: file version, size, and modification time. If it changes later, for example after a game update, baseline checks become stale and automatic sweeps stop instead of risking vanilla files.
- Backs up a baselined game file that a mod will replace. It stores the original under the plugin state, not in Overwrite.
- Places mod files with hardlinks where safe, including settings and database files. If a hardlink fails, Deploy falls back to a copy and reports it in the result.
- Produces `archive/pc/mod/modlist.txt` from the highest-priority active mod that provides it at `archive/pc/mod/modlist.txt` or `root/archive/pc/mod/modlist.txt`. Otherwise from a user-written Overwrite copy. Otherwise generates it from the active archive load order. It writes the result to Overwrite and copies it to the game root. A differing Overwrite file is moved to `reports/recovery-<stamp>/overwrite-modlist.txt` first.
- Treats Overwrite as the highest priority mod. Files already in Overwrite are included in the deployment plan.

## While Deployed

Review the toolbar status strip. `Cyberpunk 2077: Clean` means nothing is deployed. `Cyberpunk 2077: Deployed` or `Cyberpunk 2077: Deployed (N files)` means links are in place, with counts such as `pending mod changes`, `desynced`, `new`, `blocked`, and `Review` when present. `Cyberpunk 2077: Unmanaged files on game root` means review is needed for desynced, new, or blocked files. `Interrupted` means the previous operation did not finish. `Deploying`, `Restoring`, and `Working` appear while an operation runs. Close the game and run `Restore` to recover from an interrupt. State is saved per MO2 profile. While deployed, the main toolbar button is `Restore`. When shown on the strip, `Undo Deploy` and `Restore to Clean` open the same Restore flow. A `Review (N)` button appears when desynced, new, or blocked files need attention. Baseline staleness shows `Cyberpunk 2077: Blocked · <reason>`.

**Runtime files on game exit and tool exit**

- New regular files not in the clean baseline, deployment record, or kept list are moved to Overwrite, preserving their relative path.
- Logs, crash dumps, temporary files, SQLite journals, and configured filter paths are ignored during normal Deploy and runtime sweeps. They stay where they are until Restore handles them. To manage a file filtered only by a user-added pattern sooner, remove that pattern and run Clean-up. Built-in rules always apply and cannot be removed.
- If a new file sits at a path owned by an enabled mod, the sweep leaves it in place and reports a pending mod collision. Resolve it during Redeploy.
- A file that already exists at the same path in Overwrite is replaced by the captured file without a backup. Sweeps run at every MO2 startup, when `Launch Directly` exits, and on finished-run notifications while the profile is `Deployed` or `Dirty`. An allowed MO2 launch creates a run session whose exit schedules an exit sweep.

**Refresh Clean Baseline**

Use the toolbar dropdown's `Refresh Clean Baseline...` only when all mod links are gone and the game root is verified vanilla.

**Warning:** Refresh treats the current game files as the new vanilla original. If the game root still has mod files, later Restore or backup behavior will be wrong. Restore and clean up before refreshing.

1. Restore the profile. Restore must finish with no blocked rows. The profile must be `Clean`, with no deployment record, journal, or active run session.
2. Verify the game files are vanilla, for example with the store's repair or verify action before refreshing.
3. Open the dropdown and click `Refresh Clean Baseline...`. Refresh refuses while the game or REDmod is running, while mod-only locations contain unkept files, or while game files are hardlinked.
4. After it completes, the clean baseline matches the current verified game files and executable fingerprint. If the store later updates the executable again, refresh again on a clean root.

**Redeploy**

1. Close the game and REDmod. Change mods, load order, or mod files.
2. Click `Redeploy`. The `Redeploy Review` opens if there are file changes or conflict rows.
3. Resolve every `External Changes` row. Defaults are `Overwrite` for changed runtime files, `Reuse Staged File` for deleted runtime files, `Move to Overwrite` for `Staging source missing` and ordinary unmanaged files, and `Ignore` for `Logs & Temp`, baseline, protected, and read-only new rows. A row offers only its available actions, such as `Keep Deleted`, `Move to Overwrite`, `Ignore`, or `Delete`.
4. Click `Apply / Redeploy`. The result reports only changed files, or shows an error row with a reason. `Reuse Staged File` restores the mod's staged file and backs up a replaced game copy under `reports/`. `Overwrite` copies the runtime game file over the mod's staged file, saves the old staged file under `reports/`, and redeploys it. `Move to Overwrite` captures the game file rather than discarding it and replaces an existing Overwrite file without a backup. `Ignore` remembers its current size and modification time and leaves it alone until it changes again. `Delete` removes the game file without saving a copy to `reports/`. A `Staging source missing` baseline row with a verified backup has that backup restored to the game path instead. If any row is set to `Delete`, per row or in bulk, `Apply / Redeploy` asks one confirmation before changing files: `Confirm Redeploy: <n> file(s) set to Delete. <d> will be deleted permanently.` When a baseline row will be restored from a vanilla backup instead, it adds `<r> baseline file(s) will be restored from a vanilla backup instead: <paths>.` Bulk `Delete` and `Clean` only mark rows. The single confirmation is at Apply.
5. `Delete` is never a default and is disabled for protected paths. Protected game paths are `bin/x64/Cyberpunk2077.exe`, `archive/pc/content/`, and `r6/cache/`. The engine also refuses to delete them.

**External Changes rules**

`External Rules...` lets you save your own pattern-based defaults for `Redeploy Review` rows. Rules use the action names from the review. The built-in defaults apply when no rule matches. Existing sessions with no rules behave as documented above.

## Restore

Restore returns the game root to its vanilla baseline as far as safety checks allow. For each recorded deployment path, Restore leaves the path in place if it is not a regular file, or if a baselined path has no verified backup. Otherwise it removes an intact deployed path, or moves a changed game file to Overwrite first and then removes the game path. Then it restores verified backups, captures untracked regular files to Overwrite, and prunes empty folders that are not recorded in the baseline.

**Warning:** Restore replaces any existing file at the same relative path in Overwrite with a captured file without a backup. Keep a backup of a valuable custom Overwrite file before restoring.

**Warning:** Restore has no undo. It is the undo operation for Deploy. Restore never removes a baselined game path without a verified backup. Paths that are not regular files and backups that cannot be verified stay blocked and remain in place after the rest of Restore completes. Restore cannot be confirmed while any protected basegame deletion is listed.

**Restore review and what it reports**

1. Click `Restore`, or click `Undo Deploy` or `Restore to Clean` on the status strip. A read-only `Restore Review` opens with the file table and a footer summary starting `Plan:`. Confirm with `Restore`. If nothing is deployed, the preview says `Nothing is deployed for this profile.` and confirms nothing.
2. Changed deployed files in the review default to `Move to Overwrite` and are captured. Blocked rows are not silently removed or overwritten. Untracked files, including log files, are captured to Overwrite during Restore.
3. Restore sweeps only while the baseline is present and current. If the baseline is missing or stale, it removes deployed files and restores backups, skips the sweep and folder pruning, and shows a warning. Refresh the baseline only after returning the game root to verified vanilla.
4. A folder is pruned only when empty, not recorded in the baseline, and not a junction or symlink. Folders recorded in the baseline remain.
5. After a successful Restore the profile shows `Clean` and the baseline survives. To deploy again, click `Deploy` and review the new plan.

If Restore finishes with blocked rows, fix the reported path or restore the original backup first. Do not delete the plugin state folder while a deployment or blocked row is unresolved.

## Clean-up and Stale Baselines

`Clean-up Baseline...` lists regular files that block a `Clean` profile: files outside the vanilla baseline, any unkept file in mod-only locations even when listed in the baseline, plus kept files for review. Changed or missing baselined vanilla files appear as report-only rows. A `Clean` profile with blocking files shows `Unclean baseline:` on Deploy. Clean-up lets you resolve them without deploying. Clean-up is enabled only while the profile is `Clean`.

**Warning:** `Delete` permanently removes the selected game files. If any selected row is `Delete`, the confirmation says the delete is permanent and cannot be undone. `Delete` is never the default. `Move to Overwrite` replaces any existing file at the same path in Overwrite without a backup. No deleted or replaced file is copied to `reports/`. The operation report is still saved there. Moving mod files into Overwrite is not a cleanup: Overwrite has the highest priority, so the next Deploy will place those files unless you remove or change them.

1. Close the game and REDmod. The profile must be `Clean`, with no deployment record, journal, or active run session.
2. Open `Clean-up Baseline...`. Review the `Clean-up Baseline` preview.
3. Choose `Move to Overwrite`, `Keep`, or `Delete` for selected rows. `Move to Overwrite` captures the file in Overwrite under its relative path. `Keep` records it as an intentionally kept file so it no longer blocks Deploy. `Delete` removes it permanently. Missing choices are not acted on and still block Deploy.
4. Confirm with `Clean Up`. Rows blocked by protected paths stay in place.

Clean-up never adds baseline entries. It removes a baseline entry for a file it moves, deletes, or marks kept, and drops mod-only folders from the baseline list. If the executable fingerprint or baseline is stale, Clean-up refuses to run. Restore first and then use `Refresh Clean Baseline...` on the clean game. Otherwise Clean-up can resolve files that block Deploy without refreshing the baseline.

## Deploy Preview and Toolbars

- `Deploy Preview`: opened by `Deploy`. Shows a read-only table with columns `File`, `Mod`, `Action`, `Size`, plus a footer such as `Plan: 2 files, 2 hardlinks, 1 copies, 1 backup, 1 generated, 0 blocked.` Action values include `Hardlink`, `Copy`, `Back up`, and `Generate`. It offers `Deploy` and `Cancel`.
- `Clean up...`: a button in the deploy review that appears only when the plan reports an unclean baseline. It opens the Clean-up flow instead of deploying.
- `Dry Run Preview`: read-only plan from the dropdown's `Dry Run Preview`. The preview writes nothing. `Proceed to Deploy` runs the deployment unless blockers disable it.
- `Redeploy Review`: interactive table for pending changes and External Changes. Uses defaults only where a row offers one.
- `Restore Review`: read-only review, then `Restore` and `Cancel`. It has no per-file editing or bulk controls. With nothing deployed, the empty-state dialog is titled `Restore Preview` and confirms nothing.
- `Clean-up Baseline` preview: interactive row actions, then `Clean Up` and `Cancel`.
- `Deploy Complete`, `Redeploy Complete`, `Restore Complete`, and `Clean-up Baseline Complete`: result summaries with counts, timing, warnings, and a details view where applicable.

**Toolbar dropdown and Tools menu**

- `Launch Directly`: launches the real game executable with `--launcher-skip -modded`, records a run session, and monitors its exit. Works only while the profile is `Deployed`.
- `Redeploy Changed Files`: starts the incremental review, also available as the toolbar `Redeploy` button.
- `Refresh Clean Baseline...`: rebuilds the baseline from a verified clean root.
- `Clean-up Baseline...`: opens Clean-up.
- `Dry Run Preview`: scans and shows a read-only preview without writing. `Proceed to Deploy` runs the deployment unless blocked.
- `Harvest Filter...`: opens the noise filter file for editing.
- `External Rules...`: edits optional Redeploy defaults.
- `Open State Folder` and `Open Game Root`: open those folders in Explorer.
- `Settings...`: opens plugin interface preferences.
- `Last Operation Report...`: shows the latest record or sweep details.
- Normal MO2 launch protection applies while the profile is not `Clean`. MO2 launches of `Cyberpunk2077.exe`, `REDprelauncher.exe`, and `redMod.exe` are refused in that state, as described under First Deploy. An allowed launch of another tool records a run session and schedules an exit sweep.
- `Launch Directly` works only while the profile is `Deployed`. Otherwise it shows `Deploy the profile first, then use Launch Directly.`
- If the toolbar buttons do not appear, the fallback entries in `Tools` open Deploy, Restore, and Settings dialogs. When the toolbar is present, use its dropdown for actions not listed there.

## Noise Filter

`Harvest Filter...` edits `harvest_filters.txt` inside the plugin folder and saves it. One case-insensitive glob applies per line. Blank lines and lines starting with `#` are ignored. A pattern without `/` matches a file name at any depth. A trailing `/` matches a folder and everything below it.

Built-in rules always apply, even when the file is empty: `*.log`, `*.log.*`, `*.previous.log`, `*.dmp`, `crash_log_*`, `*.tmp`, `*.sqlite3-journal`, `*.sqlite3-wal`, `*.sqlite3-shm`, `desktop.ini`, `thumbs.db`, and the folders `r6/logs/`, `red4ext/logs/`, `engine/cache/`, `bin/x64/plugins/cyber_engine_tweaks/logs/`, and `bin/x64/plugins/advancedcrashreporter/reports/`.

Filtered files are excluded from Deploy plans, baseline capture, Overwrite deployment, runtime and exit sweeps, and untracked-file checks. Clean-up lists mod-only paths regardless of the filter and applies the filter only to untracked files outside mod-only locations. Filters do not apply to Restore: Restore moves new files, including log noise, to Overwrite. Filters also do not delete existing files. Removing a user-added pattern later can make matching untracked files outside mod-only locations visible to later scans. Built-in rules cannot be removed.

## Troubleshooting

Each entry gives a message you may see, what it means, and what to do. Open `Last Operation Report...` for full result rows. Do not manually delete the plugin state folder while a deployment or blocked row is unresolved.

**Deploy and Redeploy blockers**

- `Profile <name> is still deployed. Switch to it and click Restore first.`: the game folder can hold only one deployment, while state is saved per profile. Switch MO2 to that profile and click `Restore` before deploying, redeploying, cleaning up, or refreshing the baseline from this profile.
- `Profile <name> is still deployed, but that profile was renamed or deleted. Rename or recreate a profile named <name>, switch to it, and click Restore.`: the other profile's state folder still owns the game folder deployment, but its MO2 profile is gone. Rename a profile back to `<name>` or create a profile with that name, switch to it, and click `Restore`. After Restore returns the game folder to Clean, rename or remove the recovery profile as needed.
- `Game root does not exist: <path>`, `Game executable not found: <path>`, `Mods directory does not exist: <path>`, or `Profile directory does not exist: <path>`: MO2's game, executable, mods, or profile path is wrong. Correct the managed game paths and selected profile, restart MO2, then preview again.
- `Mods and game root are not on the same volume. NTFS hardlinks are impossible.` or `Game volume filesystem is <name>. NTFS is required for hardlinks.`: hardlinks cannot be made across these paths. Move MO2's mods folder and the game onto one NTFS volume.
- `Running process blocks deployment: <names>`, `Running process blocks restore: <names>`, `Running process blocks baseline cleanup: <names>`, or `Running process blocks baseline refresh: <names>`: a listed executable is running. Close it and retry.
- `Active REDmod mods are not supported in Phase 1: <n> found.`: enabled mods have REDmod `info.json` files. Deactivate them and deploy again.
- `Insufficient free space: need <bytes> bytes, have <bytes>.`: the checked total includes backups, generated modlist, and 1 GiB of headroom. Free space on the game volume.
- `Unclean baseline: <n> file(s) are not part of the vanilla game. Run Clean-up Baseline before deploying.`: leftover files block deployment. Use `Clean up...` in the preview or `Clean-up Baseline...`.
- `An interrupted operation exists. Run Restore first.`, `Previous operation is incomplete. Run Restore before deploying.`, or `Previous operation is incomplete. Run Restore before redeploying.`: a previous operation did not finish. Close the game and run `Restore`.
- `Another deployment operation is already running (PID <pid>).`: another process holds the operation lock. Wait for it to finish. If MO2 was restarted after a crash and the lock message repeats, close the leftover MO2 or helper process shown in the message and retry.
- `Restore is currently in progress.`: an operation lock is still held. Wait for it to finish. If MO2 was closed mid-operation, restart MO2 and run `Restore`.
- `Target path is occupied by a directory: <path>` or `Generated modlist target is a directory.`: a folder sits where Deploy needs a file. Rename that folder out of the way only after confirming it is not vanilla, then retry. For `archive/pc/mod/modlist.txt`, check Overwrite and the game root for a folder with that name.
- `Game root contains linked files. Cannot capture clean baseline: <paths>` or `Game root contains linked files. Cannot refresh clean baseline: <paths>`: a game file still shares file data with a mod source. Run `Restore` first. If files remain linked, move or restore those external links before refreshing.
- `Stale backup directory exists: <path>. Run Restore or inspect it first.`: backups remain from an interrupted operation. Run `Restore`. If it refuses, inspect the folder through `Open State Folder` before moving it.
- `Deploy blocked: <reasons>` or `Redeploy blocked: <reasons>`: resolve every listed reason, then retry.
- `Unresolved external changes: <n> file(s) require an explicit choice.` or `Unresolved unmanaged files: <n> file(s) require an explicit choice.`: select an action on every `External Changes` or unmanaged row. Nothing was applied.
- `Redeploy blocked: enabled mod owns unmanaged file(s): <paths>`: an enabled mod provides a path also occupied by an unmanaged game file. Disable that mod or move the file aside, then run `Redeploy` again.
- `Refusing to modify protected game path: <path>` or `Refusing to delete protected game path: <path>`: protected paths cannot be changed through the review. Leave them alone or repair the game through the store. Ignore is the only action for protected rows.
- `Refusing to delete baseline file without a verified backup: <path>` or `Refusing to adopt baseline file without a backup: <path>`: deletion or replacement lacks a verified vanilla backup. Do not delete the file manually. Cancel, verify the game through the store when not deployed, or choose `Move to Overwrite` for a non-baseline file.
- `No deployment is active. Run Deploy before Redeploy.` or `No deployment manifest found to reconcile.`: `Redeploy` needs an existing deployment. Select the profile and run `Deploy` on a clean game, or restore the state folder from backup if the status strip still shows a deployment.
- `Generated overwrite path is not a file: <path>` or `Generated modlist target is a directory.`: the generated modlist path collides with a folder or special file. Rename the conflicting folder in Overwrite or the game root, then retry.
- `Archive modlist source is unreadable: <path>: <error>` or `Overwrite archive modlist is unreadable: <path>: <error>`: a custom modlist exists but cannot be read. Fix its permissions or remove it so the plugin can generate one, then retry.
- `Generated modlist source changed during deploy: <path>`: the source modlist was edited while Deploy was applying. Do not edit mod files during an operation. Retry `Redeploy`.
- `Copy size mismatch for <source> -> <target>`: a fallback copy did not verify its size. Check free space and disk health, run `Restore`, then deploy again.
- `No files to deploy. Nothing will be written to the game root.`: the active enabled mods provide no deployable files after filtering. Enable the intended mods or select the correct profile.

**Refresh, Restore, and Clean-up**

- `Restore the deployment first. The clean baseline can only be captured while the game folder is clean.`: `Refresh Clean Baseline...` is blocked while deployed or a manifest exists. Run `Restore`, then refresh.
- `Clean-up Baseline is available only in Clean state. Restore first.`: Clean-up only runs on a clean profile. Restore first.
- `Restore the deployment and remove its manifest before cleaning the baseline.`, `Finish or clear the deployment journal before cleaning the baseline.`, or `A game run session is still active. Finish the run before cleaning the baseline.`: Clean-up found leftovers of an operation. Run `Restore` and finish closing the game or tool. If the game already exited, restart MO2 to clear the session.
- The same three messages ending `before refreshing the clean baseline` apply to Refresh. Run `Restore`, close the game, and retry Refresh.
- `Cleanup disabled: <reason>`: the baseline is stale or the profile state does not allow Clean-up. Restore first, then use `Refresh Clean Baseline...` on a verified clean root if the baseline is stale.
- `Refresh refused: mod-only locations contain file(s) that are not kept: <paths>`: mod-only locations still hold leftover files. Run Clean-up on them before refreshing.
- `Baseline stale: <reason>. Refresh Baseline before cleaning.` or `Clean-up needs state Clean. Current state is <state>.`: the preview cannot confirm. Restore the deployment, then refresh the baseline from a verified vanilla game.
- `Source file is missing or not a regular file.`: the row changed after the preview opened. Reopen Clean-up to rescan.
- `Overwrite target is not a file.`: a folder or junction occupies the target path in Overwrite. Move that non-file out of Overwrite, then retry the move.
- `Delete <n> selected file(s) permanently? This cannot be undone.`: confirmation for a permanent delete with no copy saved. Confirm only if the file is not needed. Cancel or choose `Keep` if unsure.
- `Nothing is deployed for this profile.` or `No deployment manifest or journal found to restore.`: there is nothing to restore. Do not deploy until you confirm the status strip matches the state folder.
- `Restore will refuse to unlink this baseline file because no verified backup exists.` or `Restore refuses unlink without a verified backup.`: Restore cannot safely remove that baselined file. Cancel and recover the vanilla file from a backup or store verification after confirming no deployed links remain. Do not delete the game file manually.
- `Protected basegame deletions: <n>.`: the plan would remove a protected vanilla file. Restore cannot be confirmed until that row is resolved. Repair the game through the store when not deployed, then return to a clean root and refresh the baseline if needed.
- `<n> file(s) failed cleanup and were left in place.` or `<n> file(s) were blocked by the engine and left in place.`: read the result rows for the named paths. Close programs holding those files, fix permissions, and retry. Protected rows stay blocked.
- `<n> file(s) could not be reconciled and were left in place.`, `<n> unmanaged file(s) could not be resolved and were left in place.`, or `<n> changed file(s) were left in place.`: some rows were untouched. Check the report for the paths, close anything locking them, and retry the operation.
- `<n> vanilla backup(s) were retained because the target was occupied.`: Restore could not put a backup back because its target is not a usable file. Rename the blocking folder or junction, then run `Restore` again.
- `<n> runtime file(s) could not be moved to overwrite.`: capture hit a locked or invalid path. Check the report, close the game, and retry after fixing the named path.
- `Runtime capture is skipped: clean baseline is stale (<reason>).` or `Runtime capture is skipped: clean baseline is missing.`: Restore skipped the sweep to protect vanilla data. Restore first, then refresh the baseline from a verified clean root.
- `Runtime cleanup sweep and folder cleanup were skipped because the baseline is missing or stale.` or `Runtime cleanup sweep and folder cleanup were skipped because the cleanup sweep was skipped.`: both runtime capture and empty-folder pruning were skipped. Finish `Restore`, refresh the baseline from a verified clean root, then retry.
- `Folder cleanup was skipped because the clean baseline is missing or stale.`: empty-folder pruning was skipped for the same reason. Restore and refresh before trying again.

**Launch and runtime status**

- `Deploy the profile first, then use Launch Directly.`: `Launch Directly` works only while the profile is `Deployed`. Run `Deploy`, or `Restore` if the profile is no longer deployed.
- `Launch Failed`: the game process or executable could not start. Check the game path, close other launchers, and inspect the detailed text in the dialog.
- `The profile is currently deployed with hardlinks. Restore first before launching through MO2. Use the toolbar Restore button, or Launch Directly from the toolbar menu while deployed.`: a normal MO2 launch was refused to protect the deployment. Use `Launch Directly`, or run `Restore` before using MO2's normal launch.
- `Runtime sweep failed: <error>` or `Runtime sweep failed for <n> file(s). State is <state>.`: exit capture did not finish. Open `Last Operation Report...`, fix the named error or locked path, close the game, and restart MO2 to run the startup sweep.
- `Captured <n> runtime file(s). <m> conflict(s) in reports.`: new runtime files moved to Overwrite, but some paths collided. Review the latest report and resolve them in `Redeploy`.
- `<n> runtime file(s) collide with enabled mods and were not moved.`: an enabled mod owns those paths. Resolve them in `Redeploy`. Nothing was overwritten.
- `Could not read JSON state file <path>: <error>` or `Invalid state file in <state_dir>`: the profile state file is missing, corrupt, or unreadable. Do not deploy. Open `Last Operation Report...` and `Open State Folder` to inspect the state before restoring it from backup.
- `Could not acquire the deployment lock.`: Windows refused the operation lock, usually because another MO2 or game process still holds it. Wait for other operations, restart MO2 if no operation is running, then retry.
- `The hardlink state could not be read. Open the last operation report.` or `Cyberpunk 2077: State unreadable`: the plugin could not read this profile's state. Do not deploy. Open `Last Operation Report...` and `Open State Folder` to inspect the state before restoring it from backup.
- `<n> active archive(s) are not listed in the archive modlist: <paths>` or `<n> archive modlist line(s) name archives that are not active/present.`: a custom modlist disagrees with the active load order. Edit that modlist, or remove it so Deploy can generate one, then run `Redeploy`.
- `<n> active mod folder(s) are missing. See details.` or `Some mod folders could not be fully scanned. See details.`: an enabled mod directory is absent, or a folder cannot be read. Reinstall the mod, fix permissions, or disable it, then preview again.
- `An existing deployment is present. Deploy will restore it before deploying again.` or `The previous operation is incomplete. Restore before deploying again.`: informational preview warnings. The first means Deploy will restore first. The second means you should run `Restore` before continuing.
- `Could not read the active profile or game root: <error>`: the active profile, mods folder, or game path could not be read. Select a valid profile, fix the managed game path or permissions, restart MO2 if needed, then retry.
- `The operation reported an internal error. Open Last Operation Report for details.`: the operation returned structured data instead of readable error text. Open `Last Operation Report...` and `Open State Folder`, fix the named path, permission, or lock, then retry.
- `No operation report is available yet.`: no operation has been recorded for this profile. Close the dialog. This is not an error.
- `The operation failed without an error message.`: the operation failed without returning a readable exception. Open `Last Operation Report...` and `Open State Folder` to inspect the state before retrying.
- `Open State Folder` or `Open Game Root`: the folder could not be created or opened. Read the operating-system text in the dialog, fix its path or permissions, then retry. `Open State Folder` creates the profile state folder when it is missing.
- `Save Failed`: a noise-filter or external-rule edit could not be written. Check folder permissions and free space. The change was not saved.
- A dialog titled `MO2 Hardlinker [Cyberpunk 2077]` or ending `Failed` shows the error and often `The operation report was saved in the state folder.`: read the full text and reopen `Last Operation Report...`. Fix the named path, permission, or lock, then retry.

## Risk and Recovery Notes

- Keep the mod source files. A deployed hardlink shares file data with the mod source. Editing a hardlinked mod file in place also changes the source. Redeploy places changed source files and reports runtime edits before overwriting them.
- Use `Redeploy` instead of editing linked files in the game root. A hardlinked file shares file data with the mod source, so changing it also changes that source. If Deploy fell back to a copy, only the game copy changes. `Redeploy` compares the game and source state before updating the deployment.
- Vanilla backups stay under the plugin state folder while deployed. Restore restores them, then removes the old deployment records only when the operation completes safely. Reconcile recovery copies, overwrite-modlist replacements, runtime deleted/replaced/backup files, and retained backups stay under the plugin state's `reports` folder in `reconcile-recovery-<stamp>`, `recovery-<stamp>`, `runtime-deleted-<stamp>`, `runtime-replaced-<stamp>`, `runtime-backup-<stamp>`, and `retained-backups-<stamp>` subfolders. Clean-up saves no file copy in `reports/`.
- The plugin state lives under MO2's plugin data folder in `MO2_Hardlink_Builder/<profile>`. `Open State Folder` shows the exact path. It contains the baseline, deployment record, backups, journals, reports, kept files, and optional external rules.
- Do not delete or edit the state folder manually, and do not run game verification while deployed. Restore first.
- Close MO2 while an operation is running only when unavoidable. On the next start the plugin detects an interrupted operation and blocks deployment until you restore. Restore is safe to run again after fixing what blocked it.
- `Deploy` replaces an existing hardlink to the same source safely. A path occupied by a folder blocks deployment and is listed in the preview.
- Only regular files take part in deployment and sweeps. Junctions and symlinks are not followed or pruned.
- Launching a deployed game outside the plugin is unsupported. Game files and runtime writes may be lost or misclassified.

## Credits and License

Derived from the Skyrim SE MO2 Hardlink Builder plugin by Vladmir74 (version 5.0.0), used under GPL-3.0 with the author's permission. This derivative stays under GPL-3.0. See `LICENSE` for the full license text and the preserved original attribution. Amethyst Mod Manager (v2.6.5, commit 51b876a) was used as a design reference only. No code was copied from it. Active plugin author and maintainer: ReiiXz / Arisuzea.

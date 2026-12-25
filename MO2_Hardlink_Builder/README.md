# Cyberpunk Hardlink Deploy

A Mod Organizer 2 plugin that deploys a Cyberpunk 2077 mod profile into the real game folder using NTFS hardlinks. It replaces the normal MO2 launch for deployed profiles. You start the game through the plugin, and close it normally. On game exit the plugin records files created by the game and moves new files to MO2's Overwrite folder.

Version 1.0.0.

**Terms used in this guide**

- **Game root**: the real Cyberpunk 2077 installation folder, not a virtual folder.
- **Hardlink**: a second path to the same file data on an NTFS volume. Editing through either path edits the same bytes.
- **Overwrite**: the mod folder named `Overwrite` in MO2. The plugin reads it as the highest priority source during Deploy.
- **Clean baseline**: the recorded vanilla game files and game executable fingerprint. Restore uses it to tell original files apart from files created later.
- **Deployment**: the links, copies, vanilla backups, and archive modlist output recorded for the current profile.

## Requirements

- Windows with NTFS, and Mod Organizer 2 managing Cyberpunk 2077.
- The game folder and MO2 mods folder on the same NTFS volume. Hardlinks do not cross volumes. The plugin refuses deployment during preflight when the volume check fails.
- The game and any launcher closed before Deploy, Redeploy, Restore, Clean-up, Refresh, or Dry Run. Deploy, Redeploy, Restore, Clean-up, and Refresh refuse while the game is running.
- No active REDmod mods in the profile. An active mod with `info.json` in its root blocks Deploy. Deactivate it first.
- Active and enabled mods are read from the selected MO2 profile. Disabled mods are ignored. Separators are counted and skipped.
- Free disk space for vanilla file backups and any copy-mode files. Files that are unsafe to hardlink, or whose hardlink fails, are copied instead.

## Install

1. Open the MO2 installation's `plugins` folder.
2. Place the `MO2_Hardlink_Builder` folder from the release zip there, keeping its contents.
3. Start or restart MO2.
4. Open the Cyberpunk 2077 executable dropdown and confirm the plugin toolbar button, normally labeled `Deploy`, appears.
5. If the toolbar cannot load, use the `Tools` menu entries for this plugin instead.

The release zip contains the plugin folder, `LICENSE`, and `README.md`. No Python packages are needed.

## First Deploy

**Warning:** While a profile is deployed, do not launch it through normal MO2. Use the plugin's `Launch Directly` menu item or restore the profile first. The plugin blocks MO2 launches with the message `The profile is currently deployed with hardlinks. Restore first before launching through MO2. Use the toolbar Restore button, or Launch Directly from the toolbar menu while deployed.` Launching a deployed profile outside the plugin skips exit capture and may write into mod source files.

**Warning:** `Deploy` on an already deployed profile first restores the old deployment and then deploys again. The preview warns `An existing deployment is present. Deploy will restore it before deploying again.` Use `Redeploy` for an incremental update. Neither action is an undo history.

1. Close the game and launcher. Deploy checks running processes and reports blockers such as `Blocked: Running process blocks deployment: Cyberpunk2077.exe`.
2. Select your profile in MO2. Enable only the mods you want. Deactivate every REDmod mod as described above.
3. Remove old mod files left in the game root by another tool. If files remain at mod-only paths, the preview reports `Unclean baseline:` and disables its `Deploy` button. Use `Clean up...` in that preview or the `Clean-up Baseline...` menu item.
4. Click `Deploy`. A `Deploy Preview` opens with a read-only `File`, `Mod`, `Action`, `Size` table and a count footer. Review the planned hardlinks, copies, vanilla backups, archive modlist output, and blocked rows.
5. Click `Deploy` in the preview to apply the plan, or `Cancel` to change nothing. If the game is running, the preview blocks confirmation.
6. Start the game with the toolbar's dropdown arrow and `Launch Directly`. The plugin starts the real executable with `--launcher-skip -modded`. Do not use MO2's normal Run button.
7. Close the game normally. The plugin detects the process exit and captures new runtime files into MO2's Overwrite folder. Launcher and tool processes are also monitored so their writes are not missed.
8. Later, click `Redeploy` after changing the mod list, files, or load order. It updates only differences from the current deployment.

**What Deploy does**

- Required: clean baseline missing and no deployment record exists. Deploy snapshots the game first without modifying vanilla files.
- Captures the game executable fingerprint: file version, size, and modification time. If it changes later, for example after a game update, baseline checks become stale and automatic sweeps stop instead of risking vanilla files.
- Backs up any existing game file that a mod will replace. It stores the original under the plugin state, not in Overwrite.
- Places mod files with hardlinks where safe, using copies for mutable files such as settings and databases. If a hardlink fails, Deploy falls back to a copy and reports it in the result.
- Produces `archive/pc/mod/modlist.txt` from the first active mod that provides it at `archive/pc/mod/modlist.txt` or `root/archive/pc/mod/modlist.txt`; otherwise from a user-written Overwrite copy; otherwise generated from the active archive load order. It writes the result to Overwrite and copies it to the game root. A differing Overwrite file is moved to `reports/recovery-<stamp>/overwrite-modlist.txt` first.
- Treats Overwrite as the highest priority mod. Files already in Overwrite are included in the deployment plan.

## While Deployed

Review the toolbar status strip. `Cyberpunk 2077: Clean` means nothing is deployed. `Cyberpunk 2077: Deployed` or `Cyberpunk 2077: Deployed (N files)` means links are in place, with counts such as `pending mod changes`, `drift`, `new`, `blocked`, and `Review` when present. `Dirty` means an earlier operation stopped partway and needs attention. `Interrupted` means the previous operation did not finish. `Restoring` is shown while an operation runs. Close the game and run `Restore` to recover from an interrupt. State is saved per MO2 profile. While deployed, the main toolbar button is `Restore`. When shown on the strip, `Undo Deploy` and `Restore to Clean` open the same Restore flow. A `Review (N)` button appears when drift, new files, or blocked rows need attention. Baseline staleness shows `Cyberpunk 2077: Blocked · <reason>`.

**Runtime files on game exit and tool exit**

- New regular files not in the clean baseline, deployment record, or kept list are moved to Overwrite, preserving their relative path.
- Logs, crash dumps, temporary files, SQLite journals, and configured filter paths are ignored during normal Deploy and runtime sweeps. They stay where they are until Restore handles them. To manage one sooner, remove its matching pattern from the filter and run Clean-up.
- If a new file sits at a path owned by an enabled mod, the sweep leaves it in place and reports a pending mod collision. Resolve it during Redeploy.
- A file that already exists at the same path in Overwrite is replaced by the captured file. Startups after a crash, and game or tool exit handling, run these captures. Opens in MO2's launcher also mark a deployed launch.

**Refresh Clean Baseline**

Use the toolbar dropdown's `Refresh Clean Baseline...` only when all mod links are gone and the game root is verified vanilla.

**Warning:** Refresh treats the current game files as the new vanilla original. If the game root still has mod files, later Restore or backup behavior will be wrong. Restore and clean up before refreshing.

1. Restore the profile and resolve every blocked Restore row. The profile must be `Clean`, with no deployment record, journal, or run session.
2. Verify the game files are vanilla, for example with the store's repair or verify action before refreshing.
3. Open the dropdown and click `Refresh Clean Baseline...`. Refresh refuses if the game is running, if mod-only locations contain unkept files, or if any game file is hardlinked.
4. After it completes, the clean baseline matches the current verified game files and executable fingerprint. If the store later updates the executable again, refresh again on a clean root.

**Redeploy**

1. Close the game. Change mods, load order, or mod files.
2. Click `Redeploy`. The `Redeploy Review` opens if there are file changes or conflict rows.
3. Resolve every `External Changes` row. The default actions are `Overwrite` for changed runtime files and `Reuse Staged File` for deleted runtime files. Other available actions depend on the row: `Keep Deleted`, `Move to Overwrite`, `Ignore`, or `Delete`.
4. Click `Apply / Redeploy`. The result reports only changed files, or shows an error row with a reason. `Reuse Staged File` puts back the previously staged copy. `Overwrite` replaces the game file with the current winning mod file. `Move to Overwrite` captures the game file rather than discarding it. `Ignore` remembers its current size and modification time and leaves it alone until it changes again. `Delete` is permanent and asks for confirmation.
5. `Delete` is never a default and is disabled for protected paths. Protected game paths are the executable, `archive/pc/content/`, and `r6/cache/`.

**External Changes rules**

`External Rules...` lets you save your own pattern-based defaults for `Redeploy Review` rows. Rules use the action names from the review. The built-in defaults apply when no rule matches. Existing sessions with no rules behave as documented above.

## Restore

Restore returns the game root to its vanilla baseline. For each recorded deployment path, Restore leaves the path in place if it is not a regular file, or if a baselined path has no verified backup. Otherwise it removes an intact deployed path, or moves a changed game file to Overwrite first and then removes the game path. Then it restores verified backups, captures untracked regular files to Overwrite, and prunes empty folders that are not recorded in the baseline.

**Warning:** Restore replaces any existing file at the same relative path in Overwrite with a captured file. Keep a backup of a valuable custom Overwrite file before restoring.

**Warning:** There is no undo for Restore. Restore is the undo operation for Deploy. Restore never removes a baselined game path without a verified backup. Paths that are not regular files, backups that cannot be verified, and protected basegame deletions stay blocked and remain in place after the rest of Restore completes.

**Restore review and what it reports**

1. Click `Restore`, or click `Undo Deploy` or `Restore to Clean` on the status strip. A read-only `Restore Review` opens with the file table and a footer summary starting `Plan:`. Confirm with `Restore`. If nothing is deployed, the preview says `Nothing is deployed for this profile.` and confirms nothing.
2. Changed deployed files in the review default to `Move to Overwrite` and are captured. Blocked rows are not silently removed or overwritten. Untracked files, including log files, are captured to Overwrite during Restore.
3. Restore sweeps only while the baseline is present and current. If the baseline is missing or stale, it removes deployed files and restores backups, skips the sweep and folder pruning, and shows a warning. Refresh the baseline only after returning the game root to verified vanilla.
4. A folder is pruned only when empty, not recorded in the baseline, and not a junction or symlink. Folders recorded in the baseline remain.
5. After a successful Restore the profile shows `Clean` and the baseline survives. To deploy again, click `Deploy` and review the new plan.

If Restore finishes with blocked rows, fix the reported path or restore the original backup first. Do not delete the plugin state folder while a deployment or blocked row is unresolved.

## Clean-up and Stale Baselines

`Clean-up Baseline...` lists files in a `Clean` profile that are not part of the vanilla baseline. A `Clean` profile with mod files in the game root shows `Unclean baseline:` on Deploy. Clean-up lets you resolve them without deploying. Clean-up is enabled only while the profile is `Clean`.

**Warning:** `Delete` permanently removes the selected game files. It asks for confirmation and is never the default. Moving mod files into Overwrite is not a cleanup: Overwrite has the highest priority, so the next Deploy will deploy those files unless you remove or change them.

1. Close the game and any launcher. The profile must be `Clean`, with no deployment record or journal.
2. Open `Clean-up Baseline...`. Review the `Clean-up Baseline` preview.
3. Choose `Move to Overwrite`, `Keep`, or `Delete` for selected rows. `Move to Overwrite` captures the file in Overwrite under its relative path. `Keep` records it as an intentionally kept file so it no longer blocks Deploy. Missing choices are kept.
4. Confirm with `Clean Up`. Rows blocked by protected paths stay in place.

Clean-up does not change the vanilla baseline. It only handles files outside it. If the executable fingerprint or baseline is stale after a game update, restore first and then use `Refresh Clean Baseline...` on the clean game.

## Deploy Preview and Toolbars

- `Deploy Preview`: opened by `Deploy`. Shows a read-only table with columns `File`, `Mod`, `Action`, `Size`, plus a footer such as `Plan: 2 files, 2 hardlinks, 1 copies, 1 backup, 1 generated, 0 blocked.` Action values include `Hardlink`, `Copy`, `Back up`, and `Generate`. It offers `Deploy` and `Cancel`.
- `Clean up...`: a button in the deploy review that appears only when the plan reports an unclean baseline. It opens the Clean-up flow instead of deploying.
- `Dry Run Preview`: read-only plan from the dropdown's `Dry Run Preview`. The preview writes nothing; `Proceed to Deploy` runs the deployment unless blockers disable it.
- `Redeploy Review`: interactive table for pending changes and External Changes. Uses defaults only where a row offers one.
- `Restore Review`: read-only review, then `Restore` and `Cancel`. It has no per-file editing or bulk controls. With nothing deployed, the empty-state dialog is titled `Restore Preview` and confirms nothing.
- `Clean-up Baseline` preview: interactive row actions, then `Clean Up` and `Cancel`.
- `Deploy Complete`, `Redeploy Complete`, `Restore Complete`, and `Clean-up Baseline Complete`: result summaries with counts, timing, warnings, and a details view where applicable.

**Toolbar dropdown and Tools menu**

- `Launch Directly`: launches the real game executable with `--launcher-skip -modded` and monitors its exit. Also records exit when launched through MO2's launcher.
- `Redeploy Changed Files`: starts the incremental review, also available as the toolbar `Redeploy` button.
- `Refresh Clean Baseline...`: rebuilds the baseline from a verified clean root.
- `Clean-up Baseline...`: opens Clean-up.
- `Dry Run Preview`: scans and shows a read-only preview without writing. `Proceed to Deploy` runs the deployment unless blocked.
- `Harvest Filter...`: opens the noise filter file for editing.
- `External Rules...`: edits optional Redeploy defaults.
- `Open State Folder` and `Open Game Root`: open those folders in Explorer.
- `Settings...`: opens plugin interface preferences.
- `Last Operation Report...`: shows the latest record or sweep details.
- `Launch Directly` and normal MO2 launch protection apply only to the deployed profile. Launching through MO2 while deployed is refused as described under Requirements.
- If the toolbar buttons do not appear, the fallback entries in `Tools` open Deploy, Restore, and Settings dialogs. Use the toolbar dropdown for actions not listed there.

## Noise Filter

`Harvest Filter...` edits `harvest_filters.txt` inside the plugin folder and saves it. One case-insensitive glob applies per line. Blank lines and lines starting with `#` are ignored. A pattern without `/` matches a file name at any depth. A trailing `/` matches a folder and everything below it.

Built-in rules always apply, even when the file is empty: `*.log`, `*.log.*`, `*.previous.log`, `*.dmp`, `crash_log_*`, `*.tmp`, `*.sqlite3-journal`, `*.sqlite3-wal`, `*.sqlite3-shm`, `desktop.ini`, `thumbs.db`, and the folders `r6/logs/`, `red4ext/logs/`, `engine/cache/`, `bin/x64/plugins/cyber_engine_tweaks/logs/`, and `bin/x64/plugins/advancedcrashreporter/reports/`.

Filtered files are excluded from Deploy plans, baseline capture, Overwrite deployment, runtime and exit sweeps, and Clean-up scans. Filters do not apply to Restore: Restore moves new files, including log noise, to Overwrite. Filters also do not delete existing files. Removing a pattern later does not move an existing ignored file by itself; the file becomes visible to later Deploy, sweep, or Clean-up scans. Restore always scans without the filter.

## Risk and Recovery Notes

- Keep the mod source files. A deployed hardlink shares file data with the mod source. Editing a hardlinked mod file in place also changes the source. Redeploy places changed source files and reports runtime edits before overwriting them.
- Use `Redeploy` instead of editing linked files in the game root. Using the game to save configuration that was deployed as a copy changes only the game copy; the plan reports `Runtime modified` and asks what to do.
- Vanilla backups stay under the plugin state folder while deployed. Restore restores them, then removes the old deployment records only when the operation completes safely. Recovery copies from Redeploy, runtime edits, and retained backups stay under the plugin state's `reports` folder in timestamped subfolders.
- The plugin state lives under MO2's plugin data folder in `MO2_Hardlink_Builder/<profile>`. `Open State Folder` shows the exact path. It contains the baseline, deployment record, backups, journals, reports, kept files, and optional external rules.
- Do not delete or edit the state folder manually, and do not run game verification while deployed. Restore first.
- Close MO2 while an operation is running only when unavoidable. On the next start the plugin detects an interrupted operation and blocks deployment until you restore. Restore is safe to run again after fixing what blocked it.
- `Deploy` replaces an existing hardlink to the same source safely. A path occupied by a folder blocks deployment and is listed in the preview.
- Only regular files take part in deployment and sweeps. Junctions and symlinks are not followed or pruned.
- Launching a deployed game outside the plugin is unsupported. Game files and runtime writes may be lost or misclassified.

## Credits and License

Derived from the Skyrim SE MO2 Hardlink Builder plugin by Vladmir74 (version 5.0.0), used under GPL-3.0 with the author's permission. This derivative stays under GPL-3.0. See `LICENSE` for the full license text and the preserved original attribution. Amethyst Mod Manager (v2.6.5, commit 51b876a) was used as a design reference only; no code was copied from it. Active plugin author and maintainer: ReiiXz / Arisuzea.

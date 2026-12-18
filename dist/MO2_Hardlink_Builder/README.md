# Cyberpunk Hardlink Deploy

MO2 plugin that deploys the active profile into the managed Cyberpunk 2077
game folder with NTFS hardlinks, follows Amethyst Mod Manager's Phase 1 transfer
model, and restores the game root on request.

## Attribution and License

Derived from the Skyrim SE MO2 Hardlink Builder plugin by Vladmir74 (version
5.0.0), used under GPL-3.0 with the author's permission. This derivative stays
under GPL-3.0. See `LICENSE`.

Amethyst Mod Manager (v2.6.5, commit 51b876a) was used as a design reference
only. No code was copied from it.

## Install

Extract the `MO2_Hardlink_Builder` folder into:

```text
<MO2 instance>/plugins/MO2_Hardlink_Builder/
```

Restart MO2. The plugin adds a native state-aware split control to MO2's main
toolbar and a permanent `Hardlink: ...` indicator to the status bar. If toolbar
attachment fails, three `IPluginTool` entries appear in Tools instead.

## Usage

- Clean toolbar button `Deploy`: opens the Deploy Preview, then runs Deploy in
  a worker thread with a live phase progress dialog.
- Deployed, Dirty, or Interrupted toolbar button `Restore`: opens the Restore
  Preview, then runs Restore with progress and harvest feedback.
- `Redeploy` toolbar button (and menu item): runs a diff against the manifest
  and applies only Add, Replace, Repair, and Remove operations. In-place
  hardlink edits are a no-op; atomic saves that broke a hardlink are repaired.
- Dropdown menu: `Redeploy Changed Files`, `Dry Run Preview`,
  `Open State Folder`, `Open Game Root`, `Harvest Filter...`,
  `Last Operation Report...`, `Launch Directly`, and the opt-in
  `Auto-Deploy File Changes` checkable action (default off).
- Preview and result dialogs use aligned key-value rows, have a secondary
  `Show Details` section, and never display raw dictionaries or JSON.
- Deploy and Restore reports are saved to `<state>/reports/last-operation.json`
  (raw for debugging) and `last-operation.txt` (formatted for the report dialog).

## Phase 1 Behavior

- Hardlinks every winning mod file, including RCF storage, CET state, RED4ext
  config, and `r6/cache`. Copy fallback is used only if `os.link` fails.
- Generated `archive/pc/mod/modlist.txt` is copied, never hardlinked.
- `snapshot.txt` records paths only. Restore harvests only paths absent from
  that snapshot into `overwrite/` and prunes empty directories left by deployed
  paths or runtime creation.
- In-place writes through a hardlink mutate the mod or overwrite source. This is
  intentional Amethyst-style Phase 1 behavior. Existing known paths are not
  harvested. Replacing a path with a new inode is left in place and reported.
- Logs, dumps, and caches listed in `harvest_filters.txt` are excluded from
  deploy scanning and runtime harvesting.
- State lives under `<MO2 instance>/plugins/data/MO2_Hardlink_Builder/<profile>/`.

## Reconcile and Auto-Deploy

- `reconcile(target_paths=None)` computes the diff between the manifest and
  the current winning files. It updates only affected paths and never rewrites
  `snapshot.txt`, so Restore remains the full undo.
- Displaced or diverged targets are preserved under
  `reports/reconcile-recovery-<stamp>/` before relinking. Existing vanilla
  backups are kept and never overwritten.
- Modlist enable/disable, reorder, install, and remove events mark a pending
  count on the status bar (`N changes pending - Redeploy`) without changing
  files.
- Opt-in `Auto-Deploy File Changes` watches `mods/` only with one native
  `ReadDirectoryChangesW` handle. Edits are debounced (1 s, 5 s max wait),
  filtered through the same mapping and exclusion rules, cross-checked
  against disabled or lower-priority mods, and skipped for noise files.
- Auto-deploy pauses while Cyberpunk 2077 or an MO2-launched tool is running,
  waits for a stable unlocked source, and stops for manual Redeploy on storms
  over 100 files, watcher overflows, or conflicts.
- Auto-deploy updates the manifest atomically per batch without modal dialogs
  and keeps `reports/last-operation.*` for the last manual Deploy/Restore.
  A mid-batch failure leaves the state `Dirty`; rerun Redeploy or Restore.

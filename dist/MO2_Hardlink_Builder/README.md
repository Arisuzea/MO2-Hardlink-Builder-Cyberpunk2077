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
- Dropdown menu: `Redeploy Changed Files`, `Refresh Clean Baseline...`,
  `Dry Run Preview`, `Open State Folder`, `Open Game Root`,
  `Harvest Filter...`, `Last Operation Report...`, `Launch Directly`, and the
  opt-in `Auto-Deploy File Changes` checkable action (default off).
- Preview and result dialogs use aligned key-value rows, have a secondary
  `Show Details` section, and never display raw dictionaries or JSON.
- Deploy and Restore reports are saved to `<state>/reports/last-operation.json`
  (raw for debugging) and `last-operation.txt` (formatted for the report dialog).

## Phase 1 Behavior

- Hardlinks every winning mod file, including RCF storage, CET state, RED4ext
  config, and `r6/cache`. Copy fallback is used only if `os.link` fails.
- Generated `archive/pc/mod/modlist.txt` is copied, never hardlinked.
- `clean_baseline.json` is captured once before the first Deploy when neither
  it nor `manifest.json` exists, then never rewritten by Deploy/Redeploy.
  It stores normalized vanilla file paths with size and mtime, normalized
  directories, and the game executable's file version, size, and mtime.
- A manifest without a baseline never auto-snapshots; the inline status warns
  `Baseline missing - Restore, then Refresh Baseline`. `Refresh Clean Baseline...`
  is blocked while deployed and writes atomically when the state is Clean.
- Restore sweeps `current_game_files - clean_baseline - deploy_manifest` into
  `overwrite/` with collision safety: existing different files are kept and
  the incoming file is moved under `reports/overwrite-conflicts-<stamp>/`;
  `samefile` collisions remove the redundant game link after re-verifying
  identity, keeping `overwrite/` intact. Dirty deployed targets from atomic
  saves are captured to `overwrite/` before restoring vanilla backups.
  Only directories absent from the baseline are pruned.
- A missing or stale baseline skips the sweep with an inline warning. The
  baseline survives Restore and is never deleted by cleanup.
- When state is Deployed or Dirty, game/tool exit sweeps untracked runtime
  files into `overwrite/` and hardlinks them back as `Overwrite` manifest
  entries. The sweep is gated on no running game/tool, verifies the exe
  fingerprint, rolls back failed links, and marks state Dirty on failures.
- In-place writes through a hardlink still mutate the mod or overwrite
  source. Existing known paths are not swept; paths absent from the baseline
  and manifest are moved to `overwrite/` regardless of extension or log
  filters. `harvest_filters.txt` still excludes mod paths during deploy scan.
- `snapshot.txt` is still written for progress trackers and report history,
  but it is no longer the sweep source.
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

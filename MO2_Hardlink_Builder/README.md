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

Active plugin author / maintainer: ReiiXz / Arisuzea.

Original Skyrim SE attribution to Vladmir74 (version 5.0.0) is preserved
above and in `LICENSE`.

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
  `Clean-up Baseline...`, `Dry Run Preview`, `Open State Folder`,
  `Open Game Root`, `Harvest Filter...`, `External Rules...`, `Settings...`,
  `Last Operation Report...`, and `Launch Directly`.
- `Clean-up Baseline...` is enabled in Clean state. It opens the shared table
  window in cleanup mode: `Unclean` rows default to `Move to Overwrite`, `Kept`
  rows show status `Kept` and default to `Keep`, `Verify game files` rows are
  report-only, and `Delete` requires confirmation. Kept rows can be
  filtered, moved, or explicitly deleted.
- Redeploy, Restore, and Clean-up Baseline share one large resizable table
  window (`File`, `Mod`, `Status`, `Size`, `Action`) with native status filter
  chips, search, selected-row bulk buttons, single-click Action dropdowns,
  and double-click diff. It opens maximized by default, uses MO2's native
  theme without custom stylesheets, and keeps button labels unclipped by
  wrapping bulk buttons. Bulk buttons and Action dropdown choices have plain
  tooltips explaining each action. `Delete` is never a default action in any
  mode. Restore is report-only: only the table, `Cancel`, and `Restore` are
  shown.
- Successful operations without review rows show a non-modal summary popup
  with configurable auto-close (default 8 seconds, `0` stays open).
  `Settings...` edits this and the review window and Action dropdown sizing.
- Preview dialogs use aligned key-value rows, have a secondary
  `Show Details` section, and never display raw dictionaries or JSON.
- Operation reports are saved to `<state>/reports/last-operation.json`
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
- While the state is Clean, game files are checked against the baseline. Files
  absent from `clean_baseline.json`, or sitting in mod-only locations
  (`archive/pc/mod/`, `mods/`, `red4ext/`, `r6/scripts/`, `r6/tweaks/`,
  `bin/x64/plugins/`, `bin/x64/version.dll`, `bin/x64/winmm.dll`), are unclean
  and block Deploy. Before the first automatic baseline capture only the
  mod-only check runs. `mods/.stub` is game-provided and exempt. Changed or
  missing vanilla files are report-only (`Verify game files`), a stale baseline
  disables cleanup, and harvest-filter noise is ignored outside mod-only
  locations. `cleanup(actions)` moves unclean files to `overwrite/`, deletes
  them to `reports/cleanup-<stamp>/deleted/`, or keeps them. Kept files are
  remembered in `kept_files.json`, listed as Kept, stay in place, no longer
  block Deploy, and are excluded from the baseline (and dropped if an old
  baseline listed them). Overwrite collisions save the replaced file under
  `reports/cleanup-<stamp>/replaced/`, identical copies remove the game copy,
  and cleaned paths are dropped from the baseline with empty non-vanilla
  folders pruned. `refresh_baseline` refuses while mod-only locations contain
  anything except kept files and `mods/.stub`.
- Restore sweeps `current_game_files - clean_baseline - deploy_manifest` into
  `overwrite/`, replacing any existing file; `samefile` collisions remove the
  redundant game link after re-verifying identity. Dirty deployed targets from
  atomic saves overwrite their `overwrite/` copy before restoring vanilla
  backups. Only directories absent from the baseline are pruned.
- A missing or stale baseline skips the sweep with an inline warning. The
  baseline survives Restore and is never deleted by cleanup.
- When state is Deployed or Dirty, game/tool exit sweeps untracked runtime
  files into `overwrite/` and hardlinks them back as `Overwrite` manifest
  entries. The sweep is gated on no running game/tool, verifies the exe
  fingerprint, rolls back failed links, and marks state Dirty on failures.
  Untracked files whose exact size and mtime match an `ignoredUnmanaged`
  manifest record are skipped.
- Redeploy resolves unmanaged game files with explicit choices: `Move to
  Overwrite` moves the file to `overwrite/` and tracks it as an `Overwrite`
  entry (relinked in Redeploy, moved only in Restore), `Delete` removes the
  game file directly, and `Ignore` records its size/mtime in
  `manifest.ignoredUnmanaged` so that unchanged copy stops appearing in
  Redeploy; editing it makes it reappear. Missing choices raise
  `Unresolved unmanaged files`, enabled mods owning the path block redeploy,
  and protected paths refuse Move to Overwrite and Delete.
- In-place writes through a hardlink still mutate the mod or overwrite
  source. Existing known paths are not swept; paths absent from the baseline
  and manifest are moved to `overwrite/` regardless of extension or log
  filters. `harvest_filters.txt` still excludes mod paths during deploy scan.
- `snapshot.txt` is still written for progress trackers and report history,
  but it is no longer the sweep source.
- State lives under `<MO2 instance>/plugins/data/MO2_Hardlink_Builder/<profile>/`.

## Reconcile and Modlist Pending Badge

- `reconcile(target_paths=None)` computes the diff between the manifest and
  the current winning files. It updates only affected paths and never rewrites
  `snapshot.txt`, so Restore remains the full undo.
- Displaced or diverged targets are preserved under
  `reports/reconcile-recovery-<stamp>/` before relinking. Existing vanilla
  backups are kept and never overwritten.
- Modlist enable/disable, reorder, install, and remove events mark a pending
  count on the status bar (`N changes pending - Redeploy`) without changing
  files. Redeploy stays manual; there is no mods/ file watcher or automatic
  file-change deploy.

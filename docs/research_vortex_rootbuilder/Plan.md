# Plan

## Phase 2 Approval: APPROVED

Approved with the mandatory amendments below. Phase 2 implementation may start after this section and the matching `Progress.md` record are written.

### Mandatory Plan Amendments

1. **Qt virtualization:** Review uses a flat `QTableView` with `QAbstractTableModel` and `QSortFilterProxyModel`, not `QTreeView` with `QAbstractTableModel`. `Logs & Ephemeral` is hidden by default through the proxy filter chips; domain counts stay in header badges. No persistent `QComboBox` per row and no `setIndexWidget`; the Action column uses a `QStyledItemDelegate` editor created on click/edit, keyboard accessible, rendered with the native palette.
2. **Restore sweep relink:** `sweep_runtime_files(..., relink_after_capture: bool = True)`. Restore invokes the sweep with `relink_after_capture=False` so newly captured untracked files move into `overwrite/` once and are not placed then immediately unlinked in the game root. Collision handling, `EXDEV` copy+fsync+replace fallback, rollback when relinking, and `runtimeCapture` reporting stay intact.
3. **Honest status button labels:** Do not label full Restore-to-Clean as `Undo` after Redeploy. Show `Undo Deploy` only immediately after a full Deploy from Clean; show `Restore to Clean` after Redeploy. Both open Restore Review and never delete files directly on click.
4. **No `Keep Deleted` on non-deleted rows:** Hide `Keep Deleted` from the Action dropdown for `runtime_modified` and `both_changed`. Keep the legacy `keep -> overwrite` alias only inside legacy `external_rules.py` rule parsing, and show a note only when a legacy sticky rule triggered the mapping.
5. **Compact Proof column:** Main table uses short tokens: `HL · nlink 2`, `CP · SHA ok`, `CP · modified`, `BK · ok`, `RO · no backup`, `NEW · untracked`, `DEL · missing`, `MUT · copy`. Raw `st_ino`, `st_dev`, and SHA-256 values move to the right-side Overview pane and row tooltips.
6. **Mutable policy and Overwrite copy-mode rule:** Extend copy mode with `.ini`, `.cfg`, `.toml`, `.sqlite`, `.sqlite3`, `.db` in addition to `r6/storages/`, CET, `red4ext/`, `r6/cache/`, and `.exe`. Static `.json` and `.yaml` outside mutable framework/storage prefixes stay hardlinked. Runtime edits to files owned by `Overwrite` (not an active mod) sync back quietly to `overwrite/` on sweep/restore with no Drift prompt; active-mod-owned modified files still surface as Drift and default to Overwrite. `archive/pc/mod/modlist.txt` generated handling stays intact.
7. **Disabled vs enabled mod collisions:** Untracked game file matching a disabled mod's relative path becomes `New unmanaged`, default `Move to Overwrite`. Matching an enabled mod's relative path while absent from manifest becomes a pending mod-change collision (`Blocked` / warning naming the enabled mod) and does not default to `Move to Overwrite`.
8. **Live baseline hygiene:** Never edit live `clean_baseline.json` automatically. Pre-refresh checks must remind and verify that `r6/storages/redscriptconfigframework/combatevolved.cached.json` and `red4ext/plugins/redscope/redscope-internal.log.1` and their folders are not re-captured when the user runs Refresh Clean Baseline after restoring.
9. **Vortex-style hardlink-by-default (Phase 2.8):** Supersedes the mutable copy-mode portion of Amendment 6 and extends the Proof tokens in Amendment 5. All mod-deployed regular files deploy as hardlinks by default, including `.exe`, `r6/storages/`, `r6/cache/`, CET, `red4ext/`, `.ini`, `.cfg`, `.toml`, `.sqlite`, `.sqlite3`, `.db`, `.json`, and `.yaml`. Only generated `archive/pc/mod/modlist.txt` and automatic `OSError` fallback copies in `_place_entry` stay copy-mode. Intact hardlinks match manifest `st_ino` and `st_dev` and are not SHA-256 hashed during reconcile or deploy planning. In-place edits through an intact hardlink update staging immediately and are not flagged as drift. A changed staging source with an intact target plans a silent relink on Redeploy, including MO2 Replace where target `st_nlink` drops to 1. Broken or replaced game targets surface `refchange` (default Overwrite, alternate Reuse Staged File); changed target and changed staging surface `both_changed` (default Overwrite); missing target surfaces `deleted_runtime` (default Reuse Staged File, alternate Keep Deleted); missing staging source surfaces `srcdeleted` (Move to Overwrite, or Delete Game Copy which refuses unbacked baseline keys). Proof tokens add `HL · broken`, `HL · orphaned`, `SRC · missing`, `CP · fallback`, and `GEN · modlist`; identity hardlinks show `HL · nlink N`. Restore still verifies verified backup SHA-256 for every baseline key, keeps read-only `restore_preview()` with `protected_basegame_deletions == 0`, keeps `relink_after_capture=False` sweep, `run_session.json`, `last_sweep.json`, startup recovery, `baseline-stale` hard gate, enabled-mod collision blocking, and honest `Undo Deploy` / `Restore to Clean` labels. Fix `Conflict summary` clipping in `FormattedDialog` with wrapped labels, expanding vertical size policy, and minimum height. Active plugin author metadata becomes `ReiiXz / Arisuzea`; prior Vladmir74 and GPL-3.0 attribution stays intact.

## Scope And Constraints

- **Single game:** Cyberpunk 2077 only. No multi-game deployment method registry, no mod-to-mod rule graph, no DAG cycle editor, no Vortex conflict modals reused wholesale.
- **Priority owner:** MO2's left pane remains the only mod priority authority. Per-file decisions are exceptions for runtime drift and unmanaged files, not a second load-order system.
- **Native MO2 surface:** Qt widgets only, using MO2's existing palette, fonts, icons, spacing, and `QStyle` standard icons. No custom stylesheet, no hardcoded colors, no HTML dashboard, no separate settings app.
- **Read-only planning:** Phase 1 created only these docs. Phase 2 code work starts only after explicit approval.
- **Smallest complete implementation:** Extend the existing `dist/MO2_Hardlink_Builder/` modules and tests. Do not add a plugin framework, service layer, or new dependency.

## CP2077-Only Native Conflict And Drift UI Spec

### Surface Model

- **Primary toolbar control:** keep the existing split `QToolButton` (Deploy in Clean; Restore in Deployed/Dirty/Interrupted; Inspect Report in Error) (`ui_integration.py:262-331,371-391`). Add a count suffix only when actionable items exist: `Restore (12 drift)`, `Restore (3 new)`, `Inspect Report (1 block)`. Do not add a second primary button.
- **Status strip in MO2 status bar:** replace the single word-only `Hardlink: ...` label with a compact native widget cluster on `QStatusBar`:
  - permanent `QLabel` global pill
  - `QToolButton` `Review (N)` visible only when actionable drift, new unmanaged files, or safety blocks exist
  - `QToolButton` `Undo` visible only after a successful Deploy or Redeploy, enabled while the last operation manifest is intact
- **Inline undo semantics:** After a full Deploy from Clean, the status strip button is `Undo Deploy`. After a Redeploy, it is `Restore to Clean`. Both open the Restore Review with the current manifest plan and a confirmation bar. Neither button mutates files directly. After a Restore, the button is hidden because rebuilding deleted state is not guaranteed.
- **Actionable review entry:** the full Review dialog opens automatically only when after an operation one of these is true:
  - drift rows exist (`runtime_modified`, `both_changed`, `deleted_runtime`)
  - new unmanaged files exist
  - enabled-mod collisions exist
  - safety blocks exist (missing backup, baseline stale/missing, unresolved conflict)
  Otherwise the operation report appears as a compact result strip plus `Review` and the honest restore button, not a separate modal.
- **Deploy notifications:** a native status message plus progress dialog is enough. No toast stack. No separate notification window. The progress dialog remains the existing locked `QProgressDialog` (`ui_progress.py:31-116`).
- **Blocking states:** safety blocks open the Review dialog modelessly with the Apply/Restore button disabled and a one-line reason per block. A destructive bulk action still uses a native `QMessageBox` confirmation.

### Review Dialog Layout Zones

Use one native `QDialog` titled `Cyberpunk 2077 File Drift`. No HTML, no nested modals.

1. **Header zone**
   - Title line: profile, state, and one-sentence consequence, for example `Deployed. 12 runtime changes need a decision before Redeploy.`
   - Summary badges: Drift, New unmanaged, Blocked, Ignored noise. Each badge is a `QLabel` with text, icon, and count.
2. **Filter chip row**
   - Domain chips: `All`, `Protected Basegame`, `Load Order & Mutable Registry`, `Frameworks & Plugins`, `User Configs & Persistent State`, `Logs & Ephemeral`.
   - State chips: `Drift`, `New unmanaged`, `Blocked`, `Modified copy`, `Deleted`.
   - `QLineEdit` path search with clear button; show `Search` and match count.
   - Chips are checkable `QToolButton` widgets. Active chip uses palette `Highlight`; inactive uses `Button`; no fixed colors.
3. **Main splitter**
   - Left: flat `QTableView` backed by a `QAbstractTableModel` and `QSortFilterProxyModel`; the Action column uses a `QStyledItemDelegate` editor created on click/edit. Do not use `QTreeView`, one QWidget per row, persistent per-row `QComboBox`, or `setIndexWidget`. This is the primary fix for 500+ mod scale.
   - Right: details pane with two sections:
     - `Overview`: key-value grid using `QFormLayout` (Path, Domain, State, Owning mod, Baseline, Backup, Method, Mutable rule, Framework tag, `st_ino`, `st_dev`, `st_nlink`, Source, Planned effect).
     - `Diff`: read-only `QPlainTextEdit` for UTF-8 text files up to 1 MiB; for binary, non-UTF-8, or larger files show a single reason label. Use unified diff text, no syntax highlighting dependency.
   - Splitter remembers widths per MO2 profile in plugin state, not global.
4. **Bulk action bar**
   - Scope selector: `Selected rows`, `Visible filtered rows`, `All rows`.
   - Buttons: `Set Overwrite`, `Set Reuse Staged File`, `Set Keep Deleted`, `Move to Overwrite`, `Ignore`, `Delete...`.
   - Logs domain adds `Clean...` which is destructive, allowed only for non-baseline ephemeral files, and requires confirmation.
   - Buttons apply only to rows where the action is valid; invalid rows show a disabled button with tooltip stating why.
5. **Dry-run footer**
   - Always visible summary line: `Plan: X overwrite, Y reuse, Z keep deleted, A new to overwrite, B ignored, C blocked. Links D, copies E, backups F. Protected basegame deletions: 0.`
   - Secondary line: selected scope count and any safety block count.
   - Buttons: `Cancel`, `Preview Changes` (recompute read-only), `Apply` / `Redeploy` / `Restore` as appropriate.
   - `Apply` is enabled only when every actionable row has a resolution and there are zero blocking conditions.

### Domain Rules

Domain classification is derived from normalized lowercase game-relative path plus baseline and manifest metadata.

| Domain | Path rules and precedence | Default table state |
|---|---|---|
| Protected Basegame | Baseline key for `bin/x64/Cyberpunk2077.exe`; baseline key under `archive/pc/content/**`; baseline key under `r6/cache/**` with no mod or overwrite source. Also any baseline key with no mod provenance that is not matched below. | Expanded when changed or blocked; otherwise shown only in summary |
| Load Order & Mutable Registry | `archive/pc/mod/modlist.txt`; `r6/cache/**` with mod or overwrite source; `r6/storages/**` runtime storage. | Expanded when drift exists |
| User Configs & Persistent State | Config extensions `.ini`, `.toml`, `.json`, `.cfg`, `.yaml`, `.yml`, `.sqlite`, `.sqlite3`, `.db` under framework, mod, or overwrite paths; files classified as `cet_state`, `red4ext`, `rcf_storage`; config files outside protected paths. | Expanded when drift exists |
| Frameworks & Plugins | `bin/x64/plugins/cyber_engine_tweaks/**` (CET); `red4ext/**`; `r6/scripts/**` and `engine/**` (Redscript); `r6/tweaks/**` (TweakXL); `archive/pc/mod/**` other than modlist and compiled caches (ArchiveXL payload and archives); `bin/x64/plugins/**`; `tools/**`. | Expanded when drift exists |
| Logs, Dumps & Ephemeral Noise | Harvest filter match, plus `**/logs/**`, `**/*.log`, `**/*.log.*`, `*.dmp`, `crash_log_*`, `*.tmp`, `*.sqlite3-journal`, `*.sqlite3-wal`, `*.sqlite3-shm`, `bin/x64/plugins/advancedcrashreporter/reports/**`, `red4ext/plugins/redscope/crashes/**`, `red4ext/plugins/redscope/*.log*`, `desktop.ini`, `thumbs.db`. | Collapsed by default; `Ignore` default; `Clean...` only non-baseline |

- **Precedence:** Protected Basegame > Logs & Ephemeral > Load Order & Mutable Registry > User Configs & Persistent State > Frameworks & Plugins. Framework tags (CET, RED4ext, Redscript, TweakXL, ArchiveXL) are recorded separately even when the row is grouped under User Configs.
- **Why this split:** it maps the review to what a Cyberpunk player recognizes: basegame safety, modlist/caches, framework behavior, user settings, and log noise. It does not encode mod priority, which stays in MO2.

### Column Definitions

| Column | Content | Width behavior |
|---|---|---|
| File | Game-relative path, basename first in detail tooltip; monospace only for path text | Stretch, elide middle |
| Domain | One of the five domain labels with domain icon | Resize to contents |
| State | Glyph plus label: `Drift: modified`, `Drift: both changed`, `Drift: deleted`, `New unmanaged`, `Protected`, `Blocked`, `Ignored` | Resize to contents |
| Owner | Current mod name, `Overwrite`, `Basegame`, or `Unmanaged` | Stretch small |
| Proof | Compact tokens only in the main table: `HL · nlink 2`, `CP · SHA ok`, `CP · modified`, `BK · ok`, `RO · no backup`, `NEW · untracked`, `DEL · missing`, `MUT · copy`. Raw inode, device, and SHA values live in Overview and tooltips | Resize to contents |
| Action | `QStyledItemDelegate` editor with only valid choices for that row; default preselects per rules below. No persistent row widgets | Fixed readable width |
| Consequence | Short text: `Deploy will back up and relink`, `Redeploy will overwrite staging`, `Restore will keep file`, `Restore will refuse` | Stretch small |

- Use `QAbstractTableModel` row data directly from `reconcile_preview()`/new `restore_preview()` models. Do not pre-build widgets per row.
- Enable sorting by clicking headers; filtering is model-level. Selection can span rows across domains and filters.

### Per-Row Actions And Defaults

- **Modified non-deleted rows (`runtime_modified`, `both_changed`):**
  - `Overwrite` is the preselected default. It copies the game file over the staging source and saves the prior staging file to `reports/runtime-replaced-<stamp>/`.
  - `Reuse Staged File` restores the staged file to the game and saves the current game copy to `reports/runtime-backup-<stamp>/`.
  - `Keep Deleted` is hidden from the dropdown on these rows. The legacy `keep -> overwrite` alias survives only inside `external_rules.py` rule parsing; when a legacy sticky rule triggers it, display the note `Keep Deleted -> Overwrite (modified)` with that rule badge.
- **Deleted at runtime rows:** `Reuse Staged File` is the default; `Keep Deleted` is explicit and moves the staged file to `reports/runtime-deleted-<stamp>/` before removing the manifest entry (`deploy_engine.py:1134-1171`).
- **New unmanaged rows:** `Move to Overwrite` is the default for non-noise files; `Ignore` leaves the file unmanaged and marks it ignored for this review; `Delete...` removes it only after confirmation and only if it is not a baseline key. For Logs domain, `Ignore` is the default; `Clean...` is allowed only for non-baseline files.
- **Protected Basegame rows:** no destructive action; show `Protected` and disabled action. A baseline key without a restorable backup shows `Blocked: baseline file has no restorable backup` and `Restore will refuse`.
- **Sticky rules:** keep the existing optional `external_rules.json` status/action/pattern rules but restrict actions to valid per-status defaults; newly added rows default to Overwrite/Move to Overwrite as above even without a rule.

## Hardened Restore, Sweep And New-File Capture State Machine

### States And Transitions

| State | Meaning | Legal outgoing transitions |
|---|---|---|
| Clean | No manifest or journal; game root baseline state; no active run session. | Clean -> Deploying on Deploy if preflight passes and baseline is valid or can be captured. |
| Deploying | Journal and state written; backups and placements in progress. | Deploying -> Deployed on complete; Deploying -> Interrupted on failure that cannot be healed; Deploying -> Clean only after self-heal verifies no owned residue. |
| Deployed | Manifest valid; baseline valid; no unresolved conflicts. | Deployed -> Dirty on drift/conflict/sweep failure; Deployed -> Restoring on Restore; Deployed -> Deploying on Redeploy. |
| Dirty | Deployment still active, but drift, conflict, or sweep failure exists. | Dirty -> Deployed after reconcile/sweep resolves all; Dirty -> Restoring on Restore. |
| Restoring | Restore transaction active. | Restoring -> Clean on complete; Restoring -> Interrupted on failure. |
| Interrupted | Journal or manifest indicates incomplete operation. | Interrupted -> Restoring only. Deploy and Redeploy are blocked. |
| Blocked flag | Orthogonal condition on any state: baseline missing/stale/unverifiable, backup missing/corrupt, or game process running. | Cleared by restoring prerequisites or refreshing baseline when Clean. |

- Add `run_session.json` in the state directory. Fields: `sessionId`, `launchSource` (`mo2` or `direct`), `pid` if known, `startedAt`, `exitSeen`, `exeFingerprint`, `stateAtLaunch`.
- Add `last_sweep.json`: `completedAt`, `state`, `captured`, `conflicts`, `failures`, `baselineFingerprint`, `sessionId`.
- Keep `state.json`, `manifest.json`, `journal.txt`, `clean_baseline.json`, and existing report folder names.

### Sweep And New-File Capture Algorithm (Adapted From Root Builder)

1. **Trigger points:**
   - `onAboutToRun` through MO2: create `run_session.json` before returning true; do not deploy while Deployed or Dirty (existing block stays).
   - `onFinishedRun`: set `exitSeen` true and schedule sweep after 300 ms, as today.
   - `Launch Directly`: write `run_session.json` with PID and poll process; on exit schedule sweep.
   - Restore: always run the sweep as part of its transaction when baseline is fresh.
   - Plugin startup/UI initialization: if state is Deployed or Dirty and no game process is running, schedule a startup recovery sweep once per MO2 session. This catches runs started outside MO2, MO2 crashes, and missed exit hooks.
2. **Gates:** skip if state not Deployed/Dirty (`not-deployed`); skip and keep a pending marker if game or `redMod.exe` is running (`process-running`); skip sweep and mark Blocked if baseline missing or stale (`baseline-missing`, `baseline-stale`). A Blocked baseline never authorizes deleting baseline files.
3. **Enumerate:** walk game root, skipping links and junctions, applying the same filter as baseline/sweep. Compute `untracked = current game files - baseline files - manifest entries - manifest generated`.
4. **Per untracked file:**
   - **Ephemeral noise:** do not capture by default. Record count in `ignoredNoise`; `Clean...` is an explicit user action only.
   - **Destination absent:** move the game file to `<overwrite>/<relative>` using atomic `os.replace`; if `EXDEV` fallback copy to sibling temp, fsync, replace, then remove source. Create manifest entry `{mod: "Overwrite", source: overwritePath, preferredPath: relative, priority: len(activeMods), method: link_method_for_key(key)}`; place it back into the game root through `_place_entry`; if placement fails, roll the move back by moving the overwrite file to the game path.
   - **Destination exists and is the same file (`is_same_file`):** the game path is already a hardlink to overwrite. Remove the redundant game link only after re-verifying identity, then adopt the existing overwrite path as an Overwrite entry. Never adopt a baseline key unless it has a verified backup, and never delete the overwrite file.
   - **Destination exists and differs:** keep existing overwrite file untouched; move the incoming game file to `<state>/reports/overwrite-conflicts-<stamp>/<relative>`; record `conflicts`; state becomes Dirty if not already.
   - **Locked or failed move:** retry move 3 times with 150/300/600 ms backoff; on failure leave the game file in place, record `failures`, keep `run_session.json` pending, state Dirty. Next exit/startup/restore retries.
   - **Collision with an active mod path:** if the relative key is already in a mod folder but absent from manifest (for example a disabled mod produced it), classify as `new unmanaged` in Review, not as Overwrite. Do not steal ownership from a mod; `Move to Overwrite` creates an Overwrite manifest entry that wins over later mods only when the user confirms.
5. **Empty directories:** collect directories created by deploy and by the sweep. Prune only those directories when empty and when not present in `clean_baseline.dirs`; never call a global recursive empty-folder delete like Root Builder's `deleteEmptyFolders`.
6. **State update:** write manifest and `last_sweep.json` atomically after every successful batch; on partial failure persist successes, mark Dirty, and leave remaining untracked files for retry.
7. **Stale session recovery:** at startup and before any Restore, if `run_session.json` exists and `exitSeen` is false, check `pid_running(pid)` when a PID exists; for MO2-launched sessions without a PID, check running game process names. If not running, treat as stale and run the sweep. This is the direct adaptation of Root Builder's finish-time sync, made crash-safe and hook-independent.
8. **Cross-drive handling:** overwrite and game root are normally on the same MO2 instance volume; `move_path` handles `EXDEV` by copy to temp, fsync, replace, then source delete. Never fall back to hardlink across volumes; hardlink placement already catches `OSError` and falls back to copy (`deploy_engine.py:1707-1724`).
9. **Restore sweep without relink:** `sweep_runtime_files(relink_after_capture=True)` keeps the normal exit-sweep behavior. Restore calls it with `relink_after_capture=False`: newly captured untracked files move to `overwrite/` once and are not placed then immediately unlinked in the game root. Manifest entries still record the Overwrite source and ownership proof; `runtimeCapture` reports captured and conflict counts in both modes.
10. **Overwrite-owned copy rule:** if a copy-mode target is owned by `Overwrite` (source under the overwrite directory and manifest owner `Overwrite`, not an active mod), sweep and Restore sync runtime edits back quietly to the overwrite file with an atomic replace and do not create a Drift review row. Active-mod-owned modified copy files remain Drift rows defaulting to Overwrite. Baseline-owned modified files remain protected and never sync into baseline or overwrite without an explicit row decision.
11. **Collision classification in sweep and review:** an untracked game file whose relative path belongs to a disabled mod is `New unmanaged` with default `Move to Overwrite`. If the same relative path belongs to an enabled active mod but is absent from the manifest, classify it as `pending_mod_collision`, show the enabled mod name, and do not offer or default `Move to Overwrite`; it is a `Blocked` row until the user runs Redeploy or resolves the mod change.

### Restore Safety Invariants

- **Ownership proof required for every unlink:** manifest entry plus one of:
  - hardlink: `st_ino == info.inode`, `st_dev == info.dev`, and `st_nlink >= 1`
  - copy: `targetSha256` and `targetSize`/`targetMtimeNs` match, or identity check by source inode/samefile
  - generated: SHA matches `generated[rel].sha256` after runtime-modification capture
  - never by path existence alone.
- **Protected Basegame rule:** a key present in `clean_baseline.files` is never unlinked unless:
  - a restorable backup exists at `info.backupPath`, and the backup file is a regular file whose SHA-256 equals the recorded backup SHA, and
  - the target is the deployed owned object by identity proof.
  If either condition fails, Restore records the key in `protected_blocked` / `identity_conflicts`, leaves the file in place, and never deletes it.
- **Adoption rule:** byte-identical collision skips ownership; a manifest entry for a baseline key without a verified backup is released, not adopted; `_adopt_existing` refuses baseline without backup before any file operation.
- **Backup-before-mutate rule:** before migrate, replace, repair, remove, or generated recovery on a baseline key, create and verify a backup. If a backup already exists, verify it instead of overwriting it; if corrupt, block.
- **Dry-run Restore contract:** `restore_preview()` is strictly read-only, returns `planned_remove`, `planned_restore`, `planned_capture`, `protected_blocked`, `protected_basegame_deletions`, `overwrite_conflicts`, and `sweep_skipped`. The summary must always include `Protected basegame deletions: 0`. Any nonzero value is a defect, not a warning.
- **User Copy vs Hardlink isolation:** keep copy mode for mutable and copied entries; never unlink or overwrite a copy target through a shared inode. `_atomic_copy_file` must always write a sibling temp and replace, never truncate a shared source.

### Baseline Hygiene Rules

- **Schema v2:** add `schemaVersion: 2`, `filterVersion`, `filterHash`, `ephemeralRules`, `protectedRules`, keep `createdAt`, `gameRoot`, `gameExecutable`, `exeFingerprint`, `files`, `dirs`. Keep backward read of schema v1.
- **Capture preconditions:** state Clean, no manifest, no journal, no active run session, no game/tool process. Refuse refresh if any file in game root has `st_nlink > 1` or shares an inode with a file under mods or overwrite; skip and report those as non-baseline candidates.
- **Noise denylist before capture:** apply harvest filter plus rotated log forms `*.log.*`, `*.previous.log`, `redscope-internal.log*`, crash report directories case-insensitively anywhere under `bin/x64/plugins/AdvancedCrashReporter/reports/`, `red4ext/plugins/redscope/crashes/`, dump/temp suffixes, SQLite sidecar suffixes. Logs, dumps, and reports must never re-enter `clean_baseline.json`.
- **Stale handling:** `baseline_stale_reason` remains exe version/size/mtime based. A stale baseline blocks sweeps and blocks deletion of protected basegame keys; it does not block removing non-baseline mod-owned entries. Show `Blocked: baseline stale (exe X -> Y)` and a `Refresh Baseline` action that is enabled only in Clean state.
- **No baseline auto-rewrite:** Deploy never rewrites an existing baseline; `Refresh Clean Baseline` is the only writer and only from Clean. Never delete the baseline as cleanup.
- **Live baseline pre-refresh reminder:** never edit live `clean_baseline.json` automatically. Before the user runs Refresh Clean Baseline after restoring, verify `r6/storages/redscriptconfigframework/combatevolved.cached.json` and `red4ext/plugins/redscope/redscope-internal.log.1` and their folders are absent or excluded, and that the refreshed filter will not re-capture them.

## Tightened Indicator Specification

### Layer 1: Global Status Pill

Use one permanent status-bar widget with icon, text, and tooltip. The tooltip always ends with the next operation consequence.

| Condition | Pill text | Tooltip reason and next action |
|---|---|---|
| Clean, healthy | `Cyberpunk 2077: Clean` | `Game root matches the clean baseline. Deploy will create N links and M copies.` |
| Deployed, healthy | `Cyberpunk 2077: Deployed (13,145 files, 1 backup, 22 copies)` | `All owned files match their deployment records. Restore will remove them and restore backups.` |
| Deployed, drift | `Cyberpunk 2077: Deployed (12 drift, 3 new) · Review` | `12 deployed files changed or disappeared at runtime; 3 untracked files exist. Redeploy needs decisions; Restore will capture or refuse.` |
| Deployed, pending mod changes | `Cyberpunk 2077: Deployed · 6 pending mod changes` | `MO2 profile changed; no game files changed yet. Redeploy will update 6 winning paths.` |
| Dirty | `Cyberpunk 2077: Dirty (2 drift, 1 new, 3 blocked)` | `Ownership or baseline safety blocks exist. Review before Restore; Restore will not unlink protected files without verified backups.` |
| Interrupted | `Cyberpunk 2077: Interrupted (Deploy)` | `The last Deploy did not finish. Restore is required before Deploy; report has recovery steps.` |
| Working | `Cyberpunk 2077: Deploying 45% (5,900 / 13,145)` | `Deploy is placing files. Wait for completion; controls are disabled.` |
| Error | `Cyberpunk 2077: State unreadable` | `state.json or manifest.json could not be read: <reason>. Open Last Operation Report.` |
| Blocked baseline | `Cyberpunk 2077: Blocked · baseline stale (3.0.88.46235 -> 3.0.88.65183)` | `Runtime capture sweep is skipped. Refresh Clean Baseline is available only after Restore; no protected file will be deleted.` |

- Replace every old `Hardlink: ...` string in `ui_format.py:858-945` with these labels. Counts are formatted with `format_int`.
- Do not let a pending count overwrite the Deployed count; show both.

### Layer 2: Domain Summary Badges

Show five badges in the Review header and compact versions in the status strip tooltip.

| Domain | Badge text | Tooltip reason |
|---|---|---|
| Protected Basegame | `Basegame: 0 changed` / `Basegame: 1 blocked` | `Baseline keys include bin/x64/Cyberpunk2077.exe, archive/pc/content, r6/cache. Restore refuses unlink without a verified backup.` |
| Load Order & Mutable Registry | `Registry: 1 drift, 1 pending` | `archive/pc/mod/modlist.txt and modded r6/cache can change at runtime. Default is Overwrite and copy mode.` |
| Frameworks & Plugins | `Frameworks: 4 drift` | `CET, RED4ext, Redscript, TweakXL, ArchiveXL paths. Redeploy will replace or keep each per row.` |
| User Configs & Persistent State | `Configs: 2 drift` | `INI/TOML/JSON/SQLite state. Copy entries are isolated; hardlinked configs need a decision.` |
| Logs & Ephemeral | `Logs: 18 ignored` | `Collapsed and excluded from default capture. Clean... is destructive and only allowed for non-baseline files.` |

- Badge tooltips include the exact count and whether the domain blocks Restore.
- Badges use palette text and icon, not a custom color fill.

### Layer 3: Per-File Glyph And Tooltip

Each row has one glyph plus state word. Color is never the only signal; icon shape and text label always differ.

| Glyph | Label | Meaning | Accessible pairing |
|---|---|---|---|
| Link chain | `Owned link` | Hardlink matches manifest inode/dev | Palette `Text` on `Base`; `st_ino` shown; `nlink` shown |
| Two documents | `Owned copy` | Copy matches manifest SHA/size | Palette `Text`; copy path shown |
| Shield | `Protected` | Baseline key, no mod ownership | Palette `Mid` border; text `Protected` |
| Warning triangle | `Drift` | runtime_modified or both_changed | Palette `WindowText` plus warning icon; reason text present |
| Plus badge | `New unmanaged` | Untracked file in game root | Palette `Highlight` plus plus icon; default action shown |
| Missing page | `Deleted at runtime` | Staged path absent in game root | Palette `WindowText` plus missing icon; default action shown |
| Stop badge | `Blocked` | Missing backup, baseline stale, or conflict | Danger palette role with stop icon and reason text |
| Eye-off | `Ignored noise` | Ephemeral file left unmanaged | Palette `Disabled` text plus eye-off icon |
| Archive | `Backup ok` / `No backup` | Backup exists and matches vs missing | Archive icon plus text; missing uses warning overlay |

- **Tooltip format for a file row:** first line `Path: <relative>`, then structured fields:
  - `Class: <domain> / <framework tag or none>`
  - `What happened: <one sentence with exact state and counts>`
  - `Owner: <mod, Overwrite, Basegame, Unmanaged>`
  - `Baseline: yes/no; Backup: present(sha ok)|missing|corrupt`
  - `Method: hardlink|copy; st_ino=<n>; st_dev=<n>; st_nlink=<n>`
  - `Rule: <mutable class or none>; Source: <path>`
  - `Next: Deploy will ... / Redeploy will ... / Restore will ...`
- Every tooltip must answer three questions in text: what class the file is, what happened to it, and what the next Deploy/Redeploy/Restore does. If any field is missing, show `unknown` rather than guessing.

### Old Indicator Mapping

| Existing indicator | Tightened replacement |
|---|---|
| `Hardlink: Clean` | `Cyberpunk 2077: Clean` plus 5 domain badges showing `0 changed`; tooltip states next Deploy counts |
| `Hardlink: Deployed (N files)` | `Deployed (N files, B backups, C copies)` plus `0 drift` or `D drift, U new`; Review button when actionable |
| `Hardlink: N changes pending - Redeploy` | `Deployed · N pending mod changes` with per-domain breakdown in tooltip; no loss of deployed count |
| `Hardlink: Dirty` | `Dirty (X drift, Y new, Z blocked)` plus domain badges; Review auto-opens for safety blocks |
| `Hardlink: Interrupted` | `Interrupted (<last operation>)`; tooltip states Restore required and why |
| `Hardlink: Error` | `State unreadable`; tooltip includes parse error reason and report action |
| `Hardlink: Working` | `Deploying/Restoring/Redeploying X% (done / total)` |
| `Baseline stale - Refresh Baseline` | `Blocked · baseline stale (old exe -> new exe)`; Refresh only when Clean; sweep consequence stated |
| Per-row Review text with no state icon | Per-row glyph plus label plus tooltip from the table above |
| `Show Details` text blob | Tooltip structured fields plus right-side Overview and Diff zones |

## Phased Implementation And Dry-Run Table

All paths below are relative to the repo root. Phase 2 tests run with `PYTHONPATH=` clear because Hermes' venv leaks into child Python. No code is edited in Phase 1.

| Phase | Change | Files to touch | Risk | Depends on | Rollback path | Verification tests |
|---|---|---|---|---|---|---|
| 2.1 | Baseline v2 hygiene: filter rotated logs and reports, record filter hash/version, refuse capture on linked/in-use files, strict clean preconditions | `dist/MO2_Hardlink_Builder/model/engines/baseline.py`, `model/engines/harvest_filter.py`, `model/engines/deploy_engine.py`, `tests/test_baseline.py` | Medium | None | Revert to schema v1 reader/writer via release zip and restore previous `clean_baseline.json` copy taken before tests | `test_baseline_capture_excludes_ephemeral_and_rotated_logs`, `test_refresh_baseline_refuses_when_dirty_or_linked`, `test_stale_baseline_blocks_protected_unlink`; fixture with `*.log.1`, AdvancedCrashReporter reports, SQLite sidecars, linked source |
| 2.2 | Ownership proof fields and Restore refusal invariants: `ownership`, verified backup SHA, `protected_blocked`, dry-run Restore plan with zero basegame deletion assertion | `model/engines/restore_engine.py`, `model/engines/deploy_engine.py`, `tests/test_reconcile.py`, `tests/test_baseline.py` | High, data-loss path | 2.1 | Revert restore/deploy changes; keep backups and journals; live plugin currently older and unaffected until packaged | `test_restore_refuses_backup_less_baseline_entries_copy_and_hardlink` (existing), new `test_dry_run_restore_asserts_zero_protected_basegame_deletions`, `test_corrupt_backup_leaves_baseline_protected`, `test_byte_identical_baseline_collision_survives_restore` |
| 2.3 | Mutable-file copy rules and Overwrite quiet sync: `.ini`, `.cfg`, `.toml`, `.sqlite`, `.sqlite3`, `.db` copy mode; static `.json`/`.yaml` stay hardlinked; Overwrite-owned copy edits sync quietly; active-mod copies surface Drift | `model/engines/scanner.py`, `model/engines/deploy_engine.py`, `model/engines/restore_engine.py`, `tests/test_baseline.py` or new `tests/test_mutable_rules.py` | Medium | 2.2 | Revert classifier and quiet-sync branch; keep manifest/backup records | `test_mutable_extensions_use_copy_mode`, `test_static_json_yaml_assets_stay_hardlinked`, `test_overwrite_owned_copy_syncs_quietly`, `test_active_mod_modified_copy_surfaces_drift` |
| 2.4 | Run session marker and crash/external-run recovery sweep: `run_session.json`, `last_sweep.json`, startup recovery once per MO2 session, `relink_after_capture` flag, collision classification, retry/rollback, baseline-stale hard gate | `controller/game_integration.py`, `__init__.py`, `model/engines/deploy_engine.py`, `model/engines/restore_engine.py`, `model/state.py`, `tests/test_baseline.py`, new `tests/test_runtime_sessions.py` | High, file moves | 2.1, 2.2, 2.3 | Disable recovery sweep by reverting hook/timer wiring; keep manifest entries and move files back from overwrite if needed | `test_stale_session_after_missing_onFinishedRun`, `test_direct_launch_poll_captures_file`, `test_sweep_collision_preserves_both_files`, `test_enabled_mod_collision_not_moved_to_overwrite`, `test_restore_sweep_skips_relink`, synthetic new root file `r6/config/new_runtime.json` moves to `overwrite/` with manifest Overwrite entry |
| 2.5 | Domain model and review row model: classify five CP2077 domains, compact Proof tokens, defaults (Overwrite/Reuse/Move to Overwrite/Ignore), legacy keep-only rule alias, full tooltip fields, indicator strings | new `controller/domains.py` (small pure module), `controller/review_state.py`, `controller/external_rules.py`, `controller/ui_format.py`, `tests/test_external_changes.py`, `tests/test_ui_format.py` | Medium | 2.2 | Remove `domains.py` usage and revert formatter fields; no file operations change | `test_domain_classification_cp2077_paths`, `test_modified_non_deleted_defaults_to_overwrite`, `test_keep_deleted_hidden_on_non_deleted_rows`, `test_legacy_keep_rule_maps_to_overwrite`, `test_new_unmanaged_defaults_move_to_overwrite`, `test_indicator_texts_and_domain_badges`, `test_compact_proof_tokens_and_full_tooltip` |
| 2.6 | Native Qt Review dialog: flat `QTableView` + `QAbstractTableModel` + `QSortFilterProxyModel`, delegate Action editor, 5 domain badges, filter chips (Logs hidden by default), splitter, Overview/Diff panes, bulk actions, dry-run footer | `controller/ui_dialogs.py`, `ui_integration.py`, `controller/review_state.py`, `controller/ui_format.py`, `tests/test_ui_format.py` | Medium UI, no file writes outside Apply | 2.5 | Revert to existing PreviewDialog; keep engine and models untouched | Headless model/proxy tests with 500+ rows, no per-row widgets, filtering/sorting/bulk scope, disabled Apply while blocked/unresolved, footer math ending `Protected basegame deletions: 0.` |
| 2.7 | Status strip, startup sweep, honest `Undo Deploy` / `Restore to Clean` wiring, auto-open Review only on actionable rows | `ui_integration.py`, `__init__.py`, `controller/game_integration.py`, `tests/test_ui_format.py`, `tests/test_runtime_sessions.py` | Low to medium | 2.4, 2.6 | Revert UI wiring; engine state remains recoverable through Restore | `test_status_pill_states`, `test_review_button_only_when_actionable`, `test_undo_deploy_and_restore_to_clean_labels`, `test_status_button_opens_review_not_write`, `test_startup_sweep_once_per_session` |

### Phase 2 Verification Commands

- Run from repo root with `PYTHONPATH=` empty: `PYTHONPATH= python -m unittest discover -s tests -p "test_*.py" -v`.
- Run targeted tests: `PYTHONPATH= python -m unittest tests.test_baseline tests.test_reconcile tests.test_external_changes tests.test_ui_format tests.test_runtime_sessions -v`.
- Dry-run Restore assertion must be a real read-only engine call against a fixture containing baseline `bin/x64/Cyberpunk2077.exe`, `archive/pc/content/...`, `r6/cache/...` plus at least one manifest entry with no backup. Assert `protected_basegame_deletions == 0`, blocked keys listed, no file changed on disk (hash tree before/after).
- Synthetic new root file test must start from Clean, Deploy to Deployed, create `r6/config/new_runtime.json` in the game root, simulate MO2 restart with no `onFinishedRun` and a stale `run_session.json`, run startup sweep, and assert the new file exists in `overwrite`, manifest has an `Overwrite` entry with ownership proof, and a later Restore leaves every baseline basegame file intact.
- Packaging check after all steps: rebuild `dist/MO2_Hardlink_Builder-<version>.zip` only after tests pass and manual smoke is approved; update `Progress.md` with proof.

### Stop Gate

- Phase 1 ends here. `Phase 2 Approval: PENDING`. No plugin `.py`, UI, config, manifest, baseline, mod, overwrite, or game file was modified.

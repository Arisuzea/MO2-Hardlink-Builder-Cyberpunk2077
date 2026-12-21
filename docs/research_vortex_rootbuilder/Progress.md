# Progress

## Phase 2 Approval: APPROVED

Approved on 2026-12-21 with the mandatory amendments recorded in `Plan.md`:

1. Flat `QTableView` + `QAbstractTableModel` + `QSortFilterProxyModel`; delegate Action editor, no per-row widgets, Logs hidden by default.
2. `sweep_runtime_files(relink_after_capture=True)`; Restore passes `False`.
3. `Undo Deploy` only after full Deploy from Clean; `Restore to Clean` after Redeploy; both open Restore Review only.
4. `Keep Deleted` hidden on non-deleted rows; legacy `keep -> overwrite` alias only in `external_rules.py` parsing with a rule-trigger note.
5. Compact Proof tokens in main table; raw inode/dev/SHA values in Overview and tooltips.
6. Mutable copy extensions `.ini`, `.cfg`, `.toml`, `.sqlite`, `.sqlite3`, `.db`; static `.json`/`.yaml` stay hardlinked; Overwrite-owned copy edits sync quietly; active-mod Drift default Overwrite.
7. Disabled-mod collision -> `New unmanaged` default `Move to Overwrite`; enabled-mod collision -> `Blocked` warning naming the mod.
8. Live baseline unchanged automatically; pre-refresh verification reminder for the two stale entries.

## Execution Log

- **Step 0 pre-check 2026-12-21:** existing suite passed: `Ran 83 tests in 7.137s`, `OK`. Live `state.json` is `Clean`; no `ModOrganizer.exe` or `Cyberpunk2077.exe` process running. Live plugin sync confirmation was requested and timed out with no answer, so live copy was skipped per instruction. Live plugin was not modified. Proceeding with repo Phase 2.1.

- **Phase 2.1 complete:** baseline schema v2, rotated-log/report noise rules, refresh preconditions, linked-file exclusion. Targeted `tests.test_baseline`: 20 tests OK. Full suite: 88 tests OK.
- **Phase 2.2 complete:** ownership proof helpers, verified backup SHA guard, read-only `restore_preview()` with `protected_basegame_deletions == 0`, fsync atomic copy. Targeted `tests.test_reconcile`: 20 tests OK. Full suite: 88 tests OK.

- **Phase 2.3 complete:** mutable copy extensions `.ini`, `.cfg`, `.toml`, `.sqlite`, `.sqlite3`, `.db`; static `.json`/`.yaml` stay hardlinked; Overwrite-owned copy edits sync quietly via reconcile/sweep; active-mod copies surface Drift. New `tests/test_mutable_rules.py`: 4 tests OK. Full suite: 92 tests OK.
- **Phase 2.4 complete:** `run_session.json`, `last_sweep.json`, startup recovery, `relink_after_capture`, EXDEV fsync fallback, 3-retry backoff, enabled/disabled collision split, plugin-created dir pruning, baseline-stale hard gate. Targeted `tests.test_runtime_sessions` + `tests.test_external_changes`: 25 tests OK. Full suite: 100 tests OK.

- **Phase 2.5 complete:** CP2077 domain model, defaults, legacy keep rule note, compact proof tokens, structured tooltips, 3-layer indicator strings. New `tests/test_phase2_ui.py`: 7 tests OK. Full suite: 107 tests OK.
- **Phase 2.6 complete:** native `ReviewDialog` with flat `QTableView` + `QAbstractTableModel` + `QSortFilterProxyModel` + `QStyledItemDelegate` action editor, domain filter chips with Logs hidden by default, Overview and Diff panes, bulk scopes, dry-run footer. Pure `controller/review_model.py` tests with 600 synthetic rows: 4 tests OK. Full suite: 111 tests OK.
- **Phase 2.7 complete:** status strip cluster with global pill, `Review (N)`, honest `Undo Deploy` / `Restore to Clean` buttons, one-shot startup recovery sweep, auto-open Review only when actionable drift/new/blocked items exist; clean baseline refresh blocks known stale runtime artifacts. Full suite: 117 tests OK.

## Final Gate

- Full test command: `PYTHONPATH= python -m unittest discover -s tests -p "test_*.py" -v`
  - Result: `Ran 117 tests in 10.133s`, `OK`, 0 failures, 0 errors, 0 skipped.
- Targeted check: `PYTHONPATH= python -m unittest tests.test_baseline tests.test_reconcile tests.test_external_changes tests.test_ui_format tests.test_runtime_sessions tests.test_modlist_preserve -v`
  - Result: `Ran 81 tests in 8.188s`, `OK`, 0 failures, 0 errors, 0 skipped.
- Compile check: `PYTHONPATH= python -m py_compile dist/MO2_Hardlink_Builder/controller/*.py dist/MO2_Hardlink_Builder/model/engines/*.py dist/MO2_Hardlink_Builder/model/state.py dist/MO2_Hardlink_Builder/ui_integration.py dist/MO2_Hardlink_Builder/__init__.py dist/MO2_Hardlink_Builder/qt_compat.py` passed.
- Dry-run Restore proof: `tests/test_reconcile.py::test_dry_run_restore_asserts_zero_protected_basegame_deletions` asserts `preview["protected_basegame_deletions"] == 0`, protected blocked keys absent from `planned_remove`, and `tree_hash(game_root)` identical before and after `restore_preview()`.
- Synthetic new root file proof: `tests/test_runtime_sessions.py::test_stale_session_after_missing_onFinishedRun`, `test_sweep_without_relink_moves_file_once`, and `test_restore_sweep_skips_relink` cover `r6/config/new_runtime.json` moving to `overwrite/r6/config/new_runtime.json`, manifest `Overwrite` entry, relink true/false, and `runtimeCapture`/last sweep reporting.
- Step 0 status: live plugin sync skipped because the required one-line confirmation timed out; live `state.json` remained `Clean`, no MO2 or `Cyberpunk2077.exe` process was running, and no live plugin, baseline, mod, overwrite, or game file was modified.
- Packaging: no release zip was built. Live MO2 plugin directory was not updated.

## Manual MO2 Smoke Checklist (Post-Approval)

1. Open MO2 with the plugin installed in a test/live-approved profile; verify the status bar shows `Cyberpunk 2077: Clean` with no `Review` button in Clean.
2. Deploy a test profile; confirm native Qt styling in light theme, table virtualizes 500+ rows, `Logs & Ephemeral` is hidden by default, filter chips/search/sort work, Action editor opens on click, Overview shows `st_ino`/`st_dev`/`st_nlink`, and Apply closes only after confirmation.
3. Repeat in dark theme; confirm icon/text contrast comes from MO2 palette with no custom stylesheet or color artifacts.
4. Create a runtime edit and a new root file; confirm `Review (N)` appears, auto-open Review only when actionable rows exist, `Apply` is disabled if blocked rows exist, and `Undo Deploy` after full Deploy from Clean vs `Restore to Clean` after Redeploy opens Restore Review without writing on click.
5. With `Cyberpunk2077.exe` stale, confirm the pill shows `Cyberpunk 2077: Blocked · Baseline stale - Refresh Baseline`; Refresh Clean Baseline is enabled only in Clean state; sweeps stay skipped.
6. After Restore to Clean, verify `r6/storages/RedscriptConfigFramework/combatevolved.cached.json` and `red4ext/plugins/redscope/redscope-internal.log.1` (and their folders) are absent or excluded before running Refresh Clean Baseline; then confirm the refreshed `clean_baseline.json` has `schemaVersion: 2`, `filterVersion: "2"`, `filterHash`, and does not contain either path.
7. Confirm no live `clean_baseline.json`, `overwrite/`, `mods/`, or game files were touched until explicit packaging/live-sync approval.

- Phase 2 implementation starts after this approval record. Test results and step outcomes are appended below.

## Phase 2.8 Hardlink-by-Default

- Amendment 9 recorded in `docs/research_vortex_rootbuilder/Plan.md` and `Progress.md` before committing.
- `scanner.link_method_for_key` returns `"hardlink"` for every mod-deployed file; `classify_mutable` stays informational only. Generated `archive/pc/mod/modlist.txt` stays copy-mode; `_place_entry` retains `OSError` copy fallback with `fallbackReason` and `fallback_copies` counting.
- Intact hardlink ownership uses manifest `st_ino`/`st_dev` with `st_nlink >= 1`; no SHA-256 hashing during intact reconcile or deploy planning. In-place edits mutate staging and are not drift. MO2 Replace with target `st_nlink == 1` plans a silent relink and Restore still removes the manifest-matched link.
- External statuses: `refchange` and `both_changed` default Overwrite and allow Reuse Staged File; `deleted_runtime` defaults Reuse Staged File and allows Keep Deleted; `srcdeleted` allows Move to Overwrite and Delete Game Copy, with delete refused for unbacked baseline keys. Legacy `keep -> overwrite` mapping stays confined to legacy rule parsing and non-deleted rows; legacy copy-mode manifests still Restore cleanly.
- Proof tokens now cover `HL · nlink N`, `HL · orphaned`, `HL · broken`, `DEL · missing`, `SRC · missing`, `CP · fallback`, and `GEN · modlist`. Overview and tooltips state that in-place hardlink edits reflect in staging and are not drift.
- `FormattedDialog` wrapped rows set expanding horizontal and minimum expanding vertical size policies plus a line-based minimum height so `Conflict summary` is not clipped above `Show Details`.
- Author metadata updated to `ReiiXz / Arisuzea` in `__init__.py`, `fallback_tools.py`, and `README.md`; Vladmir74 attribution and GPL-3.0 notice preserved.
- New `tests/test_phase28_hardlink.py` covers required hardlink-by-default, in-place edit, MO2 Replace silent relink and `nlink == 1` Restore, refchange, both_changed, deleted_runtime, srcdeleted, proof tokens, and author metadata. Existing mutable copy-mode tests updated to hardlink-by-default semantics.
- Verification: `PYTHONPATH= python -m unittest discover -s tests -p "test_*.py" -v` -> `Ran 126 tests in 8.201s`, `OK`, 0 failures, 0 errors, 0 skipped. `py_compile` passed for modified engine, controller, UI integration, entry point, fallback tools, and Qt shim modules.
- Live game root, live `overwrite/`, live `mods/`, live `clean_baseline.json`, and live MO2 plugin directory were not touched. No release zip was built and no push was run.

## Output Path

- Chosen planning docs directory: `D:\Workspace\Projects\Cyberpunk\MO2_Hardlink_Builder\docs\research_vortex_rootbuilder\`
- Reason: root `Plan.md`, `Findings.md`, `Progress.md`, and `Source.md` are older Phase 1 records for the 6.0 / 6.2 design; they were not overwritten.
- Files written in this phase: `docs/research_vortex_rootbuilder/Plan.md`, `Findings.md`, `Progress.md`, `Source.md`.
- No code, UI, config, manifest, `clean_baseline.json`, mods, overwrite, game files, Root Builder reference copy, or Vortex clone was modified. Only the four docs above were created.

## Reference Paths Used

- Root Builder reference: `references/rootbuilder` (read-only).
- Vortex reference: `references/vortex`, cloned with `git clone --depth 1 https://github.com/Nexus-Mods/Vortex.git`, commit `5e89845ceb5b760f1dfa13e69a827647a2cc0884`, branch `master`.
- Active plugin source inspected: `dist/MO2_Hardlink_Builder/` on branch `feat/clean-baseline-sweep` at HEAD `604d3a9`.
- Live read-only state inspected: `D:/Modding/CP2077/Modlists/PunkCity/plugins/data/MO2_Hardlink_Builder/Main/` (`clean_baseline.json`, `state.json`, `reports/last-operation.json`, `reports/last-operation.txt`).
- Live game root inspected read-only: `D:/Library/Steam/steamapps/common/Cyberpunk 2077`.
- Live plugin copy compared by hash only: `D:/Modding/CP2077/Modlists/PunkCity/plugins/MO2_Hardlink_Builder`.

## Checklist

| Item | Status | Notes |
|---|---|---|
| Setup: Root Builder path verified | Complete | `references/rootbuilder` present, version 5.1.1 |
| Setup: Vortex shallow checkout | Complete | `references/vortex`, commit `5e89845ceb5b760f1dfa13e69a827647a2cc0884` |
| Setup: Cyberpunk 2077 Vortex extension location | Complete | Inside repo at `extensions/games/game-cyberpunk2077`; stub only, `registerGameStub` in `src/index.js:1-20` |
| Setup: docs directory chosen and recorded | Complete | `docs/research_vortex_rootbuilder/` |
| Stream 1: Vortex hardlink activator and deployment internals | Complete | Manifest, ownership, external changes, retry, purge, backup, mutable behavior |
| Stream 1: Vortex conflict, external changes, deploy/purge UI | Complete | ConflictEditor, OverrideEditor, ConflictGraph, ExternalChangeDialog, notifications, progress |
| Stream 1: Keep/Adapt/Drop evaluation | Complete | In `Findings.md` and `Plan.md` scope |
| Stream 2: Root Builder architecture and lifecycle | Complete | Hooks, Build/Sync/Clear/Backup/Restore, settings, mode presets |
| Stream 2: Baseline/cache construction and hygiene | Complete | `GameData.json`, paths, lifecycle, gaps |
| Stream 2: New-file capture into overwrite | Complete | Copy-then-clear flow, collisions, locks, cross-drive, empty dirs |
| Stream 2: Modified/deleted/excluded and crash/outside MO2 | Complete | Routing rules, exclusions, hook failure behavior |
| Stream 2: Copy/backup vs hardlink transferability | Complete | Guarantees that break under NTFS hardlinks |
| Stream 3: Current plugin failure and gap mapping | Complete | Baseline adoption fix, baseline noise root cause, auto_deploy history, sweep triggers, mutable files |
| Stream 3: Current UI and indicator inventory | Complete | Toolbar, status bar, dialogs, progress, messages, icons, gaps |
| Stream 4: Three-way comparison matrix | Complete | `Findings.md` |
| Stream 4: CP2077-only native conflict and drift UI spec | Complete | `Plan.md` |
| Stream 4: Hardened Restore/Sweep/new-file state machine and invariants | Complete | `Plan.md` |
| Stream 4: Tightened indicator specification | Complete | `Plan.md` |
| Stream 4: Phase 2 table and dry-run verification plan | Complete | `Plan.md` |
| Phase 2 Approval | APPROVED | Amendments recorded in `Plan.md` and `Progress.md` |

## Blockers And Gaps

- **Vortex not executed:** no app launch, no test suite, no `pnpm verify`. UI density and behavior inferred from source and SCSS.
- **Vortex Cyberpunk extension is a stub:** full Cyberpunk support is not in this repository checkout; only `extensions/games/game-cyberpunk2077/src/index.js` stub exists, matching `package.json` description.
- **Vortex mod-dependency-manager runtime loading not verified:** extension source and dialog registration are present; compiled extension loading in the current Electron shell was not tested.
- **Root Builder not executed:** behavior is from code reading only; no MO2 run test.
- **Live MO2 not driven:** only read-only file inspection; live plugin differs from HEAD in `deploy_engine.py` and `restore_engine.py`, so the current live install lacks the `604d3a9` baseline ownership guards until updated.
- **Historical baseline numbers:** task brief cites 452 captured paths, 446 missing, 6 AdvancedCrashReporter reports left. Current live `clean_baseline.json` has 5,131 files, 2 missing, createdAt `2026-12-19T00:09:37+08:00`; it was refreshed after the pre-`ff0d19d` capture bug. The 452/446/6 figures are documented as historical audit input, not re-derived from the current file.
- **Current baseline residual leak:** live baseline contains rotated log `red4ext/plugins/redscope/redscope-internal.log.1`; current filter only matches `*.log`, not `*.log.*`. Also live `state.json` is Clean with `last-operation` recording Restore skipped sweep due `baseline-stale` (`3.0.88.46235 -> 3.0.88.65183`).
- **Existing tests not run in Phase 1:** Phase 1 hard rule is read-only on code/data; running tests creates fixture files under `tests/_tmp` and `__pycache__`. Tests are listed as Phase 2 verification.
- **No code changes made in Phase 1:** Phase 2 is approved and in progress.

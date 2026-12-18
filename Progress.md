# Progress

Read-only scout and plan complete through Stage 4. Phase 1 was implemented in `dist/MO2_Hardlink_Builder/` and packaged as `dist/MO2_Hardlink_Builder-6.0.0.zip`. No MO2 config, game, mod, or live plugin file was deployed or modified by the implementation. One approved cleanup was executed earlier: RootBuilder cache deleted with user permission. `Plan.md` and `Findings.md` record the Amethyst-style Phase 1 design.

Observation: live MO2-owned files show mtime 22:30:17 local time (`ModOrganizer.ini`, logs, `profiles/Main/initweaks.ini`, `lockedorder.txt`, `settings.ini`, and webcache files). `profiles/Main/modlist.txt` and the game tree did not change. This session issued only read commands against the live instance; those writes were not issued here.

Approved cleanup completed: deleted `D:/Modding/CP2077/Modlists/PunkCity/plugins/data/RootBuilder` (124 files, 1.52 GiB, 1,560.2 MiB freed). RootBuilder user confirmed uninstalled. Residual `[Plugins]` keys in `ModOrganizer.ini` remain.

| Stage | Status | Artifacts Updated | Open Questions | Blockers |
|---|---|---|---|---|
| Stage 0: Local Environment Scout | Complete, read-only plus approved cache deletion | `Source.md`, `Findings.md` | RootBuilder cache confirmed deleted; residual `ModOrganizer.ini` keys can be removed later. Is `zlib1.dll` and `launcher-configuration.json` vanilla? Need Steam baseline or permission to verify. | None. Live paths readable; volume, ACL, profile, game folder, overwrite, and plugin state captured. |
| Stage 1: Skyrim SE Hardlink Plugin Scan | Complete; GPL-3.0 permission recorded | `Source.md`, `Findings.md`, `Plan.md` | Author confirmed GPL-3.0: keep same license, include source, preserve attribution. Add `LICENSE` text and attribution during Phase 1. | No blocker. Do not copy Amethyst code verbatim; it remains design reference only. |
| Stage 2: Cyberpunk 2077 MO2 Plugin Scan | Complete | `Source.md`, `Findings.md` | Confirm `disable_crashreporter=false` stays false. Direct plugin launch without USVFS needs live verification. Archive modlist policy: regenerate from profile or preserve custom `PunkCity Load Order` file? | None for read-only scan. REDmod path has 0 active mods, so runtime behavior is `UNVERIFIED` until fixture test. |
| Stage 3: Amethyst Mod Manager Reference Scan | Complete, GitHub raw at commit `51b876a` | `Source.md`, `Findings.md`, `Plan.md` | Phase 1 adopts Amethyst hardlink-all plus path-only snapshot and new-path harvest. Copy-on-deploy and changed-file review move to Phase 2. Existing overwrite has 345 logs and 173 sqlite3 files; confirm leave old noise in place for now. | No local Amethyst clone. Network fetch used; not blocking. GPL-3.0 code must not be copied verbatim. |
| Stage 4: Synthesis, Removal Plan, and Verdict | Plan approved and Phase 1 implemented | `Findings.md`, `Plan.md`, `Progress.md`, `dist/MO2_Hardlink_Builder-6.0.0.zip` | D1 1A implemented: standalone-only code not carried into the Cyberpunk plugin. D2 Amethyst hardlink-all implemented with copy fallback. D3 path-only snapshot harvest and generated modlist copy implemented. | None from environment. User must deploy the plugin. |
| Phase 1 implementation | Complete, staging-tested | `dist/MO2_Hardlink_Builder/`, `dist/MO2_Hardlink_Builder-6.0.0.zip`, `tests/test_phase1.py` | 14 unittest cases pass; live read-only Dry Run completed without writing the live state path. | None. Not deployed to live MO2 by design. |


## Phase 1 Implementation Record

- Built deployable plugin at `dist/MO2_Hardlink_Builder/` and zip at `dist/MO2_Hardlink_Builder-6.0.0.zip` (sha256 `05f44ac1aab3d466f33f17c3d02c09ece7fec9238c6ea7b4e766ae1403c37bd8`).
- Phase 1 Amethyst-style behavior implemented: hardlink every winning file, copy fallback only on failure, generated `archive/pc/mod/modlist.txt` copy, path-only snapshot, snapshot diff harvest, identity-checked removal, vanilla backups, journal/state machine, noise filter, MO2 Run guard, direct launch.
- Staging tests: 14 unittest cases pass in `tests/test_phase1.py` on dummy NTFS fixture.
- Live read-only Dry Run against `PunkCity` and the managed game root: 1,371 real active mods, 112 separators, 13,135 deployable paths after filters, 4 identical collisions skipped, 1,117 generated archive names. State path was not created; no live file was changed.
- Known Phase 1 accepted behavior: in-place hardlink writes dirty mod or overwrite sources and are not harvested separately; known-path replacements are left in place and reported by identity check.


## Toolbar-Only Update 6.1.0

- Replaced `IPluginTool` with `IPlugin` so the plugin has no Tools sub-menu entry.
- `controller/toolbar.py` injects `Dry Run`, `Deploy`, and `Restore` QActions into MO2's main `QToolBar` named `toolBar` from `onUserInterfaceInitialized`, using icons in `icons/`.
- Zip: `dist/MO2_Hardlink_Builder-6.1.0.zip` (sha256 `a088cc8e9aed03a01ff2db489b2e394f7ed3e1ef7c8fb2da66e28d58af8a2c7e`).
- 14 staging tests still pass; `compileall` passes. No live deployment performed.


## Restore Empty Folder Fix 6.1.1

- Fixed Restore pruning: parent directories of removed deployed entries and generated files are now pruned when empty, including directories recorded in snapshot after Deploy.
- Added staging assertion that `r6`, `red4ext`, `archive`, and `bin/x64/plugins` created only by Deploy are gone after Restore.
- Zip: `dist/MO2_Hardlink_Builder-6.1.1.zip`. 14 staging tests pass.
- Existing empty directories left by the earlier 6.0.0/6.1.0 Restore in the live game root were not deleted by this session.


## Native UI Refactor 6.2.0

- Added `UI_ARCHITECTURE.md` and copied it into the plugin package.
- Added `ui_integration.py`: main-toolbar split `QToolButton` with state-aware Deploy/Restore/Inspect action, dropdown menu, status-bar indicator, preview/result flow, profile-change refresh, and report persistence.
- Added `fallback_tools.py`: Deploy, Restore, and Settings/Harvest Filter `IPluginTool` entries enabled only when toolbar attachment fails.
- Added native dialogs and workers: `controller/ui_format.py`, `ui_dialogs.py`, `ui_progress.py`, `ui_progress_trackers.py`.
- Retired the dashboard dialog and old toolbar injector (`controller/deploy_controller.py`, `controller/toolbar.py`) from the plugin package.
- 22 unit tests pass (14 engine/restore + 8 formatting/progress tracker tests). All engine file hashes are unchanged.
- New zip: `dist/MO2_Hardlink_Builder-6.2.0.zip` (sha256 `2723092e19b0e067dbe4076b3ef8b232f8b162a25cb59af457c3b756498a1345`).
- Not live-tested inside MO2; UI code was compile-checked only.

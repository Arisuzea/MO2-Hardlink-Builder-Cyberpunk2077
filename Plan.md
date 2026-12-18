# Plan

Planning only. No implementation code, no MO2 config edits, no dependency installs, no file moves, no hardlink creation, and no live `PunkCity` or game folder changes until explicit approval.

Exception approved and completed after Stage 4: the disabled RootBuilder cache under `PunkCity/plugins/data/RootBuilder` was deleted on the user's instruction (124 files, 1.52 GiB freed). No other live file or config was changed.

Scope: adapt the Skyrim SE hardlink plugin into a Cyberpunk 2077 MO2 Python tool plugin that deploys the active profile into the currently managed game root using NTFS hardlinks, with explicit Dry Run, Deploy, and Restore controls, overwrite capture, and non-USVFS load-order parity.

Phase 1 deliberately follows Amethyst Mod Manager's direct-to-root deployment model: hardlink every winning mod file, write a path-only snapshot after Deploy, and on Restore move only newly appeared runtime paths to `overwrite`. There is no copy-on-deploy allowlist and no per-file changed-content prompt in Phase 1. Safety rails kept from our plan: crash journal, state machine, preflight, identity-checked rollback, vanilla backups, noise filter, and MO2 Run guard. Amethyst is GPL-3.0 and remains a design reference only; no code is copied.

## License and Publishing Constraints

- Skyrim base plugin author Vladmir74 confirmed on 17 Dec 2026 that the plugin is under GPL-3.0 and may be modified for Cyberpunk. If published, the derivative must keep the same GPL-3.0 license and include the source.
- Phase 1 must add a `LICENSE` file with the GPL-3.0 text, preserve attribution to Vladmir74, and keep plugin source files in the distributed folder so the download is source.
- Amethyst Mod Manager is GPL-3.0 and is treated as a design reference only. Do not copy its code verbatim. Reimplement patterns in the derivative plugin.

## Phase 1 MVP (Amethyst-Style Hardlink Deploy)

Goal: one active profile, one managed Cyberpunk 2077 install, explicit Dry Run, Deploy, and Restore, matching Amethyst's hardlink-all transfer and new-path overwrite capture, safe enough for a staging fixture before live PunkCity.

| Workstream | Phase 1 Deliverable | Acceptance |
|---|---|---|
| Plugin skeleton and metadata | Adapt `MO2_Hardlink_Builder` to Cyberpunk wording; version 6.0.0; keep `IPluginTool`; register `onAboutToRun` guard in `init`. | Plugin loads in MO2; Tools submenu shows `Cyberpunk Hardlink Deploy`; no import or init errors. |
| Code removal | Delete standalone launcher generator, save sync, base game clone, registry, Standalone Manager, destination picker, update checker, Skyrim game profiles. | No code imports or calls removed modules; plugin has no standalone strings. |
| Scanner | Active mods from MO2 API, Overwrite highest priority, direct game-root mapping, lowercase conflict keys, Cyberpunk filters, loose archive and `.xl` routing, `archive/pc/patch` to `archive/pc/mod` remap. | Dry run reports 1,371 active real mods, 112 separators, 13,135 deployable paths after filters, and 4 identical collisions on live data without writing anything. |
| State and manifest store | Per-profile state folder under `plugins/data/MO2_Hardlink_Builder/<profile>/`; `state.json`, `manifest.json`, `journal.txt`, `snapshot.txt`, `backups/`, `logs/`, `reports/`. | State survives MO2 restart; atomic writes via `.tmp` plus `os.replace`; corrupt or missing state blocks mutation with a clear error. |
| Dry run | Scan and diff without touching game files or state files. Show hardlink counts, fallback copy counts, generated copies, mutable-class warning counts, collisions, backup size, filtered entries, and blockers. | Tree hashes before and after Dry Run are identical; `state.json` and journal unchanged. |
| Deploy engine | Preflight checks, lock, journal, backup differing vanilla collisions, identical collision skip, hardlink every winning path with inode verification, copy fallback only on hardlink failure, generated modlist copy, verification, atomic manifest commit, path-only snapshot. | Every non-generated entry is a hardlink with matching inode and nlink greater than 1; fallback copies are reported; no symlink, junction, or reparse point created; identical collisions untouched; backups match original hashes. |
| Restore engine | Identity-checked removal of deployed paths, vanilla backup restore, path-only snapshot diff harvest of new paths to `overwrite`, noise filter, whitelist, overwrite conflict recovery, empty directory prune, retry-safe. | Restore returns dummy game root to pre-deploy tree except recorded ignored noise, whitelisted files, and identity-mismatch conflicts; second Restore is a no-op. |
| Cyberpunk integration | Generate `archive/pc/mod/modlist.txt` from active priority order into overwrite as generated copy; detect REDmod mods and block Phase 1 with warning; detect `-modded` launch requirement; direct launch button. | Generated modlist has 1,117 names for live profile, Overwrite first, highest priority first, deduplicated, including `basegame_BetterKukri.archive` remapped from `archive/pc/patch`; `PunkCity Load Order` source hash unchanged. |
| UI and guardrails | Single dialog with profile status, state badge, Dry Run, Deploy, Restore, Open State Folder, Launch Directly, log, harvest filter tab. `onAboutToRun` blocks MO2 Run of Cyberpunk while not Clean. | MO2 Run returns `False` with message while Deployed; direct launch button starts exe with `--launcher-skip -modded` outside VFS, verified in staging. |
| Staging tests | Full test checklist below on dummy NTFS target used in place of the live game and live mod list. | All checklist items pass; no live PunkCity or game file changed during staging run. |

### Accepted Phase 1 Behavior (Amethyst Parity)

- Every winning mod file is hardlinked, including RCF storage JSON, CET databases and configs, RED4ext config and state, and `r6/cache`. Only generated files and hardlink-failure fallbacks are copied.
- An existing file changed in place through a hardlink changes the source (mod folder or `overwrite`). Restore removes the game link and leaves the changed source. No overwrite copy is made and no prompt is shown.
- A known path replaced by a new file (temp write plus rename) fails the identity check. The safety addition keeps the new file in place and reports a conflict instead of deleting it. Amethyst unlinks it.
- A new runtime file whose path was absent from the Deploy snapshot is harvested to `overwrite` if it passes the noise filter. Logs, crash dumps, and shader caches are left in the game folder and reported as ignored.
- Overwrite is highest priority and its winning files are hardlinked like any other source. In-place changes to an overwrite-owned path therefore stay in `overwrite`, which is the intended user-data location.
- `archive/pc/mod/modlist.txt` is generated as a copy from the active profile order. It is not hardlinked, and the `PunkCity Load Order` source file is never modified.
- Cheatsheet: Phase 1 captures new paths, not changed content. Phase 2 adds copy-on-deploy and a changed-file review.

## Phase 2 Hardening

- **Content-aware snapshot and changed-file review**: store SHA-256, size, and mtime for deployed copies and a sampled manifest; detect known-path changes; add per-file Save to overwrite or Discard dialog. Start with copy-on-deploy for RCF storage, CET state, RED4ext config, and `r6/cache`, then expand after evidence.
- **Hardlink source mutation reporting**: compare hardlinked source hashes or mtimes sampled at Deploy and Restore; warn when a mod source was modified through a link. Do not silently treat it as success. Revert requires reinstall or a kept baseline.
- **REDmod deploy at Deploy time**: detect `mods/*/info.json`, write `r6/cache/modded/MO_REDmod_load_order.txt` in overwrite, run `tools/redmod/bin/redMod.exe deploy -reportProgress -modlist=...` against the real game root, snapshot before and after, record generated output, fail Deploy on nonzero exit, and track cleanup. Test with a synthetic REDmod fixture. Current profile has 0 REDmod mods, so Phase 1 only blocks with warning.
- **Steam update and verify safety**: store game exe fingerprint and snapshot baseline; detect changed exe or game files; set `Dirty` or `GameChanged`; restore only identity-matching deployed files; preserve newer external files and retain conflicting backups; quarantine stale `overwrite/r6/cache` artifacts or stale copy-deployed cache files instead of restoring old cache over a new game build.
- **Incremental Deploy**: use the kept Skyrim `LayeredManifest` action queue for mod-list edits and changed mod folders; fall back to full redeploy when more than 40 percent of entries change, or when path mapping, transfer policy, or generated rules change. Dry run shows the exact action queue.
- **Windows mutation lock**: replace POSIX lock concepts with a Windows lock file primitive and stale PID recovery; block concurrent Deploy or Restore and block while `Cyberpunk2077.exe` or `redMod.exe` runs. Recover cleanly after process kill.
- **Locked file and long path failures**: preflight and per-entry error handling for open EXE, DLL, SQLite, and cache files; `ensure_long_path` everywhere; validate Windows reserved names and invalid characters; report all failures in one pass; leave state `Interrupted` rather than partially committing.
- **Overwrite conflict resolution**: already in Phase 1 for harvest conflicts; Phase 2 adds hash comparison and inventory summary for all overwrite destinations.
- **CrashReporter parity decision**: implement optional zero-byte `CrashReporter.exe` copy with vanilla backup only when explicitly enabled and CET is deployed. Current `disable_crashreporter=false`.
- **Reports and audit**: per-operation JSON and HTML report under state folder; include action counts, failures, backups, harvested paths, ignored paths, verification results, and duration.

## Phase 3 Optional Extras

- **First-class toolbar or status controls**: only if Tools submenu dialog is insufficient. Evaluate Qt parent-widget injection as a fragile option; otherwise treat as the explicit fork trigger.
- **Steam launch option helper**: read and optionally add `-modded` to Steam launch options with user confirmation. Writing Steam config is outside MVP and needs separate approval.
- **Migration and cleanup tooling**: archive or fold old output mods (`PunkCity CET`, `PunkCity Red4Ext`, `PunkCity RedScript`, `PunkCity Load Order`), remove residual RootBuilder keys in `ModOrganizer.ini` after confirmation (its cache was already deleted on 2026-12-17), clean overwrite noise, and offer a one-click "clean ignored noise" action from state reports.
- **Stale cache auto-clear parity**: match local game plugin `clear_cache_after_game_update` behavior with quarantine plus regenerate instead of deletion.
- **Per-mod root toggle UI**: edit `meta.ini [General] rootFolder` only if real mods need it; current data has none.
- **Manifest export, import, and compare**: let user diff two dry-run plans or export a deployment report.
- **Filter editor upgrades**: path-specific Cyberpunk presets and explain which rule skipped each file.

## Target Plugin Directory Layout

```text
MO2_Hardlink_Builder/
  __init__.py                  HardlinkBuilderPlugin (IPluginTool), init hooks, createPlugin
  LICENSE                      GPL-3.0 license text; preserve Vladmir74 attribution
  qt_compat.py                 minimal PyQt6 imports
  game_profiles.json           cyberpunk_2077 only, or constants moved to config.py
  harvest_filters.txt          Cyberpunk default rules plus user rules
  controller/
    deploy_controller.py       dialog, workers, dry run, Deploy, Restore, guard hooks
    game_integration.py        archive modlist, REDmod, direct launch, game fingerprint
  model/
    state.py                   state machine, LayeredManifest, journal, identity records
    config.py                  minimal Cyberpunk config and paths
    engines/
      scanner_engine.py        active mods, Overwrite, path mapping, filters, change gates
      deploy_engine.py         hardlink-all transfer, copy fallback, backup, generated copy, verify
      restore_engine.py        identity-checked removal, backup restore, path snapshot harvest
      harvest_filter.py        rule engine and built-in Cyberpunk rules
      verification_engine.py   size, sample hash, link and inode verification
      diagnostics.py           process, volume, space, OneDrive, Defender preflight
      path_utils.py            ensure_long_path and display helpers
      report_generator.py      JSON and HTML operation reports
      crash_logger.py          worker crash capture
      state_manager.py         modlist hash and snapshot helpers
  view/
    deploy_panel.py            profile status, state badge, actions, log
    harvest_filter_panel.py    rules list and editor
    theme.py                   light and dark theme helpers
```

Files to remove from the current source: `model/engines/feature_generator.py`, `view/progress_panel.py`, and the standalone, save-sync, registry, destination, and update-check portions of `controller/deployment_controller.py`, `model/config.py`, `game_profiles.json`, `harvest_filters.txt`, and `__init__.py`. `model/engines/linker_executor.py` becomes `deploy_engine.py`; `cleaner_engine.py` becomes `restore_engine.py`.

Runtime state layout, never inside `mods/` or the game folder:

```text
PunkCity/plugins/data/MO2_Hardlink_Builder/<profile>/
  state.json
  manifest.json
  journal.txt
  snapshot.txt
  backups/<relative game path>
  logs/deploy.log
  logs/audit.log
  reports/<timestamp>-deploy.json
  reports/<timestamp>-deploy.html
```

## Manifest JSON Schema Draft

```json
{
  "schemaVersion": 1,
  "pluginVersion": "6.0.0",
  "profile": "Main",
  "profilePath": "D:/Modding/CP2077/Modlists/PunkCity/profiles/Main",
  "gameRoot": "D:/Library/Steam/steamapps/common/Cyberpunk 2077",
  "gameExecutable": "bin/x64/Cyberpunk2077.exe",
  "gameFingerprint": {
    "exeSize": 66704848,
    "exeMtimeNs": 0,
    "snapshotCount": 5125
  },
  "state": "Deployed",
  "createdAt": "2026-12-17T00:00:00+08:00",
  "completedAt": "2026-12-17T00:00:00+08:00",
  "modlistHash": "sha256:...",
  "loadOrder": ["lowest priority mod", "higher priority mod", "PunkCity Load Order", "Overwrite"],
  "entries": {
    "archive/pc/mod/example.archive": {
      "source": "D:/Modding/CP2077/Modlists/PunkCity/mods/Example/archive/pc/mod/example.archive",
      "mod": "Example",
      "preferredPath": "archive/pc/mod/example.archive",
      "size": 123456,
      "mtimeNs": 0,
      "sha256": "optional diagnostic hash; not a capture trigger in Phase 1",
      "method": "hardlink",
      "fallbackReason": null,
      "inode": 0,
      "nlinkAfterDeploy": 2,
      "backup": null,
      "generated": false
    }
  },
  "backups": {
    "bin/x64/example.dll": {
      "backupPath": "backups/bin/x64/example.dll",
      "size": 1234,
      "mtimeNs": 0,
      "sha256": "sha256:...",
      "originalInode": 0,
      "originalDev": 0
    }
  },
  "generated": {
    "archive/pc/mod/modlist.txt": {
      "method": "copy",
      "source": "overwrite/archive/pc/mod/modlist.txt",
      "sha256": "sha256:..."
    }
  },
  "runtimeCapture": {
    "capturedCount": 0,
    "ignoredCount": 0,
    "overwriteConflicts": [],
    "identityConflicts": []
  },
  "verification": {
    "quickChecked": 0,
    "missing": [],
    "sizeMismatch": [],
    "hashSampled": 0,
    "hashMismatch": [],
    "linkMismatch": []
  }
}
```

| Field | Meaning |
|---|---|
| `entries` key | Lowercase game-root-relative path using `/`; preserves conflict identity on case-insensitive NTFS. |
| `preferredPath` | Display and on-disk casing chosen from the winning mod or Overwrite. |
| `method` | `hardlink`, `copy`, or `generated`. `copy` is only a hardlink-failure fallback or generated file. Generated files are always copy. |
| `fallbackReason` | Null for hardlinks and generated copies; error code for hardlink-to-copy fallback. |
| `sha256` | Optional diagnostic hash; Phase 1 Restore does not use content hashes to detect changed files. |
| `inode`, `nlinkAfterDeploy` | Captured immediately after successful transfer; used to prove restore target is our artifact. |
| `backup` | Null when target was absent or byte-identical and skipped; otherwise key into `backups`. |
| `journal.txt` | Separate pre-mutation file listing planned entries, backups, and generated outputs before first write. |
| `snapshot.txt` | Paths and directories present after Deploy, lowercase, directories with trailing `/`; no hashes or mtimes. |
| `state.json` | Operation state, operation id, phase, checkpoint index, timestamps, and manifest hash. |

## State Machine

```text
Clean -> Deploying -> Deployed -> Dirty/Interrupted -> Restoring -> Clean
```

| State | Meaning | Allowed Actions | Exit |
|---|---|---|---|
| `Clean` | No manifest; game root not managed by this plugin. | Dry Run, Deploy | Deploy -> `Deploying` |
| `Deploying` | Mutating Deploy in progress; journal and lock exist. | None except recovery inspection | Success -> `Deployed`; error or crash -> `Interrupted` |
| `Deployed` | Manifest committed; entries verified; snapshot written. | Dry Run, Restore, Direct Launch | Profile or game change -> `Dirty`; Restore -> `Restoring` |
| `Dirty` | Modlist hash, manifest quick check, or game fingerprint differs since Deploy. | Dry Run, Deploy reconcile, Restore | Deploy -> `Deploying`; Restore -> `Restoring` |
| `Interrupted` | Deploy or Restore stopped before completion; journal and backups retained. | Restore only; Dry Run read-only | Restore -> `Restoring`; successful recovery -> `Clean` |
| `Restoring` | Mutating Restore in progress; journal and lock exist. | None except retry after crash | Success -> `Clean`; error or crash -> `Interrupted` |

Rules:

- One mutation at a time. A Windows lock and running-game check guard every mutation.
- Never start Deploy from `Interrupted` or `Restoring`; run Restore first.
- `Dirty` detection runs on dialog open and before every operation: modlist hash, source file mtime and size, manifest quick check, game exe fingerprint, snapshot count. It does not compare deployed content bytes.
- Every mutation writes `state.json` and `journal.txt` before touching the game folder. Manifest commit is atomic after verification.
- Deploy failure stops transfer, attempts one in-process Restore self-heal, and otherwise leaves `Interrupted`. It never marks `Deployed`.
- Restore is idempotent. If the game folder already matches Clean, it reports no-op and leaves state Clean.
- Deleting or adding mods while state is `Deployed` does not auto-mutate the game folder. It marks `Dirty` on next check.
- Restore harvest uses the path set only. Known paths are never reclassified as runtime output because content or mtime changed.

## Dry-Run Preview Design

The Dry Run path is read-only and shares the same scan and diff code as Deploy.

- **Header**: active profile, game path, volume check, free space, state, last manifest timestamp.
- **Scan summary**: active real mods, separators, inactive mods, overwrite files, winning paths, total bytes, per-top-level counts.
- **Action preview**: hardlinks to create, fallback copies, generated copies, identical collisions skipped, up-to-date skipped, links to replace, links to delete.
- **Backup preview**: count and bytes of existing game files that differ from the source and need backup; top 10 paths; zero when all collisions hash-match.
- **Hardlink-all warning**: count and bytes by mutable class that will still be hardlinked in Phase 1: RCF storage, CET state, RED4ext config, r6 cache, executables. Label as expected source-mutation risk.
- **Filtered and skipped**: counts by rule: MO2 metadata, logs, crash reports, root docs and scripts, unknown top-level folders, desktop.ini, whitelisted caches.
- **Conflicts**: duplicate path providers before priority resolution, current 96 paths; top sample; resolved winner per conflict.
- **Generated outputs**: archive modlist name count, REDmod mod count, cache regeneration requirement.
- **Blockers and warnings**: game running, incomplete Restore or Deploy, state lock, different volume, insufficient free space, REDmod mods in Phase 1, game changed since Deploy, backup path collision.
- **UX**: Deploy button remains disabled while any blocker exists. Confirmation dialog repeats backup bytes, hardlink count, fallback copy count, and generated file count. Dry Run never writes reports or state; it only returns the plan object for display.

## Backup and Rollback Rules

- Journal planned entries, backups, and generated files before the first mutation.
- Back up only existing regular files whose content differs from the winning source. Byte-identical collisions are skipped and recorded as `identical_noop`.
- Move vanilla files to `backups/<rel>` with crash-safe same-volume rename. If cross-volume, copy to `<name>.tmp`, hash verify, replace destination, then delete source.
- Never overwrite an existing backup path unless the manifest proves it belongs to the current deployment. Unexpected backup path collision aborts Deploy.
- Deploy in phases: prepare directories, perform planned backups, place entries, write generated files, verify, write snapshot, commit manifest.
- On transfer error, stop further placements, keep journal and backups, attempt one safe Restore of placed entries, and set state `Interrupted` if any recovery step fails.
- Restore order: remove deployed entries whose identity matches; if identity differs leave the file and report `identityConflicts`; restore backups only when target is absent or matches deployed identity; snapshot path diff moves new valid runtime files to overwrite; leave noise in place and report; prune empty dirs; commit Clean.
- Do not copy changed hardlinked paths to overwrite. A hardlinked path present in the Deploy snapshot is a known path and is not harvested.
- Harvested new files go to `overwrite/<rel>`. Existing overwrite conflict keeps the existing file and writes the new copy under `reports/recovery-<timestamp>/<rel>`, then reports both paths.
- Mod sources are never backed up, restored, or rewritten by the plugin in Phase 1.
- Backup retention: keep backups until Restore succeeds; on success remove backup tree only after manifest and state commit. On restore conflict retain backup and report path.
- Free-space preflight requires backup bytes plus generated copy bytes plus 1 GiB margin. No full copy-deploy budget in Phase 1. Live free space is 505 GiB, so this is not a current blocker.

## Test Checklist on Dummy or Staging Target Before Live PunkCity

Use a dummy NTFS root under the project scratch area or a staging folder, a fixture `mods/` tree, a fixture `profiles/Main/modlist.txt`, a fixture `overwrite/`, and a dummy game root with sentinel files. Never point tests at `D:/Modding/CP2077/Modlists/PunkCity` or `D:/Library/Steam/steamapps/common/Cyberpunk 2077` until all checks pass.

1. **Dry run purity**: hash the dummy game tree, mods tree, overwrite tree, and state folder before and after Dry Run; assert identical. Assert reported create, skip, copy, backup, and filtered counts match fixture.
2. **Priority and conflict resolution**: higher priority mod wins, Overwrite wins over all mods, case-variant duplicate paths resolve to one lowercase key, separators skipped, inactive mods excluded, metadata skipped.
3. **Hardlink-all integrity**: after Deploy, every mod entry, including RCF JSON, CET sqlite, RED4ext INI, and `r6/cache`, shares `st_ino` with its source and has `st_nlink >= 2`; no entry is copied except generated files and simulated hardlink fallback; no symlink or junction created.
4. **Hardlink fallback**: simulate hardlink error for one entry; assert it is copied, source inode differs, method is copy with fallback reason, and report shows it.
5. **Identical collision skip**: fixture vanilla file byte-identical to mod source remains untouched, no backup created, entry marked skipped.
6. **Vanilla backup and restore**: fixture vanilla file differing from mod source is moved to `backups/<rel>` with matching SHA-256; Deploy replaces it; Restore removes deployed artifact and restores exact original bytes.
7. **Amethyst hardlink mutation**: mutate a deployed hardlinked RCF JSON in dummy game root; assert mod source bytes changed as expected; Restore removes the game link, source remains changed, no overwrite copy is created, and report lists the entry as removed normally.
8. **Identity-mismatch safety**: replace a deployed file with a new file at the same path; Restore leaves the new file, records `identityConflicts`, keeps backup, and creates no overwrite copy.
9. **New runtime file capture**: add a new non-noise runtime file in dummy game root; Restore moves it to `overwrite/<rel>`. Add changed content at a path present in snapshot; assert it is not harvested.
10. **Noise and whitelist**: add `.log`, crash dump, and shader cache files; assert left in place, counted ignored, not written to overwrite, and non-empty runtime dirs not pruned. Assert `r6/cache/tweakdb.bin`, `tweakdb_ep1.bin`, `archive/pc/content/x`, `archive/pc/ep1/y` remain untouched.
11. **Overwrite conflict**: pre-create `overwrite/r6/storages/x.json` with different content from harvested new path; assert original kept, new file written under recovery folder, both paths reported.
12. **Generated modlist**: fixture archives produce expected order with Overwrite first, highest priority first, deduplicated, CRLF and trailing newline; fixture modlist source file hash unchanged; generated copy hash recorded.
13. **Path remap and filters**: loose `.archive` and `.xl` route to `archive/pc/mod`; `archive/pc/patch/x.archive` remaps to `archive/pc/mod/x.archive`; root README, LICENSE, `Cleaner.bat`, `meta.ini`, and unknown top-level folder are skipped; counts reported.
14. **Crash during Deploy**: inject exception after several placements; assert state `Interrupted`, journal retained, manifest not committed; next Deploy is refused; Restore restores pre-deploy tree; state becomes Clean.
15. **Crash during Restore**: inject exception midway through Restore; assert state `Interrupted`, retry Restore completes, second Restore is a no-op.
16. **Snapshot sanity guard**: point state to wrong dummy root with less than 10 percent snapshot overlap; assert harvest skipped with warning, no mass move.
17. **Dirty detection**: edit fixture modlist or add a mod while Deployed; dialog status becomes Dirty; Dry Run shows expected diff.
18. **Locked file**: hold an exclusive open handle on a dummy DLL during Deploy and during Restore; assert operation fails cleanly with path in report, state `Interrupted`, no crash; retry after close succeeds.
19. **Process and launch guard**: unit test `onAboutToRun` returns `False` for game exe and redMod while state is Deployed, Dirty, or Interrupted, and `True` when Clean. Verify direct launch subprocess starts dummy exe with expected args and without `usvfs` environment or injected proxy.
20. **Path safety**: test `..` traversal entries, invalid Windows names (`CON`, `NUL`, `COM1`), trailing dot or space, very long paths over 260 characters with `\\?\\` prefix, and non-ASCII names; skip or report safely without escaping target root.
21. **Restart recovery**: kill process between state write and commit; reopen dialog; state reads `Interrupted`; Restore path completes.
22. **Live-data dry run only**: after staging passes, run only the read-only Dry Run against live PunkCity and compare counts with Findings numbers. Do not press Deploy until user approves live deployment separately.

Exit criterion for Phase 1: all 22 checks pass, no live source, game, mod, or MO2 file changed during tests, and the Dry Run preview on live data shows no unexpected blockers.

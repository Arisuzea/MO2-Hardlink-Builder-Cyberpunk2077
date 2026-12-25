# Development

This guide covers working on the plugin itself. User installation and operation are in `README.md`; UI surfaces and the controller layout are in `MO2_Hardlink_Builder/UI_ARCHITECTURE.md`.

## Layout

- `MO2_Hardlink_Builder/` is the installable plugin folder. It is also the release payload.
- `MO2_Hardlink_Builder/model/engines/` contains the file operations: profile scan, baseline capture, Deploy, Restore, harvest filter, and state helpers.
- `MO2_Hardlink_Builder/controller/` builds previews, review rows, dialogs, formatting, and settings without doing file mutations.
- `MO2_Hardlink_Builder/ui_integration.py` owns MO2 toolbar, menu, status, process monitoring, worker dispatch, and dialogs.
- `package_release.py` builds the versioned zip from the plugin folder.
- Tests use temporary game roots and profiles under `tests/_tmp/`, not a live game installation.

## Commands

Run from the repository root. Clear `PYTHONPATH` so another Python environment is not inherited.

```bash
PYTHONPATH= python -m unittest discover -s tests -p "test_*.py"
```

Run one module or test:

```bash
PYTHONPATH= python -m unittest tests.test_release -v
PYTHONPATH= python -m unittest tests.test_restore_review.RestoreReviewProjectionTests -v
```

`unittest` is the test runner. `pytest` is not required and may not be installed. Real Qt dialog checks need a PyQt5 installation that matches MO2's Python; source-level tests run without PyQt5.

Build the release zip:

```bash
python package_release.py
```

The output is `dist/MO2_Hardlink_Builder-<version>.zip`. The version comes from `MO2_Hardlink_Builder/model/version.py`. The zip contains everything under `MO2_Hardlink_Builder/` except `__pycache__` and `.pyc`/`.pyo`, including the plugin copy of `README.md`, `LICENSE`, and `UI_ARCHITECTURE.md`.

## Change conventions

- One behaviour change per commit with a Conventional Commits subject, for example `fix(restore): prune empty folders`.
- Write a failing test before changing behaviour. Keep test helper names descriptive; do not put real credentials or tokens in source, tests, or fixtures.
- Read `README.md` and the module touched before editing. Keep the user README accurate against the code: if they disagree, fix the code or report the mismatch rather than documenting current behavior inaccurately.
- Use existing engine helpers (`scan_game_tree`, `move_collision_safe`, `prune_empty_dirs`), dialog classes, and worker paths. Do not add dependencies.
- Protected baseline paths (`bin/x64/cyberpunk2077.exe`, `archive/pc/content/`, `r6/cache/`) must be refused in the engine at execution time, not only hidden in the UI. `mods/.stub` is game-provided and exempt from unclean checks.
- Restore sweeps without the harvest filter. Deploy, baseline capture, runtime sweeps, and Clean-up use the harvest filter. Internal Deploy rollback restores use `filter_sweep=True` so Deploy never sweeps ignored noise. Keep that distinction when editing `RestoreEngine.execute`.
- A new review mode must update the column tuple, action column, read-only behaviour, footer model, and the shared dialog tests.

## State and debugging

State is under `plugins/data/MO2_Hardlink_Builder/<profile>/` in the MO2 instance. It includes the clean baseline, deployment manifest, backups, journal, kept files, external rules, snapshots, and `reports/last-operation.json` plus `last-operation.txt`. Do not run tests or development commands against a live game or real MO2 profile. Release archives created by older versions can remain under `dist/` and are ignored by git.

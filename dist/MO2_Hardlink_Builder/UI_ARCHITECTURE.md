# UI Architecture

## Surfaces

- `ui_integration.py` attaches to MO2's main window. The primary control is a native `QToolButton` added to the main `QToolBar` (`toolBar`) before `actionSettings`. It uses native toolbutton popup mode, native icon sizing, and native menu widgets. A second native `Redeploy` `QToolButton` sits beside it. No standalone dashboard window and no custom colors or stylesheets.
- The same button carries the state-aware primary action and a `QMenu` dropdown. Clean shows `Deploy`; Deployed, Dirty, and Interrupted show `Restore` with a warning icon for Dirty or Interrupted; Error shows `Inspect Report`.
- A permanent `QLabel` on MO2's existing `QStatusBar` shows `Hardlink: Clean`, `Hardlink: Deployed (N files)`, `Hardlink: Dirty`, `Hardlink: Interrupted`, `Hardlink: Working`, or `Hardlink: Error`. Pending modlist or auto-deploy changes replace the text with `Hardlink: N changes pending - Redeploy`; an auto batch briefly shows `Hardlink: Auto-deploying`.
- Dialogs are native `QDialog` instances built only from `QFormLayout`, `QLabel`, `QPushButton`, `QPlainTextEdit`, `QProgressDialog`, and `QMessageBox`. Preview and result dialogs share one formatter with aligned key-value rows and a secondary `Show Details` section.

## Fallback Path

- The main plugin still implements `IPlugin` only.
- `createPlugins()` also returns three `IPluginTool` fallback objects from `fallback_tools.py`: Deploy, Restore, and Settings and Harvest Filter.
- `ui_integration.set_toolbar_active()` records whether toolbar attachment succeeded. Fallback tools report `enabledByDefault()` and `isActive()` as `not toolbar_active`, so they stay out of the Tools menu while the native toolbar control is present and appear there only when toolbar lookup or attachment fails.
- Fallback tools call the same controller methods and dialogs, not a second UI implementation.

## Threading and Progress

- Preview scans, manifest loads, Deploy, Restore, and Redeploy run in `OperationWorker(QThread)`. Only that worker touches the engine and filesystem mutation APIs.
- Opt-in auto-deploy runs in `model/engines/auto_deploy.py` on a background watcher thread with the shared engine lock; it never shows modal dialogs or replaces the last manual operation report.
- `OperationProgress` owns a native `QProgressDialog` with its cancel button removed, blocks window close and Esc while the worker runs, and polls a read-only progress tracker every 150 ms on the UI thread.
- `DeployProgressTracker` watches the planned backup files, hardlink targets, generated modlist target, snapshot file, and state file to drive phase names and the determinate `x / y files` count.
- `RestoreProgressTracker` watches deployed targets disappearing, generated files disappearing, backup targets reappearing, and the final Restore state to switch from removal to cleanup.
- `Refresh Clean Baseline...` runs on the same `OperationWorker` path. Game/tool exit sweeps run on a quiet background worker gated by the running-process check; `snapshot.txt` remains a progress/report artifact, not the sweep source.
- The progress trackers read only paths and state JSON. No engine module is modified.
- Results and failures are saved as structured JSON and a formatted text report under `<state>/reports/last-operation.json` and `last-operation.txt`. Popups never show raw dictionaries or JSON.

## Module Layout

| File | Role |
| --- | --- |
| `ui_integration.py` | Main-window controller, toolbar/menu/status attachment, action flow |
| `fallback_tools.py` | Conditional `IPluginTool` fallback entries |
| `controller/ui_format.py` | Pure formatting and report payload construction |
| `controller/ui_dialogs.py` | Native preview, result, report, and filter dialogs |
| `controller/ui_progress.py` | Worker thread and `QProgressDialog` wrapper |
| `controller/ui_progress_trackers.py` | Read-only phase and progress polling |
| `model/engines/scanner.py` | Profile scan and shared mod-to-target path mapping |
| `model/engines/auto_deploy.py` | Opt-in debounced scoped auto-deploy coordinator |
| `model/engines/watcher.py` | Native `ReadDirectoryChangesW` watcher and lock probe |

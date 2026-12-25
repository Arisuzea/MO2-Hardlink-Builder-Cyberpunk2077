# UI Architecture

## Surfaces

- `ui_integration.py` attaches to MO2's main window. The primary control is a native `QToolButton` added to the main `QToolBar` (`toolBar`) before `actionSettings`. It uses native toolbutton popup mode and follows the toolbar's live `toolButtonStyle` and `iconSize`. A second native `Redeploy` `QToolButton` sits beside it and follows those settings too. Toolbar and fallback icons follow the active MO2 theme: the Cyberpunk 2077 icon set for the `Cyberpunk-2077` stylesheets, monochrome icons tinted with the widget text color for every other theme, and the unchanged Settings icon. No standalone dashboard window, hardcoded colors, or widget stylesheets. All controls use MO2's native `palette()` and theme roles so light and dark themes keep working.
- The same button carries the state-aware primary action and a `QMenu` dropdown. Clean shows `Deploy`. Deployed, Dirty, and Interrupted show `Restore` with a warning icon for Dirty or Interrupted. Error shows `Inspect Report`. The dropdown includes `Refresh Clean Baseline...` and `Clean-up Baseline...`. Both are enabled only in Clean state. A `Review (N)` button appears on the strip when unresolved rows exist.
- The status pill shows `Cyberpunk 2077: Clean`, `Cyberpunk 2077: Deployed` or `Cyberpunk 2077: Deployed (N files)` with optional `pending mod changes`, `desynced`, `new`, `blocked`, and `Review` suffixes, `Cyberpunk 2077: Unmanaged files on game root`, `Cyberpunk 2077: Interrupted`, `Cyberpunk 2077: Deploying`, `Cyberpunk 2077: Restoring`, `Cyberpunk 2077: Blocked · ...`, or `Cyberpunk 2077: State unreadable`. The primary toolbar label is `Working...` while deploying or restoring. `Undo Deploy` and `Restore to Clean` are the optional status-strip restore action labels. Both open Restore.
- Dialogs are native `QDialog` instances built from layouts, labels, buttons, text editors, progress dialogs, and message boxes. Preview dialogs use aligned key-value rows and a secondary `Show Details` section. Successful operation results use the same formatted model in a compact popup.
- Deploy Preview, Redeploy Review, Restore Review, and Clean-up Baseline share one large resizable table window (`ReviewDialog`): window title and description line, warning banner when needed, status filter chips plus search, a sortable `QTableView`, optional bulk buttons that act only on selected rows, footer summary counts, `Cancel`, and the confirm button. The full table has `File`, `Mod`, `Status`, `Size`, and `Action` columns. It has no side detail panel. Double-clicking a non-Action row opens the diff. A single click on an editable `Action` cell opens the native dropdown. The window opens maximized by default when enabled in Settings. Bulk buttons size from font metrics and wrap to another row when narrow. Window geometry and header widths persist per profile and window type via `QSettings`. It uses no stylesheet, so MO2's palette draws the table, chips, buttons, and focus states.
- Deploy mode is report-only: columns are `File`, `Mod`, `Action`, `Size`, filter chips, search, bulk buttons, selection, editing, and diff are hidden or disabled, the Action column stays visible, and the footer uses deploy counts. `Clean up...` is visible only when the model sets `offer_cleanup` and returns `cleanup` to the controller instead of deploying. Only `Cancel` and `Deploy` are shown. In Restore mode the five-column table is report-only: filter chips, search, bulk buttons, selection, editing, and diff are hidden or disabled, the Action column stays visible with the default action label, and only `Cancel` and `Restore` are shown. Sorting is enabled in every mode. Redeploy and Clean-up modes are interactive.
- Kept files appear in the shared table with status `Kept`, have a `Kept` filter chip, can be moved or deleted as explicit choices, and default to `Keep`. Delete is never a default action in any mode. It is reachable only by choosing it in the row editor or through a `Delete` bulk button that asks for confirmation. Clean-up apply confirms if any row would be deleted. Clean-up rows with status `Unclean` default to `Move to Overwrite`. `Verify game files` rows are report-only.
- Successful operations that need no review open a non-modal summary popup with a `Close` button and an optional auto-close timer (default 8 seconds. `0` stays open). When the popup is disabled in Settings, the summary falls back to the bottom status strip.
- `Settings...` opens a native settings dialog for the result popup toggle and auto-close seconds, the maximized review window default, and the Action dropdown minimum width, with `Reset Defaults`. Values persist in `QSettings`. The same dialog is the fallback Settings tool.

## Fallback Path

- The main plugin still implements `IPlugin` only.
- `createPlugins()` also returns three `IPluginTool` fallback objects from `fallback_tools.py`: Deploy, Restore, and Settings.
- `ui_integration.set_toolbar_active()` records whether toolbar attachment succeeded. Fallback tools report `enabledByDefault()` and `isActive()` as `not toolbar_active`, so they stay out of the Tools menu while the native toolbar control is present and appear there only when toolbar lookup or attachment fails.
- Fallback tools call the same controller methods and dialogs, not a second UI implementation.

## Threading and Progress

- Preview scans, manifest loads, Deploy, Restore, Redeploy, and Clean-up Baseline run in `OperationWorker(QThread)`. Only that worker touches the engine and filesystem mutation APIs.
- `OperationProgress` owns a native `QProgressDialog` with its cancel button removed, blocks window close and Esc while the worker runs, and polls a read-only progress tracker every 150 ms on the UI thread.
- `DeployProgressTracker` watches the planned backup files, hardlink targets, generated modlist target, snapshot file, and state file to drive phase names and the determinate `x / y files` count.
- `RestoreProgressTracker` watches deployed targets disappearing, generated files disappearing, backup targets reappearing, and the final Restore state to switch from removal to cleanup.
- `Refresh Clean Baseline...` runs on the same `OperationWorker` path. Game/tool exit sweeps run on a quiet background worker gated by the running-process check. `snapshot.txt` remains a progress/report artifact, not the sweep source.
- The progress trackers read only paths and state JSON. No engine module is modified.
- Results and failures are saved as structured JSON and a formatted text report under `<state>/reports/last-operation.json` and `last-operation.txt`. Popups never show raw dictionaries or JSON.

## Module Layout

| File | Role |
| --- | --- |
| `ui_integration.py` | Main-window controller, toolbar/menu/status attachment, action flow |
| `fallback_tools.py` | Conditional `IPluginTool` fallback entries |
| `controller/ui_format.py` | Pure formatting and report payload construction |
| `controller/ui_dialogs.py` | Shared table review window, diff viewer, result, report, and filter dialogs |
| `controller/review_model.py` | Shared review table model, columns, chips, status labels, and tooltips |
| `controller/review_state.py` | Shared row choices, defaults, and resolution state (Delete never default) |
| `controller/ui_progress.py` | Worker thread and `QProgressDialog` wrapper |
| `controller/ui_progress_trackers.py` | Read-only phase and progress polling |
| `model/engines/scanner.py` | Profile scan and shared mod-to-target path mapping |
| `model/engines/baseline.py` | Clean baseline snapshot, exe fingerprint, and sweep helpers |

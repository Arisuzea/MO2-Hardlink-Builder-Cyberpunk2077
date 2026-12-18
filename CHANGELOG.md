# Changelog

## Version 5

Run **Build** once on an existing standalone to install the new launcher and bring older builds up to date for **Update**.

### Added

- **Build** — The new **Update** button applies changes to a completed standalone with compatible build records.
- **Harvest** — The **Harvest Filter** tab and `harvest_filters.txt` let you manage case-insensitive exclusions for both harvest and redeployment.
- **Report** — The redesigned report opens in Light mode and can switch to Dark from its header.
- **Report** — Sort and search results by mod in **Summary**, or search all file pages and combine filters in **Details**.
- **Launcher** — The log now includes process IDs and a save-sync summary with file counts and elapsed time.
- **Save sync** — New builds load up to 10 recent profile saves before play. Change or disable the limit with **Save Config** or by editing `standalone_metadata/config.ini`.
- **Save sync** — Each selected Skyrim save includes matching SKSE co-saves and JSON files from the Dialogue History mod, including `DialogueHistory` and `ConversationHistory`.

### Changed

- **Build** — **Build** starts from scratch after confirmation for a nonempty destination and harvests generated files from folders built by the plugin.
- **Build** — The cleanup button is now called **Clean Destination Folder**.
- **Interface** — Build, Update, and Clean use shorter prompts and messages with clear next steps.
- **Launcher** — The launch guide names the file to run and explains when the batch fallback skips MO2 sync.
- **Build** — Update detects changed mods from folder and file metadata, relinks the files those mods provide, and logs why each mod was selected.
- **Build** — File priority is recalculated in memory to speed up changes to large mod lists.
- **Scanner** — Mods and Overwrite now deploy files such as readmes and logs, with root-level MO2 metadata and the base game’s top-level `mods` and `_commonredist` folders still skipped.
- **Harvest** — Built-in exclusions cover plugin artifacts, logs, and crash dumps, and the build log counts skipped files and folders.
- **Launcher** — EXE launchers share a per-user lock, and a queued launch can recover an interrupted session from a different standalone.
- **Launcher** — Save sync compares equal-sized files by content and preserves the losing version of a conflicting save in the profile’s `_sync_backup` folder.

### Fixed

- **Build** — Update rejects malformed layered manifests and keeps the deployment marked incomplete if it is interrupted or a link, deletion, or override fails.
- **Build** — Unchecking **Use Hardlinks for Vanilla Files** now copies newly deployed base files, and those copies are excluded from the harvest.
- **Build** — Update restores the original game file when a mod that replaced it is removed.
- **Build** — Base game deployment failures appear in the report and leave the deployment marked incomplete.
- **Build** — Updates detect recreated files and timestamp-only changes and correctly handle a file named `root` at a mod’s top level.
- **Build** — MO2’s Overwrite folder takes highest priority and is refreshed and reported on each Update.
- **Clean/Rebuild** — Clean and full Build wait for you to resolve unfinished launcher sessions, including when Documents is redirected.
- **Clean/Rebuild** — Folder safety checks block parent folders of external Mods and Overwrite directories.
- **Harvest** — Generated files such as shader caches return to the correct folders after a full Build.
- **Harvest** — Wildcard-only rules that would exclude everything are ignored even when entered directly in the filter file.
- **Harvest** — The `Data/backup/` example is opt-in, and new installs use the same filters as a regenerated configuration.
- **Interface** — The Builder follows the active light or dark theme, and action buttons remain readable in either mode.
- **Standalone Manager** — Build metadata displays special characters correctly and opens local paths containing spaces or punctuation.
- **Standalone Manager** — Failed builds leave the last successful destination registered for the profile.
- **Report** — The report shows the actual mod name and reason for failed operations, including failed generated-file overrides in the Failed count.
- **Report** — The last-page button works, filenames and mod names display as text, and Update keeps the correct launcher type.
- **Launcher** — Recovery records original files before injecting settings, restores backups, and retries failed save syncs before starting a new session.
- **Launcher** — Save staging stays inside the destination saves folder so replacement uses its volume even when that folder is redirected.
- **Launcher** — Identical revisions of the same save share one backup, and the log counts only revisions written in that session.
- **Launcher** — A staging cleanup error keeps the session pending for recovery.
- **Launcher** — Recovery removes zero-byte temporary saves and preserves temporary saves that still contain data.
- **Launcher** — Direct game launches skip the extra exit delay and recover correctly if the game outlives its launcher.
- **Plugin** — MO2, the Builder, and the update checker use version `5.0.0`, and the checker treats `5`, `v5`, and `5.0.0` as the same release.

### Removed

- **Build** — The plugin no longer creates the redundant `standalone_profile` folder because the launcher reads the active MO2 profile directly.
- **Launcher** — A required `plugins.txt` must come from the MO2 profile, and the launcher prompts you if it is missing.
- **Build** — Retired change tracking and unused scanner settings were removed.
- **Plugin** — Removed unused verification modes, hidden controls, and the obsolete conflict cache.
- **Packaging** — The release excludes Python caches, the empty resources folder, and the locally generated standalone registry.

"""Read-only filesystem progress trackers for Deploy and Restore workers."""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .ui_format import format_int


@dataclass(frozen=True)
class ProgressSnapshot:
    label: str
    value: int
    total: int


def _safe_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _state_value(state_dir: Path) -> str:
    try:
        data = json.loads((Path(state_dir) / "state.json").read_text(encoding="utf-8"))
        return str(data.get("state", "")) if isinstance(data, dict) else ""
    except (OSError, ValueError, TypeError):
        return ""


def _exists(path: Path) -> bool:
    try:
        return path.exists()
    except OSError:
        return False


def _missing(path: Path) -> bool:
    return not _exists(path)


def _advance(index: int, items: List[Any], predicate: Callable[[Any], bool]) -> int:
    while index < len(items) and predicate(items[index]):
        index += 1
    return index


class BusyProgressTracker:
    """Indeterminate tracker for short scans and manifest loads."""

    def __init__(self, label: str):
        self._label = str(label)

    def poll(self) -> ProgressSnapshot:
        return ProgressSnapshot(self._label, 0, 0)


class DeployProgressTracker:
    """Poll the game root and state folder to follow engine.deploy() progress."""

    def __init__(self, plan: Dict[str, Any], game_root: Any, state_dir: Any):
        plan = _safe_dict(plan)
        self.game_root = Path(game_root)
        self.state_dir = Path(state_dir)
        entries = _safe_dict(plan.get("entries"))
        backups = _safe_dict(plan.get("backups"))
        generated = _safe_dict(plan.get("generated"))
        self.entries: List[Path] = [
            self.game_root / str(_safe_dict(info).get("preferredPath", key))
            for key, info in entries.items()
        ]
        self.hardlink_count = sum(
            1 for info in entries.values() if _safe_dict(info).get("method", "hardlink") != "copy"
        )
        self.copy_count = len(self.entries) - self.hardlink_count
        self.backups: List[Path] = []
        for key, info in backups.items():
            rel = str(_safe_dict(info).get("backupPath") or f"backups/{key}")
            self.backups.append(self.state_dir / rel)
        self.generated: List[Path] = [
            self.game_root / str(_safe_dict(info).get("preferredPath", key))
            for key, info in generated.items()
        ]
        self.snapshot_path = self.state_dir / "snapshot.txt"
        self.entry_index = 0
        self.backup_index = 0
        self.generated_index = 0
        self.total = len(self.entries) + len(self.backups) + len(self.generated) + 1

    def poll(self) -> ProgressSnapshot:
        state = _state_value(self.state_dir)
        if state not in ("Deploying", "Deployed"):
            return ProgressSnapshot(
                f"Scanning mods: preparing {format_int(self.total)} files",
                0,
                self.total,
            )
        if state == "Deployed":
            self.backup_index = len(self.backups)
            self.entry_index = len(self.entries)
            self.generated_index = len(self.generated)
            return ProgressSnapshot(
                f"Finalizing deployment: {format_int(self.total)} / {format_int(self.total)} files",
                self.total,
                self.total,
            )

        self.backup_index = _advance(self.backup_index, self.backups, _exists)
        backups_done = self.backup_index >= len(self.backups)
        if backups_done:
            self.entry_index = _advance(self.entry_index, self.entries, _exists)
        entries_done = self.entry_index >= len(self.entries)
        if entries_done:
            self.generated_index = _advance(self.generated_index, self.generated, _exists)
            if self.generated_index >= len(self.generated):
                snapshot_done = _exists(self.snapshot_path)
            else:
                snapshot_done = False
        else:
            snapshot_done = False
        value = self.backup_index + self.entry_index + self.generated_index + (1 if snapshot_done else 0)
        value = min(value, self.total)

        if self.backup_index < len(self.backups):
            label = f"Backing up vanilla files: {format_int(self.backup_index)} / {format_int(len(self.backups))} files"
        elif self.entry_index < len(self.entries):
            label = (
                f"Placing files: {format_int(self.entry_index)} / {format_int(len(self.entries))} files "
                f"(hardlinks {format_int(self.hardlink_count)}, copies {format_int(self.copy_count)})"
            )
        elif self.generated_index < len(self.generated):
            label = f"Generating modlist.txt: {format_int(self.generated_index)} / {format_int(len(self.generated))} files"
        elif not snapshot_done:
            label = f"Writing snapshot: {format_int(value)} / {format_int(self.total)} files"
        else:
            label = f"Finalizing deployment: {format_int(value)} / {format_int(self.total)} files"
        return ProgressSnapshot(label, value, self.total)


class RestoreProgressTracker:
    """Poll deployed targets and backup files to follow engine.restore() progress."""

    def __init__(self, data: Dict[str, Any], game_root: Any, state_dir: Any):
        data = _safe_dict(data)
        self.game_root = Path(game_root)
        self.state_dir = Path(state_dir)
        entries = _safe_dict(data.get("entries"))
        backups = _safe_dict(data.get("backups"))
        generated = _safe_dict(data.get("generated"))
        self.entries: List[Path] = [
            self.game_root / str(_safe_dict(info).get("preferredPath", key))
            for key, info in entries.items()
        ]
        self.backups: List[Path] = [
            self.game_root / str(_safe_dict(info).get("preferredPath", key))
            for key, info in backups.items()
        ]
        self.generated: List[Path] = [
            self.game_root / str(_safe_dict(info).get("preferredPath", key))
            for key, info in generated.items()
        ]
        self.entry_index = 0
        self.generated_index = 0
        self.backup_index = 0
        self.total = len(self.entries) + len(self.generated) + len(self.backups) + 1

    def poll(self) -> ProgressSnapshot:
        state = _state_value(self.state_dir)
        if state == "Clean":
            return ProgressSnapshot(
                f"Finalizing restore: {format_int(self.total)} / {format_int(self.total)} files",
                self.total,
                self.total,
            )
        if state != "Restoring":
            return ProgressSnapshot(
                f"Preparing restore: {format_int(self.total)} files",
                0,
                self.total,
            )

        self.entry_index = _advance(self.entry_index, self.entries, _missing)
        entries_done = self.entry_index >= len(self.entries)
        if entries_done:
            self.generated_index = _advance(self.generated_index, self.generated, _missing)
        generated_done = self.generated_index >= len(self.generated)
        if entries_done and generated_done:
            self.backup_index = _advance(self.backup_index, self.backups, _exists)
        value = self.entry_index + self.generated_index + self.backup_index
        value = min(value, self.total - 1)

        if self.entry_index < len(self.entries):
            label = f"Removing deployed files: {format_int(self.entry_index)} / {format_int(len(self.entries))} files"
        elif self.generated_index < len(self.generated):
            label = f"Removing generated files: {format_int(self.generated_index)} / {format_int(len(self.generated))} files"
        elif self.backup_index < len(self.backups):
            label = f"Restoring vanilla backups: {format_int(self.backup_index)} / {format_int(len(self.backups))} files"
        else:
            value = self.total - 1
            label = "Harvesting overwrite: scanning for new runtime files"
        return ProgressSnapshot(label, value, self.total)

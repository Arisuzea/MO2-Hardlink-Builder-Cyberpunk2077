"""State files, atomic writes, and the single-operation lock."""

import json
import os
import time
from datetime import datetime
from pathlib import Path

from .engines.path_utils import ensure_long_path

STATE_FILE = "state.json"
LOCK_FILE = "deploy.lock"
BLOCKING_PROFILE_STATES = ("Deployed", "Dirty", "Restoring", "Interrupted")


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}")
    with open(ensure_long_path(tmp), "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(ensure_long_path(tmp), ensure_long_path(path))


def atomic_write_text(path: Path, text: str) -> None:
    atomic_write_bytes(path, text.encode("utf-8"))


def atomic_write_json(path: Path, data) -> None:
    atomic_write_text(path, json.dumps(data, indent=2, sort_keys=False) + "\n")


def read_json(path: Path, default=None):
    path = Path(path)
    if not path.is_file():
        return default
    try:
        with open(ensure_long_path(path), "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError) as e:
        raise ValueError(f"Could not read JSON state file {path}: {e}") from e


def load_state(state_dir: Path) -> dict:
    data = read_json(Path(state_dir) / STATE_FILE, default=None)
    if data is None:
        return {"state": "Clean", "updatedAt": None}
    if not isinstance(data, dict) or not data.get("state"):
        raise ValueError(f"Invalid state file in {state_dir}")
    return data


def save_state(state_dir: Path, data: dict) -> None:
    payload = dict(data)
    payload["updatedAt"] = now_iso()
    atomic_write_json(Path(state_dir) / STATE_FILE, payload)


def other_active_profile(state_dir: Path, profiles_root=None):
    state_dir = Path(state_dir)
    profiles_root = Path(profiles_root) if profiles_root else None
    try:
        candidates = sorted(state_dir.parent.iterdir(), key=lambda path: path.name.lower())
    except OSError:
        return None
    for candidate in candidates:
        if not candidate.is_dir():
            continue
        try:
            if candidate.resolve() == state_dir.resolve():
                continue
            if not (candidate / STATE_FILE).is_file():
                continue
            state = load_state(candidate).get("state", "Clean")
        except (OSError, ValueError):
            continue
        if state not in BLOCKING_PROFILE_STATES:
            continue
        return {
            "name": candidate.name,
            "state": state,
            "profileExists": profiles_root is None
            or (profiles_root / candidate.name).is_dir(),
        }
    return None


def other_profile_block_message(profile: dict) -> str:
    name = profile["name"]
    if profile.get("profileExists", True):
        return f"Profile {name} is still deployed. Switch to it and click Restore first."
    return (
        f"Profile {name} is still deployed, but that profile was renamed or deleted. "
        f"Rename or recreate a profile named {name}, switch to it, and click Restore."
    )


def pid_running(pid: int) -> bool:
    if not pid or pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = ctypes.windll.kernel32.OpenProcess(
                PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid)
            )
            if not handle:
                return False
            try:
                code = wintypes.DWORD()
                if not ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return False
                return code.value == 259  # STILL_ACTIVE
            finally:
                ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


class InstanceLock:
    def __init__(self, state_dir: Path):
        self.state_dir = Path(state_dir)
        self.path = self.state_dir / LOCK_FILE
        self.pid = os.getpid()

    def __enter__(self):
        self.state_dir.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(ensure_long_path(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(str(self.pid))
                return self
            except FileExistsError:
                try:
                    text = self.path.read_text(encoding="utf-8").strip()
                    other = int(text) if text.isdigit() else 0
                except OSError:
                    other = 0
                if other and pid_running(other):
                    raise RuntimeError(f"Another deployment operation is already running (PID {other}).")
                try:
                    self.path.unlink()
                except OSError:
                    time.sleep(0.05)
        raise RuntimeError("Could not acquire the deployment lock.")

    def __exit__(self, exc_type, exc, tb):
        try:
            text = self.path.read_text(encoding="utf-8").strip()
            if text == str(self.pid):
                self.path.unlink()
        except OSError:
            pass
        return False

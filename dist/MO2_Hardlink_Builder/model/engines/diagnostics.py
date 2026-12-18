"""Small Windows preflight checks (processes, volume, free space)."""

import os
import shutil
import subprocess
from pathlib import Path

from .path_utils import ensure_long_path


def running_processes(names=("Cyberpunk2077.exe", "redMod.exe")):
    if os.name != "nt":
        return []
    found = []
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    for name in names:
        try:
            result = subprocess.run(
                ["tasklist", "/FI", f"IMAGENAME eq {name}", "/NH"],
                capture_output=True, text=True, timeout=10, creationflags=creationflags,
            )
        except Exception:
            continue
        text = (result.stdout or "").lower()
        if name.lower() in text and "no tasks are running" not in text:
            found.append(name)
    return found


def same_volume(paths) -> bool:
    devices = set()
    for p in paths:
        try:
            devices.add(os.stat(ensure_long_path(p)).st_dev)
        except OSError:
            return False
    return len(devices) == 1


def filesystem_name(path) -> str:
    if os.name != "nt":
        return ""
    try:
        import ctypes

        root = os.path.splitdrive(str(Path(path).absolute()))[0] + "\\"
        buf = ctypes.create_unicode_buffer(261)
        ok = ctypes.windll.kernel32.GetVolumeInformationW(
            ctypes.c_wchar_p(root), None, 0, None, None, None, buf, len(buf)
        )
        return buf.value if ok else ""
    except Exception:
        return ""


def free_bytes(path) -> int:
    try:
        return shutil.disk_usage(ensure_long_path(path)).free
    except OSError:
        return 0

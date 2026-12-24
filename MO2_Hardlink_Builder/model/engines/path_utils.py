"""Path helpers shared by the Cyberpunk hardlink deploy plugin."""

import os
from pathlib import Path


def ensure_long_path(path) -> str:
    """Return an absolute Windows extended-length path when needed."""
    text = str(Path(path).absolute())
    if os.name != "nt" or text.startswith("\\\\?\\"):
        return text
    if text.startswith("\\\\"):
        return "\\\\?\\UNC\\" + text[2:]
    return "\\\\?\\" + text


def long_exists(path) -> bool:
    return os.path.exists(ensure_long_path(path))


def long_is_file(path) -> bool:
    return os.path.isfile(ensure_long_path(path))


def long_is_dir(path) -> bool:
    return os.path.isdir(ensure_long_path(path))


def normalize_key(rel_path) -> str:
    """Canonical game-relative key: forward slashes, no edges, lowercase."""
    return str(rel_path).replace("\\", "/").strip("/").lower()


def is_same_file(a, b) -> bool:
    try:
        return os.path.samefile(ensure_long_path(a), ensure_long_path(b))
    except OSError:
        return False


def clean_path_for_display(path) -> str:
    text = str(path)
    if text.startswith("\\\\?\\UNC\\"):
        return "\\\\" + text[8:]
    if text.startswith("\\\\?\\"):
        return text[4:]
    return text

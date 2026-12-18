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


def clean_path_for_display(path) -> str:
    text = str(path)
    if text.startswith("\\\\?\\UNC\\"):
        return "\\\\" + text[8:]
    if text.startswith("\\\\?\\"):
        return text[4:]
    return text

import hashlib
import logging
import shutil
from pathlib import Path

logger = logging.getLogger(__name__)

def save_modlist_snapshot(modlist_path: Path, output_path: Path):
    """Save a copy of the profile's modlist for troubleshooting."""
    if modlist_path.exists():
        try:
            shutil.copy2(modlist_path, output_path)
        except OSError as e:
            logger.warning("Failed to save modlist snapshot: %s", e)


def hash_modlist(modlist_path) -> str:
    """
    Returns the SHA-256 hex digest of modlist.txt, or empty string on error.
    Used by Gate 1 (Topology Gate) to detect load-order changes without
    a line-by-line parse.
    """
    h = hashlib.sha256()
    try:
        with open(modlist_path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except Exception as e:
        logger.warning("hash_modlist: could not hash %s: %s", modlist_path, e)
        return ""


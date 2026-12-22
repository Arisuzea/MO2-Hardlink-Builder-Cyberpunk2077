"""Build the installable MO2 plugin zip from MO2_Hardlink_Builder/."""

import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PLUGIN = ROOT / "MO2_Hardlink_Builder"


def plugin_version() -> str:
    source = (PLUGIN / "model" / "version.py").read_text(encoding="utf-8")
    match = re.search(r"PLUGIN_VERSION\s*=\s*\((\d+),\s*(\d+),\s*(\d+)\)", source)
    if not match:
        raise SystemExit("Could not read PLUGIN_VERSION from model/version.py")
    return ".".join(match.groups())


def main() -> None:
    version = plugin_version()
    output = ROOT / "dist" / f"MO2_Hardlink_Builder-{version}.zip"
    output.parent.mkdir(parents=True, exist_ok=True)
    files = sorted(
        path
        for path in PLUGIN.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts and path.suffix not in (".pyc", ".pyo")
    )
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            archive.write(path, f"MO2_Hardlink_Builder/{path.relative_to(PLUGIN).as_posix()}")
    print(f"{output} ({len(files)} files)")


if __name__ == "__main__":
    main()

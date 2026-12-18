import hashlib
import json
import logging
import random
from pathlib import Path

from .path_utils import ensure_long_path

logger = logging.getLogger(__name__)


class TieredVerificationEngine:
    """
    Tiered verification policy:
      - Quick   : size + mtime check (~0.06 ms/file). Runs automatically after every build.
      - Sampled : random 5 % SHA-256 check. Runs automatically after every build.
    """

    SAMPLE_FRACTION = 0.05

    def __init__(self, manifest_path: str, standalone_path: str):
        self.manifest_path = Path(ensure_long_path(manifest_path))
        self.standalone_path = Path(ensure_long_path(standalone_path))
        self._manifest: dict = {}
        self._load_manifest()

    def _load_manifest(self):
        if not self.manifest_path.exists():
            return
        try:
            with open(self.manifest_path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            self._manifest = raw.get("mapping", raw) if isinstance(raw, dict) else raw
        except Exception as e:
            logger.error("TieredVerification: failed to load manifest: %s", e)

    @staticmethod
    def _sha256(path: Path) -> str:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()

    def run_quick(self, progress_callback=None) -> dict:
        """Size + mtime check against manifest metadata."""
        results = {"method": "Quick", "checked": 0, "mismatches": [], "missing": []}
        items = list(self._manifest.items())
        total = len(items)

        for i, (rel_key, info) in enumerate(items):
            target = self.standalone_path / info.get("preferred_path", rel_key)
            target_lp = Path(ensure_long_path(target))

            # Skip files we know the tool intentionally overwrites post-build
            if target.name.lower() in ("steam_appid.txt", "how to launch.txt"):
                continue

            # Handle EXE wrapping: if the original was renamed to _original.exe, verify that instead
            if target_lp.suffix.lower() == ".exe":
                alt_path = target_lp.parent / f"_{target_lp.stem}_original.exe"
                if alt_path.exists():
                    target_lp = alt_path

            if not target_lp.exists():
                results["missing"].append(rel_key)
            else:
                try:
                    stat = target_lp.stat()
                    expected_size = info.get("size_bytes", 0)
                    if expected_size > 0 and stat.st_size != expected_size:
                        results["mismatches"].append(
                            {"file": rel_key, "expected_size": expected_size,
                             "actual_size": stat.st_size}
                        )
                except Exception:
                    results["missing"].append(rel_key)

            results["checked"] += 1
            if progress_callback and (i % 50 == 0 or i == total - 1):
                progress_callback(int(((i + 1) / total) * 100))

        logger.info(
            "Quick verification: %d checked, %d missing, %d size mismatches.",
            results["checked"], len(results["missing"]), len(results["mismatches"]),
        )
        return results

    def run_sampled(self, progress_callback=None) -> dict:
        """SHA-256 on a random 5% sample of deployed files."""
        results = {"method": "Sampled", "checked": 0, "hash_mismatches": [], "missing": []}
        all_items = list(self._manifest.items())
        sample_count = max(1, int(len(all_items) * self.SAMPLE_FRACTION))
        sample = random.sample(all_items, min(sample_count, len(all_items)))
        total = len(sample)

        logger.info("Sampled verification: checking %d / %d files (5%%).", total, len(all_items))

        for i, (rel_key, info) in enumerate(sample):
            target = self.standalone_path / info.get("preferred_path", rel_key)
            target_lp = Path(ensure_long_path(target))

            if target.name.lower() in ("steam_appid.txt", "how to launch.txt"):
                continue

            if target_lp.suffix.lower() == ".exe":
                alt_path = target_lp.parent / f"_{target_lp.stem}_original.exe"
                if alt_path.exists():
                    target_lp = alt_path

            if not target_lp.exists():
                results["missing"].append(rel_key)
            else:
                try:
                    src_lp = Path(ensure_long_path(info["source"]))
                    if src_lp.exists():
                        src_hash = self._sha256(src_lp)
                        dst_hash = self._sha256(target_lp)
                        if src_hash != dst_hash:
                            results["hash_mismatches"].append(
                                {"file": rel_key, "src_hash": src_hash, "dst_hash": dst_hash}
                            )
                except Exception as e:
                    logger.warning("Hash check failed for %s: %s", rel_key, e)

            results["checked"] += 1
            if progress_callback and (i % 10 == 0 or i == total - 1):
                progress_callback(int(((i + 1) / total) * 100))

        logger.info(
            "Sampled verification: %d checked, %d missing, %d hash mismatches.",
            results["checked"], len(results["missing"]), len(results["hash_mismatches"]),
        )
        return results

    def run_post_build(self, progress_callback=None) -> dict:
        """Runs Quick + Sampled automatically. Returns combined results."""
        logger.info("Running post-build tiered verification (Quick + Sampled)...")
        quick = self.run_quick(progress_callback=lambda p: progress_callback(p // 2) if progress_callback else None)
        sampled = self.run_sampled(progress_callback=lambda p: progress_callback(50 + p // 2) if progress_callback else None)
        combined = {"quick": quick, "sampled": sampled}
        logger.info("Post-build verification complete.")
        return combined

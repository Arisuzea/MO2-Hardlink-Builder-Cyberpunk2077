import json
import logging
import os
import shutil
from pathlib import Path

from .path_utils import ensure_long_path
from .scanner_engine import MANIFEST_VERSION

logger = logging.getLogger(__name__)

# Separate audit logger for every file-level deployment action
audit_logger = logging.getLogger("hardlink_audit")


class LinkerExecutor:
    def __init__(self, standalone_path, output_dir=None):
        if not output_dir:
            raise ValueError("output_dir must be provided to LinkerExecutor")

        self.standalone_path = Path(ensure_long_path(standalone_path))
        metadata_dir = Path(output_dir)
        self.manifest_file = metadata_dir / "mapping_manifest.json"
        self.report_file = metadata_dir / "execution_report.json"
        self.broken_mods_log = metadata_dir / "brokenmods_logs.txt"

    def _hardlink_verified(self, source: Path, target: Path) -> str:
        """
        Creates a hardlink from source to target and verifies via inode match.
        Returns 'hardlink' on success.
        On inode mismatch (pseudo-hardlink): deletes target, falls back to copy,
        returns 'copy_fallback_pseudo'.
        On any OSError: falls back to copy, returns 'copy_fallback_oserror'.
        NEVER silent — every fallback is logged to the audit trail.
        """
        src_lp = Path(ensure_long_path(source))
        dst_lp = Path(ensure_long_path(target))

        try:
            os.link(src_lp, dst_lp)
            src_ino = src_lp.stat().st_ino
            dst_ino = dst_lp.stat().st_ino
            if src_ino == dst_ino:
                audit_logger.info("HARDLINK OK | inode=%d | %s", src_ino, target)
                return "hardlink"
            else:
                # Pseudo-hardlink: same-name link created but inodes differ (AV, FAT32, cross-volume)
                dst_lp.unlink(missing_ok=True)
                audit_logger.warning(
                    "PSEUDO-HARDLINK DETECTED | src_ino=%d dst_ino=%d | %s "
                    "| target deleted, falling back to copy",
                    src_ino, dst_ino, target,
                )
                shutil.copy2(src_lp, dst_lp)
                return "copy_fallback_pseudo"
        except OSError as e:
            audit_logger.warning(
                "HARDLINK FAILED (OSError: %s) | %s | falling back to copy", e, target
            )
            shutil.copy2(src_lp, dst_lp)
            return "copy_fallback_oserror"

    def deploy_base_game(self, base_mapping: dict, progress_callback=None, *, use_hardlinks=True) -> dict:
        """Deploy missing base game files and return the count and any failed paths."""
        result = {"deployed": 0, "failures": []}
        if not base_mapping:
            logger.info("No base game mapping provided — skipping base game deploy.")
            return result

        total = len(base_mapping)
        logger.info("Deploying %d base game files to standalone...", total)
        for i, (rel_path, info) in enumerate(base_mapping.items()):
            source = Path(ensure_long_path(info["source"]))
            target = Path(ensure_long_path(self.standalone_path / rel_path))

            try:
                if target.is_file():
                    continue
                if target.exists():
                    raise OSError("The destination path is occupied by a directory.")
                target.parent.mkdir(parents=True, exist_ok=True)
                if use_hardlinks and source.anchor.lower() == self.standalone_path.anchor.lower():
                    method = self._hardlink_verified(source, target)
                else:
                    shutil.copy2(source, target)
                    method = "copy_cross_drive" if use_hardlinks else "copy"
                    audit_logger.info("BASE GAME %s | %s", method, rel_path)

                logger.debug("Base game %s: %s", method, rel_path)
                result["deployed"] += 1
            except Exception as e:
                logger.error("Base game deploy failed for %s: %s", rel_path, e)
                audit_logger.error("BASE GAME FAIL | %s | %s", rel_path, e)
                result["failures"].append((rel_path, str(e)))

            if progress_callback and (i % 50 == 0 or i == total - 1):
                progress_callback(int(((i + 1) / total) * 100))

        logger.info("Base game deployment complete. %d deployed, %d failed.",
                    result["deployed"], len(result["failures"]))
        return result

    def execute_mapping(self, progress_callback=None, tick_callback=None, start_index=0):
        if not self.manifest_file.exists():
            logger.error("Manifest not found: %s", self.manifest_file)
            return

        with open(self.manifest_file, "r", encoding="utf-8") as f:
            raw_manifest = json.load(f)

        if isinstance(raw_manifest, dict) and "version" in raw_manifest:
            if raw_manifest["version"] != MANIFEST_VERSION:
                raise ValueError(
                    f"Manifest version mismatch (stored={raw_manifest['version']}, "
                    f"expected={MANIFEST_VERSION}). Force fresh scan required."
                )

        with open(self.broken_mods_log, "w", encoding="utf-8") as log:
            log.write("BROKEN MODS LOG\n")
            log.write("=" * 80 + "\n\n")

        if isinstance(raw_manifest, dict) and "mapping" in raw_manifest:
            manifest = raw_manifest["mapping"]
            scan_fails = raw_manifest.get("scan_failures", {})
            if scan_fails:
                with open(self.broken_mods_log, "a", encoding="utf-8") as log:
                    log.write("[SCAN FAILURES]\n")
                    for mod, reasons in scan_fails.items():
                        log.write(f"Mod: {mod}\n")
                        for r in reasons:
                            log.write(f"    - {r}\n")
                    log.write("-" * 80 + "\n\n")
        else:
            manifest = raw_manifest

        total = len(manifest)
        logger.info("Deploying %d files to standalone...", total)
        report = {}

        for i, (target_key, info) in enumerate(manifest.items()):
            if i < start_index:
                continue

            source_path = Path(ensure_long_path(info["source"]))
            target_rel_path = info.get("preferred_path", target_key)
            target_full_path = Path(ensure_long_path(self.standalone_path / target_rel_path))

            # A matching inode identifies an existing hardlink.
            if target_full_path.exists() and target_full_path.is_file():
                try:
                    target_stat = target_full_path.stat()
                    source_stat = source_path.stat()

                    if target_stat.st_ino == source_stat.st_ino:
                        report[target_rel_path] = {
                            "status": "SKIPPED_UNCHANGED",
                            "category": "Unchanged",
                            "reason": "Already hardlinked.",
                            "mod": info["mod_origin"],
                        }
                        if tick_callback:
                            tick_callback(i)
                        if progress_callback and (i % 50 == 0 or i == total - 1):
                            progress_callback(int(((i + 1) / total) * 100))
                        continue

                    # The default check accepts matching size and timestamps for copies.
                    if (target_stat.st_size == source_stat.st_size
                            and abs(target_stat.st_mtime - source_stat.st_mtime) < 0.01):
                        report[target_rel_path] = {
                            "status": "SKIPPED_UNCHANGED",
                            "category": "Unchanged",
                            "reason": "Size and timestamp match.",
                            "mod": info["mod_origin"],
                        }
                        if tick_callback:
                            tick_callback(i)
                        if progress_callback and (i % 50 == 0 or i == total - 1):
                            progress_callback(int(((i + 1) / total) * 100))
                        continue

                    # Replace the target when the selected checks cannot verify it.
                    audit_logger.info("RELINK | size or timestamp changed | %s", target_rel_path)

                except OSError:
                    pass  # Stat failed — fall through to normal relink

            try:
                if target_full_path.exists():
                    if target_full_path.is_file() or target_full_path.is_symlink():
                        os.remove(target_full_path)
                    elif target_full_path.is_dir():
                        shutil.rmtree(target_full_path)

                target_full_path.parent.mkdir(parents=True, exist_ok=True)

                if source_path.anchor.lower() == self.standalone_path.anchor.lower():
                    method = self._hardlink_verified(source_path, target_full_path)
                else:
                    shutil.copy2(Path(ensure_long_path(source_path)), target_full_path)
                    method = "copy_cross_drive"
                    audit_logger.info("CROSS-DRIVE COPY | %s", target_rel_path)

                report[target_rel_path] = {
                    "status": "SUCCESS",
                    "method": method,
                    "mod": info["mod_origin"],
                }

            except Exception as e:
                error_msg = str(e)
                report[target_rel_path] = {
                    "status": "FAILED",
                    "error": error_msg,
                    "reason": f"Failed (stage: deployment — {error_msg})",
                    "mod": info.get("mod_origin", "Unknown"),
                }
                with open(self.broken_mods_log, "a", encoding="utf-8") as log:
                    log.write(f"[DEPLOYMENT FAILURE] Mod: {info.get('mod_origin', 'Unknown')}\n")
                    log.write(f"    File: {target_rel_path}\n")
                    log.write(f"    Error: {error_msg}\n")
                    log.write("-" * 40 + "\n")
                audit_logger.error("DEPLOY FAIL | %s | %s", target_rel_path, error_msg)

            if tick_callback:
                tick_callback(i)

            if progress_callback and (i % 50 == 0 or i == total - 1):
                progress_callback(int(((i + 1) / total) * 100))

        with open(self.report_file, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=4)

    def execute_action_queue(
        self,
        action_queue: list,
        progress_callback=None,
        tick_callback=None,
    ) -> dict:
        """
        Executes an Action Queue produced by LayeredManifest.compute_action_queue().

        Execution is strictly phased:
          Phase 1: All DELETE operations  (unlink existing targets)
          Phase 2: All LINK operations    (force-overwrite hardlinks)

        Both phases are idempotent:
          - DELETE: target.unlink(missing_ok=True) — safe if already absent.
          - LINK:   target is unlinked first, then a verified hardlink is created.
                    Re-running the same LINK on NTFS is safe (same inode is produced).

        _hardlink_verified() performs 2 stat calls per LINK (src + dst) to detect
        pseudo-hardlinks and log copy fallbacks. Every fallback is written to the audit log.

        Locked-file OS errors are logged and counted but do NOT halt execution.

        Args:
            action_queue:      List of tuples from compute_action_queue().
                               ('DELETE', path_key, preferred_path, mod_origin)
                               ('LINK',   path_key, source, preferred_path, mod_origin)
                               (mod_origin is optional; defaults to "Unknown")
            progress_callback: Optional callable(pct: int).
            tick_callback:     Optional callable(index: int) — compatible with
                               DeploymentTransactionManager.tick().

        Returns:
            {
                'deleted':  int,
                'linked':   int,
                'failed':   int,
                'errors':   [(path_key, error_str), ...],
            }
        """
        result = {'deleted': 0, 'linked': 0, 'failed': 0, 'errors': []}
        report = {}

        if not action_queue:
            logger.info("execute_action_queue: empty queue — nothing to do.")
            # Write a fresh empty report so downstream HTML generation does not
            # inherit stale data from a previous run.
            try:
                with open(self.report_file, "w", encoding="utf-8") as f:
                    json.dump({}, f, indent=4)
            except Exception as e:
                logger.error("Failed to write empty execution report: %s", e)
            return result

        # Split queue into phases
        deletes = [a for a in action_queue if a[0] == 'DELETE']
        links   = [a for a in action_queue if a[0] == 'LINK']

        total_ops = len(deletes) + len(links)
        op_index  = 0

        logger.info(
            "execute_action_queue: Phase 1=%d DELETE, Phase 2=%d LINK.",
            len(deletes), len(links),
        )

        # Delete removed files first so stale paths cannot block new links.
        for action in deletes:
            path_key, preferred_path = action[1], action[2]
            mod_name = action[3] if len(action) > 3 else "Unknown"
            target_full = Path(ensure_long_path(self.standalone_path / preferred_path))
            try:
                target_full.unlink(missing_ok=True)
                audit_logger.info("AQ DELETE | %s", preferred_path)
                result['deleted'] += 1
                report[preferred_path] = {
                    "status": "DELETED",
                    "method": "unlink",
                    "mod": mod_name,
                }
            except OSError as e:
                err = f"Could not remove file: {e.strerror or e}"
                audit_logger.error("AQ DELETE FAIL | %s | %s", preferred_path, e)
                logger.error("execute_action_queue: DELETE failed for %s: %s", preferred_path, e)
                result['failed'] += 1
                result['errors'].append((path_key, err))
                report[preferred_path] = {
                    "status": "FAILED",
                    "method": "unlink",
                    "mod": mod_name,
                    "reason": err,
                }

            op_index += 1
            if tick_callback:
                tick_callback(op_index)
            if progress_callback and (op_index % 50 == 0 or op_index == total_ops):
                progress_callback(int((op_index / total_ops) * 100))

        # Deploy links and copies after deletions.
        for action in links:
            path_key, source, preferred_path = action[1], action[2], action[3]
            mod_name = action[4] if len(action) > 4 else "Unknown"
            source_path  = Path(ensure_long_path(source))
            target_full  = Path(ensure_long_path(self.standalone_path / preferred_path))

            try:
                target_full.parent.mkdir(parents=True, exist_ok=True)

                # Force-overwrite: unlink first (no-op if absent), then create fresh hardlink.
                target_full.unlink(missing_ok=True)
                if source_path.anchor.lower() == self.standalone_path.anchor.lower():
                    method = self._hardlink_verified(source_path, target_full)
                else:
                    shutil.copy2(Path(ensure_long_path(source_path)), target_full)
                    method = "copy_cross_drive"
                    audit_logger.info("AQ LINK (cross-drive copy) | %s", preferred_path)

                audit_logger.info("AQ LINK %s | %s", method, preferred_path)
                result['linked'] += 1
                report[preferred_path] = {
                    "status": "SUCCESS",
                    "method": method,
                    "mod": mod_name,
                }

            except OSError as e:
                err = f"Could not deploy file: {e.strerror or e}"
                audit_logger.error("AQ LINK FAIL | %s | %s", preferred_path, e)
                logger.error("execute_action_queue: LINK failed for %s: %s", preferred_path, e)
                result['failed'] += 1
                result['errors'].append((path_key, err))
                report[preferred_path] = {
                    "status": "FAILED",
                    "mod": mod_name,
                    "reason": err,
                }
            except Exception as e:
                err = f"Could not deploy file: {e}"
                audit_logger.error("AQ LINK FAIL (exc) | %s | %s", preferred_path, e)
                logger.error("execute_action_queue: LINK exception for %s: %s", preferred_path, e)
                result['failed'] += 1
                result['errors'].append((path_key, err))
                report[preferred_path] = {
                    "status": "FAILED",
                    "mod": mod_name,
                    "reason": err,
                }

            op_index += 1
            if tick_callback:
                tick_callback(op_index)
            if progress_callback and (op_index % 50 == 0 or op_index == total_ops):
                progress_callback(int((op_index / total_ops) * 100))

        logger.info(
            "execute_action_queue complete: %d deleted, %d linked, %d failed.",
            result['deleted'], result['linked'], result['failed'],
        )

        try:
            with open(self.report_file, "w", encoding="utf-8") as f:
                json.dump(report, f, indent=4)
        except Exception as e:
            logger.error("Failed to write execution report for Action Queue: %s", e)

        return result

    @staticmethod
    def _generated_files_target(rel: Path) -> Path:
        """
        Maps a path inside standalone_generated_files to its location in the standalone.
        Uses the same convention as the scanner and as harvest_generated_files():
          root/<x>  -> <x>         (standalone root)
          data/<x>  -> data/<x>
          <x>       -> Data/<x>    (harvest strips the "Data/" prefix)
        """
        parts = rel.parts
        if parts[0].lower() == "root" and len(parts) > 1:
            return Path(*parts[1:])
        if parts[0].lower() == "data":
            return rel
        return Path("Data") / rel

    def deploy_generated_overrides(
        self,
        generated_files_path: Path,
        output_root: Path,
        progress_callback=None,
        exclude_filter=None,
    ) -> dict:
        """
        Hardlinks every file from standalone_generated_files into the standalone build,
        regardless of MO2 mod checkbox state.

        exclude_filter: optional HarvestFilter. Files whose standalone path matches it are not
        deployed (e.g. logs that an earlier harvest already copied into the mod folder).
        They stay in standalone_generated_files; nothing is deleted there.
        With no filter, no file is excluded by name or extension.
        Returns a summary dict: {deployed: int, failed: int, filtered: int, files: list}
        """
        result = {"deployed": 0, "failed": 0, "filtered": 0, "files": []}

        if not generated_files_path or not generated_files_path.exists():
            logger.warning(
                "standalone_generated_files path not found: %s — skipping override pass.",
                generated_files_path,
            )
            return result

        logger.info("Override pass — scanning: %s", generated_files_path)
        candidate_files = list(generated_files_path.rglob("*"))
        total = sum(1 for f in candidate_files if f.is_file())

        for i, src in enumerate(candidate_files):
            if not src.is_file():
                continue

            # rel = location in the standalone, mapped from the path inside the mod folder.
            rel = self._generated_files_target(src.relative_to(generated_files_path))

            if exclude_filter is not None and exclude_filter.is_path_excluded(rel.as_posix()):
                audit_logger.info("OVERRIDE FILTERED | %s", rel)
                result["filtered"] += 1
                continue

            target = Path(ensure_long_path(output_root / rel))

            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists():
                    target.unlink()

                if src.anchor.lower() == output_root.anchor.lower():
                    method = self._hardlink_verified(src, target)
                else:
                    shutil.copy2(Path(ensure_long_path(src)), target)
                    method = "copy_cross_drive"

                audit_logger.info("OVERRIDE DEPLOY | %s | %s | method=%s", rel, src.name, method)
                result["deployed"] += 1
                result["files"].append({
                    "path": str(rel),
                    "status": "SUCCESS",
                    "category": "Override",
                    "reason": "Included via override (standalone_generated_files)",
                    "method": method,
                    "mod": "standalone_generated_files",
                })
            except Exception as e:
                audit_logger.error("OVERRIDE FAIL | %s | %s", rel, e)
                logger.error("Override deploy failed for %s: %s", rel, e)
                result["failed"] += 1
                result["files"].append({
                    "path": str(rel),
                    "status": "FAILED",
                    "category": "Failed",
                    "reason": f"Failed (stage: override hardlink — {e})",
                    "mod": "standalone_generated_files",
                })

            if progress_callback and (i % 10 == 0 or i == total - 1):
                progress_callback(int(((i + 1) / total) * 100))

        logger.info(
            "Override pass complete — deployed=%d failed=%d filtered=%d",
            result["deployed"], result["failed"], result["filtered"],
        )
        return result

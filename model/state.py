"""Track deployment checkpoints and resolve file ownership."""
import hashlib
import json
import logging
import os
import re
from pathlib import Path

logger = logging.getLogger(__name__)

STATE_FILE_NAME = ".deployment_state"
CHECKPOINT_INTERVAL = 500  # checkpoint every 500 files


class DeploymentTransactionManager:
    """
    Writes a .deployment_state file before the deployment loop begins.
    Checkpoints every CHECKPOINT_INTERVAL files processed.
    On clean completion, removes the state file.
    On restart with an incomplete state file, callers can query and offer Resume/Rebuild.
    """

    def __init__(self, standalone_path: str):
        self.standalone_path = Path(standalone_path)
        self.state_file = self.standalone_path / STATE_FILE_NAME
        self._checkpoint_counter = 0

    @staticmethod
    def _hash_file(path: Path) -> str:
        """SHA-256 of the manifest file for state identity."""
        h = hashlib.sha256()
        try:
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(65536), b""):
                    h.update(chunk)
        except Exception:
            pass
        return h.hexdigest()

    def begin(self, manifest_path: str, *, exclusive: bool = False):
        """Record the starting manifest and optionally claim an unmarked destination."""
        manifest_hash = self._hash_file(Path(manifest_path))
        state = {
            "manifest_hash": manifest_hash,
            "manifest_path": str(manifest_path),
            "checkpoint_index": 0,
            "complete": False,
        }
        try:
            with open(self.state_file, "x" if exclusive else "w", encoding="utf-8") as f:
                json.dump(state, f, indent=2)
            logger.info("Deployment state written: %s", self.state_file)
        except OSError as e:
            logger.error("Failed to write deployment state: %s", e)
            if exclusive:
                raise

        self._checkpoint_counter = 0

    def tick(self, current_index: int):
        """Call inside the deployment loop every iteration. Checkpoints automatically."""
        self._checkpoint_counter += 1
        if self._checkpoint_counter >= CHECKPOINT_INTERVAL:
            self._write_checkpoint(current_index)
            self._checkpoint_counter = 0

    def _write_checkpoint(self, index: int):
        if not self.state_file.exists():
            return
        try:
            with open(self.state_file, "r", encoding="utf-8") as f:
                state = json.load(f)
            state["checkpoint_index"] = index
            with open(self.state_file, "w", encoding="utf-8") as f:
                json.dump(state, f, indent=2)
            logger.debug("Checkpoint written at file index %d.", index)
        except Exception as e:
            logger.warning("Failed to write checkpoint: %s", e)

    def complete(self):
        """Called on clean completion — removes the state file."""
        try:
            if self.state_file.exists():
                self.state_file.unlink()
            logger.info("Deployment state file removed (clean completion).")
        except Exception as e:
            logger.warning("Failed to remove deployment state file: %s", e)

    def get_incomplete_state(self) -> dict | None:
        """
        Returns the incomplete state dict if a previous deployment was interrupted,
        else None. Callers use this to offer Resume/Full Rebuild.
        """
        if not self.state_file.exists():
            return None
        try:
            with open(self.state_file, "r", encoding="utf-8") as f:
                state = json.load(f)
            if state.get("complete"):
                return None
            return state
        except Exception as e:
            logger.warning("Could not read deployment state file: %s", e)
            return None


# Version 2 includes Overwrite and files skipped by the previous scanner.
LAYERED_MANIFEST_VERSION = 2


class LayeredManifest:
    """
    Two-layer manifest held entirely in RAM.

    Layer A  (mod_index):
        mod_name -> {
            'files':      {rel_key: {size, mtime, source, preferred_path, is_root}},
            'root_mtime': float,   # mtime of the mod root directory
            'meta_mtime': float,   # mtime of meta.ini (0 if absent)
            'file_count': int,
        }

    Layer B  (path_owners):
        virtual_path_key -> [mod_high_prio, ..., mod_low_prio]
        path_owners[key][0] is always the active (winning) owner.

    Invariant check on load: path_owners[key][0] must match the mod that currently
    provides that virtual path as the highest-priority owner.
    A mismatch indicates a corrupt manifest — the build must be aborted.
    """

    def __init__(self):
        # Layer A: {mod_name -> mod_entry}
        self.mod_index: dict = {}
        # Layer B: {virtual_path_key -> [ordered owner list]}
        self.path_owners: dict = {}
        # Convenience: {virtual_path_key -> winning entry dict} derived from Layer A + B
        self._active_map: dict = {}
        # Runtime only (not saved): mods detected as changed by the scanner in this build.
        # compute_action_queue() re-hardlinks every path these mods win.
        self.changed_mods: set = set()

    # Persistence
    def save(self, manifest_path) -> None:
        """
        Atomically writes the two-layer manifest as JSON using a .tmp file + os.replace().
        The atomic rename prevents a partially written file from being read on crash.
        """
        path = Path(manifest_path)
        tmp = path.with_suffix(".json.tmp")

        payload = {
            "version": LAYERED_MANIFEST_VERSION,
            "mod_index": self.mod_index,
            "path_owners": self.path_owners,
        }
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
            os.replace(str(tmp), str(path))
            logger.info("LayeredManifest saved atomically → %s", path)
        except Exception as e:
            logger.error("LayeredManifest save failed: %s", e)
            raise

    @classmethod
    def load(cls, manifest_path) -> 'LayeredManifest':
        """
        Loads a LayeredManifest from disk and immediately runs the invariant check.

        Raises:
            FileNotFoundError  — manifest does not exist (caller should trigger full build).
            ValueError         — schema version mismatch or invariant violation.
                                 Caller MUST abort the build — do NOT fall back silently.
        """
        path = Path(manifest_path)
        if not path.exists():
            raise FileNotFoundError(f"LayeredManifest not found: {path}")

        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)

        # Schema version guard — old flat manifests are rejected explicitly
        if (not isinstance(raw, dict) or not isinstance(raw.get("mod_index"), dict)
                or not isinstance(raw.get("path_owners"), dict)):
            raise ValueError(
                "LayeredManifest: incompatible or corrupt schema detected. "
                "A full rebuild is required to regenerate the manifest."
            )

        stored_ver = raw.get("version")
        if stored_ver != LAYERED_MANIFEST_VERSION:
            raise ValueError(
                f"LayeredManifest version mismatch (stored={stored_ver}, "
                f"expected={LAYERED_MANIFEST_VERSION}). Full rebuild required."
            )

        instance = cls()
        instance.mod_index = raw["mod_index"]
        instance.path_owners = raw["path_owners"]
        try:
            instance._rebuild_active_map()
            violations = instance._check_invariant()
        except (AttributeError, KeyError, TypeError) as e:
            raise ValueError("LayeredManifest contains invalid file or ownership data.") from e
        if violations:
            sample = ", ".join(list(violations)[:5])
            raise ValueError(
                f"LayeredManifest invariant violation on load: top_of_stack != active_owner "
                f"for {len(violations)} path(s). Sample: [{sample}]. "
                "Build aborted — manifest is corrupt. Perform a full rebuild."
            )

        logger.info(
            "LayeredManifest loaded OK: %d mods, %d paths.",
            len(instance.mod_index), len(instance.path_owners),
        )
        return instance

    # Internal helpers
    def _rebuild_active_map(self) -> None:
        """
        Derives _active_map from Layer A + B in one pass.
        Called after load and after every bulk recompute.
        """
        self._active_map = {}
        for path_key, owners in self.path_owners.items():
            if not isinstance(owners, list) or (owners and not isinstance(owners[0], str)):
                raise ValueError("LayeredManifest contains an invalid owner list.")
            if not owners:
                continue
            winning_mod = owners[0]
            mod_entry = self.mod_index.get(winning_mod, {})
            file_entry = mod_entry.get("files", {}).get(path_key)
            if file_entry:
                if not isinstance(file_entry.get("source"), str) or not file_entry["source"]:
                    raise ValueError("LayeredManifest contains a file without a source path.")
                self._active_map[path_key] = dict(file_entry, mod_origin=winning_mod)

    def _check_invariant(self) -> set:
        """
        Returns the set of path_keys where path_owners[key][0] != the mod
        that actually provides that file with the highest confirmed load-order index.
        An empty set means the invariant holds.
        """
        violations = set()
        for path_key, owners in self.path_owners.items():
            if not owners:
                continue
            top = owners[0]
            # Verify top-of-stack mod actually has this file in Layer A
            if path_key not in self.mod_index.get(top, {}).get("files", {}):
                violations.add(path_key)
        return violations

    def full_recompute_layer_b(self, load_order: list) -> None:
        """
        Recomputes Layer B (path_owners) entirely from Layer A (mod_index) in RAM.
        Called when the load order changes. Does NOT touch the filesystem.

        Args:
            load_order: Active mod names ordered low→high priority
                        (index 0 = lowest, last = highest priority). The Overwrite
                        folder must be included as the last (highest) entry, otherwise
                        its files are treated as inactive and never deployed.
        """
        # Build priority lookup: higher index = higher priority.
        priority = {mod: idx for idx, mod in enumerate(load_order)}

        # For each virtual path, collect ACTIVE mods (in load_order) that provide it.
        # Mods absent from load_order are inactive/disabled — never included in path_owners.
        path_to_providers: dict = {}
        for mod_name, mod_entry in self.mod_index.items():
            if mod_name not in priority:
                continue  # Disabled / inactive mod — skip entirely
            for path_key in mod_entry.get("files", {}):
                if path_key not in path_to_providers:
                    path_to_providers[path_key] = []
                path_to_providers[path_key].append(mod_name)

        new_owners: dict = {}
        for path_key, providers in path_to_providers.items():
            # Sort descending by priority (highest first = index 0)
            sorted_owners = sorted(
                providers,
                key=lambda m: priority[m],
                reverse=True,
            )
            new_owners[path_key] = sorted_owners

        self.path_owners = new_owners
        self._rebuild_active_map()
        logger.info(
            "LayeredManifest: full Layer B recompute complete — %d paths rebuilt in RAM.",
            len(self.path_owners),
        )

    def compute_action_queue(self, old_manifest: 'LayeredManifest | None') -> list:
        """
        Diffs the new RAM state (self) against old_manifest to produce an Action Queue.
        Returns a list of action tuples:
            ('DELETE', virtual_path_key, old_target_preferred_path, mod_origin)
            ('LINK',   virtual_path_key, source_abs_path, preferred_path, mod_origin)

        mod_origin is appended last so existing index positions are unchanged.
        It is used only for reporting.

        Phase ordering is enforced by the consumer (LinkerExecutor):
            Phase 1: all DELETEs first
            Phase 2: all LINKs
        """
        queue = []

        if old_manifest is None:
            # Fresh build — everything is a LINK, nothing to DELETE
            for path_key, entry in self._active_map.items():
                queue.append(('LINK', path_key, entry['source'], entry.get('preferred_path', path_key),
                              entry.get('mod_origin', 'Unknown')))
            logger.info("Action Queue (fresh): %d LINK operations.", len(queue))
            return queue

        old_map = old_manifest._active_map
        new_map = self._active_map

        # Paths removed from new state → DELETE
        for path_key, old_entry in old_map.items():
            if path_key not in new_map:
                queue.append(('DELETE', path_key, old_entry.get('preferred_path', path_key),
                              old_entry.get('mod_origin', 'Unknown')))

        # Relink new files and files whose owner, source, or metadata changed.
        # Also relink every winning file from a changed mod.
        changed_mod_relinks = 0
        for path_key, new_entry in new_map.items():
            old_entry = old_map.get(path_key)
            new_mod = new_entry.get('mod_origin', 'Unknown')
            if old_entry is None:
                # New file
                queue.append(('LINK', path_key, new_entry['source'], new_entry.get('preferred_path', path_key), new_mod))
            elif (old_entry.get('source') != new_entry.get('source')
                  or old_entry.get('mod_origin') != new_entry.get('mod_origin')
                  or old_entry.get('size_bytes') != new_entry.get('size_bytes')
                  or old_entry.get('mtime') != new_entry.get('mtime')):
                # Owner, source path or file metadata changed — relink
                queue.append(('LINK', path_key, new_entry['source'], new_entry.get('preferred_path', path_key), new_mod))
            elif new_entry.get('mod_origin') in self.changed_mods:
                # Unchanged-looking file of a mod that changed — relink anyway
                queue.append(('LINK', path_key, new_entry['source'], new_entry.get('preferred_path', path_key), new_mod))
                changed_mod_relinks += 1

        delete_count = sum(1 for a in queue if a[0] == 'DELETE')
        link_count   = sum(1 for a in queue if a[0] == 'LINK')
        logger.info(
            "Action Queue computed: %d DELETE + %d LINK = %d total ops "
            "(%d LINK from %d changed mod(s)).",
            delete_count, link_count, len(queue), changed_mod_relinks, len(self.changed_mods),
        )
        return queue


# Update (incremental build) eligibility
LAYERED_MANIFEST_FILE_NAME = "layered_manifest.json"


def format_update_refusal(reason: str) -> str:
    """User-facing text shown when the Update button is refused."""
    separator = " " if reason.endswith((".", "!", "?")) else ". "
    return f"{reason}{separator}Run Build first."


def check_update_eligibility(sa_path, load_manifest: bool = False) -> tuple:
    """
    Decides whether the destination folder holds a previous build that an incremental Update
    can safely build on. Read-only: it never changes anything in the folder.

    All of these must hold:
      - the folder exists and is not empty,
      - standalone_metadata/standalone_metadata.json exists (written when a build finishes),
      - there is no .deployment_state (a previous deployment was interrupted: the layered
        manifest is saved BEFORE deployment, so it could list files that were never linked),
      - mapping_manifest.json exists,
      - layered_manifest.json exists, with the current schema version.

    load_manifest=False  cheap checks only (safe on the UI thread): the schema version is read
                         from the start of the file; a file whose version cannot be seen there
                         is left for the full load to judge.
    load_manifest=True   also loads the layered manifest, which validates its structure and
                         invariant, and returns it so the caller does not load it a second time.

    Returns (ok, reason, layered_manifest_or_None). reason is "" when ok.
    """
    sa = Path(sa_path)
    try:
        if not sa.is_dir():
            return False, "Destination folder not found", None
        if not any(sa.iterdir()):
            return False, "Destination is empty", None
    except OSError as e:
        logger.warning("Could not read Update destination: %s", e)
        return False, "Cannot read the destination folder", None

    meta_dir = sa / "standalone_metadata"
    if not (meta_dir / "standalone_metadata.json").is_file():
        return False, "No completed build was found in this folder", None

    if (sa / STATE_FILE_NAME).exists():
        return False, "The previous deployment is incomplete", None

    if not (meta_dir / "mapping_manifest.json").is_file():
        return False, "The file list is missing", None

    layered = meta_dir / LAYERED_MANIFEST_FILE_NAME
    if not layered.is_file():
        return False, "The update manifest is missing", None

    try:
        with open(layered, "rb") as f:
            head = f.read(4096).decode("utf-8", errors="ignore")
    except OSError as e:
        logger.warning("Could not read the update manifest: %s", e)
        return False, "The update manifest cannot be read", None
    m = re.search(r'"version"\s*:\s*(\d+)', head)
    if m and int(m.group(1)) != LAYERED_MANIFEST_VERSION:
        return False, "The update manifest is incompatible", None

    if not load_manifest:
        return True, "", None

    try:
        manifest = LayeredManifest.load(str(layered))
    except (ValueError, OSError) as e:
        logger.warning("Invalid update manifest: %s", e)
        return False, "The update manifest is invalid", None
    return True, "", manifest

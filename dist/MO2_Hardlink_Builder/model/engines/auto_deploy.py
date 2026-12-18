"""Opt-in scoped auto-deploy coordinator for changes inside the mods tree."""

import threading
import time
from pathlib import Path

from ..state import atomic_write_json, pid_running, read_json
from .diagnostics import running_processes
from .harvest_filter import HarvestFilter
from .path_utils import normalize_key
from .restore_engine import remove_file
from .scanner import map_relative
from .watcher import DirectoryWatcher, is_write_locked

IGNORE_DIRS = frozenset({".git", "fomod"})
IGNORE_NAMES = frozenset({"meta.ini", "mo2_separator.txt", "desktop.ini", "thumbs.db"})
IGNORE_SUFFIXES = (".tmp", ".bak", ".swp", ".swo")
PENDING_FILE = "pending.json"


def is_ignored_event(rel_path) -> bool:
    text = normalize_key(rel_path)
    parts = text.split("/")
    if any(part in IGNORE_DIRS for part in parts[:-1]):
        return True
    name = parts[-1]
    if name in IGNORE_NAMES or name.startswith("~$") or name.endswith(IGNORE_SUFFIXES):
        return True
    return False


def event_to_target_key(rel_path, harvest_filter):
    """Map a mods-root relative event path to a normalized game target key."""
    text = normalize_key(rel_path)
    parts = text.split("/")
    if len(parts) < 2 or is_ignored_event(text):
        return None
    rest = parts[1:]
    _target, key, _reason = map_relative(rest, rest[-1], harvest_filter)
    return key


class AutoDeployCoordinator:
    def __init__(
        self,
        engine,
        on_change=None,
        debounce=1.0,
        max_wait=5.0,
        storm_limit=100,
        stability_wait=0.15,
        process_checker=None,
        stability_checker=None,
        enable_watcher=True,
    ):
        self.engine = engine
        self.on_change = on_change
        self.debounce = float(debounce)
        self.max_wait = float(max_wait)
        self.storm_limit = int(storm_limit)
        self.stability_wait = float(stability_wait)
        self.process_checker = process_checker or running_processes
        self.stability_checker = stability_checker
        self._lock = threading.RLock()
        self._pending = set()
        self._suppressed = set()
        self._paused = False
        self._running = False
        self._overflow = False
        self._tool_running = False
        self._direct_pid = None
        self._debounce_timer = None
        self._max_timer = None
        self._retry_timer = None
        self._watcher = None
        self._enable_watcher = enable_watcher
        self.last_result = None
        self.version = 0
        self._stopped = False
        self._load_pending()

    # ---------- state ----------

    @property
    def pending_count(self) -> int:
        with self._lock:
            return len(self._pending) if self._pending else (1 if self._overflow else 0)

    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def running(self) -> bool:
        return self._running

    def status(self) -> dict:
        return {
            "pending": self.pending_count,
            "running": self._running,
            "paused": self._paused,
            "overflow": self._overflow,
        }

    def _notify(self):
        if self.on_change is None:
            return
        try:
            self.on_change(self.status())
        except Exception:
            pass

    def _pending_path(self, engine=None) -> Path:
        engine = engine or self.engine
        return Path(engine.state_dir) / PENDING_FILE

    def _load_pending(self):
        engine = self.engine
        try:
            data = read_json(self._pending_path(engine), default=None)
        except ValueError:
            return
        if isinstance(data, dict) and isinstance(data.get("pending"), list):
            self._pending.update(normalize_key(item) for item in data["pending"])
            self._overflow = bool(data.get("overflow"))
            if self._overflow:
                self._paused = True

    def _save_pending(self, engine=None):
        engine = engine or self.engine
        try:
            if not self._pending and not self._overflow:
                remove_file(self._pending_path(engine))
                return
            atomic_write_json(self._pending_path(engine), {
                "pending": sorted(self._pending),
                "overflow": self._overflow,
            })
        except Exception:
            pass

    # ---------- lifecycle ----------

    def start(self):
        with self._lock:
            self._stopped = False
        if self._watcher is None and self._enable_watcher:
            self._watcher = DirectoryWatcher(self.engine.mods_dir, self.handle_events)
            self._watcher.start()
        if self._pending and not self._paused:
            self._schedule_debounce()

    def stop(self):
        with self._lock:
            self._stopped = True
            self._cancel_timers()
            self._save_pending(self.engine)
        if self._watcher is not None:
            self._watcher.stop()
            self._watcher = None

    def set_engine(self, engine):
        with self._lock:
            self.engine = engine

    def reset(self):
        with self._lock:
            self._cancel_timers()
            self._pending.clear()
            self._overflow = False
            self._paused = False
            self.last_result = None
            self._save_pending()
        self._notify()

    def notify_tool_session(self, running: bool):
        with self._lock:
            self._tool_running = bool(running)
            if not running and self._pending and not self._paused:
                self._schedule_debounce()
        if not running:
            self._notify()

    def notify_direct_launch(self, pid):
        with self._lock:
            self._direct_pid = int(pid) if pid else None
            if self._pending and not self._paused:
                self._schedule_retry()

    def suppress_keys(self, keys):
        with self._lock:
            self._suppressed.update(normalize_key(key) for key in keys or [])

    def clear_suppressed(self):
        with self._lock:
            self._suppressed.clear()

    # ---------- events ----------

    def handle_events(self, rel_paths, overflow=False):
        with self._lock:
            engine = self.engine
        hf = HarvestFilter.load(engine.harvest_filter_path)
        active = set(engine.active_mods)
        keys = set()
        with self._lock:
            if overflow:
                self._overflow = True
            for rel in rel_paths or []:
                text = str(rel).replace("\\", "/").strip("/")
                parts = text.split("/")
                if len(parts) < 2 or parts[0] not in active:
                    continue
                key = event_to_target_key(text, hf)
                if key and key not in self._suppressed:
                    keys.add(key)
            if keys:
                self._pending.update(keys)
            if keys or overflow:
                self._save_pending(engine)
                if not self._stopped and not self._paused:
                    self._schedule_debounce()
                    self._schedule_max_wait()
                self._notify()

    def _schedule_debounce(self):
        if self._debounce_timer is not None:
            self._debounce_timer.cancel()
        timer = threading.Timer(self.debounce, self._timer_flush, args=("debounce",))
        timer.daemon = True
        self._debounce_timer = timer
        timer.start()

    def _schedule_max_wait(self):
        if self._max_timer is not None:
            return
        timer = threading.Timer(self.max_wait, self._timer_flush, args=("max",))
        timer.daemon = True
        self._max_timer = timer
        timer.start()

    def _schedule_retry(self, delay=2.0):
        if self._retry_timer is not None:
            return
        timer = threading.Timer(float(delay), self._timer_flush, args=("retry",))
        timer.daemon = True
        self._retry_timer = timer
        timer.start()

    def _cancel_timers(self):
        for name in ("_debounce_timer", "_max_timer", "_retry_timer"):
            timer = getattr(self, name)
            if timer is not None:
                timer.cancel()
                setattr(self, name, None)

    def _timer_flush(self, kind="debounce"):
        with self._lock:
            if kind == "debounce":
                self._debounce_timer = None
            elif kind == "max":
                self._max_timer = None
            elif kind == "retry":
                self._retry_timer = None
            if self._stopped or self._running or self._paused:
                return
            if not self._pending and not self._overflow:
                return
        self.flush()

    # ---------- apply ----------

    def _gate_blocked(self) -> bool:
        if self._tool_running:
            return True
        if self._direct_pid and pid_running(self._direct_pid):
            return True
        try:
            return bool(self.process_checker())
        except Exception:
            return True

    def _is_stable(self, path) -> bool:
        if self.stability_checker is not None:
            try:
                return bool(self.stability_checker(path))
            except Exception:
                return False
        try:
            first = Path(path).stat()
        except OSError:
            return False
        if is_write_locked(path):
            return False
        if self.stability_wait > 0:
            time.sleep(self.stability_wait)
        try:
            second = Path(path).stat()
        except OSError:
            return False
        if (first.st_size, first.st_mtime_ns) != (second.st_size, second.st_mtime_ns):
            return False
        return not is_write_locked(path)

    def flush(self) -> bool:
        with self._lock:
            if self._stopped or self._running or self._paused:
                return False
            engine = self.engine
            keys = set(self._pending)
            overflow = self._overflow
            if not keys and not overflow:
                return False
            self._running = True
            self._cancel_timers()
            self._pending.clear()
            self._overflow = False
        try:
            if overflow or len(keys) > self.storm_limit:
                with self._lock:
                    self._paused = True
                    self._pending.update(keys)
                    self._overflow = overflow
                    self._save_pending(engine)
                return False
            if self._gate_blocked():
                with self._lock:
                    self._pending.update(keys)
                    self._schedule_retry()
                return False
            sources = []
            if keys and hasattr(engine, "desired_sources"):
                sources = engine.desired_sources(keys)
            if any(not self._is_stable(path) for path in sources):
                with self._lock:
                    self._pending.update(keys)
                    self._schedule_retry()
                return False
            with self._lock:
                if self._stopped:
                    self._pending.update(keys)
                    self._save_pending(engine)
                    return False
            result = engine.reconcile(sorted(keys))
            with self._lock:
                self.last_result = result
                self.version += 1
                conflicts = list(result.get("conflicts") or []) if isinstance(result, dict) else []
                if conflicts:
                    self._pending.update(conflicts)
                    self._paused = True
                self._save_pending(engine)
            return True
        except RuntimeError as exc:
            with self._lock:
                self._pending.update(keys)
                if "lock" in str(exc).lower() or "already running" in str(exc).lower():
                    self._schedule_retry()
                else:
                    self._paused = True
            return False
        except Exception:
            with self._lock:
                self._pending.update(keys)
                self._paused = True
                self._save_pending(engine)
            return False
        finally:
            with self._lock:
                self._running = False
                if self._pending and not self._paused and not self._stopped and self._retry_timer is None:
                    self._schedule_debounce()
            self._notify()

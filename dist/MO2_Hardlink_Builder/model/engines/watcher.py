"""Windows directory watcher (ReadDirectoryChangesW) and file lock probes."""

import ctypes
import os
import struct
import threading
from ctypes import wintypes
from pathlib import Path

FILE_LIST_DIRECTORY = 0x0001
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
FILE_SHARE_DELETE = 0x00000004
OPEN_EXISTING = 3
FILE_ATTRIBUTE_NORMAL = 0x80
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
GENERIC_READ = 0x80000000
NOTIFY_FILTER = 0x00000001 | 0x00000002 | 0x00000008 | 0x00000010
BUFFER_BYTES = 64 * 1024
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
_API = None


def _api():
    global _API
    if _API is None:
        if os.name != "nt":
            _API = False
            return False
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.restype = wintypes.HANDLE
        kernel32.CreateFileW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        ]
        kernel32.ReadDirectoryChangesW.restype = wintypes.BOOL
        kernel32.ReadDirectoryChangesW.argtypes = [
            wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, wintypes.BOOL,
            wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID, wintypes.LPVOID,
        ]
        kernel32.CancelIoEx.restype = wintypes.BOOL
        kernel32.CancelIoEx.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        _API = kernel32
    return _API


def _parse_buffer(buffer, length):
    events = []
    base = ctypes.addressof(buffer)
    offset = 0
    while offset + 12 <= length:
        next_offset, action, name_length = struct.unpack(
            "<III", ctypes.string_at(base + offset, 12)
        )
        name = ctypes.wstring_at(base + offset + 12, name_length // 2)
        events.append((name, action))
        if next_offset == 0:
            break
        offset += next_offset
    return events


def is_write_locked(path) -> bool:
    """True when an exclusive open fails with a sharing or lock violation."""
    if os.name != "nt":
        return False
    kernel32 = _api()
    handle = kernel32.CreateFileW(
        str(Path(path)), GENERIC_READ, 0, None, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, None
    )
    if handle == INVALID_HANDLE_VALUE or not handle:
        return ctypes.get_last_error() in (32, 33)
    kernel32.CloseHandle(handle)
    return False


class DirectoryWatcher:
    """Watch one directory tree with a single ReadDirectoryChangesW handle."""

    def __init__(self, root, on_events):
        self.root = str(Path(root))
        self.on_events = on_events
        self._stop = threading.Event()
        self._thread = None
        self._handle = None

    def start(self):
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="hardlink-watcher", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        kernel32 = _api()
        handle = self._handle
        if kernel32 and handle:
            try:
                kernel32.CancelIoEx(handle, None)
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def _run(self):
        kernel32 = _api()
        if not kernel32:
            self._stop.wait()
            return
        handle = kernel32.CreateFileW(
            self.root,
            FILE_LIST_DIRECTORY,
            FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
            None,
            OPEN_EXISTING,
            FILE_FLAG_BACKUP_SEMANTICS,
            None,
        )
        if handle == INVALID_HANDLE_VALUE or not handle:
            if not self._stop.is_set():
                self.on_events([], True)
            return
        self._handle = handle
        try:
            buffer = ctypes.create_string_buffer(BUFFER_BYTES)
            returned = wintypes.DWORD()
            while not self._stop.is_set():
                ok = kernel32.ReadDirectoryChangesW(
                    handle, buffer, BUFFER_BYTES, True, NOTIFY_FILTER,
                    ctypes.byref(returned), None, None,
                )
                if self._stop.is_set():
                    break
                if not ok:
                    err = ctypes.get_last_error()
                    if err == 995:  # ERROR_OPERATION_ABORTED
                        break
                    self.on_events([], True)
                    if err in (5, 32, 87):
                        break
                    continue
                if returned.value == 0:
                    self.on_events([], True)
                    continue
                events = _parse_buffer(buffer, returned.value)
                paths = [name for name, action in events if action in (1, 2, 3, 4, 5)]
                if paths:
                    self.on_events(paths, False)
        finally:
            self._handle = None
            kernel32.CloseHandle(handle)

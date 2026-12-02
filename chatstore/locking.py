"""Shared and exclusive locks on stable files, using the local OS."""

import os
from contextlib import contextmanager


class LockBusy(OSError):
    """A non-blocking lock could not be acquired."""


if os.name == "nt":
    import ctypes
    import msvcrt
    from ctypes import wintypes

    LOCKFILE_EXCLUSIVE_LOCK = 0x00000002

    class _Overlapped(ctypes.Structure):
        _fields_ = [
            ("Internal", ctypes.c_size_t),
            ("InternalHigh", ctypes.c_size_t),
            ("Offset", wintypes.DWORD),
            ("OffsetHigh", wintypes.DWORD),
            ("hEvent", wintypes.HANDLE),
        ]

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _lock_file = _kernel.LockFileEx
    _lock_file.argtypes = (
        wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
        wintypes.DWORD, ctypes.POINTER(_Overlapped),
    )
    _lock_file.restype = wintypes.BOOL

    _unlock_file = _kernel.UnlockFileEx
    _unlock_file.argtypes = (
        wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
        ctypes.POINTER(_Overlapped),
    )
    _unlock_file.restype = wintypes.BOOL

    @contextmanager
    def file_lock(path, exclusive=True, blocking=True):
        with path.open("a+b") as handle:
            descriptor = msvcrt.get_osfhandle(handle.fileno())
            region = _Overlapped()
            flags = LOCKFILE_EXCLUSIVE_LOCK if exclusive else 0
            if not blocking:
                flags |= 0x00000001  # LOCKFILE_FAIL_IMMEDIATELY
            # Lock byte zero on the synchronous handle, even if the file is empty.
            if not _lock_file(descriptor, flags, 0, 1, 0, ctypes.byref(region)):
                error = ctypes.get_last_error()
                if not blocking and error == 33:  # ERROR_LOCK_VIOLATION
                    raise LockBusy("lock is held") from None
                raise ctypes.WinError(error)
            try:
                yield
            finally:
                if not _unlock_file(descriptor, 0, 1, 0, ctypes.byref(region)):
                    raise ctypes.WinError(ctypes.get_last_error())
else:
    import fcntl

    @contextmanager
    def file_lock(path, exclusive=True, blocking=True):
        with path.open("a+b") as handle:
            mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
            if not blocking:
                mode |= fcntl.LOCK_NB
            try:
                fcntl.flock(handle, mode)
            except BlockingIOError as error:
                raise LockBusy("lock is held") from error
            yield

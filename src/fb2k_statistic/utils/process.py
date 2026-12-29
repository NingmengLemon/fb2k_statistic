"""Process liveness checks.

``os.kill(pid, 0)`` is not a liveness probe on Windows: CPython forwards the
signal to ``TerminateProcess``, so asking whether a process exists would kill
it. The Windows branch queries the process handle instead.
"""

from __future__ import annotations

import os
import sys


def is_process_alive(pid: int) -> bool | None:
    """Return whether a process is running, or ``None`` if it cannot be known."""
    if pid <= 0:
        return None
    if sys.platform == "win32":
        return _is_process_alive_windows(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _is_process_alive_windows(pid: int) -> bool | None:
    if sys.platform != "win32":
        return None
    import ctypes

    process_query_limited_information = 0x1000
    error_access_denied = 5
    still_active = 259

    kernel32 = ctypes.CDLL("kernel32.dll", use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    kernel32.GetExitCodeProcess.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]

    handle = kernel32.OpenProcess(process_query_limited_information, 0, pid)
    if not handle:
        # Access denied means the process exists but belongs to another user.
        return ctypes.get_last_error() == error_access_denied
    try:
        exit_code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return None
        return exit_code.value == still_active
    finally:
        kernel32.CloseHandle(handle)

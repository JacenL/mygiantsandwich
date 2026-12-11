"""Memory readings for the safety limits (bot and app), by direct calls only.

Nothing here lists processes: on 2026-12-10 a process stuck while exiting made
every process-table call on the Mac (ps, pgrep, ...) hang. These ask about one
known process id (``proc_pid_rusage``) or the system (``sysctl``).
"""
from __future__ import annotations

import ctypes
import os

_libproc = ctypes.CDLL("/usr/lib/libproc.dylib")
_libc = ctypes.CDLL("/usr/lib/libc.dylib")


class _RusageV2(ctypes.Structure):
    _fields_ = [("uuid", ctypes.c_uint8 * 16)] + [(n, ctypes.c_uint64) for n in (
        "user_time", "system_time", "pkg_idle_wkups", "interrupt_wkups", "pageins", "wired_size",
        "resident_size", "phys_footprint", "proc_start_abstime", "proc_exit_abstime", "child_user_time",
        "child_system_time", "child_pkg_idle_wkups", "child_interrupt_wkups", "child_pageins",
        "child_elapsed_abstime", "diskio_bytesread", "diskio_byteswritten")]


_RUSAGE_INFO_V2 = 2


def footprint_mb(pid: int | None = None) -> float | None:
    """A process's memory footprint in MB (what Activity Monitor shows, and what
    macOS judges when it runs short), or None if it cannot be read."""
    ru = _RusageV2()
    if _libproc.proc_pid_rusage(int(pid or os.getpid()), _RUSAGE_INFO_V2, ctypes.byref(ru)) != 0:
        return None
    return ru.phys_footprint / 1048576.0


def _sysctl_int(name: str) -> int | None:
    v = ctypes.c_int(0)
    size = ctypes.c_size_t(ctypes.sizeof(v))
    if _libc.sysctlbyname(name.encode(), ctypes.byref(v), ctypes.byref(size), None, 0) != 0:
        return None
    return int(v.value)


def free_memory_percent() -> int | None:
    """How much of the Mac's memory is available, 0-100 (kern.memorystatus_level)."""
    return _sysctl_int("kern.memorystatus_level")


class _SwapUsage(ctypes.Structure):
    _fields_ = [("total", ctypes.c_uint64), ("avail", ctypes.c_uint64), ("used", ctypes.c_uint64),
                ("pagesize", ctypes.c_uint32), ("encrypted", ctypes.c_bool)]


def swap_used_mb() -> float | None:
    s = _SwapUsage()
    size = ctypes.c_size_t(ctypes.sizeof(s))
    if _libc.sysctlbyname(b"vm.swapusage", ctypes.byref(s), ctypes.byref(size), None, 0) != 0:
        return None
    return s.used / 1048576.0


def mac_is_short_of_memory() -> str | None:
    """A reason not to start more work on this Mac right now, or None."""
    free = free_memory_percent()
    if free is not None and free < 10:
        return f"only {free}% of the Mac's memory is free"
    swap = swap_used_mb()
    if swap is not None and swap > 6000:
        return f"the Mac is using {swap / 1024:.1f} GB of swap"
    return None

"""macOS idle-sleep protection only while AudiobookQC is processing.

Uses Apple's public IOPMAssertionCreateWithName / IOPMAssertionRelease API.
An idle-system assertion does NOT keep the display illuminated and never
changes the user's macOS energy settings. It cannot prevent lid-close,
explicit sleep, low battery, or thermal emergency sleep.
"""
from __future__ import annotations

import ctypes
import logging
import sys

log = logging.getLogger(__name__)

# kCFStringEncodingUTF8; CoreFoundation makes an owned CFString.
_CF_UTF8 = 0x08000100
_TYPE = b"PreventUserIdleSystemSleep"
_REASON = b"AudiobookQC: audiobook narration verification"


def _is_macos() -> bool:
    return sys.platform == "darwin"


def _create_macos_assertion():
    """Create a process-owned idle-sleep assertion; fail if not activated."""
    cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    iokit = ctypes.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")

    cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p,
                                              ctypes.c_uint32]
    cf.CFStringCreateWithCString.restype = ctypes.c_void_p
    cf.CFRelease.argtypes = [ctypes.c_void_p]
    cf.CFRelease.restype = None
    iokit.IOPMAssertionCreateWithName.argtypes = [
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_uint32)]
    iokit.IOPMAssertionCreateWithName.restype = ctypes.c_int32
    iokit.IOPMAssertionRelease.argtypes = [ctypes.c_uint32]
    iokit.IOPMAssertionRelease.restype = ctypes.c_int32

    assertion_type = cf.CFStringCreateWithCString(None, _TYPE, _CF_UTF8)
    assertion_name = None
    try:
        assertion_name = cf.CFStringCreateWithCString(None, _REASON, _CF_UTF8)
        if not assertion_type or not assertion_name:
            raise OSError("CoreFoundation could not create power assertion strings")
        assertion_id = ctypes.c_uint32(0)
        code = iokit.IOPMAssertionCreateWithName(
            ctypes.c_void_p(assertion_type), 1,
            ctypes.c_void_p(assertion_name), ctypes.byref(assertion_id))
        if code != 0:
            raise OSError(f"IOKit returned {code} while activating idle-sleep protection")
        return iokit, assertion_id.value
    finally:
        if assertion_name:
            cf.CFRelease(ctypes.c_void_p(assertion_name))
        if assertion_type:
            cf.CFRelease(ctypes.c_void_p(assertion_type))


class MacIdleSleepGuard:
    """Idempotent per-worker hold; safe with pause/restart and repeated release."""

    def __init__(self):
        self._handle = None

    def acquire(self) -> bool:
        if not _is_macos():
            return False
        if self._handle is not None:
            return True
        try:
            self._handle = _create_macos_assertion()
        except Exception as exc:
            raise RuntimeError(
                "Не удалось отключить автоматический сон Mac на время проверки. "
                "Работа не запущена, чтобы не оставить ночной анализ без защиты. "
                f"Причина: {exc}") from exc
        return True

    def release(self) -> None:
        handle = self._handle
        self._handle = None
        if handle is None:
            return
        iokit, assertion_id = handle
        try:
            code = iokit.IOPMAssertionRelease(ctypes.c_uint32(assertion_id))
            if code != 0:
                log.warning("macOS power assertion release returned %s", code)
        except Exception:
            # Do not mask a processing failure or leave an ACTIVE worker stuck.
            log.exception("Failed to release macOS idle-sleep assertion")

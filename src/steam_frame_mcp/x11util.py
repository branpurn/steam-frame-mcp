"""Minimal X11 helpers via ctypes. Read-only property access and WM_DELETE_WINDOW."""

from __future__ import annotations

import ctypes
import ctypes.util
import threading
from typing import Any

from steam_frame_mcp.parsers import parse_xprop
from steam_frame_mcp.runtime import run_cmd, which

DISPLAY = ":0"
_X11_LOCK = threading.Lock()
_X11 = None
_X_ERROR_HANDLER = None


class XClientMessageEvent(ctypes.Structure):
    """ClientMessage layout matching Xlib on 64-bit (including ARM64)."""

    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("window", ctypes.c_ulong),
        ("message_type", ctypes.c_ulong),
        ("format", ctypes.c_int),
        ("data", ctypes.c_long * 5),
    ]


def xprop_root(*atoms: str) -> dict[str, Any]:
    binary = which("xprop")
    if not binary:
        return {}
    args = [binary, "-root", *atoms] if atoms else [binary, "-root"]
    proc = run_cmd(args, env={"DISPLAY": DISPLAY})
    if proc.returncode != 0:
        return {}
    return parse_xprop(proc.stdout)


def xprop_window(window_id: int) -> dict[str, Any]:
    binary = which("xprop")
    if not binary:
        return {}
    proc = run_cmd(
        [binary, "-id", str(window_id)],
        env={"DISPLAY": DISPLAY},
    )
    if proc.returncode != 0:
        return {}
    return parse_xprop(proc.stdout)


def configure_x11(x11: Any) -> Any:
    """Bind pointer-width argtypes so Display* is not truncated to 32-bit on ARM64."""
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XCloseDisplay.restype = ctypes.c_int
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    x11.XFlush.restype = ctypes.c_int
    x11.XFlush.argtypes = [ctypes.c_void_p]
    x11.XSync.restype = ctypes.c_int
    x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
    x11.XInternAtom.restype = ctypes.c_ulong
    x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    x11.XSendEvent.restype = ctypes.c_int
    x11.XSendEvent.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_int,
        ctypes.c_long,
        ctypes.c_void_p,
    ]
    x11.XSetErrorHandler.restype = ctypes.c_void_p
    x11.XSetErrorHandler.argtypes = [ctypes.c_void_p]
    return x11


def _ignore_x_error(_display: int | None, _event: int | None) -> int:
    return 0


def _load_x11() -> Any | None:
    global _X11, _X_ERROR_HANDLER
    if _X11 is not None:
        return _X11
    lib_name = ctypes.util.find_library("X11")
    if not lib_name:
        return None
    x11 = configure_x11(ctypes.cdll.LoadLibrary(lib_name))
    handler_type = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
    _X_ERROR_HANDLER = handler_type(_ignore_x_error)
    x11.XSetErrorHandler(_X_ERROR_HANDLER)
    _X11 = x11
    return x11


def send_wm_delete(window_id: int) -> bool:
    """Ask a window to close via WM_DELETE_WINDOW. Returns False if X11 is unavailable."""
    if window_id <= 0:
        return False
    with _X11_LOCK:
        try:
            x11 = _load_x11()
            if not x11:
                return False
            display = x11.XOpenDisplay(DISPLAY.encode("ascii"))
            if not display:
                return False
            try:
                wm_protocols = x11.XInternAtom(display, b"WM_PROTOCOLS", 0)
                wm_delete = x11.XInternAtom(display, b"WM_DELETE_WINDOW", 0)
                event = XClientMessageEvent()
                event.type = 33  # ClientMessage
                event.serial = 0
                event.send_event = 1
                event.display = display
                event.window = int(window_id)
                event.message_type = wm_protocols
                event.format = 32
                event.data[0] = wm_delete
                event.data[1] = 0  # CurrentTime
                event.data[2] = 0
                event.data[3] = 0
                event.data[4] = 0
                x11.XSendEvent(display, int(window_id), 0, 0, ctypes.byref(event))
                x11.XSync(display, 0)
                x11.XFlush(display)
                return True
            finally:
                x11.XCloseDisplay(display)
        except Exception:
            return False

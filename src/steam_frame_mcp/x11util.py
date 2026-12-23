"""Minimal X11 helpers via ctypes. Read-only property access and WM_DELETE_WINDOW."""

from __future__ import annotations

import ctypes
import ctypes.util
from typing import Any

from steam_frame_mcp.parsers import parse_xprop
from steam_frame_mcp.runtime import run_cmd, which

DISPLAY = ":0"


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


def send_wm_delete(window_id: int) -> bool:
    """Ask a window to close via WM_DELETE_WINDOW. Returns False if X11 is unavailable."""
    lib_name = ctypes.util.find_library("X11")
    if not lib_name:
        return False
    x11 = ctypes.cdll.LoadLibrary(lib_name)
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    display = x11.XOpenDisplay(DISPLAY.encode("ascii"))
    if not display:
        return False
    try:
        x11.XInternAtom.restype = ctypes.c_ulong
        x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        wm_protocols = x11.XInternAtom(display, b"WM_PROTOCOLS", 0)
        wm_delete = x11.XInternAtom(display, b"WM_DELETE_WINDOW", 0)

        class XClientMessageEvent(ctypes.Structure):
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

        event = XClientMessageEvent()
        event.type = 33  # ClientMessage
        event.serial = 0
        event.send_event = 1
        event.display = display
        event.window = window_id
        event.message_type = wm_protocols
        event.format = 32
        event.data[0] = wm_delete
        event.data[1] = 0
        event.data[2] = 0
        event.data[3] = 0
        event.data[4] = 0
        x11.XSendEvent.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_int,
            ctypes.c_long,
            ctypes.c_void_p,
        ]
        x11.XSendEvent(display, window_id, 0, 0, ctypes.byref(event))
        x11.XFlush(display)
        return True
    finally:
        x11.XCloseDisplay(display)

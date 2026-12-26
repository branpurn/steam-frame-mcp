"""Newline-delimited JSON-RPC client for frame-vr-daemon."""

from __future__ import annotations

import json
import os
import socket
from pathlib import Path
from typing import Any


class DaemonError(RuntimeError):
    pass


def default_socket_path() -> str:
    env = os.environ.get("STEAM_FRAME_MCP_VR_SOCK")
    if env:
        return env
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime:
        return str(Path(runtime) / "steam-frame-mcp-vr.sock")
    return "/tmp/steam-frame-mcp-vr.sock"


class DaemonClient:
    def __init__(self, socket_path: str | None = None, timeout_s: float = 3.0) -> None:
        self.socket_path = socket_path or default_socket_path()
        self.timeout_s = timeout_s
        self._next_id = 1

    def available(self) -> bool:
        return Path(self.socket_path).exists()

    def call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        timeout_s: float | None = None,
    ) -> Any:
        request = {
            "jsonrpc": "2.0",
            "id": self._next_id,
            "method": method,
            "params": params or {},
        }
        self._next_id += 1
        payload = json.dumps(request) + "\n"
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(self.timeout_s if timeout_s is None else timeout_s)
                sock.connect(self.socket_path)
                sock.sendall(payload.encode("utf-8"))
                chunks: list[bytes] = []
                while True:
                    data = sock.recv(4096)
                    if not data:
                        break
                    chunks.append(data)
                    if b"\n" in data:
                        break
        except OSError as exc:
            raise DaemonError(f"daemon socket error: {exc}") from exc
        raw = b"".join(chunks).decode("utf-8").strip()
        if not raw:
            raise DaemonError("empty daemon response")
        message = json.loads(raw.splitlines()[0])
        if "error" in message:
            err = message["error"]
            raise DaemonError(str(err.get("message", err)))
        return message.get("result")

    def ping(self) -> dict[str, Any]:
        result = self.call("ping")
        return result if isinstance(result, dict) else {"ok": False}

    def capture_headset_view(
        self, output_path: str | None = None, timeout_s: float | None = None
    ) -> Any:
        params: dict[str, Any] = {}
        if output_path:
            params["output_path"] = output_path
        return self.call("capture_headset_view", params, timeout_s=timeout_s)

    def capture_vr_screenshot(
        self,
        output_path: str | None = None,
        timeout_s: float | None = None,
        keep_stereo: bool = False,
    ) -> Any:
        params: dict[str, Any] = {"keep_stereo": bool(keep_stereo)}
        if output_path:
            params["output_path"] = output_path
        return self.call("capture_vr_screenshot", params, timeout_s=timeout_s)

    def spawn_3d_model(self, params: dict[str, Any] | None = None) -> Any:
        return self.call("spawn_3d_model", params)

    def update_3d_model(self, params: dict[str, Any] | None = None) -> Any:
        return self.call("update_3d_model", params)

    def remove_3d_model(self, model_id: str) -> Any:
        return self.call("remove_3d_model", {"id": model_id})

    def clear_3d_models(self) -> Any:
        return self.call("clear_3d_models")

    def show_toast(self, text: str, overlay_key: str | None = None) -> Any:
        params: dict[str, Any] = {"text": text}
        if overlay_key:
            params["overlay_key"] = overlay_key
        return self.call("show_toast", params)

    def trigger_haptic(self, hand: str = "auto", duration_us: int = 2500) -> Any:
        return self.call("trigger_haptic", {"hand": hand, "duration_us": int(duration_us)})

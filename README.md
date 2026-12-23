# Vanilla Steam Frame MCP v0.1.2

Lean, host-native MCP server plus a C++ OpenVR helper daemon for stock Valve Steam Frame
(SteamOS ARM64, SteamVR, Gamescope `PerAppId`). No containers, Flatpak, Distrobox, Docker,
or root required.

## Architecture

```
 MCP client
     |  stdio  or  streamable-http 127.0.0.1:8770
     v
 steam-frame-mcp  (Python FastMCP)
     |-- health / windows / capture / launch     host tools: xprop, gamescopectl, xwd, vrcmd
     |-- input_action                            frame-ei-input  -->  $XDG_RUNTIME_DIR/gamescope-0-ei
     |                                           (connect, act, disconnect)
     +-- spatial / cursor / drawings
              |
              v  Unix JSON-RPC  $XDG_RUNTIME_DIR/steam-frame-mcp-vr.sock
        frame-vr-daemon  (C++)
              |-- mock backend on CI / when /opt/steamvr is absent
              +-- OpenVR overlay app on device
                    poses, chaperone (+ .vrchap fallback), overlay transforms
                    3D cursor, callout cards, simple 3D objects
```

Stock Gamescope already floats a standard top-level X11 window on `DISPLAY=:0` as
`gamescope.gamescope-0.window.<id>`, where `<id>` is the Gamescope virtual connector id
(not the X11 window id). `list_windows` matches those live overlays by window title and
leaves `overlay_key` unset when no real overlay exists. This project never writes
`GAMESCOPE_*` or `STEAM_GAME` root properties.

MCP overlays set `VROverlayFlags_VisibleInDashboard` so they remain visible while the
SteamVR Dashboard is open, face the HMD with overlay `+Z` toward the viewer (`+X` right,
`+Y` up), and leave `VROverlayFlags_NoBackside` unset. Overlay alpha and color are set to
full brightness. Consecutive MCP drawings are treated as staging obstacles so they land
side by side. The 3D cursor prefers the native Valve Steam `left_ptr` Xcursor
(`/usr/share/icons/steam/cursors/left_ptr`, override with `SF_CURSOR_PATH`), draws a
Noto Sans `Grok` subtitle (`SF_CURSOR_LABEL`, empty disables it), parks beside spawned
callouts, and requests the Steam Frame `no_depth_test` / `no_depth_write` compositor
bits used by `system.pointer`. Callout cards use FreeType2 Noto Sans when available.

DashboardTab overlays (`valve.steam.gamepadui.main`, floated Gamescope windows) return
`WrongTransformType` from `GetOverlayTransformAbsolute`. The daemon always reads 3D poses
with `GetTransformForOverlayCoordinates(overlay, TrackingUniverseStanding, {0.5, 0.5})`.

## MCP tools

| Tool | Purpose |
| --- | --- |
| `health_check` | Daemon socket, SteamVR, Gamescope `PerAppId` (overlays, cmdline, journal), `gamescope-0-ei`, `DISPLAY=:0` |
| `get_spatial_state` | HMD, controllers, chaperone, overlays with 3D poses, Gamescope windows |
| `list_windows` | Read-only `GAMESCOPE_FOCUSABLE_WINDOWS` matched to live Gamescope overlay keys |
| `launch_floating_app` | Start a GUI command on `DISPLAY=:0` (Flatpak-aware); float the new overlay via `vrcmd --dock-overlay` |
| `close_window` | Close by tracked PID or X11 id (`WM_DELETE_WINDOW` / `SIGTERM`) |
| `capture_screen` | `gamescopectl screenshot` (polls for the async PNG), with `xwd` fallback |
| `input_action` | On-demand libei `move`, `move_abs`, `click`, `scroll`, `key`, `type_text` |
| `cursor_glide` / `cursor_hide` | Move or hide the free-floating 3D AI cursor |
| `draw_callout` / `draw_3d_object` / `clear_drawings` | Spatial callouts and primitives |

Callouts and objects use cursor-first staging by default: compute a nearby point in front of
the HMD that avoids existing panels and stays inside chaperone bounds, glide the 3D cursor
there, then spawn the overlay at the cursor.

## Build and test (any Linux VM)

```sh
cmake -S daemon -B daemon/build -DSF_MOCK_OPENVR=ON
cmake --build daemon/build
ctest --test-dir daemon/build --output-on-failure

python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/ruff check src tests scripts
.venv/bin/pytest -q
python3 scripts/scan_pii.py
```

`SF_MOCK_OPENVR` defaults to ON when `/opt/steamvr/bin/linuxarm64/libopenvr_api.so` is absent.
The real OpenVR translation unit is still compiled against vendored or host headers as a
readiness check.

## On-device install (Steam Frame, no sudo)

```sh
./scripts/install-on-frame.sh
```

This builds `frame-vr-daemon` and `frame-ei-input` with host `cmake`/`g++`, installs a user
venv, and enables user systemd units:

- `systemd/frame-vr-daemon.service`
- `systemd/steam-frame-mcp.service`

Manual run:

```sh
frame-vr-daemon
steam-frame-mcp --transport streamable-http --host 127.0.0.1 --port 8770
# or
steam-frame-mcp --transport stdio
```

## Verify on device

1. `systemctl --user status frame-vr-daemon steam-frame-mcp`
2. Call `health_check` and confirm the daemon socket, `DISPLAY=:0`, and `gamescope-0-ei`.
3. Call `get_spatial_state` and confirm overlay poses, including DashboardTab panels.
4. `launch_floating_app` with a simple GUI binary (or `firefox`) and confirm a
   `gamescope.gamescope-0.window.<id>` overlay appears **floated** in world space
   (`dock_location` defaults to `world`; `dashboard` leaves it docked).
5. `cursor_glide` with `auto_stage=true`, then `draw_callout`.
6. `input_action` with `dry_run=true`, then a real click; confirm no lingering virtual devices.

## Layout

- `daemon/` — C++ daemon, mock/real OpenVR backends, unit tests
- `ei/` — `frame-ei-input` libei helper
- `src/steam_frame_mcp/` — FastMCP server, parsers, spatial staging
- `scripts/install-on-frame.sh` — user-level on-device install
- `daemon/third_party/openvr/` — vendored OpenVR headers (Valve BSD license)

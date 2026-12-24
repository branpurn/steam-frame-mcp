# Vanilla Steam Frame MCP v0.1.9

Lean, host-native MCP server plus a C++ OpenVR helper daemon for stock Valve Steam Frame
(SteamOS ARM64, SteamVR, Gamescope `PerAppId`). No containers, Flatpak, Distrobox, Docker,
or root required.

## Architecture

```
 MCP client
     |  stdio  or  streamable-http 127.0.0.1:8770
     v
 steam-frame-mcp  (Python FastMCP)
     |-- health / windows / capture / fov / launch  host tools: xprop, gamescopectl, xwd, vrcmd, ffmpeg
     |-- input_action                            frame-ei-input  -->  $XDG_RUNTIME_DIR/gamescope-0-ei
     |                                           (connect, act, disconnect)
     +-- spatial / cursor / drawings / native 3D meshes
              |
              v  Unix JSON-RPC  $XDG_RUNTIME_DIR/steam-frame-mcp-vr.sock
        frame-vr-daemon  (C++)
              |-- mock backend on CI / when /opt/steamvr is absent
              +-- OpenVR overlay app on device
                    poses, chaperone (+ .vrchap fallback), overlay transforms
                    controller laser rays + overlay hits, 3D cursor, callouts
                    IVRMailbox_002 SceneGraph meshes in vrcompositor (no virtual devices)
                    IVRScreenshots::TakeStereoScreenshot mixed-reality FOV capture
                    tabletop surfaces, SceneGraph wireframe handles, 30–60 Hz rigid-body physics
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

`get_spatial_state` reports each hand as `controllers.left` / `controllers.right` with a
standing-universe laser ray (`origin`, `direction` along the OpenVR render-model `"tip"`
component `-Z`, matching SteamVR's native laser; falls back to the raw controller pose
`-Z` when `VRRenderModels` / `"tip"` is unavailable, with `tip_calibrated` true/false)
and the closest visible overlay hit from `IVROverlay::ComputeOverlayIntersection`
(`overlay_key`, `name`, 3D `point`, `distance_m`, surface `normal`, `(u, v)`). `hit` is
`null` when the laser points into empty space; `aim_point` is the hit or a 1 m point
along the ray. Spawned native meshes appear under `models`. Registered tabletops
appear under `surfaces`.

`spawn_3d_model` publishes a hardware-verified `IVRMailbox_002` SceneGraph update to
`vrcompositor_systemlayer`. The daemon owns overlay key `steam.frame.mcp.scenegraph`
(identity standing transform, shown with no texture) so `vrcompositor` treats the
graph as visible. Stock Valve render models (`unit_cube`, `unit_sphere`, …) pass
through; `.glb` / `.gltf` files convert to `.obj` + `.mtl` + `.tga` under
`~/.cache/steam-frame-mcp/models/` (Pillow is optional for JPEG textures). When
`color` is set, the rendermodel node also publishes Valve's `"tint"` property so
untextured meshes pick up the color instead of rendering fullbright. There are
no virtual tracked devices and no per-frame CPU copies.

`hmd.projection` carries Steam Frame FOV intrinsics: per-eye `GetProjectionRaw` tangent
bounds (`left`/`right`/`top`/`bottom`) plus `eye_to_head_x` (IPD offset) and screenshot
FOV degrees. Mock mode uses live Steam Frame values (`left≈-1.670`, IPD `x≈±0.03478 m`,
screenshot FOV `85°×85°`).

`capture_fov` grabs a mixed-reality compositor frame via OpenVR
`IVRScreenshots::TakeStereoScreenshot` (primary path, ~220 ms, 960×1080 **single-eye**
preview PNG — not the 16:9 HeadsetView crop — zero keep-warm and no `/dev/video99`
contention). `system.HeadsetView` is a strictly **visible-only** fallback
(`IVROverlay::GetOverlayImageData` when `visible == true` and non-blank — showing a
hidden overlay returns a stale cached frame). If both fail, it falls back to
`/dev/video99` (V4L2 loopback fed by `steamvr-v4l2cam`). Frames narrower than
`max_width` (default 1280) are not upscaled. The controller laser hit — or a 1.2 m
point along the ray when nothing virtual is hit — is projected into that frame using
the matching frustum: `vr_screenshot` uses a centered symmetric pinhole from
SteamVR's screenshot FOV (typically 85°×85° at 960×1080); HeadsetView / V4L2
use `GetProjectionRaw` plus a 16:9 crop. The 3D controller tip pose is unchanged.
When `annotate_laser` is on (or `measure_depth=true`), `capture_fov` optionally
keeps the side-by-side stereo PNG long enough to estimate metric depth at the
laser pixel via stereo disparity, then deletes the temp file. Raw captures with
`annotate_laser=false` stay unannotated. After a successful grab, `capture_fov`
fires Valve's OEM Steam screenshot shutter (`pw-play` / `paplay` on
`camera1.wav`) and a short controller haptic pulse. Both cues are on by default,
never block capture, and no-op if the player, wav, or OpenVR device is missing.
Mute with `set_capture_preferences`, `STEAM_FRAME_MCP_SHUTTER_SOUND`, or per-call
`shutter_sound=false`.

Resting a tracked controller on a tabletop (`y` 0.35–1.45 m, still ≥ 1.2 s)
registers a horizontal surface at controller height minus 3.5 cm. `mark_surface`
does the same on demand. New or edited surfaces show a SceneGraph wireframe
rectangle with four corner handles that fade after ~3 s, or stay while a trigger
drag resizes the rectangle. Opt-in rigid-body physics on `spawn_3d_model`
(`physics=true`) ticks at ~60 Hz: gravity, floor `y=0`, tabletop OBB bounce,
Chaperone play-area soft walls, and controller poke/toss. SceneGraph publishes
only when a body moves more than 0.5 mm / 0.5°, capped at 60 Hz. Grip (or
trigger ≥ 0.65, when not resizing a surface) within 0.14 m of a body's surface
grabs it; release throws with smoothed controller velocity. `grabbed_by` is
`"left"` / `"right"` / `null` on each model.

## MCP tools

| Tool | Purpose |
| --- | --- |
| `health_check` | Daemon socket, SteamVR, Gamescope `PerAppId` (overlays, cmdline, journal), `gamescope-0-ei`, `DISPLAY=:0` |
| `get_spatial_state` | HMD, left/right controller laser rays and overlay hits, chaperone, overlays, Gamescope windows, surfaces |
| `list_windows` | Read-only `GAMESCOPE_FOCUSABLE_WINDOWS` matched to live Gamescope overlay keys |
| `launch_floating_app` | Start a GUI command on `DISPLAY=:0` (Flatpak-aware); float the new overlay via `vrcmd --dock-overlay` |
| `close_window` | Close by tracked PID or X11 id (`WM_DELETE_WINDOW` / `SIGTERM`) |
| `capture_screen` | `gamescopectl screenshot` (polls for the async PNG), with `xwd` fallback |
| `capture_fov` | Mixed-reality FOV + laser (`IVRScreenshots` ~220 ms primary, visible HeadsetView, V4L2 fallback); 85° screenshot pinhole; optional stereo depth; OEM shutter + haptic |
| `input_action` | On-demand libei `move`, `move_abs`, `click`, `scroll`, `key`, `type_text` |
| `cursor_glide` / `cursor_hide` | Move or hide the free-floating 3D AI cursor |
| `draw_callout` / `draw_3d_object` / `clear_drawings` | Spatial callouts and primitives (clears native 3D models by default) |
| `set_capture_preferences` | Persist shutter sound / haptic (default on); override with `STEAM_FRAME_MCP_SHUTTER_SOUND` |
| `spawn_3d_model` / `remove_3d_model` | Native `vrcompositor` SceneGraph meshes (stock names, `.obj`, or `.glb`/`.gltf`); optional `physics` |
| `apply_impulse` / `set_object_physics` | Toss or enable rigid-body physics on a spawned mesh |
| `mark_surface` / `show_surface_outline` / `list_surfaces` / `remove_surface` | Register, outline, list, or delete tabletop surfaces |

Callouts and objects use cursor-first staging by default: compute a nearby point in front of
the HMD that avoids existing panels and stays inside chaperone bounds, glide the 3D cursor
there, then spawn the overlay at the cursor.

The OEM `Grok` cursor is the agent avatar. Mutating tools (`launch_floating_app`, `close_window`,
`input_action`, `draw_callout`, `draw_3d_object`, `spawn_3d_model`, `remove_3d_model`,
`clear_drawings`) auto-glide it to the relevant window or 3D target and park beside the panel,
with `move_cursor=false` as an opt-out. The Noto Sans subtitle pill can show a short
micro-status (`Grok · launching`, `Grok · clicking`, `Grok · drawing`, `Grok · spawning 3D`, …)
and falls back to `Grok` after settling. After ~5 s of inactivity the cursor overlay fades out
(`SF_CURSOR_IDLE_S`, `idle_timeout_s` on `cursor_glide`). Read-only tools never move or wake
the cursor.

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
6. `spawn_3d_model` with `unit_cube` (or a `.glb`) and confirm a native mesh in compositor space.
7. `input_action` with `dry_run=true`, then a real click; confirm no lingering virtual devices.
8. `capture_fov` and confirm a 960×1080 (or downscaled, never upscaled) mixed-reality PNG with a cyan/gold laser reticle. Primary path is `IVRScreenshots` (~220 ms). If that fails, a **visible** `system.HeadsetView` or V4L2 `/dev/video99` still returns a live frame.

## Layout

- `daemon/` — C++ daemon, mock/real OpenVR backends, unit tests
- `ei/` — `frame-ei-input` libei helper
- `src/steam_frame_mcp/` — FastMCP server, parsers, spatial staging, FOV projection
- `scripts/install-on-frame.sh` — user-level on-device install
- `daemon/third_party/openvr/` — vendored OpenVR headers (Valve BSD license)

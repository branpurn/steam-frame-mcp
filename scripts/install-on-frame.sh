#!/usr/bin/env bash
# Build and install steam-frame-mcp on a stock Steam Frame host. No sudo.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PREFIX="${HOME}/.local"
SHARE="${PREFIX}/share/steam-frame-mcp"
BIN="${PREFIX}/bin"
SYSTEMD_USER="${HOME}/.config/systemd/user"
BUILD_DIR="${ROOT}/daemon/build"

mkdir -p "${BIN}" "${SHARE}" "${SYSTEMD_USER}"

CMAKE_ARGS=(-S "${ROOT}/daemon" -B "${BUILD_DIR}" -DCMAKE_BUILD_TYPE=Release)
if [[ -x /opt/steamvr/bin/linuxarm64/libopenvr_api.so ]]; then
  CMAKE_ARGS+=(-DSF_MOCK_OPENVR=OFF)
else
  CMAKE_ARGS+=(-DSF_MOCK_OPENVR=ON)
fi

if command -v ninja >/dev/null 2>&1; then
  CMAKE_ARGS+=(-G Ninja)
fi

cmake "${CMAKE_ARGS[@]}"
cmake --build "${BUILD_DIR}"
install -m 0755 "${BUILD_DIR}/frame-vr-daemon" "${BIN}/frame-vr-daemon"
install -m 0755 "${BUILD_DIR}/frame-ei-input" "${BIN}/frame-ei-input"

python3 -m venv "${SHARE}/venv"
"${SHARE}/venv/bin/pip" install --upgrade pip
"${SHARE}/venv/bin/pip" install -e "${ROOT}"

install -m 0644 "${ROOT}/systemd/frame-vr-daemon.service" "${SYSTEMD_USER}/frame-vr-daemon.service"
install -m 0644 "${ROOT}/systemd/steam-frame-mcp.service" "${SYSTEMD_USER}/steam-frame-mcp.service"

systemctl --user daemon-reload
systemctl --user enable --now frame-vr-daemon.service steam-frame-mcp.service
systemctl --user restart frame-vr-daemon.service steam-frame-mcp.service

echo "Installed frame-vr-daemon, frame-ei-input, and steam-frame-mcp user services."
echo "Verify with: ${SHARE}/venv/bin/python -c 'from steam_frame_mcp.tools import health_check; print(health_check())'"

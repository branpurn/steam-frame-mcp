#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"

CXX="${CXX:-g++}" cmake -S daemon -B daemon/build -DSF_MOCK_OPENVR=ON -DSF_BUILD_TESTS=ON
cmake --build daemon/build
ctest --test-dir daemon/build --output-on-failure

if [[ ! -d .venv ]]; then
  python3 -m venv .venv
  .venv/bin/pip install -e ".[dev]"
fi
.venv/bin/ruff check src tests scripts
.venv/bin/pytest -q
python3 scripts/scan_pii.py
echo "verify.sh: all checks passed"

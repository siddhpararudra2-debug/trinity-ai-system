#!/usr/bin/env bash
# M17 — macOS portable bundle builder.
#
# Product decision: macOS bundle ships api/ + web/ (no native daemon,
# same as Linux). The native Trinity.exe daemon is Windows-only (WinHTTP,
# Qt6, MSVC toolchain), so this bundle deliberately ships WITHOUT it.
# Python engines (math, cad with OpenCascade, research, simulation,
# robotics) are fully live on macOS via the Python bridge.
#
# Reuses the same spec as the Linux/Windows bundle (trinity-api.spec),
# cross-platform via PyInstaller. The config path and src wholesale
# inclusion are the same on all three platforms.
#
# Run on a macOS CI runner with Xcode/CommandLineTools:
#   packaging/build_macos.sh [version]   # version defaults to 1.0.0
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(dirname "$HERE")"
VER="${1:-1.0.0}"
OUT="$ROOT/packaging/dist/TrinityAI-$VER-macos64"

echo "== [1/5] build env =="
python -m pip install --upgrade pip
python -m pip install -r "$ROOT/requirements.txt"
python -m pip install ".[cad,vision]"
python -m pip install "pyinstaller==6.22.3"

echo "== [2/5] api: PyInstaller onedir =="
cd "$ROOT/packaging"
rm -rf build/trinity-api dist/trinity-api
python -m PyInstaller --clean -y trinity-api.spec

echo "== [3/5] Verify kernel import ==="
python - <<'PY'
import OCP.STEPControl  # identity check: build env can import the kernel
print("OCP build-env identity check ok")
PY

echo "== [4/5] smoke test =="
python packaging/smoke_bundle.py --platform macos "$OUT"

echo "== [5/5] done =="
echo "macOS bundle written to $OUT"
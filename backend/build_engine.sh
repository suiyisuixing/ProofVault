#!/bin/bash
set -euo pipefail

backend="$(cd "$(dirname "$0")" && pwd)"
python="$backend/.venv/bin/python"
output="${PROOFVAULT_ENGINE_DIR:-$backend/dist}"
mkdir -p "$output"
output="$(cd "$output" && pwd)"
scratch="$(mktemp -d "$output/.freeze.XXXXXX")"
trap 'if [[ -d "$scratch/previous" && ! -e "$output/proofvault-engine" ]]; then
    mv "$scratch/previous" "$output/proofvault-engine"
  fi
  rm -rf "$scratch"' EXIT
export PYINSTALLER_CONFIG_DIR="$scratch/pyinstaller-cache"
cd "$backend"
"$python" -c 'import platform, sys; assert platform.system() == "Darwin" and platform.machine() == "arm64" and sys.version_info[:2] == (3, 13)'
metadata="$scratch/_build_info.json"
if [[ -n "${PROOFVAULT_BUILD_INFO_FILE:-}" ]]; then
  /bin/cp "$PROOFVAULT_BUILD_INFO_FILE" "$metadata"
else
  version="$("$python" -c 'from app.version import current_version; print(current_version())')"
  channel="$("$python" -c 'from app.version import current_release; print(current_release()[1])')"
  "$python" -m app.build_identity "$metadata" --version "$version" --channel "$channel"
fi
"$python" -m PyInstaller --noconfirm --clean --onedir --target-arch arm64 \
  --name proofvault-engine --distpath "$scratch/dist" --workpath "$scratch/work" --specpath "$scratch" \
  --hidden-import uvicorn.loops.asyncio --hidden-import uvicorn.protocols.http.h11_impl \
  --hidden-import uvicorn.lifespan.on --hidden-import uvicorn.logging \
  --exclude-module numpy --exclude-module scipy \
  --collect-data certifi --collect-data tzdata \
  --add-data "$backend/app/workspace/example_evidence:app/workspace/example_evidence" \
  --add-data "$metadata:app" \
  "$backend/run_server.py"

engine="$scratch/dist/proofvault-engine/proofvault-engine"
[[ "$(/usr/bin/lipo -archs "$engine")" == arm64 ]]
PROOFVAULT_DATA_DIR="$scratch/engine-test-data" "$engine" --help >/dev/null
if [[ -e "$output/proofvault-engine" ]]; then
  mv "$output/proofvault-engine" "$scratch/previous"
fi
mv "$scratch/dist/proofvault-engine" "$output/proofvault-engine"
printf 'Frozen engine: %s\n' "$output/proofvault-engine"

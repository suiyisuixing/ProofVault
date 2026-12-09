#!/bin/bash
set -euo pipefail

desktop="$(cd "$(dirname "$0")" && pwd)"
project="$(cd "$desktop/.." && pwd)"
assets="$project/assets"
release="${PROOFVAULT_RELEASE_DIR:-$project/release}"
python="$project/backend/.venv/bin/python"
version="${PROOFVAULT_VERSION:-1.0.0}"
app_name=ProofVault.app
pkg_name="ProofVault-${version}-Installer.pkg"
dmg_name="ProofVault-${version}-macOS-arm64.dmg"
artifacts=("$app_name" "$pkg_name" "$dmg_name" SHA256SUMS.txt)

if [[ ! -x "$python" ]] || ! "$python" -c 'import PyInstaller, dmgbuild'; then
    printf '%s\n' 'Install backend/requirements.txt and backend/requirements-build.txt in the arm64 Python 3.13 backend/.venv first.' >&2
    exit 1
fi
[[ "$(/usr/bin/uname -m)" == arm64 ]]
[[ -f "$project/frontend/dist/index.html" ]]
if [[ ! "$version" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]]; then
    printf '%s\n' 'PROOFVAULT_VERSION must be a three-part release version such as 1.0.1.' >&2
    exit 1
fi
mkdir -p "$release"
release="$(cd "$release" && pwd)"
stage="$(mktemp -d "$release/.stage.XXXXXX")"
publishing=0
published=()
cleanup() {
    status=$?
    if [[ $publishing == 1 ]]; then
        for artifact in "${published[@]}"; do
            rm -rf "$release/$artifact"
        done
        for artifact in "${artifacts[@]}"; do
            if [[ -e "$stage/previous/$artifact" ]]; then
                mv "$stage/previous/$artifact" "$release/$artifact"
            fi
        done
    fi
    rm -rf "$stage"
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

"$project/backend/build_engine.sh"
payload="$stage/payload"
app="$payload/$app_name"
main="$app/Contents/MacOS/ProofVault"
resources="$app/Contents/Resources"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Helpers" "$resources" "$stage/pkg-resources" "$stage/previous"
/usr/bin/swiftc -O -target arm64-apple-macos13.0 -swift-version 5 -parse-as-library \
    -module-cache-path "$stage/swift-modules" -o "$main" "$desktop/ProofVaultApp.swift" "$desktop/ExportFile.swift"
/usr/bin/swiftc -O -target arm64-apple-macos13.0 -swift-version 5 -parse-as-library \
    -module-cache-path "$stage/swift-modules" -o "$app/Contents/Helpers/proofvault-update" \
    "$desktop/ProofVaultUpdater.swift" "$desktop/AppReplacement.swift"
"$python" - "$desktop" "$assets" "$stage" "$app/Contents/Info.plist" "$version" <<'PY'
import plistlib
import sys
from pathlib import Path

desktop, assets, stage, info_path = map(Path, sys.argv[1:5])
version = sys.argv[5]
info = plistlib.loads((desktop / "Info.plist").read_bytes())
old_version = info["CFBundleShortVersionString"]
info["CFBundleShortVersionString"] = info["CFBundleVersion"] = version
info_path.write_bytes(plistlib.dumps(info))
template = (desktop / "InstallerDistribution.xml").read_text()
(stage / "Distribution.xml").write_text(template.replace(old_version, version))
for name in ("pkg-welcome.html", "pkg-conclusion.html"):
    resource = (assets / name).read_bytes()
    (stage / "pkg-resources" / name).write_bytes(resource.replace(old_version.encode(), version.encode()))
PY
/usr/bin/plutil -lint "$app/Contents/Info.plist"
/bin/cp "$assets/ProofVault.icns" "$resources/ProofVault.icns"
/usr/bin/ditto "$project/frontend/dist" "$resources/web"
/usr/bin/ditto "$project/backend/dist/proofvault-engine" "$resources/engine"

printf '%s\n' 'Signing arm64 executables and libraries'
while IFS= read -r -d '' binary; do
    if [[ "$(/usr/bin/file -b "$binary")" == *Mach-O* ]]; then
        [[ "$(/usr/bin/lipo -archs "$binary")" == arm64 ]]
        /usr/bin/codesign --force --sign - --timestamp=none "$binary"
    fi
done < <(/usr/bin/find "$app/Contents" -type f -print0)
while IFS= read -r -d '' framework; do
    /usr/bin/codesign --force --sign - --timestamp=none "$framework"
    /usr/bin/codesign --verify --deep --strict "$framework"
done < <(/usr/bin/find "$resources/engine" -depth -type d -name '*.framework' -print0)
/usr/bin/codesign --force --deep --sign - --timestamp=none "$app"
/usr/bin/codesign --verify --deep --strict --verbose=2 "$app"

component_plist="$stage/Components.plist"
/usr/bin/pkgbuild --analyze --root "$payload" "$component_plist"
"$python" - "$component_plist" "$app_name" <<'PY'
from pathlib import Path
import plistlib
import sys

path = Path(sys.argv[1])
components = plistlib.loads(path.read_bytes())
if [entry.get("RootRelativeBundlePath") for entry in components] != [sys.argv[2]]:
    raise SystemExit("Unexpected bundles in the PKG payload")
components[0]["BundleIsRelocatable"] = False
path.write_bytes(plistlib.dumps(components))
PY
/usr/bin/pkgbuild --root "$payload" --component-plist "$component_plist" \
    --identifier com.yuwei.proofvault.pkg --version "$version" --install-location /Applications \
    "$stage/ProofVault-component.pkg"
/usr/bin/productbuild --distribution "$stage/Distribution.xml" \
    --package-path "$stage" --resources "$stage/pkg-resources" "$stage/$pkg_name"

"$project/backend/.venv/bin/dmgbuild" -s "$desktop/dmg_settings.py" \
    -D "app=$app" -D "icon=$assets/ProofVault.icns" -D "background=$assets/dmg-background.png" \
    ProofVault "$stage/$dmg_name"
/usr/bin/hdiutil verify "$stage/$dmg_name"

mv "$app" "$stage/$app_name"
(
    cd "$stage"
    files=("$pkg_name" "$dmg_name" "$app_name/Contents/MacOS/ProofVault" \
        "$app_name/Contents/Resources/engine/proofvault-engine")
    for file in "${files[@]}"; do
        printf '# %s bytes  %s\n' "$(/usr/bin/stat -f %z "$file")" "$file"
    done
    /usr/bin/shasum -a 256 "${files[@]}"
) >"$stage/SHA256SUMS.txt"

publishing=1
for artifact in "${artifacts[@]}"; do
    if [[ -e "$release/$artifact" ]]; then
        mv "$release/$artifact" "$stage/previous/$artifact"
    fi
    published+=("$artifact")
    mv "$stage/$artifact" "$release/$artifact"
done
publishing=0
printf 'Release built in %s\n' "$release"

#!/bin/bash
set -euo pipefail

desktop="$(cd "$(dirname "$0")" && pwd)"
project="$(cd "$desktop/.." && pwd)"
assets="$project/assets"
python="$project/backend/.venv/bin/python"
version="${PROOFVAULT_VERSION:-1.2.1}"
app_name=ProofVault.app
pkg_name="ProofVault-${version}-Installer.pkg"
dmg_name="ProofVault-${version}-macOS-arm64.dmg"
build_app_only="${PROOFVAULT_BUILD_APP_ONLY:-0}"
dmg_mode="${PROOFVAULT_DMG_MODE:-dmgbuild}"
artifacts=("$app_name" "$pkg_name" "$dmg_name" SHA256SUMS.txt BUILD_INFO.json)

if [[ "$version" == "0.1" ]]; then
    channel=trial
    release="${PROOFVAULT_RELEASE_DIR:-$project/release/本地试用版-0.1}"
    artifacts=("$app_name" BUILD_INFO.json)
elif [[ "$version" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]]; then
    channel=stable
    release="${PROOFVAULT_RELEASE_DIR:-$project/release}"
else
    printf '%s\n' 'Use 0.1 for the local trial, or explicitly supply a three-part release version.' >&2
    exit 1
fi
if [[ "$build_app_only" == 1 ]]; then
    : "${PROOFVAULT_RELEASE_DIR:?Set PROOFVAULT_RELEASE_DIR to a fresh candidate directory}"
    artifacts=("$app_name" BUILD_INFO.json)
fi
if [[ ! -x "$python" ]] || ! "$python" -c 'import PyInstaller'; then
    printf '%s\n' 'Install backend/requirements.txt and backend/requirements-build.txt in the arm64 Python 3.13 backend/.venv first.' >&2
    exit 1
fi
if [[ "$channel" == stable && "$build_app_only" != 1 ]]; then
    case "$dmg_mode" in
        dmgbuild) "$python" -c 'import dmgbuild' ;;
        offline) "$python" -c 'import ds_store, mac_alias' ;;
        *) printf '%s\n' 'PROOFVAULT_DMG_MODE must be dmgbuild or offline.' >&2; exit 1 ;;
    esac
fi
[[ "$(/usr/bin/uname -m)" == arm64 ]]
mkdir -p "$release"
release="$(cd "$release" && pwd)"
if [[ "$build_app_only" == 1 && ( -e "$release/$app_name" || -e "$release/BUILD_INFO.json" ) ]]; then
    printf '%s\n' 'Candidate output already exists. Use a fresh directory.' >&2
    exit 1
fi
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

commit="${PROOFVAULT_BUILD_COMMIT:-$(git -C "$project" rev-parse --verify HEAD 2>/dev/null || true)}"
(
    cd "$project/backend"
    "$python" -m app.build_identity "$stage/BUILD_INFO.json" --version "$version" --channel "$channel" --commit "$commit"
)
# Compile the checked-out UI into this release's staging directory.
(
    cd "$project/frontend"
    npm run build -- --outDir "$stage/web"
)
PROOFVAULT_ENGINE_DIR="$stage/engine" PROOFVAULT_BUILD_INFO_FILE="$stage/BUILD_INFO.json" "$project/backend/build_engine.sh"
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
"$python" - "$desktop" "$assets" "$stage" "$app/Contents/Info.plist" "$version" "$channel" <<'PY'
import json
import plistlib
import sys
from pathlib import Path

desktop, assets, stage, info_path = map(Path, sys.argv[1:5])
version = sys.argv[5]
info = plistlib.loads((desktop / "Info.plist").read_bytes())
old_version = info["CFBundleShortVersionString"]
info["CFBundleShortVersionString"] = info["CFBundleVersion"] = version
info["ProofVaultReleaseChannel"] = sys.argv[6]
info["ProofVaultBuildID"] = json.loads((stage / "BUILD_INFO.json").read_text())["buildId"]
if sys.argv[6] == "trial":
    info["ProofVaultCrawl4AIPython"] = str(desktop.parent / "backend" / ".venv" / "bin" / "python")
info_path.write_bytes(plistlib.dumps(info))
if sys.argv[6] == "trial":
    sys.exit(0)
template = (desktop / "InstallerDistribution.xml").read_text()
(stage / "Distribution.xml").write_text(template.replace(old_version, version))
for name in ("pkg-welcome.html", "pkg-conclusion.html"):
    resource = (assets / name).read_bytes()
    (stage / "pkg-resources" / name).write_bytes(resource.replace(old_version.encode(), version.encode()))
PY
/usr/bin/plutil -lint "$app/Contents/Info.plist"
/bin/cp "$assets/ProofVault.icns" "$resources/ProofVault.icns"
/usr/bin/ditto "$stage/web" "$resources/web"
/usr/bin/ditto "$stage/engine/proofvault-engine" "$resources/engine"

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
(
cd "$project/backend"
"$python" - "$resources" "$main" "$stage/BUILD_INFO.json" <<'PYBUILD'
import hashlib
import json
import sys
from pathlib import Path

from app.build_identity import PROJECT, source_digest

resources, host, manifest = map(Path, sys.argv[1:])
web = resources / "web"
contents = resources.parent
files = [host, contents / "Info.plist", contents / "Helpers/proofvault-update",
         resources / "engine" / "proofvault-engine", *sorted(web.rglob("*"))]
metadata = json.loads(manifest.read_text())
if source_digest(PROJECT) != metadata["sourceSha256"]:
    raise SystemExit("Source files changed during the build. Build again from a fixed work tree.")
digests = {}
for path in files:
    if path.is_file():
        with path.open("rb") as stream:
            digests[path.relative_to(resources.parent).as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
metadata["artifactsSha256"] = digests
manifest.write_text(json.dumps(metadata, indent=2, sort_keys=True) + "\n")
PYBUILD
)

publish_artifacts() {
    publishing=1
    for artifact in "${artifacts[@]}"; do
        if [[ -e "$release/$artifact" ]]; then
            mv "$release/$artifact" "$stage/previous/$artifact"
        fi
        published+=("$artifact")
        mv "$stage/$artifact" "$release/$artifact"
    done
    publishing=0
}

if [[ "$channel" == trial || "$build_app_only" == 1 ]]; then
    mv "$app" "$stage/$app_name"
    publish_artifacts
    printf 'Local app and build record written to %s\n' "$release"
    exit 0
fi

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

if [[ "$dmg_mode" == offline ]]; then
    "$python" "$desktop/build_unmounted_dmg.py" "$app" "$stage/$dmg_name"
else
    "$project/backend/.venv/bin/dmgbuild" -s "$desktop/dmg_settings.py" \
        -D "app=$app" -D "icon=$assets/ProofVault.icns" -D "background=$assets/dmg-background.png" \
        ProofVault "$stage/$dmg_name"
fi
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

publish_artifacts
printf 'Release built in %s\n' "$release"

#!/bin/bash
set -euo pipefail

repo="suiyisuixing/ProofVault"
version="${1:-}"
if [[ $# -ne 1 || "$version" != "0.1" && ! "$version" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]]; then
    printf '%s\n' "Usage: $0 0.1" >&2
    exit 2
fi
export PROOFVAULT_RELEASE_CHANNEL=stable
tag="v$version"
project="$(cd "$(dirname "$0")/.." && pwd)"
cd "$project"
python="$project/backend/.venv/bin/python"
export PROOFVAULT_RELEASE_DIR="$project/release"
gh_cli="$(command -v gh)"
git_auth=(-c credential.helper= -c "credential.helper=!$gh_cli auth git-credential")

case "$(git remote get-url origin)" in
    "https://github.com/$repo"|"https://github.com/$repo.git"|"git@github.com:$repo.git") ;;
    *) printf '%s\n' "origin must point to $repo." >&2; exit 1 ;;
esac
if [[ -n "$(git status --porcelain)" ]]; then
    printf '%s\n' "Commit the source changes before creating a release." >&2
    exit 1
fi
revision="$(git rev-parse --verify HEAD)"
local_tag="$(git rev-parse --verify --quiet "refs/tags/$tag^{commit}" || true)"
remote_refs="$(git "${git_auth[@]}" ls-remote --tags origin "refs/tags/$tag" "refs/tags/$tag^{}")"
remote_tag="$(awk 'NR == 1 { target = $1 } $2 ~ /\^\{\}$/ { target = $1 } END { print target }' <<< "$remote_refs")"
for current in "$local_tag" "$remote_tag"; do
    if [[ -n "$current" && "$current" != "$revision" ]]; then
        printf '%s\n' "$tag already points to another commit." >&2
        exit 1
    fi
done

"$python" desktop/audit_release_source.py --tree "$revision"
(cd frontend && pnpm test)
(
    unset PROOFVAULT_VERSION PROOFVAULT_APP_BUNDLE
    cd backend
    "$python" -m pytest -q
)
PROOFVAULT_VERSION="$version" ./desktop/build_release.sh
PROOFVAULT_VERSION="$version" "$python" desktop/verify_release.py
[[ "$(git rev-parse --verify HEAD)" == "$revision" && -z "$(git status --porcelain)" ]]

if [[ -z "$local_tag" ]]; then
    git tag "$tag" "$revision"
fi
if [[ -z "$remote_tag" ]]; then
    git "${git_auth[@]}" push origin "refs/tags/$tag:refs/tags/$tag"
fi
installers=("release/ProofVault-${version}-macOS-arm64.dmg" "release/ProofVault-${version}-Installer.pkg")
manifest=release/SHA256SUMS.txt
build_info=release/BUILD_INFO.json
if draft="$("$gh_cli" release view "$tag" --repo "$repo" --json isDraft --jq .isDraft 2>/dev/null)"; then
    "$gh_cli" release upload "$tag" "${installers[@]}" --repo "$repo" --clobber
    "$gh_cli" release upload "$tag" "$manifest" "$build_info" --repo "$repo" --clobber
    if [[ "$draft" == true ]]; then
        "$gh_cli" release edit "$tag" --repo "$repo" --draft=false --latest
    fi
else
    "$gh_cli" release create "$tag" "${installers[@]}" "$manifest" "$build_info" --repo "$repo" \
        --verify-tag --latest --title "ProofVault $tag 正式版" --generate-notes
fi
"$gh_cli" release view "$tag" --repo "$repo" --json tagName,url,isDraft,assets

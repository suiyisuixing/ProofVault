import re
from urllib.parse import urlsplit

DEFAULT_GITHUB_UPDATE_REPO = "suiyisuixing/ProofVault"
COORDINATES = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


def normalize_update_repo(value: str) -> str:
    # Check C0, DEL and C1 before strip() or URL parsing can erase them.
    if any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in value):
        raise ValueError("GitHub 更新仓库格式无效")
    repo = value.strip()
    if not repo:
        return ""
    if "://" in repo:
        try:
            parts = urlsplit(repo)
        except ValueError:
            raise ValueError("GitHub 更新仓库须为 owner/repo 或 GitHub HTTPS 仓库地址") from None
        if (parts.scheme != "https" or parts.netloc.lower() != "github.com"
                or any(char in repo for char in ("?", "#", "@", "\\"))
                or repo != "".join(repo.split())):
            raise ValueError("GitHub 更新仓库须为 owner/repo 或 GitHub HTTPS 仓库地址")
        repo = parts.path.removeprefix("/").removesuffix("/")
    if (not COORDINATES.fullmatch(repo) or ".." in repo or len(repo) > 200
            or any(part in {".", "-"} for part in repo.split("/"))):
        raise ValueError("GitHub 更新仓库格式无效")
    if repo.lower().endswith(".git"):
        repo = repo[:-4]
    # Settings and update requests may each normalize the same value.
    # Never let a second validation pass select a different repository.
    if (repo.lower().endswith(".git") or not COORDINATES.fullmatch(repo)
            or repo.split("/")[-1] in {".", "-"}):
        raise ValueError("GitHub 更新仓库格式无效")
    return repo

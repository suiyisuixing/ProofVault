from typing import Literal, TypeAlias

from pydantic import field_validator

from app.schemas import WireModel
from app.updater.repo import normalize_update_repo

AssetKind: TypeAlias = Literal["", "dmg", "pkg"]
InstallMode: TypeAlias = Literal["self_replace", "pkg_installer"]
UpdateState: TypeAlias = Literal["idle", "checking", "up_to_date", "available", "downloading",
                           "downloaded", "installing", "error"]


class CheckUpdate(WireModel):
    repo: str = ""

    @field_validator("repo")
    @classmethod
    def normalized(cls, repo: str) -> str:
        return normalize_update_repo(repo)


class UpdaterStatus(WireModel):
    release_channel: Literal["trial"] | None = None
    current_version: str
    latest_version: str
    release_tag: str = ""
    update_available: bool = False
    repo: str = ""
    auto_update_check: bool = False
    auto_update_download: bool = False
    state: UpdateState = "idle"
    progress: int = 0
    downloaded_bytes: int = 0
    total_bytes: int = 0
    asset_name: str = ""
    asset_kind: AssetKind = ""
    release_url: str = ""
    release_notes: str = ""
    published_at: str = ""
    last_checked_at: str = ""
    downloaded_path: str = ""
    sha256_verified: bool = False
    can_self_replace: bool = False
    install_mode: InstallMode = "pkg_installer"
    message: str = ""
    error: str = ""


class InstallResult(WireModel):
    ok: Literal[True] = True
    mode: InstallMode
    target_path: str
    should_quit_app: bool
    message: str


class UpdateError(ValueError):
    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status

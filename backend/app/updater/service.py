import hashlib
import hmac
import os
import stat
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event, RLock, Thread
from time import monotonic

import httpx

from app.audit.store import Redactor
from app.config import Settings, SettingsStore
from app.filesystem import exclusive_file_lock, open_regular_file
from app.local_time import local_stamp, system_zone
from app.schemas import SettingsPatch
from app.updater.github import CHECKSUM_NAME, MAX_ASSET_BYTES, Github, Release, ReleaseAsset, chunks
from app.updater.install import NativeInstaller
from app.updater.models import InstallResult, UpdateError, UpdaterStatus
from app.updater.repo import DEFAULT_GITHUB_UPDATE_REPO
from app.version import ReleaseChannel, parse_version

CHECK_INTERVAL = timedelta(hours=6)
BUSY = {"checking", "downloading", "installing"}
MANUAL_ONLY = "非官方仓库仅支持手动检查和下载。请独立核实发布者身份和安装包来源。"


def official_repo(repo: str) -> bool:
    # Settings and CheckUpdate already normalize URLs to owner/repository.
    return repo.casefold() == DEFAULT_GITHUB_UPDATE_REPO.casefold()


@dataclass(frozen=True)
class DownloadPlan:
    repo: str
    tag: str
    version: str
    asset: ReleaseAsset
    manifest: ReleaseAsset


def secure_directory(path: Path) -> Path:
    path.mkdir(mode=0o700, exist_ok=True)
    if path.is_symlink() or not path.is_dir():
        raise UpdateError("更新缓存目录无效")
    return path


def matches_checksum(path: Path, digest: str, size: int) -> bool:
    try:
        fd = open_regular_file(path, os.O_RDONLY)
        with os.fdopen(fd, "rb") as file:
            metadata = os.fstat(file.fileno())
            if not stat.S_ISREG(metadata.st_mode) or not 0 < metadata.st_size <= MAX_ASSET_BYTES:
                return False
            if size and metadata.st_size != size:
                return False
            return hmac.compare_digest(hashlib.file_digest(file, "sha256").hexdigest(), digest)
    except OSError:
        return False


class Updater:
    def __init__(
        self, settings: SettingsStore, version: str, *, release_channel: ReleaseChannel = "stable",
        app_bundle: Path | None = None,
        parent_pid: int | None = None, transport: httpx.BaseTransport | None = None,
        clock: Callable[[], datetime] | None = None,
    ):
        self.settings = settings
        self.version = version
        self.release_channel = release_channel
        self.native = NativeInstaller(app_bundle, parent_pid, settings.path.parent)
        self.transport = transport
        zone = system_zone()
        self.clock = clock or (lambda: datetime.now(zone))
        self.lock = RLock()
        self.stopping = Event()
        self.status = self.idle("")
        self.plan: DownloadPlan | None = None
        self.digest = ""
        self.generation = 0
        self.schedule_repo = ""
        self.next_check: datetime | None = None
        self.replacement = None

    def idle(self, repo: str) -> UpdaterStatus:
        message = "可检查 GitHub 最新版本" if repo else "请在设置中填写 GitHub 仓库后检查更新"
        if repo and not official_repo(repo):
            message = MANUAL_ONLY
        if self.release_channel == "trial":
            message = f"本地试用版 {self.version}，公开版本更新已暂停，版本调整由你确认。"
        return UpdaterStatus(
            release_channel="trial" if self.release_channel == "trial" else None,
            current_version=self.version, latest_version=self.version, repo=repo,
            message=message,
        )

    def configure(self) -> Settings:
        """Read the persisted settings under the state lock and discard stale release plans."""
        config = self.settings.read()
        if self.status.repo.casefold() != config.github_update_repo.casefold():
            self.generation += 1
            self.status = self.idle(config.github_update_repo)
            self.plan = None
            self.digest = ""
        self.status.repo = config.github_update_repo
        official = official_repo(config.github_update_repo)
        self.status.auto_update_check = official and config.auto_update_check
        self.status.auto_update_download = official and config.auto_update_download
        self.status.can_self_replace = official and self.release_channel != "trial" and self.native.can_replace
        self.status.install_mode = (
            "self_replace" if self.status.can_self_replace and self.status.asset_kind == "dmg" else "pkg_installer"
        )
        return config

    def read(self) -> UpdaterStatus:
        with self.lock:
            self.configure()
            if self.replacement is not None and self.replacement.poll() is not None:
                self.replacement = None
                if self.status.state == "installing":
                    self.status.state = "downloaded"
                    self.status.message = "上次替换流程已退出，可重新安装"
            return self.status.model_copy()

    def due(self, now: datetime) -> bool:
        if self.release_channel == "trial":
            return False
        with self.lock:
            config = self.configure()
            repo = config.github_update_repo.casefold() if self.status.auto_update_check else ""
            if repo != self.schedule_repo:
                self.schedule_repo = repo
                self.next_check = None
            if not repo or self.status.state in BUSY:
                return False
            now = now.astimezone(UTC)
            if self.next_check is not None and now < self.next_check:
                return False
            self.next_check = now + CHECK_INTERVAL
            return True

    def valid_operation(self, generation: int) -> bool:
        self.configure()
        return not self.stopping.is_set() and self.generation == generation

    def require_public_updates(self) -> None:
        if self.release_channel == "trial":
            raise UpdateError(self.status.message)

    def check(self, repo: str = "", *, automatic: bool = False) -> UpdaterStatus:
        with self.lock:
            if automatic and self.release_channel == "trial":
                return self.read()
            self.require_public_updates()
            if repo:
                self.settings.update(SettingsPatch(github_update_repo=repo))
            config = self.configure()
            if not config.github_update_repo:
                if automatic:
                    return self.status.model_copy()
                raise UpdateError("请先配置 GitHub 更新仓库（格式：owner/repo）", 422)
            if (automatic and not self.status.auto_update_check) or self.status.state in BUSY:
                return self.status.model_copy()
            generation = self.generation
            self.next_check = self.clock().astimezone(UTC) + CHECK_INTERVAL
            self.schedule_repo = config.github_update_repo.casefold() if self.status.auto_update_check else ""
            self.plan, self.digest = None, ""
            self.status = self.idle(config.github_update_repo)
            self.status.state = "checking"
            self.status.message = "正在检查 GitHub Releases"
        github = Github(config, self.transport)
        try:
            release = github.latest(config.github_update_repo)
            current_key = parse_version(self.version)[1]
            # The official numbering restarted at 0.1. A stale "latest" response
            # must not offer a previously published 1.x build as an upgrade.
            if (official_repo(config.github_update_repo) and current_key[0][0] == 0
                    and (1, 0, 0) <= release.key[0] <= (1, 2, 3)):
                raise UpdateError("已忽略重新编号前的历史版本，请稍后重新检查")
            newer = release.key > current_key
            plan = self.select_assets(release, config.github_update_repo) if newer else None
            verified, digest = False, ""
            if plan:
                path = self.cache_path(plan)
                if path.exists():
                    digest = github.checksum(plan.manifest, plan.asset.name)
                    verified = matches_checksum(path, digest, plan.asset.size)
        except (UpdateError, OSError) as error:
            self.fail(generation, str(error) if isinstance(error, UpdateError) else "无法读取本地更新缓存",
                      checked=True)
            return self.read()

        with self.lock:
            if not self.valid_operation(generation):
                return self.status.model_copy()
            self.plan, self.digest = plan, digest
            public = Redactor(config)
            self.status.latest_version = release.version
            self.status.release_tag = release.tag
            self.status.release_url = release.web_url
            self.status.release_notes = public.text(release.notes)
            self.status.published_at = public.text(release.published_at)
            self.status.last_checked_at = local_stamp(self.clock())
            self.status.update_available = newer
            if not self.status.update_available:
                self.status.state = "up_to_date"
                self.status.message = "当前已是最新版本"
            elif plan is None:
                self.status.state = "error"
                self.status.error = "最新 Release 缺少匹配的安装包或 SHA256SUMS.txt"
                self.status.message = self.status.error
            else:
                self.status.asset_name = plan.asset.name
                self.status.asset_kind = Path(plan.asset.name).suffix[1:]
                self.status.total_bytes = plan.asset.size
                self.status.state = "available"
                self.status.message = "发现可下载的新版本" if official_repo(plan.repo) else MANUAL_ONLY
                if verified:
                    self.downloaded(path)
                elif self.status.auto_update_check and self.status.auto_update_download:
                    self.start_download(plan, config, generation)
            self.configure()
            return self.status.model_copy()

    def select_assets(self, release: Release, repo: str) -> DownloadPlan | None:
        manifest = release.assets.get(CHECKSUM_NAME)
        dmg = release.assets.get(f"ProofVault-{release.version}-macOS-arm64.dmg")
        pkg = release.assets.get(f"ProofVault-{release.version}-Installer.pkg")
        asset = (dmg or pkg) if official_repo(repo) and self.native.can_replace else (pkg or dmg)
        return DownloadPlan(repo, release.tag, release.version, asset, manifest) if asset and manifest else None

    def cache_path(self, plan: DownloadPlan) -> Path:
        root = secure_directory(self.settings.path.parent / "updates")
        # Keep the official cache path stable across upgrades. Forks cannot share it.
        if not official_repo(plan.repo):
            namespace = hashlib.sha256(plan.repo.casefold().encode()).hexdigest()
            root = secure_directory(root / f"manual-{namespace}")
        directory = secure_directory(root / plan.tag)
        return directory / plan.asset.name

    def download(self) -> UpdaterStatus:
        with self.lock:
            self.require_public_updates()
            self.configure()
            if self.status.state in BUSY:
                return self.status.model_copy()
            need_check = self.plan is None
        if need_check:
            self.check()
        with self.lock:
            config = self.configure()
            if self.status.state in BUSY:
                return self.status.model_copy()
            if self.plan is None:
                raise UpdateError(self.status.error or "当前没有可下载的新版本")
            path = self.cache_path(self.plan)
            if self.digest and matches_checksum(path, self.digest, self.plan.asset.size):
                self.downloaded(path)
            else:
                self.start_download(self.plan, config, self.generation)
            return self.status.model_copy()

    def start_download(self, plan: DownloadPlan, config: Settings, generation: int) -> None:
        self.status.state = "downloading"
        self.status.message = "正在下载并核验 GitHub 安装包"
        self.status.error = ""
        self.status.progress = self.status.downloaded_bytes = 0
        self.status.total_bytes = plan.asset.size
        self.status.sha256_verified = False
        self.status.downloaded_path = ""
        Thread(target=self.download_file, args=(plan, config, generation), daemon=True,
               name="proofvault-update-download").start()

    def download_file(self, plan: DownloadPlan, config: Settings, generation: int) -> None:
        github = Github(config, self.transport)
        try:
            final = self.cache_path(plan)
            part = final.with_name(final.name + ".part")
            with exclusive_file_lock(final.parent / f".{final.name}.lock"):
                part.unlink(missing_ok=True)
                try:
                    with self.lock:
                        if not self.valid_operation(generation):
                            return
                    digest = github.checksum(plan.manifest, plan.asset.name)
                    if not matches_checksum(final, digest, plan.asset.size):
                        self.write_part(github, plan, part, digest, generation)
                    with self.lock:
                        if not self.valid_operation(generation):
                            return
                        if part.exists():
                            part.replace(final)
                        self.digest = digest
                        self.downloaded(final)
                finally:
                    part.unlink(missing_ok=True)
        except (UpdateError, OSError) as error:
            self.fail(generation, str(error) if isinstance(error, UpdateError) else "无法写入更新安装包")

    def write_part(self, github: Github, plan: DownloadPlan, target: Path, expected: str, generation: int) -> None:
        digest = hashlib.sha256()
        count = 0
        with github.asset(plan.asset) as response:
            length = response.headers.get("content-length", "")
            identity = response.headers.get("content-encoding", "").lower() in {"", "identity"}
            advertised = int(length) if identity and length.isascii() and length.isdigit() and len(length) <= 10 else 0
            total = plan.asset.size or advertised
            if total > MAX_ASSET_BYTES:
                raise UpdateError("安装包超过大小上限")
            fd = open_regular_file(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
            with os.fdopen(fd, "wb") as file:
                for chunk in chunks(response, total or MAX_ASSET_BYTES, monotonic() + 1800):
                    digest.update(chunk)
                    file.write(chunk)
                    count += len(chunk)
                    with self.lock:
                        if not self.valid_operation(generation):
                            return
                        self.status.downloaded_bytes = count
                        self.status.total_bytes = total
                        self.status.progress = min(99, count * 100 // total) if total else 0
                file.flush()
                os.fsync(file.fileno())
        if not count or (total and count != total) or not hmac.compare_digest(digest.hexdigest(), expected):
            raise UpdateError("安装包 SHA-256 校验失败，已丢弃未校验文件")

    def downloaded(self, path: Path) -> None:
        size = path.stat().st_size
        self.status.state = "downloaded"
        self.status.progress = 100
        self.status.downloaded_bytes = self.status.total_bytes = size
        self.status.downloaded_path = str(path)
        self.status.sha256_verified = True
        self.status.message = (
            "安装包已通过 SHA-256 校验" if official_repo(self.status.repo)
            else f"文件与该仓库的 SHA-256 清单一致。{MANUAL_ONLY}"
        )
        self.status.error = ""

    def fail(self, generation: int, message: str, *, checked: bool = False) -> None:
        with self.lock:
            if self.valid_operation(generation):
                self.status.state = "error"
                self.status.error = self.status.message = message
                self.status.sha256_verified = False
                self.status.downloaded_path = ""
                if checked:
                    self.status.last_checked_at = local_stamp(self.clock())

    def install(self) -> InstallResult:
        with self.lock:
            self.require_public_updates()
            config = self.configure()
            if not official_repo(config.github_update_repo) or (self.plan and not official_repo(self.plan.repo)):
                raise UpdateError(MANUAL_ONLY)
            if self.status.state != "downloaded" or not self.status.sha256_verified or not self.digest or not self.plan:
                raise UpdateError("请先下载并校验安装包")
            plan, generation, expected = self.plan, self.generation, self.digest
            path = self.cache_path(plan)
            self.status.state = "installing"
            self.status.message = "正在复核并准备安装"
        try:
            with exclusive_file_lock(path.parent / f".{path.name}.lock"):
                if not matches_checksum(path, expected, plan.asset.size):
                    raise UpdateError("安装包 SHA-256 二次复核失败，请重新下载")
                # The checksum may take time. Re-read settings and serialize launch with changes.
                with self.lock, exclusive_file_lock(self.settings.lock_path):
                    if not self.valid_operation(generation) or self.plan is not plan or not official_repo(self.status.repo):
                        raise UpdateError("更新来源已变化，请重新检查")
                    outcome, worker = self.native.install(path, plan.version)
        except (UpdateError, OSError) as error:
            message = str(error) if isinstance(error, UpdateError) else "无法准备 macOS 安装"
            self.fail(generation, message)
            raise UpdateError(message) from None
        with self.lock:
            if self.valid_operation(generation):
                self.status.message = outcome.message
                self.replacement = worker
                if not outcome.should_quit_app:
                    self.status.state = "downloaded"
        return outcome

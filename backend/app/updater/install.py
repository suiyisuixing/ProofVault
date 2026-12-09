import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from time import sleep

from app.updater.models import InstallResult, UpdateError
from app.version import app_bundle_version

BUNDLE_ID = "com.yuwei.proofvault"
HELPER = Path("Contents/Helpers/proofvault-update")
QUARANTINE = "com.apple.quarantine"


def bundle_identifier(bundle: Path) -> str:
    with (bundle / "Contents" / "Info.plist").open("rb") as source:
        info = plistlib.load(source)
    if not isinstance(info, dict) or info.get("CFBundleExecutable") != "ProofVault":
        raise ValueError("ProofVault App 主程序标识无效")
    return info.get("CFBundleIdentifier", "")


def checked_command(args: list, message: str, *, timeout: int = 60) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(args, check=True, capture_output=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        raise UpdateError(message) from None


def team_identifier(bundle: Path) -> str:
    result = checked_command(["/usr/bin/codesign", "-d", "--verbose=4", bundle], "无法读取应用签名身份")
    match = re.search(rb"^TeamIdentifier=(\S+)$", result.stderr, re.M)
    return match[1].decode("ascii") if match and match[1] != b"not" else ""


def verify_bundle(candidate: Path, current: Path, version: str) -> None:
    if candidate.is_symlink() or not candidate.is_dir():
        raise UpdateError("DMG 缺少正常的 ProofVault.app")
    checked_command(["/usr/bin/codesign", "--verify", "--deep", "--strict", candidate],
                    "新版 ProofVault.app 未通过 codesign 严格签名校验")
    try:
        if bundle_identifier(candidate) != BUNDLE_ID or app_bundle_version(candidate) != version:
            raise ValueError
    except (ValueError, OSError, plistlib.InvalidFileException):
        raise UpdateError("DMG 中的 App 标识或版本与 Release 不匹配") from None
    current_team = team_identifier(current)
    if current_team and team_identifier(candidate) != current_team:
        raise UpdateError("新版 App 签名的开发团队与已安装版本不一致")

    # Ad-hoc builds have no developer identity. Keep the system's launch protection for them.
    if not current_team:
        return
    try:
        checked_command(["/usr/bin/xattr", "-p", QUARANTINE, candidate], "无法读取新版 App 的隔离属性", timeout=10)
    except UpdateError:
        return
    checked_command(["/usr/sbin/spctl", "--assess", "--type", "execute", candidate],
                    "新版 App 未通过 Gatekeeper 评估", timeout=30)
    checked_command(["/usr/bin/xattr", "-d", QUARANTINE, candidate], "无法清理新版 App 的暂存隔离属性", timeout=10)


class NativeInstaller:
    def __init__(self, app_bundle: Path | None, parent_pid: int | None, data_dir: Path):
        self.bundle = app_bundle.absolute() if app_bundle is not None else None
        self.parent_pid = parent_pid
        self.data_dir = data_dir

    @property
    def can_replace(self) -> bool:
        path = self.bundle
        if (sys.platform != "darwin" or path is None or path.suffix != ".app" or path.is_symlink()
                or not os.access(path.parent, os.W_OK | os.X_OK) or not os.access(path / HELPER, os.X_OK)):
            return False
        try:
            return bundle_identifier(path) == BUNDLE_ID
        except (OSError, ValueError, plistlib.InvalidFileException):
            return False

    def install(self, asset: Path, version: str) -> tuple[InstallResult, subprocess.Popen | None]:
        bundle = self.bundle
        if sys.platform != "darwin":
            raise UpdateError("安装更新需要 macOS")
        if asset.suffix == ".dmg" and bundle is not None and self.can_replace:
            worker = self.prepare_replacement(bundle, asset, version)
            return InstallResult(
                mode="self_replace", target_path=str(bundle), should_quit_app=True,
                message="新版本已通过 SHA-256 与签名核验，正在自动替换并重启 ProofVault…",
            ), worker

        checked_command(["/usr/bin/open", asset], "无法打开已校验的 macOS 安装包")
        message = "已打开 macOS 安装向导" if asset.suffix == ".pkg" else "已挂载校验通过的 DMG，可拖入 Applications"
        return InstallResult(
            mode="pkg_installer", target_path="/Applications/ProofVault.app",
            should_quit_app=False, message=message,
        ), None

    def prepare_replacement(self, bundle: Path, image: Path, version: str) -> subprocess.Popen:
        original = bundle.stat(follow_symlinks=False)
        stage = Path(tempfile.mkdtemp(prefix=".proofvault-update-", dir=bundle.parent))
        candidate = stage / "ProofVault.app"
        try:
            self.extract(image, candidate)
            verify_bundle(candidate, bundle, version)
            backup_slot = stage / f".{bundle.name}.backup"
            candidate.rename(backup_slot)
            tool = stage / "proofvault-update"
            shutil.copy2(bundle / HELPER, tool)
            checked_command(["/usr/bin/codesign", "--verify", "--strict", tool], "更新助手签名无效")
            command = [
                tool, bundle, backup_slot, str(self.parent_pid or 0), str(os.getpid()),
                str(original.st_dev), str(original.st_ino), self.data_dir,
            ]
            return subprocess.Popen(command, cwd=stage, stdin=subprocess.DEVNULL, start_new_session=True)
        except (OSError, UpdateError):
            if not (stage / "mounted").is_mount():
                shutil.rmtree(stage, ignore_errors=True)
            raise

    @staticmethod
    def extract(image: Path, candidate: Path) -> None:
        # Use a unique, private read-only mount; do not open Finder during staging.
        mount = candidate.parent / "mounted"
        mount.mkdir()
        checked_command(
            ["/usr/bin/hdiutil", "attach", "-readonly", "-nobrowse", "-noautoopen", "-mountpoint", mount, image],
            "无法以只读方式挂载更新镜像",
        )
        try:
            bundle = mount / "ProofVault.app"
            if not bundle.is_dir() or bundle.is_symlink():
                raise UpdateError("DMG 缺少正常的 ProofVault.app")
            checked_command(["/usr/bin/ditto", bundle, candidate], "无法暂存新版 ProofVault.app")
        finally:
            for attempt in range(3):
                try:
                    checked_command(["/usr/bin/hdiutil", "detach", mount], "无法卸载更新镜像")
                    break
                except UpdateError:
                    if attempt == 2:
                        raise
                    sleep(0.2)
        mount.rmdir()

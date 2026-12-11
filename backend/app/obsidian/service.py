import json
import logging
import os
import re
from pathlib import Path
from urllib.parse import quote, urlencode

from pydantic import Field, field_validator

from app.archives.models import DailyDetail
from app.archives.service import Archives, ArchiveScope
from app.filesystem import exclusive_file_lock, open_regular_file, write_text_atomically
from app.local_time import local_stamp, validate_day
from app.schemas import DEFAULT_SECTIONS, GenerationOptions, WireModel, safe_subfolder

LOGGER = logging.getLogger(__name__)
INDEX = "00_ProofVault知识库总索引.md"
MARKER = "---\ngenerated_by: ProofVault\n"
AWARD_NOTE_VERSION = "award_evidence_version: 1"
MAX_SYNC_DAYS = 366
FOLDERS = {"papers": "论文迭代", "awards": "比赛获奖", "github": "GitHub开源"}
SUFFIXES = {"papers": "论文更新", "awards": "比赛获奖", "github": "GitHub开源"}


class SyncRequest(WireModel):
    vault_path: str | None = None
    subfolder: str | None = None
    dates: list[str] | None = Field(default=None, max_length=MAX_SYNC_DAYS)

    @field_validator("vault_path")
    @classmethod
    def path(cls, value: str | None) -> str | None:
        return GenerationOptions.vault_path(value) if value is not None else None

    @field_validator("subfolder")
    @classmethod
    def relative_path(cls, value: str | None) -> str | None:
        return safe_subfolder(value) if value is not None else None

    @field_validator("dates")
    @classmethod
    def days(cls, values: list[str] | None) -> list[str] | None:
        return sorted({validate_day(value) for value in values}, reverse=True) if values is not None else None


class SyncResult(WireModel):
    ok: bool = True
    vault_path: str
    target_dir: str
    synced_files_count: int
    index_note_path: str
    obsidian_uri: str
    synced_at: str


class ObsidianStatus(WireModel):
    enabled: bool
    vault_path: str
    subfolder: str
    vault_exists: bool = False
    synced_files_count: int = 0
    last_synced_at: str = ""
    obsidian_uri: str = ""


def uri(path: Path) -> str:
    return "obsidian://open?" + urlencode({"path": str(path)}, quote_via=quote)


def real_vault(text: str) -> Path:
    path = Path(text)
    if not path.is_absolute():
        raise ValueError("请选择存在的 Obsidian 知识库绝对路径")
    resolved = path.resolve(strict=True)
    if not resolved.is_dir():
        raise ValueError("Obsidian 知识库路径必须为文件夹")
    return resolved


def directory(base: Path, relative: Path, *, create: bool = False) -> Path:
    path = base
    for part in relative.parts:
        path /= part
        if path.is_symlink():
            raise ValueError("Obsidian 同步路径包含符号链接")
        if create:
            path.mkdir(mode=0o700, exist_ok=True)
        if path.exists() and not path.is_dir():
            raise ValueError("Obsidian 目标路径包含非文件夹条目")
    return path


def managed_header(path: Path) -> str:
    if path.is_dir():
        return ""
    try:
        fd = open_regular_file(path, os.O_RDONLY)
    except FileNotFoundError:
        return ""
    with os.fdopen(fd, "rb") as stream:
        content = stream.read(512).decode("utf-8", errors="replace").replace("\r\n", "\n")
    return content if content.startswith(MARKER) else ""


def write_note(target: Path, text: str) -> None:
    if target.is_symlink() or (target.exists() and not managed_header(target)):
        raise ValueError("同步目标与现有非 ProofVault 笔记冲突")
    write_text_atomically(target, text)


def note_text(detail: DailyDetail, section: str) -> str:
    regions = {item.region for item in detail.articles}
    region = next(iter(regions)) if len(regions) == 1 else "all"
    rows = [
        MARKER.rstrip(), f"date: {detail.date}", f"region: {region}", f"language: {detail.archive_language}",
        "sections: " + json.dumps(detail.archive_sections), f"item_count: {detail.project_count}", "tags: [ProofVault]",
    ]
    if section == "awards":
        rows.append(AWARD_NOTE_VERSION)
    rows.extend(("---", ""))
    return "\n".join(rows) + "\n" + detail.markdown


def generated_notes(target: Path) -> list[tuple[str, str, Path]]:
    notes = []
    daily = directory(target, Path("每日内容"))
    if daily.is_dir():
        for month in daily.iterdir():
            if month.is_dir() and not month.is_symlink() and re.fullmatch(r"\d{4}-\d{2}", month.name):
                for note in month.glob("????-??-??.md"):
                    if not note.is_symlink() and note.stem.startswith(month.name) and managed_header(note):
                        notes.append((note.stem, "每日内容", note))
    for section, folder in FOLDERS.items():
        folder_path = directory(target, Path(folder))
        if folder_path.is_dir():
            for note in folder_path.glob(f"????-??-??_{SUFFIXES[section]}.md"):
                if not note.is_symlink() and managed_header(note):
                    notes.append((note.name[:10], folder, note))
    return sorted(notes, key=lambda item: (item[0], item[1]), reverse=True)


class Obsidian:
    def __init__(self, archives: Archives):
        self.archives = archives

    def status(self) -> ObsidianStatus:
        config = self.archives.settings.read()
        status = ObsidianStatus(enabled=config.obsidian_enabled, vault_path=config.obsidian_vault_path,
                                subfolder=config.obsidian_subfolder)
        try:
            root = real_vault(status.vault_path)
            status.vault_exists = True
            target = directory(root, Path(status.subfolder))
            index = target / INDEX
            status.obsidian_uri = uri(index if index.is_file() and not index.is_symlink() else root)
            if target.is_dir():
                status.synced_files_count = len(generated_notes(target))
                if header := managed_header(index):
                    status.synced_files_count += 1
                    if match := re.search(r'^synced_at: "([^"]+)"$', header, re.M):
                        status.last_synced_at = match[1]
        except (ValueError, OSError, RuntimeError):
            pass
        return status

    def sync(self, payload: SyncRequest) -> SyncResult:
        config = self.archives.settings.read()
        root = real_vault(payload.vault_path or config.obsidian_vault_path)
        if not os.access(root, os.W_OK | os.X_OK):
            raise ValueError("Obsidian 知识库不可写")
        subfolder = payload.subfolder or config.obsidian_subfolder
        days = payload.dates if payload.dates is not None else self.archives.dates()
        with exclusive_file_lock(self.archives.data_dir / ".obsidian.lock"):
            target = directory(root, Path(subfolder), create=True)
            index = target / INDEX
            selection = {day: ("all", *DEFAULT_SECTIONS) for day in days}
            awards_folder = directory(target, Path(FOLDERS["awards"]))
            for path in awards_folder.glob(f"????-??-??_{SUFFIXES['awards']}.md"):
                day = path.name[:10]
                if day in selection or path.is_symlink() or not (header := managed_header(path)):
                    continue
                if AWARD_NOTE_VERSION not in header.splitlines():
                    try:
                        selection[validate_day(day)] = ("awards",)
                    except ValueError:
                        continue
            pending = []
            obsolete = []
            for day, sections in selection.items():
                for section in sections:
                    if section == "all":
                        parent, filename = Path("每日内容", day[:7]), f"{day}.md"
                    else:
                        parent, filename = Path(FOLDERS[section]), f"{day}_{SUFFIXES[section]}.md"
                    detail = self.archives.get(day, section, strict=True)
                    if detail is not None:
                        folder = directory(target, parent, create=True)
                        pending.append((folder / filename, note_text(detail, section)))
                    elif section != "all":
                        path = directory(target, parent) / filename
                        if not path.is_symlink() and managed_header(path):
                            batches = self.archives.batches(day)
                            if batches and not self.archives.select(batches, ArchiveScope(section=section))[1]:
                                obsolete.append(path)
            for path in [index, *(item[0] for item in pending)]:
                if path.is_symlink() or (path.exists() and not managed_header(path)):
                    raise ValueError("同步目标与现有非 ProofVault 笔记冲突")
            for path, text in pending:
                write_note(path, text)
            for path in obsolete:
                if not path.is_symlink() and managed_header(path):
                    path.unlink(missing_ok=True)
            now = local_stamp(self.archives.audit.clock())
            lines = [MARKER.rstrip(), "synced_at: " + json.dumps(now), "tags: [ProofVault]", "---", "",
                     "# ProofVault 知识库总索引", ""]
            last_day = ""
            for day, label, path in generated_notes(target):
                if day != last_day:
                    lines.extend(("", f"## {day}", ""))
                    last_day = day
                relative = path.relative_to(root).with_suffix("").as_posix()
                lines.append(f"- [[{relative}|{label}]]")
            write_note(index, "\n".join(lines) + "\n")
        return SyncResult(vault_path=str(root), target_dir=str(target), synced_files_count=len(pending) + 1,
                          index_note_path=str(index), obsidian_uri=uri(index), synced_at=now)

    def auto_sync(self, days: list[str]) -> None:
        config = self.archives.settings.read()
        if days and config.obsidian_enabled and config.obsidian_vault_path:
            try:
                self.sync(SyncRequest(dates=days if len(days) <= MAX_SYNC_DAYS else None))
            except (ValueError, OSError, RuntimeError) as error:
                LOGGER.warning("Obsidian 同步暂未完成（%s）", type(error).__name__)

import hashlib
import ipaddress
import json
import re
from collections import defaultdict
from collections.abc import Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import SplitResult, urlsplit

from app.analytics.award_state import assess_vitality
from app.config import get_data_dir
from app.filesystem import exclusive_file_lock, write_bytes_atomically, write_json_atomically
from app.metric_grounding import bound_measurement, named_in
from app.schemas import IntelligenceRecord, MetricEvidence, MetricItem, SourceEvidence

HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", re.I | re.ASCII)
REPO_PART = re.compile(r"[a-z0-9_][a-z0-9._-]*", re.I | re.ASCII)
PLACEHOLDER_DOMAINS = ("example.com", "example.net", "example.org")
LOCAL_SUFFIXES = (".example", ".invalid", ".test", ".localhost", ".local")
SENTENCE_BOUNDARY = re.compile(r"(?<=[。！？!?])|(?<=\.)\s+(?=\D)")
UNVERIFIED_NOTE = re.compile(
    r"[^：:]{0,45}(?:非(?:公告|报道|论文)正文|未经(?:核实|证实|验证)|虚构(?:数据|示例)|"
    r"(?:示例|演示)数据|仅供演示|(?:unverified|fabricated|synthetic|illustrative) (?:example|data))"
    r"[^：:]{0,24}[：:]", re.I,
)


class ProvenanceError(ValueError):
    """The record or snapshot does not meet the evidence contract."""


def normalize_text(value: str) -> str:
    return " ".join(value.split())


def assertion_text(text: str) -> str:
    """Keep the original layout for award tables and omit explicitly labelled examples."""
    verified = []
    for line in text.splitlines():
        start = 0
        for boundary in SENTENCE_BOUNDARY.finditer(line):
            if UNVERIFIED_NOTE.match(line, start, boundary.start()):
                break
            start = boundary.end()
        else:
            if not UNVERIFIED_NOTE.match(line, start):
                start = len(line)
        verified.append(line[:start])
    return "\n".join(verified)


def validate_source_url(url: str) -> SplitResult:
    if not url or "\\" in url or any(char.isspace() or ord(char) < 32 for char in url):
        raise ProvenanceError("URL 须为完整的 HTTP(S) 网址")
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").removesuffix(".")
        port = parts.port
    except ValueError:
        raise ProvenanceError("URL 的主机名或端口无效") from None
    if (
        parts.scheme not in {"http", "https"}
        or not host
        or "@" in parts.netloc
        or port == 0
    ):
        raise ProvenanceError("URL 须为不含账号信息的完整 HTTP(S) 网址")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        try:
            host = host.encode("idna").decode("ascii").lower()
        except UnicodeError:
            raise ProvenanceError("URL 的主机名无效") from None
        if "." not in host or not all(HOST_LABEL.fullmatch(part) for part in host.split(".")):
            raise ProvenanceError("URL 的主机名无效")
        if host.endswith(LOCAL_SUFFIXES) or any(
            host == domain or host.endswith("." + domain) for domain in PLACEHOLDER_DOMAINS
        ):
            raise ProvenanceError("URL 使用了占位或本地保留域名")
    return parts


def repo_identity(url: str) -> tuple[str, str, str] | None:
    """Return provider and repository coordinates for a site or metadata URL."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower().removeprefix("www.").removesuffix(".")
    if parts.scheme not in {"http", "https"} or parts.port not in {None, 80, 443}:
        return None
    segments = parts.path.strip("/").split("/")
    if host == "api.github.com" and segments[:1] == ["repos"]:
        host, segments = "github.com", segments[1:]
    if host == "gitee.com" and segments[:3] == ["api", "v5", "repos"]:
        segments = segments[3:]
    if host not in {"github.com", "gitee.com"} or len(segments) != 2:
        return None
    owner, name = segments
    name = name.removesuffix(".git")
    if REPO_PART.fullmatch(owner) and REPO_PART.fullmatch(name):
        return host, owner, name
    return None


def parse_timestamp(value: str) -> datetime:
    if "T" not in value and " " not in value:
        raise ValueError("时间须包含日期和时刻")
    parsed = datetime.fromisoformat(value)
    return parsed.replace(tzinfo=parsed.tzinfo or UTC).astimezone(UTC)


def iso_utc(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def compute_post_award_vitality(
    award_year_or_date: str | int | date | datetime | None,
    last_commit_iso: str,
    *,
    now: datetime | None = None,
    repository_verified: bool = False,
) -> bool:
    return assess_vitality(
        repository_found=repository_verified, repository_verified=repository_verified,
        award_date=str(award_year_or_date or ""), last_activity_at=last_commit_iso,
        observed_at=now or datetime.now(UTC),
    ) == "confirmed_post_award_active"


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class SnapshotStore:
    def __init__(self, data_dir: Path):
        self.data_dir = data_dir

    @staticmethod
    def path_for(url: str, *, raw: bool = False) -> str:
        digest = sha256_text(url)
        directory = "audit_snapshots" if raw else "snapshots"
        return f"{directory}/{digest}.json"

    def read_captures(self, url: str, *, raw: bool = False) -> list[str]:
        try:
            data = json.loads((self.data_dir / self.path_for(url, raw=raw)).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except (ValueError, OSError):
            raise ProvenanceError("本地快照无法读取") from None
        if not isinstance(data, list) or any(not isinstance(item, str) for item in data):
            raise ProvenanceError("本地快照格式无效")
        return data

    def save_snapshot(self, url: str, raw_text: str, *, raw: bool = False) -> str:
        validate_source_url(url)
        if not raw_text.strip():
            raise ProvenanceError("快照正文不得为空")
        relative_path = self.path_for(url, raw=raw)
        path = self.data_dir / relative_path
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with exclusive_file_lock(path.parent / ".snapshots.lock"):
            captures = self.read_captures(url, raw=raw)
            changed = captures[-1:] != [raw_text] if raw else raw_text not in captures
            if changed:
                # Keep older revisions so refreshing a shared URL never destroys its evidence.
                write_json_atomically(path, [*captures, raw_text])
        return relative_path

    def save_blob(self, body: bytes) -> str:
        if not body or len(body) > 20 * 1024 * 1024:
            raise ProvenanceError("原始附件或网页为空，或超出 20 MiB 快照上限")
        digest = hashlib.sha256(body).hexdigest()
        path = self._blob_path(digest)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with exclusive_file_lock(path.parent / ".snapshots.lock"):
            if self.read_blob(digest) is None:
                write_bytes_atomically(path, body)
        return digest

    def _blob_path(self, digest: str) -> Path:
        if not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise ProvenanceError("原始快照 SHA-256 无效")
        root = self.data_dir / "snapshots"
        folder = root / "raw"
        path = folder / f"{digest}.bin"
        if any(candidate.is_symlink() for candidate in (root, folder, path)):
            raise ProvenanceError("原始快照路径包含符号链接")
        return path

    def read_blob(self, digest: str) -> bytes | None:
        path = self._blob_path(digest)
        try:
            if path.stat().st_size > 20 * 1024 * 1024:
                raise ProvenanceError("原始快照超出有效大小")
            body = path.read_bytes()
        except FileNotFoundError:
            return None
        if hashlib.sha256(body).hexdigest() != digest:
            raise ProvenanceError("原始快照的 SHA-256 不一致")
        return body


def save_snapshot(url: str, raw_text: str) -> str:
    return SnapshotStore(get_data_dir()).save_snapshot(url, raw_text)


def metric_occurs(value: str, text: str) -> bool:
    value = normalize_text(value)
    if not value:
        return False
    pattern = re.escape(value)
    if re.match(r"^[+−-]?(?:\d|\.\d)", value):
        pattern = r"(?<![\d.+−-])(?<!\d,)" + pattern
    if value[-1].isdigit():
        pattern += r"(?!\d|[.,]\d)"
    return re.search(pattern, text) is not None



def metric_can_infer_subject(record: IntelligenceRecord, index: int) -> bool:
    source = record.sources[index]
    return index == 0 or named_in(record.name, source.title) or (
        bool(source.url == record.github.url) and source.domain in {"github.com", "gitee.com"}
    )


def metric_evidence(
    record: IntelligenceRecord, metric: MetricItem, text: str, *, quote: str = "",
) -> MetricEvidence | None:
    index = metric.ref_idx
    if not 0 <= index < len(record.sources):
        return None
    original = assertion_text(text)
    candidate = bound_measurement(
        metric.label, metric.value, original, record.name,
        allow_implicit=metric_can_infer_subject(record, index), quote=quote,
    )
    if candidate is None:
        return None
    previous = metric.evidence
    return MetricEvidence(
        status="matched", origin="public_source", subject=record.name, polarity="affirmative",
        metric=candidate.metric, condition=candidate.condition, quote=candidate.quote,
        anchor=f"快照文本第 {candidate.line} 行",
        checked_at=previous.checked_at if previous and previous.quote == candidate.quote else iso_utc(datetime.now(UTC)),
        reason="同一断言的主体、指标、数值、单位和报告条件与快照一致",
    )

def matching_source_texts(
    source: SourceEvidence, snapshots: SnapshotStore, captures: Mapping[str, str] | None = None,
    *, label: str = "source",
) -> list[str]:
    try:
        validate_source_url(source.url)
        parse_timestamp(source.fetched_at)
    except (ValueError, OverflowError) as error:
        raise ProvenanceError(f"{label} 的 URL 或 fetchedAt 无效（{error}）") from None
    if not 200 <= source.http_code < 300 or not re.match(rf"^{source.http_code}\s+\S", source.status):
        raise ProvenanceError(f"{label} 缺少与 HTTP 状态码一致的成功抓取状态")
    if not 10 <= len(source.quote.strip()) <= 600:
        raise ProvenanceError(f"{label}.quote 须为 10 至 600 字符的原文")
    if source.snapshot_path != snapshots.path_for(source.url):
        raise ProvenanceError(f"{label}.snapshotPath 与 URL 的 SHA-256 不符")
    if source.raw_sha256 and snapshots.read_blob(source.raw_sha256) is None:
        raise ProvenanceError(f"{label} 的原始快照缺失")
    texts = [captures[source.url]] if captures is not None and source.url in captures else (
        snapshots.read_captures(source.url)
    )
    quote = normalize_text(source.quote)
    matching = [text for text in texts if quote in normalize_text(text)]
    if not matching:
        raise ProvenanceError(f"{label}.quote 在本地快照中未找到")
    return matching


def validate_record(
    record: IntelligenceRecord,
    snapshots: SnapshotStore,
    captures: Mapping[str, str] | None = None,
) -> None:
    if not record.sources:
        raise ProvenanceError("sources 至少需要 1 条已核验来源")

    metrics_by_source: dict[int, list[tuple[int, MetricItem]]] = defaultdict(list)
    for idx, metric in enumerate(record.metrics):
        if not 0 <= metric.ref_idx < len(record.sources):
            raise ProvenanceError(f"metrics[{idx}].refIdx 越界")
        metrics_by_source[metric.ref_idx].append((idx, metric))

    verified_repos = set()
    for idx, source in enumerate(record.sources):
        label = f"sources[{idx}]"
        matching = matching_source_texts(source, snapshots, captures, label=label)
        for metric_idx, metric in metrics_by_source[idx]:
            matching = [text for text in matching if metric_occurs(metric.value, normalize_text(text)) and (
                not metric.evidence or metric_evidence(record, metric, text, quote=metric.evidence.quote) is not None
            )]
            if not matching:
                raise ProvenanceError(f"metrics[{metric_idx}].value 或指标绑定在对应来源快照中未找到")
        identity = repo_identity(source.url)
        if identity is not None:
            verified_repos.add(tuple(part.casefold() for part in identity))

    if record.github.url:
        validate_source_url(record.github.url)
        identity = repo_identity(record.github.url)
        if identity is None or tuple(part.casefold() for part in identity) not in verified_repos:
            raise ProvenanceError("github.url 缺少已核验的对应仓库来源")

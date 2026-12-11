import json
import re
from dataclasses import dataclass, field
from threading import Lock
from time import monotonic, sleep
from urllib.parse import urlencode, urljoin, urlsplit

from app.fetching import FetchError, FetchedDocument, PublicFetcher, validate_fetch_target
from app.manual_ingest import make_evidence
from app.provenance_gate import metric_occurs, normalize_text
from app.schemas import AwardInfo, SourceEvidence

ENGLISH_METRIC = r"F1(?:[- ]score)?|accuracy|precision|recall|latency|throughput"
CHINESE_METRIC = r"准确率|召回率|精确率|延迟|吞吐量"
METRIC_SEPARATOR = r"\s*(?:score\s*)?(?:[:：=]|为|达到|of\b|is\b|was\b)?\s*"
WORD_BEFORE = r"(?<![A-Za-z0-9_])"
WORD_AFTER = r"(?![A-Za-z0-9_])"
METRIC_PATTERN = re.compile(
    rf"(?P<label>{WORD_BEFORE}(?:{ENGLISH_METRIC}){WORD_AFTER}|{CHINESE_METRIC}){METRIC_SEPARATOR}"
    r"(?P<value>\d+(?:\.\d+)?(?:\s*(?:%|％|ms|s|秒|毫秒|x|倍))?)(?![A-Za-z0-9_%％]|[.,]\d)",
    re.I,
)
ENGLISH_METRIC_LABEL = re.compile(ENGLISH_METRIC, re.I)


@dataclass(frozen=True)
class Capture:
    source: SourceEvidence
    text: str
    metrics: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Candidate:
    url: str
    title: str = ""
    support: Capture | None = None
    winner: bool = False
    repo_metadata: dict | None = None


@dataclass
class Article:
    name: str
    summary: str
    evidence: list[Capture]
    links: list[str] = field(default_factory=list)
    award: AwardInfo = field(default_factory=AwardInfo)
    video_url: str = ""
    repo_url: str = ""


def valid_link(url: str, base: str = "") -> str:
    try:
        resolved = urljoin(base, url.strip())
        validate_fetch_target(resolved)
        return resolved
    except ValueError:
        return ""


def query_url(url: str, **params: str | int) -> str:
    return url + "?" + urlencode(params)


def read_json(fetcher: PublicFetcher, url: str, *, token: str = "") -> tuple[FetchedDocument, object]:
    document = fetcher.get(url, github_token=token, api=True)
    try:
        return document, json.loads(document.body)
    except (ValueError, RecursionError):
        raise FetchError("来源没有返回有效的 JSON") from None


def raw_metrics(text: str) -> tuple[tuple[str, str], ...]:
    clean = normalize_text(text)
    found: dict[tuple[str, str], None] = {}
    for match in METRIC_PATTERN.finditer(clean):
        label, value = match["label"], match["value"]
        if metric_occurs(value, clean):
            found[label, value] = None
        if len(found) == 12:
            break
    return tuple(found)


def embedded_metric_only(label: str, value: str, texts: list[str]) -> bool:
    """Identify an apparent English metric assembled by the former, unbounded pattern."""
    if not ENGLISH_METRIC_LABEL.fullmatch(label):
        return False
    literal_label = re.escape(label)
    standalone = re.compile(rf"{WORD_BEFORE}{literal_label}{WORD_AFTER}", re.I)
    alleged_pair = re.compile(rf"{literal_label}{METRIC_SEPARATOR}{re.escape(value)}(?!\d|[.,]\d)", re.I)
    return not any(standalone.search(text) for text in texts) and any(alleged_pair.search(text) for text in texts)


def capture(
    document: FetchedDocument,
    title: str,
    text: str,
    *,
    quote: str = "",
    api: bool = False,
    metrics: tuple[tuple[str, str], ...] = (),
) -> Capture:
    body = text.strip()
    span = normalize_text(quote or body)[:600].rstrip()
    if len(span) < 10 or span not in normalize_text(body):
        raise FetchError("来源未提供可保存的原文片段")
    return Capture(make_evidence(document, title, span, api=api), body, metrics)


class RequestPacer:
    def __init__(self, interval: float):
        self.interval = interval
        self.lock = Lock()
        self.next_at: dict[str, float] = {}

    def wait(self, url: str, *, deadline: float = float("inf")) -> None:
        host = urlsplit(url).hostname or ""
        with self.lock:
            now = monotonic()
            slot = max(self.next_at.get(host, now), now)
            if slot >= deadline:
                raise FetchError("在本轮抓取期限内无法安排同域请求")
            self.next_at[host] = slot + self.interval
        if slot > now:
            sleep(slot - now)

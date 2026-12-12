import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import parse_qsl, urlsplit

from app.analytics.award_state import observed_timestamp
from app.fetching import FetchedDocument


COMMIT_PAGE_SIZE = 100
TRUNCATED = "提交列表分页截断"
INVALID_COMMIT = "提交记录缺少有效时区、超出观测窗口或格式异常"
INVALID_RELEASE = "公开发版时间缺少有效时区、晚于观测时刻或格式异常"
UNSUPPORTED_COVERAGE = "来源未证实默认分支提交覆盖范围"
ROLLING_PERIOD = "默认分支 · 截至观测时刻 · 90 日按 7 天分段"


@dataclass(frozen=True)
class CommitPage:
    dates: tuple[datetime, ...]
    limits: tuple[str, ...]


def same_endpoint(document: FetchedDocument, endpoint: str) -> bool:
    actual, expected = urlsplit(document.url), urlsplit(endpoint)
    return ((actual.scheme, actual.hostname, actual.path) == (expected.scheme, expected.hostname, expected.path)
            and actual.port in {None, 443}
            and (not expected.query or sorted(parse_qsl(actual.query)) == sorted(parse_qsl(expected.query))))


def has_next_page(document: FetchedDocument) -> bool:
    for name, value in document.response_headers:
        if name.casefold() == "link" and re.search(r'\brel\s*=\s*["\']?next\b', value, re.I):
            return True
        if name.casefold() == "x-next-page" and value.strip() not in {"", "0"}:
            return True
    return False


def parse_commit_page(document: FetchedDocument, rows: object, *, endpoint: str, now: datetime,
                      since: datetime | None = None, page_size: int = COMMIT_PAGE_SIZE) -> CommitPage:
    if not same_endpoint(document, endpoint) or not isinstance(rows, list):
        return CommitPage((), (UNSUPPORTED_COVERAGE,))
    dates = []
    limits = []
    sha_seen = set()
    for row in rows:
        commit = row.get("commit") if isinstance(row, dict) else None
        committer = commit.get("committer") if isinstance(commit, dict) else None
        raw = committer.get("date") if isinstance(committer, dict) else None
        stamp = observed_timestamp(raw) if isinstance(raw, str) else None
        sha = row.get("sha") if isinstance(row, dict) else None
        duplicate = isinstance(sha, str) and bool(sha) and sha in sha_seen
        if isinstance(sha, str) and sha:
            sha_seen.add(sha)
        if not duplicate and stamp is not None and stamp <= now and (since is None or stamp >= since):
            dates.append(stamp)
        elif INVALID_COMMIT not in limits:
            limits.append(INVALID_COMMIT)
    if len(rows) >= page_size or has_next_page(document):
        limits.append(TRUNCATED)
    return CommitPage(tuple(dates), tuple(limits))


def commit_count_30d(dates: tuple[datetime, ...], now: datetime) -> int:
    return sum(now - timedelta(days=30) <= stamp <= now for stamp in dates)


def latest_commit_by_week(dates: tuple[datetime, ...], now: datetime) -> dict[int, datetime]:
    weeks = {}
    for stamp in dates:
        if now - timedelta(days=90) <= stamp <= now:
            bucket = (now - stamp) // timedelta(days=7)
            weeks[bucket] = max(stamp, weeks.get(bucket, stamp))
    return weeks


def observed_release_dates(rows: object, now: datetime) -> tuple[list[tuple[datetime, dict]], bool]:
    if not isinstance(rows, list):
        return [], False
    dates = []
    complete = True
    for row in rows:
        if not isinstance(row, dict):
            complete = False
            continue
        if row.get("draft") is True:
            continue
        raw = row.get("published_at")
        if isinstance(raw, str) and (stamp := observed_timestamp(raw)) and stamp <= now:
            dates.append((stamp, row))
        else:
            complete = False
    return dates, complete

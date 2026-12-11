import re
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from app.connectors.cn_sources.free_search import search_public_web
from app.connectors.cn_sources.gitee_bilibili_connector import discover_gitee, is_bilibili_video
from app.connectors.cn_sources.official_awards import award_project_key
from app.connectors.common import Candidate, query_url, read_json, valid_link
from app.fetching import FetchError, PublicFetcher
from app.manual_ingest import extract_page
from app.provenance_gate import ProvenanceError, SnapshotStore, iso_utc, repo_identity
from app.research.models import Association, EvidenceKind, Observation, ResearchEvidence, ResearchItem
from app.research.signals import timestamp

IDENTITY_CHARACTERS = re.compile(r"[^\w]+", re.UNICODE)


def entity_key(value: str) -> str:
    return IDENTITY_CHARACTERS.sub("", value.casefold()).replace("_", "")


def project_terms(value: str) -> list[str]:
    # A branded prefix can be a useful search term. Verification always checks the full name.
    parts = re.split(r"\s*[:：—–]\s*", value, maxsplit=1)
    return [part[:110] for part in parts if len(entity_key(part)) >= 4]


def canonical_url(url: str, *, retain_query: bool = False) -> str:
    parts = urlsplit(url)
    host = (parts.hostname or "").removeprefix("www.")
    query = "?" + parts.query if retain_query and parts.query and not (repo_identity(url) or is_bilibili_video(url)) else ""
    return host + parts.path.rstrip("/") + query


def linked_targets(document) -> set[str]:
    if document.content_type not in {"text/html", "application/xhtml+xml"}:
        return set()
    soup = BeautifulSoup(document.body, "html.parser", from_encoding=document.encoding)
    return {canonical_url(url, retain_query=True) for tag in soup.find_all("a", href=True)
            if (url := valid_link(str(tag["href"]), document.url))}


def make_proof(snapshots: SnapshotStore, document, label: str, kind: EvidenceKind, *,
               anchor: str = "", quote: str = "") -> ResearchEvidence:
    return ResearchEvidence(
        url=document.url, label=label, kind=kind, sha256=snapshots.save_blob(document.body),
        mime_type=document.content_type, anchor=anchor, quote=quote,
        fetched_at=document.fetched_at, http_status=document.http_code,
    )


def github_search(fetcher: PublicFetcher, phrase: str) -> list[Candidate]:
    clause = phrase.replace('"', '').replace('\\', '')
    url = query_url("https://api.github.com/search/repositories", q=f'"{clause}" in:name,description', per_page=4)
    _, payload = read_json(fetcher, url)
    rows = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return []
    return [Candidate(link, str(row.get("name", ""))) for row in rows[:4]
            if isinstance(row, dict) and row.get("private") is False
            and isinstance(row.get("html_url"), str)
            and (link := valid_link(row["html_url"])) and repo_identity(link)]


def decide_association(item: ResearchItem, url: str, body: str, remote_links: set[str],
                       official_urls: set[str], official_links: set[str]) -> tuple[bool, str]:
    title = award_project_key(item.title)
    context = award_project_key(body)
    if len(title) < 4 or title not in context:
        return False, "候选页面未出现完整作品名"
    if canonical_url(url) in official_links and official_urls.intersection(remote_links):
        return True, "作品名一致，公告与候选页面互链"
    nearby = [context[max(0, match.start() - 400):match.end() + 400]
              for match in re.finditer(re.escape(title), context)]
    if len(school := award_project_key(item.institution)) >= 4 and school != title and any(school in text for text in nearby):
        return True, "作品名及学校或机构在双方原文中一致"
    people = {name for person in item.people if len(name := award_project_key(person)) >= 2}
    if any(person != title and any(person in text for text in nearby) for person in people):
        return True, "作品名及成员在双方原文中一致"
    return False, "同名线索，学校、成员或双向链接尚无充分证明"


def discover_associations(
    item: ResearchItem, fetcher: PublicFetcher, snapshots: SnapshotStore,
    *, official_urls: set[str], official_links: set[str],
    extra_candidates: tuple[Candidate, ...] = (), capture_candidates: bool = False,
) -> tuple[list[Association], list[ResearchEvidence]]:
    terms = project_terms(item.title)
    direct = []
    for target in sorted(official_links):
        host = "www." if target.startswith("bilibili.com/") else ""
        url = f"https://{host}{target}"
        if repo_identity(url) or is_bilibili_video(url):
            direct.append(Candidate(url, item.title))
    if not terms:
        return [], []
    phrase = terms[0]
    with ThreadPoolExecutor(max_workers=3) as pool:
        searches = (
            pool.submit(github_search, fetcher, phrase),
            pool.submit(discover_gitee, fetcher, 4, query=phrase),
            pool.submit(search_public_web, fetcher, f'{phrase} 路演 site:bilibili.com', 4,
                        accept=lambda row: is_bilibili_video(row.url)),
        )
        found = {canonical_url(row.url): row for row in (*direct, *extra_candidates)}
        for task in searches:
            try:
                for row in task.result():
                    found.setdefault(canonical_url(row.url), row)
            except FetchError:
                continue

    def inspect(candidate: Candidate) -> tuple[Association, ResearchEvidence | None]:
        kind: EvidenceKind = "repository" if repo_identity(candidate.url) else "demo"
        reason = "候选原文暂不可访问，待核实"
        status = "candidate"
        proof = None
        try:
            doc = fetcher.get(candidate.url)
            identity = repo_identity(doc.url)
            if ((kind == "repository" and identity == repo_identity(candidate.url))
                    or (kind == "demo" and is_bilibili_video(doc.url)
                        and canonical_url(doc.url) == canonical_url(candidate.url))):
                page = extract_page(doc)
                verified, reason = decide_association(
                    item, doc.url, f"{page.title}\n{page.description}\n{page.text}", linked_targets(doc),
                    official_urls, official_links,
                )
                if verified:
                    status = "verified"
                if verified or capture_candidates:
                    proof = make_proof(snapshots, doc, page.title, kind, quote=page.description[:200])
        except (FetchError, ProvenanceError):
            pass
        return Association(url=candidate.url, title=candidate.title, kind=kind, status=status, reason=reason), proof

    with ThreadPoolExecutor(max_workers=4) as pool:
        checked = list(pool.map(inspect, list(found.values())[:8]))
    return [row for row, _ in checked], [proof for _, proof in checked if proof]


def observe_repository(fetcher: PublicFetcher, snapshots: SnapshotStore, url: str) -> tuple[Observation, list[ResearchEvidence]]:
    identity = repo_identity(url)
    if not identity:
        raise FetchError("关联页面不是已支持的仓库")
    host, owner, name = identity
    api = "https://api.github.com" if host == "github.com" else "https://gitee.com/api/v5"
    base = f"{api}/repos/{owner}/{name}"
    metadata, payload = read_json(fetcher, base)
    if (not isinstance(payload, dict) or payload.get("private") is not False
            or payload.get("temp_clone_token") or repo_identity(metadata.url) != identity):
        raise FetchError("来源未确认是对应的公开仓库")
    proof = make_proof(snapshots, metadata, "公开仓库元数据", "repository")
    license_value = payload.get("license")
    if isinstance(license_value, dict):
        license_value = license_value.get("spdx_id")
    stars = payload.get("stargazers_count")
    observation = Observation(
        observed_at=metadata.fetched_at, evidence_sha256=proof.sha256,
        stars=stars if type(stars) is int and stars >= 0 else None,
        license=license_value[:100] if isinstance(license_value, str) else "",
    )
    evidence = [proof]
    observed = timestamp(metadata.fetched_at)
    if observed is None:
        return observation, evidence
    since = observed - timedelta(days=30)
    with ThreadPoolExecutor(max_workers=2) as pool:
        releases = pool.submit(read_json, fetcher, query_url(base + "/releases", per_page=8))
        try:
            observe_commits(fetcher, snapshots, base, host, observed, since, observation, evidence)
        except FetchError:
            pass
        try:
            release_doc, release_rows = releases.result()
        except FetchError:
            return observation, evidence
    release_url = urlsplit(release_doc.url)
    if (release_url.hostname == urlsplit(base).hostname and release_url.path == urlsplit(base + "/releases").path
            and isinstance(release_rows, list)):
        dates = [stamp for row in release_rows if isinstance(row, dict) and row.get("draft") is not True
                 and isinstance(published := row.get("published_at"), str)
                 and (stamp := timestamp(published)) is not None and stamp <= observed]
        if dates:
            observation.latest_release_at = iso_utc(max(dates))
            evidence.append(make_proof(snapshots, release_doc, "公开版本发布日期", "repository"))
    return observation, evidence


def observe_commits(fetcher, snapshots, base, host, observed, since, observation, evidence) -> None:
    try:
        commits_doc, commits = read_json(fetcher, query_url(base + "/commits", since=iso_utc(since), per_page=100))
        target = urlsplit(commits_doc.url)
        if target.hostname != urlsplit(base).hostname or target.path != urlsplit(base + "/commits").path:
            return
        if isinstance(commits, list):
            dates = []
            for row in commits:
                commit = row.get("commit") if isinstance(row, dict) else None
                committer = commit.get("committer") if isinstance(commit, dict) else None
                raw_date = committer.get("date") if isinstance(committer, dict) else None
                if isinstance(raw_date, str) and (date := timestamp(raw_date)) and since <= date <= observed:
                    dates.append(date)
            if dates:
                observation.latest_commit_at = iso_utc(max(dates))
            # A full first page does not prove the total count.
            if len(commits) == len(dates) and len(commits) < 100 and host == "github.com":
                observation.commit_count_30d = len(dates)
            if dates or observation.commit_count_30d is not None:
                evidence.append(make_proof(snapshots, commits_doc, "默认分支近 30 天提交记录", "repository"))
        if not observation.latest_commit_at:
            last_doc, last = read_json(fetcher, query_url(base + "/commits", per_page=1))
            target = urlsplit(last_doc.url)
            if (target.hostname == urlsplit(base).hostname and target.path == urlsplit(base + "/commits").path
                    and isinstance(last, list) and last and isinstance(last[0], dict)):
                commit = last[0].get("commit")
                committer = commit.get("committer") if isinstance(commit, dict) else None
                date = committer.get("date") if isinstance(committer, dict) else None
                if isinstance(date, str) and (stamp := timestamp(date)) and stamp <= observed:
                    observation.latest_commit_at = iso_utc(stamp)
                    evidence.append(make_proof(snapshots, last_doc, "默认分支最近提交原文", "repository"))
    except FetchError:
        pass

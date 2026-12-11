from __future__ import annotations

import os
import json
import re
from concurrent.futures import ThreadPoolExecutor
from time import monotonic
from urllib.parse import urlsplit
from xml.etree import ElementTree

import httpx

from app.analytics.award_state import assess_vitality, vitality_label
from app.analytics.devpost_diligence import mutual_submission_links, read_submission
from app.analytics.diligence_models import DiligenceReport, DiligenceSignal, RelatedEvidence, TeamEvidence
from app.analytics.diligence_repository import README_LINK, scan_repository
from app.analytics.diligence_sources import EvidenceReader
from app.analytics.noise_filter import category_for
from app.analytics.software_track import classify_software
from app.award_evidence import anchored_official_award
from app.config import Settings
from app.connectors.cn_sources.crawl4ai_fetcher import render_public_page, renderer_available
from app.connectors.cn_sources.free_search import search_public_web
from app.connectors.cn_sources.gitee_bilibili_connector import is_bilibili_video
from app.connectors.cn_sources.official_awards import award_project_key, discover_official_awards, official_host
from app.connectors.cn_sources.wechat_public import canonical_wechat_url, fetch_wechat_article
from app.connectors.common import Candidate, query_url, valid_link
from app.connectors.global_sources.devpost_community_connector import devpost_article, discover_devpost, is_devpost_project
from app.db.repository import Repository
from app.fetching import FetchError, FetchedDocument, open_fetcher
from app.provenance_gate import ProvenanceError, iso_utc, matching_source_texts, normalize_text, parse_timestamp, repo_identity, sha256_text
from app.research.enrichment import canonical_url, discover_associations, entity_key, linked_targets, observe_repository
from app.research.models import Association, ResearchEvidence, ResearchItem
from app.research.service import award_id
from app.research.signals import calculate_signals
from app.research.store import ResearchStore
from app.search.papers import arxiv_identifier, field_list, field_object, field_text, openalex_url

ATOM = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
QUESTIONS = [
    "核心流程在哪些公开测试、数据或运行实例中可复现？",
    "团队如何区分自研实现、开源依赖和第三方模型服务的贡献？",
    "如提供商业服务，仓库许可、训练数据和外部接口的使用边界如何界定？",
    "有哪些可回查的用户验证、公开演示或近期迭代证据？",
]


def investigation_key(source: str) -> str:
    return "due-" + sha256_text(source.casefold())[:32]


def make_report(query: str, repository: Repository, kind: str, key: str, url: str = "") -> DiligenceReport:
    return DiligenceReport(key=key, query=query, title=query, kind=kind, url=url,
                           captured_at=iso_utc(repository.clock()), questions=QUESTIONS.copy())


def related_kind(url: str) -> str:
    if arxiv_identifier(url):
        return "paper"
    if repo_identity(url):
        return "repository"
    if is_bilibili_video(url):
        return "demo"
    if official_host(url) or is_devpost_project(url):
        return "award"
    return ""


def append_link(report: DiligenceReport, title: str, url: str, kind: str, evidence: str,
                reason: str, *, confirmed: bool = False) -> None:
    if url == report.url or any(row.url == url and row.kind == kind for row in report.related):
        return
    if kind and valid_link(url) and (evidence or not confirmed):
        report.related.append(RelatedEvidence(
            title=title[:180], url=url, kind=kind, status="verified" if confirmed else "candidate",
            evidence_sha256=evidence, reason=reason,
        ))


def web_candidates(reader: EvidenceReader, phrase: str, limit: int = 6):
    proofs = {}
    def observe(requested, document, error, duration):
        if document and document.body and document.http_code == 200:
            host = urlsplit(document.url).hostname or ""
            if host in {"cn.bing.com", "www.bing.com", "html.duckduckgo.com", "lite.duckduckgo.com", "duckduckgo.com"}:
                proof = reader.record(document, "公开网页搜索索引", "notice")
                proofs[proof.sha256] = document.body
    network = reader.fetcher.observed(observe).limited(4)
    hits = search_public_web(network, phrase, limit, accept=lambda row: bool(related_kind(row.url)))
    # Bind each candidate to a frozen response from which its URL/title came.
    from app.connectors.cn_sources.free_search import parse_results
    rows = {}
    for proof in reader.all():
        if proof.sha256 in proofs and proof.label == "公开网页搜索索引":
            document = FetchedDocument(proof.url, proofs[proof.sha256], proof.mime_type, None,
                                       proof.http_status, "OK", proof.fetched_at)
            for item in parse_results(document):
                rows.setdefault(item.url, proof.sha256)
    return [(hit, rows[hit.url]) for hit in hits if hit.url in rows]


def public_related(report: DiligenceReport, reader: EvidenceReader) -> None:
    phrase = re.sub(r'["\\]', "", report.title)[:130]
    if not phrase or len(entity_key(phrase)) < 3:
        return
    with ThreadPoolExecutor(max_workers=3) as pool:
        indexed = pool.submit(web_candidates, reader, f'"{phrase}" (获奖 OR 项目路演 OR hackathon)', 7)
        works = pool.submit(reader.optional_json, openalex_url(phrase, 6), "OpenAlex 相关论文索引", "notice")
        for candidate, sha in indexed.result():
            append_link(report, candidate.title, candidate.url, related_kind(candidate.url), sha,
                        "词名交叉检索命中，项目归属待核验")
        papers, proof, _ = works.result()
        if proof:
            for row in field_list(field_object(papers).get("results"))[:6]:
                fields = field_object(row)
                title = field_text(fields.get("title"))
                if len(entity_key(phrase)) < 5 or entity_key(phrase) not in entity_key(title):
                    continue
                loc = field_object(fields.get("primary_location"))
                url = field_text(loc.get("landing_page_url")) or field_text(fields.get("doi")) or field_text(fields.get("id"))
                append_link(report, title, url, "paper", proof.sha256, "名称匹配，论文与项目关系待核验")


def parse_arxiv(report: DiligenceReport, reader: EvidenceReader, identifier: str) -> None:
    url = query_url("https://export.arxiv.org/api/query", id_list=identifier, max_results=1)
    try:
        document = reader.get(url, accept="application/atom+xml")
    except FetchError:
        document = None
    if not document or b"<!DOCTYPE" in document.body.upper():
        fallback_arxiv(report, reader, identifier)
        return
    proof = reader.record(document, "arXiv Atom 论文元数据", "notice")
    try:
        root = ElementTree.fromstring(document.body)
    except ElementTree.ParseError:
        fallback_arxiv(report, reader, identifier)
        return
    version_requested = bool(re.search(r"v[1-9]\d*$", identifier, flags=re.I))
    for row in root.findall("atom:entry", ATOM):
        actual = arxiv_identifier(row.findtext("atom:id", "", ATOM))
        if (not actual or (actual.casefold() != identifier.casefold() if version_requested
                           else re.sub(r"v\d+$", "", actual, flags=re.I).casefold() != identifier.casefold())):
            continue
        report.url = f"https://arxiv.org/abs/{actual}"
        report.title = normalize_text(row.findtext("atom:title", "", ATOM)) or identifier
        report.description = normalize_text(row.findtext("atom:summary", "", ATOM))[:2600]
        report.shape = "论文研究成果"
        for author in row.findall("atom:author", ATOM)[:30]:
            if name := normalize_text(author.findtext("atom:name", "", ATOM)):
                affiliations = [normalize_text(item.text) for item in author.findall("arxiv:affiliation", ATOM) if item.text]
                report.team.append(TeamEvidence(name=name, role="arXiv 署名作者", affiliation="；".join(affiliations),
                                                evidence_sha256=proof.sha256))
        date = row.findtext("atom:published", "", ATOM)
        report.event_date = date
        report.signals.append(DiligenceSignal(label="arXiv 版本及首次公开时间", value=actual, detail=date,
                                                evidence=[proof.sha256]))
        comment = row.findtext("arxiv:comment", "", ATOM)
        for raw in re.findall(r"https?://[^\s<>]+", comment):
            linked = raw.rstrip(").,。；")
            append_link(report, linked, linked, related_kind(linked), proof.sha256, "论文附言提供的关联线索")
        return
    fallback_arxiv(report, reader, identifier)


def fallback_arxiv(report: DiligenceReport, reader: EvidenceReader, identifier: str) -> None:
    from bs4 import BeautifulSoup

    document = reader.get(f"https://arxiv.org/abs/{identifier}")
    soup = BeautifulSoup(document.body, "html.parser", from_encoding=document.encoding)
    proof = reader.record(document, "arXiv 论文摘要原文", "notice")
    def meta(name):
        return [normalize_text(str(node.get("content", ""))) for node in soup.find_all("meta", attrs={"name": name})
                if node.get("content")]

    titles = meta("citation_title")
    actual = arxiv_identifier(document.url)
    requested = identifier.casefold()
    base = re.sub(r"v\d+$", "", requested)
    if (not titles or not actual or (actual.casefold() != requested and
            (base != requested or re.sub(r"v\d+$", "", actual.casefold()) != base))):
        raise FetchError("未在 arXiv 原文核对到指定版本的论文")
    report.url = f"https://arxiv.org/abs/{actual}"
    report.title = titles[0]
    abstract = soup.select_one("blockquote.abstract, .abstract")
    report.description = normalize_text(abstract.get_text(" ", strip=True))[:2600] if abstract else ""
    report.shape = "论文研究成果"
    report.signals.append(DiligenceSignal(label="arXiv 原文论文标识", value=actual, detail="已读取官方摘要页",
                                          evidence=[proof.sha256]))
    report.team = [TeamEvidence(name=name, role="arXiv 署名作者", evidence_sha256=proof.sha256)
                   for name in meta("citation_author")[:30]]


def apply_award(report: DiligenceReport, item: ResearchItem, evidence: list[ResearchEvidence],
                main: ResearchEvidence) -> None:
    report.key = item.project_id or item.id
    report.title, report.description = item.title, item.description
    report.url = main.url.split("#", 1)[0] + "#" + main.anchor
    report.shape = "正式获奖作品" if item.status == "confirmed" else "拟授奖公示作品"
    report.award_status = "confirmed" if item.status == "confirmed" else "provisional"
    report.award_tier, report.award_institution = item.tier, item.institution
    report.award_date = item.award_date if item.status == "confirmed" else ""
    report.event_date, report.first_captured_at = report.award_date or item.published_at, item.captured_at
    report.award_event = " · ".join(x for x in (item.event, item.edition, item.track) if x)
    report.evidence.extend(evidence)
    report.signals.append(DiligenceSignal(
        label="正式奖项" if item.status == "confirmed" else "拟授奖项", value=item.tier,
        detail=report.award_event, evidence=[main.sha256],
    ))
    prefix = "正式获奖名单" if item.status == "confirmed" else "拟授奖公示"
    report.team = [TeamEvidence(name=person, role=prefix + "成员", affiliation=item.institution,
                                evidence_sha256=main.sha256) for person in item.people]
    if not report.team and item.institution:
        report.team = [TeamEvidence(name=item.institution, role=prefix + "机构", evidence_sha256=main.sha256)]


def local_award(report: DiligenceReport, repository: Repository, institution: str = "") -> ResearchItem | None:
    target = award_project_key(report.query)
    entries = [row for row in ResearchStore(repository.db).list_items()
               if row.status == "confirmed" and (award_project_key(row.title) == target
                                                  or row.project_id == report.query or row.id == report.query)]
    if institution:
        entries = [row for row in entries if entity_key(row.institution) == entity_key(institution)]
    if len(entries) > 1:
        raise ValueError("存在多个同名获奖作品，请输入档案卡中的项目 ID")
    if entries:
        row = entries[0]
        evidence = [proof for proof in row.evidence if repository.snapshots.read_blob(proof.sha256)]
        main = next((proof for proof in evidence if proof.anchor), None)
        if main is not None and repository.get_project(row.project_id):
            apply_award(report, row, evidence, main)
            return row

    direct = repository.get_project(report.query)
    projects = [direct] if direct and direct.section == "awards" else [
        row for row in repository.list_projects(section="awards", q=report.query).items if award_project_key(row.name) == target
    ]
    if institution:
        projects = [row for row in projects if entity_key(row.award.org) == entity_key(institution)]
    if len(projects) > 1:
        raise ValueError("存在多个同名获奖作品，请输入档案卡中的项目 ID")
    if projects:
        row = projects[0]
        for citation in row.sources:
            try:
                matches = matching_source_texts(citation, repository.snapshots)
                body = matches[-1].encode()
            except ProvenanceError:
                continue
            digest = repository.snapshots.save_blob(body)
            report.evidence.append(ResearchEvidence(
                url=citation.url, label="既有核验文本 · " + citation.title, kind="notice", sha256=digest,
                quote=citation.quote, fetched_at=citation.fetched_at, http_status=citation.http_code,
                mime_type="text/plain", anchor=citation.anchor,
            ))
        if report.evidence and row.award.tier:
            report.key, report.title, report.description = row.id, row.name, row.summary
            report.url = report.evidence[0].url
            report.shape = "正式获奖作品"
            report.award_status = "confirmed"
            report.award_tier, report.award_event, report.award_institution = row.award.tier, row.award.event, row.award.org
            report.award_date = report.event_date = row.award.date
            report.signals.append(DiligenceSignal(label="既有项目已核验奖项", value=row.award.tier, detail=row.award.event,
                                                  evidence=[proof.sha256 for proof in report.evidence]))
    return None


def find_award(report: DiligenceReport, reader: EvidenceReader, *, render_enabled: bool, institution: str = ""):
    phrase = re.sub(r'["\\]', "", report.query)
    configured = os.environ.get("PROOFVAULT_OFFICIAL_AWARDS_URLS", "")
    sources = tuple(value.strip() for value in configured.split(",") if value.strip()) or None

    def render(document):
        time_left = reader.fetcher.deadline - monotonic()
        if time_left < 2 or not renderer_available():
            return document
        try:
            result = render_public_page(document.url, initial=document, timeout=min(time_left, 12))
        except FetchError:
            return document
        reader.record(result.document, "动态赛事原文", "rendered")
        return result.document

    renderer = render if render_enabled else None
    entries = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        # A Chinese title should search published lists even if public search
        # engines have not indexed the work inside the organizer's attachment.
        primary = pool.submit(discover_official_awards, reader.fetcher, 16, source_urls=sources,
                              render=renderer, project_query=report.query) if re.search(r"[\u3400-\u9fff]", phrase) else None
        index = pool.submit(web_candidates, reader, f'"{phrase}" (获奖 OR winner OR 奖项)', 8)
        devpost = None if institution or primary else pool.submit(discover_devpost, reader.fetcher.limited(6),
                                                                   phrase, 8, winners_only=True)
        hits = index.result()
        if primary:
            entries.extend(primary.result().entries)
    official = tuple(hit.url for hit, _ in hits if official_host(hit.url))[:4]
    if official and not any(entry.status == "final" for entry in entries):
        entries.extend(discover_official_awards(reader.fetcher.limited(6), 16, source_urls=official,
                                               render=renderer, project_query=report.query).entries)
    provisional, confirmed = {}, {}
    for entry in entries:
        if institution and entity_key(entry.institution) != entity_key(institution):
            continue
        if entry.status == "final":
            tier = anchored_official_award(entry.anchored_url, entry.title, entry.quote, entry.evidence_text,
                                          normalize_text(entry.project).casefold())
            if tier and tier == entry.tier:
                confirmed.setdefault(award_id(entry), entry)
        else:
            provisional.setdefault(award_id(entry), entry)
    matched = confirmed or provisional
    if len(matched) > 1:
        raise ValueError("发现多个同名获奖或拟授奖作品，请使用对应项目档案")
    if matched:
        key, entry = next(iter(matched.items()))
        kind = ("rendered" if "Crawl4AI" in entry.document.reason else
                "notice" if entry.document.url == entry.notice.url else "attachment")
        main = reader.record(entry.document, entry.title, kind, anchor=entry.anchor, quote=entry.quote)
        evidence = [main]
        if entry.notice.url != entry.document.url:
            evidence.append(reader.record(entry.notice, "组委会公告", "notice"))
        item = ResearchItem(
            id=key, title=entry.project, region="cn", status="confirmed" if confirmed else "provisional",
            captured_at=entry.document.fetched_at, published_at=entry.published_at, description=entry.quote,
            award_date=entry.award_date if confirmed else "",
            event=entry.full_event_name or entry.event, edition=entry.edition, track=entry.track, tier=entry.tier,
            institution=entry.institution, people=list(entry.people), evidence=evidence,
        )
        apply_award(report, item, evidence, main)
        return item, hits, set()
    devpost_hits = devpost.result() if devpost else []
    unique = dict((hit.url, hit) for hit in devpost_hits if entity_key(hit.title) == entity_key(report.query))
    for hit, digest in hits:
        if not institution and is_devpost_project(hit.url):
            unique.setdefault(hit.url, hit)
        append_link(report, hit.title, hit.url, related_kind(hit.url), digest, "名称搜索命中，奖项及项目归属待核验")
    matching = {}
    for hit in list(unique.values())[:6]:
        if is_devpost_project(hit.url):
            try:
                document = reader.get(hit.url)
                article = devpost_article(document)
            except (FetchError, ProvenanceError):
                continue
            if entity_key(article.name) == entity_key(report.query) and article.award.tier:
                matching[canonical_url(document.url)] = document
    if len(matching) > 1:
        raise ValueError("存在多个同名获奖作品，请使用官方作品链接")
    if matching:
        document = next(iter(matching.values()))
        report.key = investigation_key(canonical_url(document.url))
        item, submitted = read_submission(report, reader, document)
        return item, hits, submitted
    if hits:
        report.shape = "同名公开线索待核验"
        report.award_status = "unverified"
        return None, hits, set()
    raise FetchError("未找到该作品的可核验公开材料，请检查名称或使用仓库及论文链接")


def enrich_award(report: DiligenceReport, item: ResearchItem, reader: EvidenceReader, store: ResearchStore,
                 hits, submitted: set[str]) -> None:
    official = [proof for proof in report.evidence
                if proof.kind in {"notice", "rendered", "attachment"} and official_host(proof.url)]
    official_urls = {canonical_url(proof.url, retain_query=True) for proof in official}
    official_links: set[str] = set()
    for proof in official:
        if proof.mime_type in {"text/html", "application/xhtml+xml"} and (raw := reader.snapshots.read_blob(proof.sha256)):
            official_links.update(linked_targets(FetchedDocument(
                proof.url, raw, proof.mime_type, None, proof.http_status, "", proof.fetched_at,
            )))
    if submitted:
        official_urls.add(canonical_url(report.url))
        official_links.update(submitted)
        mutual_submission_links(report, reader, submitted)
    indexed = {canonical_url(hit.url): digest for hit, digest in hits}
    extra = [hit for hit, _ in hits if related_kind(hit.url) in {"repository", "demo"}]
    extra.extend(Candidate(row.url, row.title) for row in item.associations)
    verified_repository = next((row.url for row in report.related if row.status == "verified" and row.kind == "repository"), "")
    with ThreadPoolExecutor(max_workers=1) as pool:
        parallel_candidates = pool.submit(
            discover_associations, item, reader.fetcher, reader.snapshots, official_urls=official_urls,
            official_links=official_links, extra_candidates=tuple(extra), capture_candidates=True,
        )
        # A directly corroborated repository should not wait for exploratory
        # searches on unrelated hosts before its official telemetry request.
        observations = observe_award_repository(report, item, reader, store, verified_repository) if verified_repository else []
        roles, proofs = parallel_candidates.result()
    for role in roles:
        url_key = canonical_url(role.url)
        raw = next((proof for proof in proofs if proof.kind == role.kind and canonical_url(proof.url) == url_key), None)
        append_link(report, role.title or role.url, role.url, role.kind,
                    raw.sha256 if raw else indexed.get(url_key, ""), role.reason,
                    confirmed=bool(raw and role.status == "verified"))
    report.evidence.extend(proofs)
    if not verified_repository:
        repository = next((row.url for row in report.related if row.status == "verified" and row.kind == "repository"), "")
        if repository:
            observations = observe_award_repository(report, item, reader, store, repository)
    associations = [
        Association(url=row.url, title=row.title, kind=row.kind, status=row.status, reason=row.reason)
        for row in report.related if row.kind in {"repository", "demo"}
    ]
    current = item.model_copy(update={"associations": associations, "evidence": report.evidence})
    report.investor_signals = signals = calculate_signals(current, observations)
    report.vitality, report.latest_activity_at = signals.vitality, signals.latest_activity_at
    report.facts.stars, report.facts.commits_30d = signals.stars, signals.commit_count_30d
    report.facts.latest_commit_at, report.facts.license = signals.latest_commit_at, signals.license
    report.facts.license_review = signals.license_review
    for hit, digest in hits:
        append_link(report, hit.title, hit.url, related_kind(hit.url), digest, "公开搜索命中，项目归属待核验")


def observe_award_repository(report: DiligenceReport, item: ResearchItem, reader: EvidenceReader,
                             store: ResearchStore, repository: str):
    try:
        observation, sources = observe_repository(reader.fetcher, reader.snapshots, repository)
    except FetchError:
        return []
    report.observed_repository = repository
    report.evidence.extend(sources)
    report.signals.append(DiligenceSignal(label="已核验仓库的本次公开观测", value=repository,
                                          detail=observation.observed_at, evidence=[proof.sha256 for proof in sources]))
    record_commit_evidence(report, reader, observation.latest_commit_at, repository, sources)
    return [observation, *[
        old for old in store.observations(item.id, repository)
        if old.observed_at < observation.observed_at and reader.snapshots.read_blob(old.evidence_sha256)
    ]]


def record_commit_evidence(report: DiligenceReport, reader: EvidenceReader, timestamp: str, repository: str,
                           sources: list[ResearchEvidence]) -> None:
    if not timestamp:
        return
    identity = repo_identity(repository)
    for source in sources:
        if not urlsplit(source.url).path.endswith("/commits"):
            continue
        raw = reader.snapshots.read_blob(source.sha256)
        if not raw:
            continue
        try:
            commits = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        if not isinstance(commits, list):
            continue
        for row in commits:
            fields = field_object(field_object(row).get("commit"))
            recorded_at = field_text(field_object(fields.get("committer")).get("date"))
            digest = field_text(field_object(row).get("sha"))
            try:
                if not recorded_at or parse_timestamp(recorded_at) != parse_timestamp(timestamp):
                    continue
            except ValueError:
                continue
            if not re.fullmatch(r"[0-9a-f]{40,64}", digest):
                continue
            url = f"https://{identity[0]}/{identity[1]}/{identity[2]}/commit/{digest}" if identity else ""
            source.quote = f"{recorded_at} · {digest}"
            report.signals.append(DiligenceSignal(label="已核验仓库的最近提交", value=timestamp, detail=digest,
                                                  url=url, evidence=[source.sha256]))
            return


def run_due_diligence(query: str, *, repository: Repository, settings: Settings,
                      transport: httpx.BaseTransport | None = None, institution: str = "") -> DiligenceReport:
    normalized = normalize_text(query)
    if not 1 <= len(normalized) <= 500 or any(ord(char) < 32 for char in normalized):
        raise ValueError("请输入有效的公开项目链接或获奖作品名称")
    link = valid_link(normalized)
    identity = repo_identity(link) if link else None
    paper = arxiv_identifier(link) if link else ""
    submission = is_devpost_project(link) if link else False
    wechat = canonical_wechat_url(link) if link else ""
    if "://" in normalized and not (identity or paper or submission or wechat):
        raise ValueError("链接仅支持公开 GitHub/Gitee 仓库、arXiv 论文、Devpost 作品和微信公众号文章")
    if wechat:
        with open_fetcher(settings, transport) as fetcher:
            fetcher = fetcher.limited(18).fast_requests(connect=3, read=5)
            article = fetch_wechat_article(fetcher, link, render=transport is None)
            reader = EvidenceReader(fetcher, repository.snapshots)
            report = make_report(article.url, repository, "article",
                                 "due-" + sha256_text(article.url)[:32], article.document.url)
            report.title = article.title[:300]
            report.publisher = article.account[:180]
            report.description = article.body[:1800]
            report.shape = "微信公众号公开文章"
            report.first_captured_at = report.captured_at
            report.questions = []
            report.evidence.append(reader.record(
                article.document, "微信公众号文章原文", "rendered" if article.rendered else "notice",
                anchor="js_content", quote=article.body[:600],
            ))
            report.research_category = category_for(
                title=report.title, urls=(report.url,), summary=report.description,
            )
            return report
    kind = "repository" if identity else "paper" if paper else "award"
    canonical = "/".join(identity) if identity else ("arxiv:" + re.sub(r"v\d+$", "", paper, flags=re.I)) if paper else canonical_url(link) if submission else award_project_key(normalized)
    report = make_report(normalized, repository, kind, investigation_key(canonical), link)
    with open_fetcher(settings, transport) as fetcher:
        reader = EvidenceReader(fetcher.limited(18).fast_requests(connect=3, read=5), repository.snapshots)
        if identity:
            readme = scan_repository(report, reader, identity)
            for match in README_LINK.finditer(readme):
                target = next(group for group in match.groups() if group)
                append_link(report, target, target, related_kind(target), report.facts.readme_sha256, "仓库 README 原文列出")
        elif paper:
            parse_arxiv(report, reader, paper)
        else:
            hits, submitted = [], set()
            if submission:
                document = reader.get(link)
                if not is_devpost_project(document.url):
                    raise FetchError("来源跳转到其他页面")
                item, submitted = read_submission(report, reader, document)
            else:
                item = local_award(report, repository, institution)
                if not item and not report.award_status:
                    item, hits, submitted = find_award(report, reader, render_enabled=transport is None, institution=institution)
            if item:
                if institution and submission and entity_key(institution) not in {entity_key(person) for person in item.people}:
                    raise ValueError("导入名单的团队与公开作品团队尚未匹配")
                related_reader = EvidenceReader(fetcher.limited(17).fast_requests(connect=4, read=7), repository.snapshots)
                enrich_award(report, item, related_reader, ResearchStore(repository.db), hits, submitted)
        if not report.investor_signals:
            public_related(report, reader)
        for proof in reader.all():
            if not any(existing.sha256 == proof.sha256 and existing.url == proof.url for existing in report.evidence):
                report.evidence.append(proof)
    report.first_captured_at = report.first_captured_at or report.captured_at
    report.software_track = classify_software(report.title, report.description, report.award_event)
    if not report.investor_signals:
        report.latest_activity_at = report.facts.latest_commit_at
        report.vitality = assess_vitality(
            repository_found=bool(identity or any(row.kind == "repository" for row in report.related)),
            repository_verified=bool(identity), award_date=report.award_date,
            last_activity_at=report.latest_activity_at, observed_at=repository.clock(),
        )
    report.research_category = category_for(
        title=report.title, urls=(report.url, *(row.url for row in report.related if row.status == "verified")),
        summary=report.description, verified_award=report.award_status == "confirmed", verified_identity=bool(identity or paper),
    )
    return report


def markdown_safe(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def render_memo(report: DiligenceReport, *, notes: str = "") -> str:
    title = markdown_safe(normalize_text(report.title))
    lines = [f"# {title} · 项目技术尽调", "",
             f"获奖/发布日 {report.event_date or report.award_date or '待核验'}",
             f"首次捕获日 {report.first_captured_at or report.captured_at}",
             f"最新开发异动日 {report.latest_activity_at or '待核验'}",
             f"赛后活动 {vitality_label(report.vitality)}",
             f"工程形态 {report.shape}", ""]
    if report.url:
        lines.extend((f"公开入口 <{report.url}>", ""))
    if report.description:
        lines.extend(("## 痛点与项目场景", "", markdown_safe(report.description), ""))
    if report.award_status in {"confirmed", "provisional"}:
        status = "正式获奖结果" if report.award_status == "confirmed" else "拟授奖公示"
        award = " · ".join(value for value in (report.award_event, report.award_tier, report.award_institution) if value)
        lines.extend((f"奖项状态 {status} · {markdown_safe(award)}", ""))
    lines.extend(("## 确定性技术证据", ""))
    lines.extend(f"- {signal.label} · {markdown_safe(signal.value)}。{markdown_safe(signal.detail)}"
                 + (f" 证据 `{'、'.join(signal.evidence)}`" if signal.evidence else "")
                 for signal in report.signals)
    lines.extend(("", "## 团队与公开来源", ""))
    for member in report.team:
        lines.append(f"- {markdown_safe(member.name)} · {member.role} {markdown_safe(member.affiliation)} · `{member.evidence_sha256}`")
        lines.extend(f"  - {link.label} <{link.url}> · `{link.evidence_sha256}`"
                     for link in member.public_links + member.representative_repositories)
    lines.extend(("", "## 关联资料", ""))
    lines.extend(f"- {'已核验' if row.status == 'verified' else '候选待核实'} · {markdown_safe(row.title)} <{row.url}>"
                 + (f" · `{row.evidence_sha256}`" if row.evidence_sha256 else "")
                 for row in report.related)
    lines.extend(("", "## 待核实问题", "", *(f"- {item}" for item in report.questions), "",
                  "## 原始证据索引", ""))
    lines.extend(f"- {markdown_safe(proof.label)} <{proof.url}> · `{proof.sha256}` · HTTP {proof.http_status} · {proof.fetched_at}"
                 + (f" · {proof.anchor}" if proof.anchor else "") for proof in report.evidence)
    if notes.strip():
        lines.extend(("", "## 私人尽调笔记", "", markdown_safe(notes.strip())))
    return "\n".join(lines).rstrip() + "\n"

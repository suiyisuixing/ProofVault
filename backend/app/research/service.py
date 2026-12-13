import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from functools import partial
from threading import Lock
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from app.analytics.award_state import observed_timestamp
from app.analytics.software_track import classify_software
from app.audit.models import AiAudit, UrlLog
from app.audit.recording import RunRecorder
from app.audit.store import url_key
from app.config import Settings
from app.connectors.cn_sources.cn_feeds_and_wechat import FeedEntry, article_identity, poll_public_feeds
from app.connectors.cn_sources.crawl4ai_fetcher import render_public_page, renderer_available, should_render
from app.connectors.cn_sources.free_search import search_public_web
from app.connectors.cn_sources.official_awards import OfficialAwardEntry, discover_official_awards
from app.connectors.cn_sources.open_competition_solutions import discover_open_competition_solutions
from app.connectors.cn_sources.reverse_award_repos import discover_award_repositories
from app.connectors.cn_sources.wechat_article_exporter import exporter_status, poll_exporter
from app.connectors.cn_sources.wechat_public import (
    WeChatArticle, canonical_wechat_url, discover_wechat_articles, fetch_wechat_article,
)
from app.connectors.common import Candidate, capture
from app.db.repository import Repository
from app.editorial import classified_record
from app.fetching import FetchError, FetchedDocument, PublicFetcher, open_fetcher
from app.manual_ingest import extract_page
from app.provenance_gate import ProvenanceError, iso_utc, normalize_text, sha256_text
from app.research.enrichment import canonical_url, discover_associations, entity_key, linked_targets, make_proof, observe_repository
from app.research.models import Association, FeedSourceState, ResearchEvidence, ResearchItem, ResearchResponse, ResearchSources, SourceState
from app.research.repository_links import extract_repository_links, repository_link
from app.research.signals import calculate_signals
from app.research.store import ResearchStore
from app.research_feed_config import DEFAULT_RESEARCH_FEED_URLS
from app.schemas import AwardInfo, IntelligenceRecord

LOGGER = logging.getLogger(__name__)

EXPORTER_DETAILS = {
    "ready": "本地公众号导出服务可用",
    "needs_auth": "本地导出服务需要授权",
    "degraded": "本地导出服务有文章列表，但部分正文暂不可取得",
    "offline": "本地公众号导出服务未启用或无法连接",
    "not_configured": "未启用本地公众号导出服务",
}
WECHAT_QUERY = "大学生竞赛 科创 获奖公告"
PAPER_FEED_HOSTS = {"rss.arxiv.org", "huggingface.co", "papers.takara.ai"}
EARLY_TERMS = (
    ('site:gitee.com 竞赛 "开源方案"', ("开源", "复盘", "获奖", "方案")),
    ('site:bilibili.com 高校科创 "项目路演"', ("路演", "演示", "作品")),
    ('site:edu.cn 科创项目 "种子轮"', ("种子轮", "路演", "融资", "科创")),
    ('天池 冠军 "开源方案" 赛题复盘', ("冠军", "方案", "复盘")),
)


class ResearchBusy(Exception):
    pass


def award_id(entry: OfficialAwardEntry) -> str:
    key = "|".join(map(entity_key, (entry.event, entry.edition, entry.track, entry.project, entry.institution)))
    prefix = "research-provisional-" if entry.status == "provisional" else "research-award-"
    return prefix + sha256_text(key)[:32]


def lead_id(url: str) -> str:
    return "research-lead-" + sha256_text(article_identity(url))[:32]


def is_wechat_domain(url: str) -> bool:
    return (urlsplit(url).hostname or "").rstrip(".").lower() == "mp.weixin.qq.com"


def merge_proofs(old: list[ResearchEvidence], incoming: list[ResearchEvidence]) -> list[ResearchEvidence]:
    proofs = {(item.url, item.sha256, item.anchor): item for item in incoming}
    for item in old:
        proofs.setdefault((item.url, item.sha256, item.anchor), item)
    return list(proofs.values())[:40]


class ResearchService:
    def __init__(self, repository: Repository, transport: httpx.BaseTransport | None = None):
        self.repository = repository
        self.transport = transport
        self.store = ResearchStore(repository.db)
        self.snapshots = repository.snapshots
        self.lock = Lock()
        self.lead_lock = Lock()

    def state(self, *, probe: bool = False) -> ResearchResponse:
        items = [self.store.projected_item(item, self.snapshots, now=self.repository.clock())
                 for item in self.store.list_items()]
        states = self.store.sources()
        official = states.get("official", SourceState(status="pending", detail="等待首次赛事抓取"))
        crawl = states.get("crawl4ai", SourceState(status="available", detail="需要时才渲染公开动态页"))
        if not renderer_available():
            crawl = SourceState(status="offline", detail="渲染器或运行环境尚未安装")
        configured_feeds = self.repository.settings.read().research_feed_urls
        public_feeds = (SourceState(status="not_configured", detail="未启用公开 RSS")
                        if configured_feeds == [] else states.get(
                            "public_feeds", SourceState(status="pending", detail="等待首次公开 RSS 采集"),
                        ))
        wechat = states.get("wechat_public", SourceState(status="available", detail="支持公开微信文章链接与搜狗微信发现"))
        exporter = states.get("wechat_exporter")
        if probe or exporter is None:
            status = exporter_status()
            exporter = SourceState(status=status, detail=EXPORTER_DETAILS[status],
                                   updated_at=exporter.updated_at if exporter else "")
        return ResearchResponse(items=items, total=len(items), sources=ResearchSources(
            official=official, crawl4ai=crawl, public_feeds=public_feeds, wechat_public=wechat, wechat_exporter=exporter,
            open_competitions=states.get("open_competitions", SourceState(status="pending", detail="更新投研时抓取公开方案")),
            award_repositories=states.get("award_repositories", SourceState(status="pending", detail="更新投研时反查仓库披露")),
        ))

    def render(self, fetcher: PublicFetcher, document: FetchedDocument) -> FetchedDocument:
        if not should_render(document):
            return document
        try:
            result = render_public_page(document.url, initial=document, fetcher=fetcher)
        except FetchError:
            self.store.status("crawl4ai", SourceState(status="degraded", detail="动态页面渲染失败，继续处理其他来源"))
            raise
        proof = make_proof(self.snapshots, result.document, "动态赛事原文", "rendered")
        self.store.status("crawl4ai", SourceState(
            status="ready", updated_at=proof.fetched_at, detail=f"渲染快照 SHA-256 {proof.sha256}",
        ))
        return result.document

    def refresh(self, settings: Settings) -> ResearchResponse:
        if not self.lock.acquire(blocking=False):
            raise ResearchBusy
        try:
            job_id = "research-" + uuid4().hex
            with self.repository.db.transaction(write=True) as db:
                self.repository.audit.start(db, job_id, "radar", "cn", "国内赛事直采与投研线索")
            recorder = RunRecorder(job_id, self.repository.audit, self.snapshots, settings)
            completed = False
            try:
                with open_fetcher(settings, self.transport) as fetcher:
                    with ThreadPoolExecutor(max_workers=4) as pool:
                        official = pool.submit(self.collect_official, fetcher, recorder, 24) if settings.enable_cn_sources else None
                        leads = pool.submit(self.collect_feeds, fetcher, settings) if settings.enable_cn_sources else None
                        early = pool.submit(self.collect_early, fetcher) if settings.enable_cn_sources else None
                        open_repos = pool.submit(self.collect_open_discovery, fetcher, settings) if settings.enable_cn_sources else None
                        if official:
                            official.result()
                        if leads:
                            leads.result()
                        if early:
                            early.result()
                        if open_repos:
                            open_repos.result()
                    self.refresh_associations(fetcher)
                completed = True
            finally:
                with self.repository.db.transaction(write=True) as db:
                    self.repository.audit.finish(db, job_id, "done" if completed else "failed")
                self.repository.finish_archives(job_id, success=completed)
            return self.state()
        finally:
            self.lock.release()

    def collect_official(self, fetcher: PublicFetcher, recorder: RunRecorder, limit: int) -> list[tuple[str, bool]]:
        configured = os.environ.get("PROOFVAULT_OFFICIAL_AWARDS_URLS", "")
        sources = tuple(value.strip() for value in configured.split(",") if value.strip()) or None
        network = fetcher.fast_requests(connect=4, read=8).limited(18)
        discovered = discover_official_awards(
            network, limit + min(8, limit),
            source_urls=sources, render=partial(self.render, network) if renderer_available() else None,
        )
        finalized = []
        prepared = 0
        accepted_sources: dict[str, FetchedDocument] = {}
        for entry in discovered.entries:
            if entry.status == "final" and len(finalized) >= limit:
                continue
            try:
                result = self.ingest_award(entry, recorder)
            except (ProvenanceError, FetchError) as error:
                LOGGER.info("Official award row could not be archived: %s", type(error).__name__)
                continue
            prepared += 1
            accepted_sources[entry.notice.url] = entry.notice
            accepted_sources[entry.document.url] = entry.document
            if result:
                finalized.append(result)
        recorder.found(list(accepted_sources))
        for document in accepted_sources.values():
            digest = self.snapshots.save_blob(document.body)
            recorder.store.log_url(recorder.job_id, url_key(document.url), UrlLog(
                phase="extract", url=document.url, http_code=document.http_code, outcome="accepted",
                reason=f"官方来源原始快照已存 · SHA-256 {digest}", bytes=len(document.body), duration_ms=0,
                fetched_at=document.fetched_at,
            ))
        failed = sum(item.stage == "fetch" for item in discovered.diagnostics)
        parsed = sum(item.stage == "parse" for item in discovered.diagnostics)
        self.store.status("official", SourceState(
            status="ready" if prepared else "degraded" if failed else "empty",
            updated_at=iso_utc(self.repository.clock()),
            detail=f"解析 {parsed} 份原文，核验 {len(finalized)} 条正式结果，处理 {prepared} 条逐项证据，来源失败 {failed} 次",
        ))
        return finalized

    def collect_daily(self, fetcher: PublicFetcher, recorder: RunRecorder, limit: int) -> list[tuple[str, bool]]:
        if not self.lock.acquire(blocking=False):
            return []
        try:
            return self.collect_official(fetcher, recorder, limit)
        finally:
            self.lock.release()

    def poll_subscriptions(self) -> None:
        settings = self.repository.settings.read()
        if not settings.enable_cn_sources or not self.lock.acquire(blocking=False):
            return
        try:
            with open_fetcher(settings, self.transport) as fetcher:
                self.collect_feeds(fetcher, settings)
        finally:
            self.lock.release()

    def ingest_award(self, entry: OfficialAwardEntry, recorder: RunRecorder) -> tuple[str, bool] | None:
        key = award_id(entry)
        prior_final_key = award_id(replace(entry, status="final")) if entry.status == "provisional" else key
        provisional_key = award_id(replace(entry, status="provisional")) if entry.status == "final" else key
        self.store.rekey_legacy_provisional(prior_final_key, provisional_key)
        old = self.store.get(key)
        anchored = replace(entry.document, url=entry.anchored_url)
        kind = "rendered" if "Crawl4AI" in anchored.reason else "attachment" if anchored.url != entry.notice.url and entry.document is not entry.notice else "notice"
        evidence = [make_proof(self.snapshots, entry.document, entry.title, kind, anchor=entry.anchor, quote=entry.quote)]
        if entry.notice.url != entry.document.url:
            evidence.append(make_proof(self.snapshots, entry.notice, "组委会公告", "notice"))
        previous = old.evidence if old else []
        item = ResearchItem(
            id=key, title=entry.project, region="cn", status="confirmed" if entry.status == "final" else "provisional",
            captured_at=old.captured_at if old else entry.document.fetched_at, published_at=entry.published_at,
            award_date=entry.award_date or (old.award_date if old else ""),
            software_track=classify_software(entry.project, entry.track),
            description=normalize_text(entry.quote), event=entry.full_event_name or entry.event,
            edition=entry.edition, track=entry.track,
            tier=entry.tier, institution=entry.institution, people=list(entry.people),
            evidence=merge_proofs(previous, evidence), associations=old.associations if old else [],
            enriched_at=old.enriched_at if old else "",
        )
        result = None
        if entry.status == "final":
            source = capture(anchored, entry.title, entry.evidence_text, quote=entry.quote)
            primary = source.source.model_copy(update={"raw_sha256": evidence[0].sha256, "anchor": entry.anchor})
            year = re.search(r"20\d{2}", entry.edition)
            record = IntelligenceRecord(
                id=key, region="cn", name=entry.project, section="awards", topic=entry.event,
                award=AwardInfo(event=entry.full_event_name or entry.event, short_event=entry.event,
                                track=entry.track, tier=entry.tier,
                                org=entry.institution, year=year[0] if year else "", date=item.award_date,
                                published_at=entry.published_at),
                summary=normalize_text(entry.quote)[:220], sources=[primary],
            )
            captures = {primary.url: source.text}
            record = classified_record(record, self.snapshots, captures)
            if record.section != "awards" or record.award.tier != entry.tier:
                raise ProvenanceError("无法从该作品的原始行和奖级重建正式获奖证据")
            exists = self.repository.get_project(key) is not None
            saved = self.repository.upsert_project(
                record, captures=captures,
                run=recorder.with_project(AiAudit(project_id=key, project_name=entry.project,
                                                 note="项目及奖级由赛事原文逐行核验")),
            )
            item.project_id = saved.id
            result = (saved.id, not exists)
        repository_url = next((link.url for link in item.associations
                               if link.kind == "repository" and link.status == "verified"), "")
        item.signals = calculate_signals(item, self.store.observations(item.id, repository_url) if repository_url else [])
        self.store.put(item)
        return result

    def collect_feeds(self, fetcher: PublicFetcher, settings: Settings) -> None:
        urls = DEFAULT_RESEARCH_FEED_URLS if settings.research_feed_urls is None else settings.research_feed_urls
        with ThreadPoolExecutor(max_workers=5) as ingest, ThreadPoolExecutor(max_workers=2) as sources:
            tasks = []
            submitted = set()

            def submit_public(entries: tuple[FeedEntry, ...]) -> None:
                for entry in entries:
                    if entry.url in submitted:
                        continue
                    submitted.add(entry.url)
                    article_fetcher = fetcher.fast_requests(connect=2.5, read=4).limited(10)
                    tasks.append(ingest.submit(self.ingest_feed, article_fetcher, entry))

            public_task = sources.submit(
                poll_public_feeds, fetcher, urls, limit=max(25, len(urls)),
                on_ready=lambda _source, entries: submit_public(entries),
            )
            private_task = sources.submit(poll_exporter)
            public = public_task.result()
            submit_public(public.items)
            self.store.status("public_feeds", SourceState(
                status=public.status, updated_at=public.checked_at,
                detail=f"读取 {public.succeeded}/{public.total} 个公开订阅源，取得 {len(public.items)} 条线索",
                feeds=[FeedSourceState(
                    url=row.url, final_url=row.final_url, status=row.status, http_status=row.http_status,
                    elapsed_ms=row.elapsed_ms, articles=len(row.items),
                    detail="网络受限 · 本轮跳过" if row.status == "offline" else row.reason,
                ) for row in public.sources],
            ))
            private = private_task.result()
            self.store.status("wechat_exporter", SourceState(
                status=private.status, updated_at=iso_utc(self.repository.clock()),
                detail=f"{EXPORTER_DETAILS[private.status]} · 取得 {len(private.items)} 条线索",
            ))
            for item in private.items:
                entry = FeedEntry(item.url, item.title, item.summary, item.published_at, item.document, item.publisher)
                tasks.append(ingest.submit(self.ingest_feed, fetcher, entry, article=item.document, is_subscription=False))
            for task in tasks:
                try:
                    task.result()
                except (FetchError, ProvenanceError):
                    continue

    def collect_early(self, fetcher: PublicFetcher) -> None:
        network = fetcher.fast_requests(connect=2, read=3).limited(7)
        generic_articles = network.scoped(lambda url: not is_wechat_domain(url))

        def find(term: tuple[str, tuple[str, ...]]):
            query, markers = term
            return search_public_web(network, query, 3, accept=lambda row: any(word in row.title for word in markers))

        with ThreadPoolExecutor(max_workers=4) as pool:
            candidates = {row.url: row for group in pool.map(find, EARLY_TERMS) for row in group}

        def ingest(candidate) -> None:
            if is_wechat_domain(candidate.url):
                return  # The dedicated discovery path verifies article metadata and content.
            try:
                doc = generic_articles.get(candidate.url)
                source = doc
                if renderer_available() and should_render(doc):
                    doc = self.render(generic_articles, doc)
                page = extract_page(doc)
                item = FeedEntry(doc.url, page.title, page.description or page.text, "", source)
                self.ingest_feed(network, item, article=doc, is_subscription=False)
            except (FetchError, ProvenanceError):
                return

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(ingest, list(candidates.values())[:8]))
        self.collect_public_wechat(fetcher)

    def collect_public_wechat(self, fetcher: PublicFetcher) -> None:
        network = fetcher.fast_requests(connect=3, read=5).limited(12)
        urls = set(discover_wechat_articles(network, WECHAT_QUERY, limit=6))
        captured = 0
        for url in sorted(urls)[:6]:
            try:
                article = fetch_wechat_article(network, url)
                entry = FeedEntry(article.url, article.title, article.body, "", article.document, article.account)
                self.ingest_feed(network, entry, article=article.document, is_subscription=False, wechat_article=article)
                captured += 1
            except (FetchError, ProvenanceError):
                continue
        self.store.status("wechat_public", SourceState(
            status="ready" if captured else "empty", updated_at=iso_utc(self.repository.clock()),
            detail=f"发现 {len(urls)} 篇公开文章，核实正文 {captured} 篇",
        ))

    def ingest_feed(self, fetcher: PublicFetcher, entry: FeedEntry, *, article: FetchedDocument | None = None,
                    is_subscription: bool = True, wechat_article: WeChatArticle | None = None) -> None:
        wechat_url = canonical_wechat_url(entry.url)
        key = lead_id(wechat_article.url if wechat_article else entry.url)
        old = self.store.get(key)
        evidence = [make_proof(self.snapshots, entry.document, "订阅流原文", "feed", quote=entry.title)] if is_subscription else []
        if evidence and old and old.evidence and old.evidence[0].sha256 == evidence[0].sha256 and len(old.evidence) > 1:
            return
        summary = entry.summary
        publisher = entry.publisher
        repositories = dict.fromkeys((*entry.repository_urls, *extract_repository_links(summary)))
        try:
            if wechat_article is None and wechat_url and article is None:
                wechat_article = fetch_wechat_article(fetcher, entry.url)
            if wechat_article is not None:
                key = lead_id(wechat_article.url)
                document, title = wechat_article.document, wechat_article.title
                summary, publisher = wechat_article.body, wechat_article.account
            else:
                if article is None and is_wechat_domain(entry.url):
                    raise FetchError("微信公众号地址格式不受支持")
                document = article or fetcher.scoped(lambda url: not is_wechat_domain(url)).get(entry.url)
                if article is None and renderer_available() and should_render(document):
                    document = self.render(fetcher, document)
                page = extract_page(document)
                title, summary = page.title, page.description or page.text or summary
            kind = "rendered" if (wechat_article and wechat_article.rendered) or "Crawl4AI" in document.reason else "notice"
            evidence.append(make_proof(self.snapshots, document, title, kind, quote=summary[:260]))
            html = document.body[:160_000].decode("utf-8", errors="replace")
            repositories.update(dict.fromkeys(extract_repository_links(html)))
        except FetchError:
            pass
        if not evidence:
            return
        with self.lead_lock:
            old = self.store.get(key)
            feed_source = urlsplit(entry.document.url)
            international_feed = (
                feed_source.hostname in PAPER_FEED_HOSTS
                or (feed_source.hostname == "raw.githubusercontent.com"
                    and "/huggingface-daily-paper-feed/" in feed_source.path)
            )
            associations = {row.url.casefold(): row for row in old.associations} if old else {}
            for link in repositories:
                if url := repository_link(link):
                    associations.setdefault(url.casefold(), Association(
                        url=url, title=urlsplit(url).path.strip("/"), kind="repository", status="candidate",
                        reason="订阅条目或文章原文直接给出仓库链接，团队归属待核验",
                    ))
            item = ResearchItem(
                id=key, title=entry.title, status="lead", region="global" if international_feed else "cn",
                description=normalize_text(summary)[:1200], published_at=entry.published_at or (old.published_at if old else ""),
                publisher=publisher or (old.publisher if old else ""),
                software_track=classify_software(entry.title, summary),
                captured_at=old.captured_at if old else entry.document.fetched_at,
                evidence=merge_proofs(old.evidence if old else [], evidence), associations=list(associations.values())[:30],
                enriched_at=old.enriched_at if old else "",
            )
            repository_url = next((link.url for link in item.associations
                                   if link.kind == "repository" and link.status == "verified"), "")
            item.signals = calculate_signals(item, self.store.observations(item.id, repository_url) if repository_url else [])
            self.store.put(item)

    def collect_open_discovery(self, fetcher: PublicFetcher, settings: Settings) -> None:
        confirmed = [row for row in self.store.list_items() if row.status == "confirmed"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            venues = pool.submit(
                discover_open_competition_solutions, fetcher, limit=6,
                render=partial(self.render, fetcher) if renderer_available() else None,
            )
            search = pool.submit(
                discover_award_repositories, fetcher, limit=6, github_token=settings.github_token.get_secret_value(),
            )
            venue_count = 0
            try:
                for solution in venues.result():
                    sources = [
                        make_proof(self.snapshots, solution.source, "赛场公开方案原文", "notice", quote=solution.quote[:300]),
                        make_proof(self.snapshots, solution.repository, "公开代码仓证据", "repository"),
                    ]
                    if solution.implementation is not None:
                        sources.append(make_proof(self.snapshots, solution.implementation, "公开源码目录证据", "repository"))
                    saved = self.store_open_repository(
                        solution.repository_url, solution.title, solution.event, solution.rank,
                        solution.quote, "国内开源赛场", sources,
                    )
                    venue_count += int(saved)
                    if saved and confirmed:
                        self.check_known_award(confirmed, solution.title, solution.event, solution.repository_url, fetcher)
            except (FetchError, ProvenanceError):
                LOGGER.info("开源赛场部分证据暂不可用")
            reverse_count = 0
            try:
                for candidate in search.result().candidates:
                    sources = [
                        make_proof(self.snapshots, document, "公开仓库披露与代码证据", "repository",
                                   quote=candidate.quote[:300] if document == candidate.disclosure_document else "")
                        for document in candidate.documents
                    ]
                    saved = self.store_open_repository(
                        candidate.url, candidate.title, candidate.event, candidate.award,
                        candidate.quote, "国内获奖仓反查", sources, latest_commit=candidate.latest_commit_at,
                    )
                    reverse_count += int(saved)
                    if saved and confirmed:
                        self.check_known_award(confirmed, candidate.title, candidate.event, candidate.url, fetcher)
            except (FetchError, ProvenanceError):
                LOGGER.info("获奖仓反查部分证据暂不可用")
        now = iso_utc(self.repository.clock())
        self.store.status("open_competitions", SourceState(
            status="ready" if venue_count else "empty", updated_at=now,
            detail=f"留存 {venue_count} 个有公开代码仓证据的赛场方案",
        ))
        self.store.status("award_repositories", SourceState(
            status="ready" if reverse_count else "empty", updated_at=now,
            detail=f"留存 {reverse_count} 个有参赛或获奖披露的候选代码仓",
        ))

    def check_known_award(self, awards: list[ResearchItem], title: str, event: str, repo: str,
                          fetcher: PublicFetcher) -> None:
        project_key, event_key = entity_key(title), entity_key(event)
        if len(project_key) < 4 or not event_key:
            return
        matches = [
            award for award in awards
            if entity_key(award.title) == project_key and (known := entity_key(award.event))
            and (event_key in known or known in event_key)
        ]
        if len(matches) == 1:
            self.enrich_item(matches[0], fetcher.fast_requests(connect=2, read=3).limited(7),
                             extra_candidates=(Candidate(repo, title),))

    def store_open_repository(self, repo: str, title: str, event: str, rank: str, quote: str,
                              source: str, proofs: list[ResearchEvidence], *, latest_commit: str = "") -> bool:
        url = repository_link(repo)
        if not url or not any(proof.kind == "repository" for proof in proofs):
            return False
        key = "research-open-repo-" + sha256_text(url.casefold())[:32]
        with self.lead_lock:
            old = self.store.get(key)
            previous = old.evidence if old else []
            now = self.repository.clock()
            commit = observed_timestamp(latest_commit)
            item = ResearchItem(
                id=key, title=normalize_text(title)[:180] or urlsplit(url).path.strip("/"), status="lead", region="cn",
                event=normalize_text(event)[:160], publisher=old.publisher if old else source, track="开源软件 / AI 方案",
                reported_competition_result=normalize_text(rank)[:160] or (old.reported_competition_result if old else ""),
                repository_latest_commit_at=(latest_commit if commit and commit <= now else
                                             old.repository_latest_commit_at if old else ""),
                description=normalize_text(quote)[:1000],
                captured_at=old.captured_at if old else proofs[0].fetched_at or iso_utc(now),
                evidence=merge_proofs(previous, proofs),
                associations=[Association(
                    url=url, title=urlsplit(url).path.strip("/"), kind="repository", status="candidate",
                    reason="已有公开代码证据，赛事结果和团队归属仍按官方名单及独立来源核验",
                )],
                enriched_at=old.enriched_at if old else "",
            )
            item.signals = calculate_signals(item, [], now=now)
            self.store.put(item)
        return True

    def refresh_associations(self, fetcher: PublicFetcher) -> None:
        targets = sorted(self.store.list_items(), key=lambda row: row.enriched_at)[:6]
        network = fetcher.fast_requests(connect=2.5, read=4).limited(10)
        with ThreadPoolExecutor(max_workers=3) as pool:
            tasks = [pool.submit(self.enrich_item, item, network) for item in targets]
            for task in tasks:
                try:
                    task.result()
                except (FetchError, ProvenanceError):
                    continue

    def enrich_item(self, item: ResearchItem, fetcher: PublicFetcher, *,
                    extra_candidates: tuple[Candidate, ...] = ()) -> None:
        original = [proof for proof in item.evidence if proof.kind in {"notice", "rendered", "attachment"}]
        official_urls = {canonical_url(proof.url, retain_query=True) for proof in original}
        official_links: set[str] = set()
        if item.status == "confirmed":
            for proof in original[:2]:
                if proof.mime_type not in {"text/html", "application/xhtml+xml"}:
                    continue
                raw = self.snapshots.read_blob(proof.sha256)
                if raw:
                    official_links.update(linked_targets(FetchedDocument(
                        proof.url, raw, proof.mime_type, None, proof.http_status, "", proof.fetched_at,
                    )))
        roles, proofs = discover_associations(item, fetcher, self.snapshots,
                                              official_urls=official_urls, official_links=official_links,
                                              extra_candidates=extra_candidates)
        associations = {row.url: row for row in item.associations}
        for role in roles:
            prior = associations.get(role.url)
            if not prior or role.status == "verified" or prior.status == "candidate":
                associations[role.url] = role
        item.associations = list(associations.values())[:30]
        repo = next((row.url for row in item.associations if row.kind == "repository" and row.status == "verified"), "")
        if repo:
            try:
                observation, sources = observe_repository(fetcher, self.snapshots, repo)
                self.store.observe(item.id, repo, observation)
                proofs.extend(sources)
            except FetchError:
                pass
        item.evidence = merge_proofs(item.evidence, proofs)
        item.enriched_at = iso_utc(self.repository.clock())
        item.signals = calculate_signals(item, self.store.observations(item.id, repo) if repo else [])
        self.store.put(item)

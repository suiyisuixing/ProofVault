import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Lock
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from app.analytics.software_track import classify_software
from app.audit.models import AiAudit, UrlLog
from app.audit.recording import RunRecorder
from app.audit.store import url_key
from app.config import Settings
from app.connectors.cn_sources.crawl4ai_fetcher import render_public_page, renderer_available, should_render
from app.connectors.cn_sources.free_search import search_public_web
from app.connectors.cn_sources.official_awards import OfficialAwardEntry, discover_official_awards
from app.connectors.cn_sources.wewe_rss_connector import FeedEntry, poll_wewe, wewe_status
from app.connectors.common import capture
from app.db.repository import Repository
from app.editorial import classified_record
from app.fetching import FetchError, FetchedDocument, PublicFetcher, open_fetcher
from app.manual_ingest import extract_page
from app.provenance_gate import ProvenanceError, iso_utc, normalize_text, sha256_text
from app.research.enrichment import canonical_url, discover_associations, entity_key, linked_targets, make_proof, observe_repository
from app.research.models import ResearchEvidence, ResearchItem, ResearchResponse, ResearchSources, SourceState
from app.research.signals import calculate_signals
from app.research.store import ResearchStore
from app.schemas import AwardInfo, IntelligenceRecord

LOGGER = logging.getLogger(__name__)

WEWE_DETAILS = {
    "ready": "已读取可用公众号订阅",
    "needs_auth": "服务已响应，尚无公众号订阅内容。请扫码并添加订阅",
    "offline": "本地订阅服务暂不可用",
    "not_configured": "未配置本地订阅服务",
}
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
        if probe or "wewe_rss" not in states:
            status = wewe_status()
            prior = states.get("wewe_rss")
            wewe = SourceState(status=status, detail=WEWE_DETAILS[status],
                               updated_at=prior.updated_at if prior else "")
        else:
            wewe = states["wewe_rss"]
        return ResearchResponse(items=items, total=len(items), sources=ResearchSources(
            official=official, crawl4ai=crawl, wewe_rss=wewe,
        ))

    def render(self, document: FetchedDocument) -> FetchedDocument:
        if not should_render(document):
            return document
        try:
            result = render_public_page(document.url, initial=document)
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
                    with ThreadPoolExecutor(max_workers=3) as pool:
                        official = pool.submit(self.collect_official, fetcher, recorder, 24) if settings.enable_cn_sources else None
                        leads = pool.submit(self.collect_feeds, fetcher) if settings.enable_cn_sources else None
                        early = pool.submit(self.collect_early, fetcher) if settings.enable_cn_sources else None
                        if official:
                            official.result()
                        if leads:
                            leads.result()
                        if early:
                            early.result()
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
        discovered = discover_official_awards(
            fetcher.fast_requests(connect=4, read=8).limited(18), limit + min(8, limit),
            source_urls=sources, render=self.render if renderer_available() else None,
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
                self.collect_feeds(fetcher)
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

    def collect_feeds(self, fetcher: PublicFetcher) -> None:
        poll = poll_wewe(fetcher, limit=25)
        self.store.status("wewe_rss", SourceState(
            status=poll.status, updated_at=poll.checked_at, detail=WEWE_DETAILS[poll.status],
        ))
        article_fetcher = fetcher.fast_requests(connect=2.5, read=4).limited(12)
        with ThreadPoolExecutor(max_workers=4) as pool:
            tasks = [pool.submit(self.ingest_feed, article_fetcher, entry) for entry in poll.items]
            for task in tasks:
                try:
                    task.result()
                except (FetchError, ProvenanceError):
                    continue

    def collect_early(self, fetcher: PublicFetcher) -> None:
        network = fetcher.fast_requests(connect=2, read=3).limited(7)

        def find(term: tuple[str, tuple[str, ...]]):
            query, markers = term
            return search_public_web(network, query, 3, accept=lambda row: any(word in row.title for word in markers))

        with ThreadPoolExecutor(max_workers=4) as pool:
            candidates = {row.url: row for group in pool.map(find, EARLY_TERMS) for row in group}

        def ingest(candidate) -> None:
            try:
                doc = network.get(candidate.url)
                source = doc
                if renderer_available() and should_render(doc):
                    doc = self.render(doc)
                page = extract_page(doc)
                item = FeedEntry(doc.url, page.title, page.description or page.text, "", source)
                self.ingest_feed(network, item, article=doc, is_subscription=False)
            except (FetchError, ProvenanceError):
                return

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(ingest, list(candidates.values())[:8]))

    def ingest_feed(self, fetcher: PublicFetcher, entry: FeedEntry, *, article: FetchedDocument | None = None,
                    is_subscription: bool = True) -> None:
        key = "research-lead-" + sha256_text(canonical_url(entry.url))[:32]
        old = self.store.get(key)
        evidence = [make_proof(self.snapshots, entry.document, "订阅流原文", "feed", quote=entry.title)] if is_subscription else []
        if evidence and old and old.evidence and old.evidence[0].sha256 == evidence[0].sha256 and len(old.evidence) > 1:
            return
        summary = entry.summary
        try:
            document = article or fetcher.get(entry.url)
            if article is None and renderer_available() and should_render(document):
                document = self.render(document)
            page = extract_page(document)
            summary = page.description or page.text or summary
            kind = "rendered" if "Crawl4AI" in document.reason else "notice"
            evidence.append(make_proof(self.snapshots, document, page.title, kind, quote=summary[:260]))
        except FetchError:
            pass
        if not evidence:
            return
        with self.lead_lock:
            old = self.store.get(key)
            item = ResearchItem(
                id=key, title=entry.title, status="lead", region="cn",
                description=normalize_text(summary)[:1200], published_at=entry.published_at or (old.published_at if old else ""),
                software_track=classify_software(entry.title, summary),
                captured_at=old.captured_at if old else entry.document.fetched_at,
                evidence=merge_proofs(old.evidence if old else [], evidence), associations=old.associations if old else [],
                enriched_at=old.enriched_at if old else "",
            )
            repository_url = next((link.url for link in item.associations
                                   if link.kind == "repository" and link.status == "verified"), "")
            item.signals = calculate_signals(item, self.store.observations(item.id, repository_url) if repository_url else [])
            self.store.put(item)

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

    def enrich_item(self, item: ResearchItem, fetcher: PublicFetcher) -> None:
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
                                              official_urls=official_urls, official_links=official_links)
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

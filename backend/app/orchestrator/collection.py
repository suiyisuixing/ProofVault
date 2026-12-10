import hashlib
import logging
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from functools import partial
from itertools import zip_longest
from urllib.parse import urlsplit

import httpx

from app.audit.models import AiAudit
from app.audit.recording import RunRecorder
from app.config import Settings, SettingsStore
from app.connectors.cn_sources.content_extractor import extract_articles
from app.connectors.cn_sources.free_search import discover_domestic, search_public_web
from app.connectors.cn_sources.gitee_bilibili_connector import bilibili_article, discover_gitee, is_bilibili_video
from app.connectors.cn_sources.portal import PortalHomepage
from app.connectors.common import Article, Candidate, Capture, valid_link
from app.connectors.global_sources.devpost_community_connector import (
    devpost_article, discover_arxiv, discover_devpost, discover_hn, is_devpost_project,
)
from app.connectors.global_sources.github_connector import RepoDetails, discover_github, enrich_repo
from app.connectors.papers import discover_papers
from app.db.entity_merge import metric_key, project_name_key, project_repo_key
from app.db.repository import Repository
from app.editorial import classified_record
from app.extractor.refinement import refine_record
from app.fetching import FetchError, FetchedDocument, PublicFetcher, open_fetcher
from app.provenance_gate import ProvenanceError, metric_occurs, normalize_text, repo_identity
from app.schemas import DEFAULT_SECTIONS, CollectJobCreate, ConcreteSection, GithubTelemetry, IntelligenceRecord, JobEvent, JobStage, MetricItem, Region

LOGGER = logging.getLogger(__name__)
TECH_CONTEXT = re.compile(
    r"(?:framework|repository|software|open.source|github|release)|开源|框架|软件|获奖|大赛",
    re.I,
)


@dataclass
class Group:
    region: Region
    name: str
    repo_url: str
    articles: list[Article] = field(default_factory=list)
    repo: RepoDetails | None = None


def region_for_url(url: str) -> Region:
    host = (urlsplit(url).hostname or "").rstrip(".")
    if host.endswith((".cn", ".中国")) or host in {"gitee.com", "www.gitee.com", "bilibili.com", "www.bilibili.com"}:
        return "cn"
    return "global"


def extract_candidate(
    fetcher: PublicFetcher, candidate: Candidate, query: str, *, direct: bool = False,
    recorder: RunRecorder | None = None,
) -> tuple[list[Article], FetchedDocument | None]:
    document = None
    try:
        document = fetcher.get(candidate.url)
        if is_devpost_project(document.url):
            articles = [devpost_article(document)]
        elif is_bilibili_video(document.url):
            articles = [bilibili_article(document)]
        elif (
            urlsplit(document.url).hostname == "api.github.com"
            and repo_identity(document.url)
        ):
            # Archive the public repository projection in the telemetry stage.
            articles = []
        else:
            articles = extract_articles(document, query, direct=direct)
    except (FetchError, ProvenanceError) as error:
        if document and recorder:
            recorder.reject("extract", candidate.url, str(error))
        if isinstance(error, PortalHomepage):
            return [], document
        articles = []
    root = repo_identity(document.url if document else candidate.url)
    if not articles and (candidate.support or root):
        summary = candidate.support.source.quote[:220] if candidate.support else ""
        name = root[-1] if root else candidate.title
        articles = [Article(name, summary, [])]
    for article in articles:
        if candidate.support:
            article.evidence.append(candidate.support)
        if root:
            article.repo_url = document.url if document else candidate.url
            article.name = root[-1]
    if document and not articles and recorder:
        recorder.reject("extract", candidate.url, "页面未提取到可核验的具体项目")
    return articles, document


def preferred_repo(article: Article) -> str:
    return article.repo_url or next((url for url in article.links if project_repo_key(url)), "")


def describe_match(left: str, right: str) -> bool:
    left_key, right_key = project_name_key(left), project_name_key(right)
    return len(left_key) >= 2 and left_key == right_key


def add_to_groups(groups: list[Group], article: Article, region: Region) -> None:
    repo = preferred_repo(article)
    key = project_repo_key(repo)
    names = [group for group in groups if describe_match(group.name, article.name)]
    match = next((group for group in groups if key and project_repo_key(group.repo_url) == key), None)
    if match is None:
        compatible = [group for group in names if not (key and group.repo_url) or project_repo_key(group.repo_url) == key]
        verified_keys = {project_repo_key(group.repo_url) for group in compatible if group.repo_url}
        if len(verified_keys) <= 1:
            match = next(iter(compatible), None)
    if match is None:
        groups.append(Group(region, article.name, repo, [article]))
        return
    match.repo_url = match.repo_url or repo
    match.articles.append(article)


def mentions_name(text: str, name: str) -> bool:
    value = re.escape(name.strip())
    if not value:
        return False
    if name.isascii():
        return bool(re.search(rf"(?<![A-Za-z0-9]){value}(?![A-Za-z0-9])", text, re.I))
    return name.casefold() in text.casefold()


def belongs_to_target(article: Article, name: str, repo: str) -> bool:
    if not project_name_key(name):
        return True
    requested_repo = project_repo_key(repo)
    hint = project_repo_key(preferred_repo(article))
    if hint and hint == requested_repo:
        return True
    if requested_repo and hint:
        return False
    if describe_match(article.name, name):
        return True

    proof = "\n".join(item.source.quote for item in article.evidence)
    if requested_repo and requested_repo.split("/", 1)[-1] in proof.casefold():
        return True
    # A common term in a scholarly abstract is not a repository match.
    if any(item.source.domain == "export.arxiv.org" for item in article.evidence):
        return False
    if mentions_name(article.name, name):
        return not requested_repo or bool(TECH_CONTEXT.search(article.name + " " + proof))
    return not requested_repo and mentions_name(proof, name) and bool(TECH_CONTEXT.search(proof))


def coalesce_captures(evidence: list[Capture]) -> list[Capture]:
    grouped: dict[str, Capture] = {}
    for item in evidence:
        prior = grouped.get(item.source.url)
        if prior is None:
            grouped[item.source.url] = item
        elif prior.source.fetched_at == item.source.fetched_at:
            # Both projections came from the same HTTP response.
            grouped[item.source.url] = replace(
                prior, text="\n\n".join(dict.fromkeys((prior.text, item.text))),
                metrics=tuple(dict.fromkeys((*prior.metrics, *item.metrics))),
            )
    return list(grouped.values())


def make_record(group: Group, topic: str) -> tuple[IntelligenceRecord, dict[str, str]] | None:
    evidence: list[Capture] = [
        item for article in group.articles for item in article.evidence
    ]
    if group.repo:
        evidence.extend(group.repo.evidence)
    sources = []
    metrics: dict[tuple[str, str], MetricItem] = {}
    captures: dict[str, str] = {}
    for item in coalesce_captures(evidence):
        idx = len(sources)
        sources.append(item.source)
        captures[item.source.url] = item.text
        clean = normalize_text(item.text)
        for label, value in item.metrics:
            if metric_occurs(value, clean):
                metric = MetricItem(label=label, value=value, ref_idx=idx)
                metrics.setdefault(metric_key(metric), metric)
    if not sources:
        return None
    repo = group.repo.telemetry if group.repo else GithubTelemetry()
    primary = group.articles[0]
    best_award = next(
        (article.award for article in group.articles if article.award.tier),
        next((article.award for article in group.articles if article.award.event), primary.award),
    )
    summary = next((article.summary for article in group.articles if article.summary), "")
    summary = summary or (group.repo.summary if group.repo else "") or sources[0].quote[:220]
    video = next((article.video_url for article in group.articles if article.video_url), "")
    identity = project_repo_key(repo.url) or (sources[0].url + "\0" + project_name_key(group.name))
    digest = hashlib.sha256(identity.encode()).hexdigest()[:24]
    return IntelligenceRecord(
        id=f"collect-{digest}", region=group.region, topic=topic or "未分类",
        name=group.name, summary=summary, subtitle=summary[:120], award=best_award,
        github=repo, video_url=video, metrics=list(metrics.values()), sources=sources,
    ), captures


def stage_budget(timeout: int, ceiling: int) -> int:
    return min(ceiling, max(8, timeout * 2))


def discover(
    fetcher: PublicFetcher, scopes: list[Region], query: str, limit: int, settings: Settings,
    *, radar: bool, target: bool, channels: tuple[ConcreteSection, ...] | None = None,
) -> list[tuple[Region, Candidate]]:
    work: list[tuple[Region, Callable[[], list[Candidate]]]] = []
    awards = channels is None or "awards" in channels
    github = channels is None or "github" in channels
    if "cn" in scopes:
        if github and (radar or channels is not None):
            work.append(("cn", partial(discover_gitee, fetcher, limit)))
        if awards:
            year_suffix = str(datetime.now(UTC).year) if radar else ""
            cn_query = normalize_text(f"{query} {year_suffix}")
            work.append(("cn", partial(discover_domestic, fetcher, cn_query, limit, radar=radar)))
    if "global" in scopes:
        if github:
            token = settings.github_token.get_secret_value()
            work.append(("global", partial(discover_github, fetcher, query, limit, token, radar=radar)))
        if awards:
            work.append(("global", partial(discover_devpost, fetcher, query, limit,
                                           winners_only=radar or channels is not None)))
        if query and channels is None:
            work.extend([
                ("global", partial(discover_hn, fetcher, query, limit)),
                ("global", partial(discover_arxiv, fetcher, query, limit)),
            ])
        if target and awards:
            work.append(("global", partial(search_public_web, fetcher, f"{query} open source award", min(4, limit))))
    batches: list[list[tuple[Region, Candidate]]] = []
    with ThreadPoolExecutor(max_workers=6) as workers:
        pending = [(region, workers.submit(task)) for region, task in work]
        for region, future in pending:
            try:
                batches.append([(region, item) for item in future.result()])
            except (FetchError, ProvenanceError):
                continue
    result = []
    seen = set()
    for round_robin in zip_longest(*batches):
        for item in round_robin:
            if item:
                _, candidate = item
                key = candidate.url, candidate.support.source.url if candidate.support else ""
                if key not in seen:
                    result.append(item)
                    seen.add(key)
    return result[: limit * max(len(scopes), 1)]


class CollectionRunner:
    def __init__(
        self, repository: Repository, settings: SettingsStore,
        transport: httpx.BaseTransport | None = None,
        model_transport: httpx.BaseTransport | None = None,
    ):
        self.repository = repository
        self.settings = settings
        self.transport = transport
        self.model_transport = model_transport

    def run(self, job_id: str) -> None:
        payload = self.repository.job_request(job_id)
        if payload is None:
            return
        added: list[str] = []
        updated: set[str] = set()
        try:
            settings = self.settings.read()
            recorder = RunRecorder(job_id, self.repository.audit, self.repository.snapshots, settings)
            scopes = [
                region for region, enabled in (("cn", settings.enable_cn_sources), ("global", settings.enable_global_sources))
                if enabled and payload.region in {"all", region}
            ]
            planned = payload.mode == "radar" or bool(payload.model_fields_set & {"section", "sections", "language"}) or (
                set(settings.enabled_sections) != set(DEFAULT_SECTIONS)
            )
            selected = list(dict.fromkeys(
                [payload.section] if payload.section != "all" else payload.sections or settings.enabled_sections
            ))
            channels = tuple(section for section in selected if section != "papers") if planned else None
            paper_records = []
            with open_fetcher(settings, self.transport) as fetcher:
                query = payload.query if payload.mode != "radar" or payload.sections is None else ""
                if planned and "papers" in selected and "global" in scopes:
                    paper_fetcher = recorder.fetcher(fetcher, "discover").limited(
                        stage_budget(settings.request_timeout_sec, 45)
                    )
                    papers = discover_papers(paper_fetcher, query, min(16, max(4, payload.max_items)))
                    for paper in papers:
                        recorder.found([entry.source.url for entry in paper.evidence])
                        paper_records.append(paper.record(query or "论文迭代"))
                if channels == ():
                    self.stage(job_id, 2, "extract", 25, f"已提取 {len(paper_records)} 篇论文的公开元数据")
                    self.stage(job_id, 3, "github_telemetry", 60, "正在整理论文版本和原始链接")
                    groups, topic = [], query
                else:
                    groups, topic = self.prepare(job_id, payload, scopes, settings, fetcher, recorder, channels=channels)
            self.stage(job_id, 4, "verify_persist", 80, "正在执行原文锚点核验与模型精炼入库")
            records = []
            for group in groups:
                result = make_record(group, topic)
                if result is None:
                    continue
                record, captures = result
                if channels:
                    if channels == ("github",):
                        record = record.model_copy(update={"section": "github"})
                    record = classified_record(record, self.repository.snapshots, captures)
                    section = record.section
                    if section not in channels:
                        if channels == ("awards",):
                            recorder.reject("extract", record.sources[0].url, "缺少与该项目对应的可核验获奖结果")
                        continue
                    record = record.model_copy(update={"id": f"{record.id}-{section}"})
                records.append((record, captures))
            if planned:
                buckets = [[item for item in [*paper_records, *records] if item[0].section == section]
                           for section in selected]
                records = [item for row in zip_longest(*buckets) for item in row if item is not None]
            for record, captures in records:
                if len(added) + len(updated) >= payload.max_items:
                    break
                audit = AiAudit(project_id=record.id, project_name=record.name)
                try:
                    refined = refine_record(
                        record, captures, settings, self.repository.snapshots, self.model_transport,
                        audit=audit, language=payload.language,
                    )
                    refreshed = {field for field in ("summary", "subtitle")
                                 if getattr(refined, field) != getattr(record, field)}
                    saved, inserted = self.repository.merge_project(
                        refined, captures=captures, refresh_prose=refreshed, run=recorder.with_project(audit),
                        separate_section=planned,
                    )
                except ProvenanceError as error:
                    recorder.rejected_project(audit, str(error))
                    continue
                if inserted:
                    added.append(saved.id)
                elif saved.id not in added:
                    updated.add(saved.id)
            success = bool(added or updated)
            detail = f"已核验入库 {len(added)} 个新项目，合并更新 {len(updated)} 个项目"
            if not success:
                detail = "未获得可核验的项目来源" if scopes else "所选区域的信源发现已在设置中关闭"
            self.final(job_id, added, detail, success=success)
        except Exception as error:
            LOGGER.error("采集任务 %s 执行失败（%s）", job_id, type(error).__name__)
            self.final(job_id, added, "采集执行失败，已提交的项目仍可查看", success=False)

    def prepare(
        self, job_id: str, payload: CollectJobCreate, scopes: list[Region],
        settings: Settings, fetcher: PublicFetcher, recorder: RunRecorder,
        *, channels: tuple[ConcreteSection, ...] | None = None,
    ) -> tuple[list[Group], str]:
        query = normalize_text(payload.query)
        target = payload.mode == "target"
        radar = payload.mode == "radar"
        limit = min(16, max(4, payload.max_items * 2))
        discover_fetcher = recorder.fetcher(fetcher, "discover").limited(stage_budget(settings.request_timeout_sec, 35))
        primary_articles: list[Article] = []
        primary_page = None
        url_like = target and bool(re.match(r"https?://", query, re.I))
        direct = valid_link(query) if url_like else ""
        region = scopes[0] if len(scopes) == 1 else region_for_url(direct) if direct else "global"
        seed = query
        if radar and channels is not None and payload.sections is not None:
            seed = ""
        linked_repo = ""
        if direct and scopes:
            recorder.found([direct])
            primary_articles, primary_page = extract_candidate(
                recorder.fetcher(discover_fetcher, "extract"), Candidate(direct), "", direct=True, recorder=recorder,
            )
            if primary_articles:
                seed = primary_articles[0].name
                linked_repo = preferred_repo(primary_articles[0])
            else:
                seed = ""
        candidates = (
            discover(discover_fetcher, scopes, seed, limit, settings, radar=radar, target=target, channels=channels)
            if scopes and (radar or seed) and (not url_like or direct) else []
        )
        recorder.found([candidate.url for _, candidate in candidates])
        self.stage(job_id, 2, "extract", 25, f"发现 {len(candidates) + bool(direct and scopes)} 个候选来源，正在提取原文")

        groups: list[Group] = []
        if primary_articles:
            for article in primary_articles:
                add_to_groups(groups, article, region)
        documents = {}
        if primary_page:
            documents[project_repo_key(primary_page.url)] = primary_page
        extraction = recorder.fetcher(fetcher, "extract").limited(stage_budget(settings.request_timeout_sec, 40))
        selected = [(scope, candidate) for scope, candidate in candidates if candidate.url != direct]
        with ThreadPoolExecutor(max_workers=5) as workers:
            pending = [
                (scope, candidate, workers.submit(extract_candidate, extraction, candidate, seed if not radar else "",
                                                  recorder=recorder))
                for scope, candidate in selected
            ]
            for scope, candidate, task in pending:
                articles, document = task.result()
                if document and (key := project_repo_key(document.url)):
                    documents[key] = document
                matches = [article for article in articles if not target or belongs_to_target(article, seed, linked_repo)]
                if articles and not matches:
                    recorder.reject("extract", candidate.url, "候选来源无法与目标项目建立可核验关联")
                for article in matches:
                    if target and not (direct and len(primary_articles) > 1):
                        article.name = seed or article.name
                    add_to_groups(groups, article, scope)

        groups = groups[: min(limit, payload.max_items + 2)]
        for group in groups:
            links = list(dict.fromkeys(link for article in group.articles for link in article.links))
            for link in links[:4]:
                if project_repo_key(link) or any(item.source.url == link for a in group.articles for item in a.evidence):
                    continue
                recorder.found([link])
                related, _ = extract_candidate(extraction, Candidate(link), group.name, recorder=recorder)
                group.articles.extend(article for article in related if belongs_to_target(article, group.name, group.repo_url))

        self.stage(job_id, 3, "github_telemetry", 60, f"已提取 {len(groups)} 个候选项目，正在对账仓库及最新提交")
        telemetry = recorder.fetcher(fetcher, "github_telemetry").limited(stage_budget(settings.request_timeout_sec, 50))
        with ThreadPoolExecutor(max_workers=4) as workers:
            pending = [
                (group, workers.submit(enrich_repo, telemetry, settings, group.repo_url,
                                       site_document=documents.get(project_repo_key(group.repo_url))))
                for group in groups if group.repo_url
            ]
            for group, task in pending:
                try:
                    group.repo = task.result()
                except FetchError:
                    continue
        return groups, (seed if not url_like else "目标挖掘") or "日常雷达"

    def stage(self, job_id: str, step: int, stage: JobStage, progress: int, message: str) -> None:
        self.repository.record_job_event(JobEvent(
            job_id=job_id, step=step, stage=stage, status="running", progress=progress, message=message,
        ))

    def final(self, job_id: str, added: list[str], message: str, *, success: bool) -> None:
        self.repository.record_job_event(JobEvent(
            job_id=job_id, step=4, stage="verify_persist", status="done" if success else "failed",
            progress=100, message=message, added_count=len(added), added_ids=added,
        ))
        self.repository.finish_archives(job_id, success=success)

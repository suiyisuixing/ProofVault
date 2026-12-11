import logging
import re
from collections import Counter, OrderedDict
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from functools import partial
from threading import Lock
from time import monotonic
from urllib.parse import parse_qsl, urlencode, urlsplit

import httpx

from app.analytics.noise_filter import category_for, project_category
from app.config import Settings
from app.connectors.common import valid_link
from app.db.repository import Repository
from app.fetching import open_fetcher
from app.provenance_gate import repo_identity
from app.search import providers
from app.search.models import LiveSearchRequest, LiveSearchResponse, SearchItem
from app.search.papers import arxiv_identifier
from app.search.providers import Channel
from app.search.queries import expand_queries

SEARCH_BUDGET_SECONDS = 3.15
FAST_RESPONSE_SECONDS = 2.75
CACHE_TTL_SECONDS = 300
CACHE_CAPACITY = 96
PER_SOURCE_LIMIT = 25
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SearchTask:
    source: str
    query: str
    fetch: Channel


@dataclass(frozen=True)
class WebResults:
    items: list[SearchItem]
    sources: list[str]


def tasks_for(request: LiveSearchRequest, queries: list[str], github_token: str) -> list[SearchTask]:
    text = queries[-1]  # Prefer translated English for the first pass on international indexes.
    section = request.section
    papers = section in {"all", "papers"}
    repos = section in {"all", "github"}
    contests = section in {"all", "awards"}
    global_sources = request.region != "cn"
    domestic_sources = request.region != "global"
    tasks: list[SearchTask] = []
    bilingual: list[SearchTask] = []

    def add(name: str, term: str, channel: Channel, *, also_original: bool = False) -> None:
        tasks.append(SearchTask(name, term, channel))
        if also_original and len(queries) > 1:
            bilingual.append(SearchTask(name, request.query, channel))

    if global_sources and papers:
        add("openalex", text, partial(providers.openalex, region="global"), also_original=True)
        add("huggingface_papers", text, providers.huggingface, also_original=True)
        add("arxiv", "\n".join(queries), providers.arxiv)
    if domestic_sources and papers:
        domestic_paper_query = text if request.region == "all" else request.query
        add("openalex_cn", domestic_paper_query, partial(providers.openalex, region="cn"),
            also_original=domestic_paper_query != request.query)
    if global_sources and repos:
        add("github_api", text, partial(providers.github, token=github_token), also_original=True)
        add("github_recent", text, partial(providers.github, token=github_token, recent=True), also_original=True)
        add("hn_algolia", text, providers.hacker_news, also_original=True)
    if domestic_sources and repos:
        add("gitee", request.query, providers.gitee)
    if global_sources and contests:
        add("devpost", text, partial(providers.devpost, winners_only=section == "awards"), also_original=True)
    if domestic_sources:
        add("bing_cn", request.query, partial(providers.indexed_web, engine="bing", region="cn", section=section))
        add("duckduckgo", request.query,
            partial(providers.indexed_web, engine="duckduckgo", region="cn", section=section))
    if global_sources and repos:
        add("huggingface_spaces", text, providers.huggingface_spaces)
    if domestic_sources and repos:
        for platform, site in (("oschina", "oschina.net"), ("juejin", "juejin.cn"), ("bilibili", "bilibili.com")):
            add(platform, request.query, partial(providers.indexed_web, engine="duckduckgo", region="cn",
                                                  section="github", site=site))
    if global_sources and contests:
        add("kaggle", text, partial(providers.indexed_web, engine="duckduckgo", region="global",
                                    section="awards", site="kaggle.com"))
    if domestic_sources and contests:
        add("university_awards", request.query, partial(providers.indexed_web, engine="bing", region="cn",
                                                       section="awards", site="edu.cn"))
    # Schedule the alternate language while priority sources are still making progress.
    return [*tasks[:10], *bilingual, *tasks[10:]]


def normalized_url(url: str) -> str:
    parts = urlsplit(url)
    query = urlencode(sorted(
        (key, value) for key, value in parse_qsl(parts.query)
        if not key.lower().startswith("utm_") and key.lower() not in {"fbclid", "gclid"}
    ))
    host = parts.netloc.casefold().removeprefix("www.")
    return f"{host}{parts.path.rstrip('/')}?{query}" if query else f"{host}{parts.path.rstrip('/')}"


def item_identities(item: SearchItem) -> set[str]:
    keys = {normalized_url(item.url)}
    if repo := repo_identity(item.url):
        keys.add("/".join(repo).casefold())
    if item.section == "papers":
        for url in (item.url, *item.extra_urls):
            if identifier := arxiv_identifier(url):
                keys.add("arxiv:" + re.sub(r"v\d+$", "", identifier.casefold()))
            elif urlsplit(url).hostname in {"doi.org", "dx.doi.org", "openalex.org"}:
                keys.add(normalized_url(url).casefold())
        title = re.sub(r"[^\w]", "", item.title.casefold())
        if len(title) >= 10:
            keys.add("paper-title:" + title)
    return keys


def local_matches(repository: Repository, request: LiveSearchRequest, queries: list[str]) -> list[SearchItem]:
    hits: dict[str, SearchItem] = {}
    docs = repository.documentation_repos()
    for query in queries:
        response = repository.list_projects(region=request.region, section=request.section, q=query)
        for project in response.items:
            if not project.sources:
                continue
            first = project.sources[0]
            link = valid_link(project.paper.abs_url if project.paper else project.github.url)
            main_url = link or valid_link(first.url)
            if not main_url:
                continue
            item = providers.result_item(
                url=main_url, title=project.editorial_title or project.name, source="本地库",
                region=project.region, section=project.section or "github",
                snippet=project.editorial_body or project.summary,
                links=tuple(source.url for source in project.sources),
                highlights=(providers.count_label(project.github.stars, "Stars") if project.github.has_repo else "",
                            project.award.tier),
                published_at=project.paper.published_at if project.paper else "",
            )
            if item:
                hits[project.id] = item.model_copy(update={
                    "id": project.id, "origin": "local_vault", "in_vault_project_id": project.id,
                    "research_category": project_category(project, docs),
                })
    return list(hits.values())


def combine_channels(channels: list[list[SearchItem]], request: LiveSearchRequest) -> list[SearchItem]:
    results: list[SearchItem] = []
    seen: dict[str, int] = {}
    for index in range(max(map(len, channels), default=0)):
        for channel in channels:
            if index >= len(channel):
                continue
            item = channel[index]
            if request.region not in {"all", item.region} or request.section not in {"all", item.section}:
                continue
            keys = item_identities(item)
            existing_indices = {seen[key] for key in keys if key in seen}
            if existing_indices:
                position = min(existing_indices)
                first = results[position]
                extra = list(dict.fromkeys((*first.extra_urls, item.url, *item.extra_urls)))
                results[position] = first.model_copy(update={
                    "extra_urls": [url for url in extra if url != first.url][:8],
                })
            else:
                position = len(results)
                results.append(item)
            for key in keys:
                seen[key] = position
    return results


class LiveSearch:
    def __init__(
        self, repository: Repository, transport: httpx.BaseTransport | None, *, budget: float = SEARCH_BUDGET_SECONDS,
    ):
        self.repository = repository
        self.transport = transport
        self.budget = budget
        self.pool = ThreadPoolExecutor(max_workers=12, thread_name_prefix="proofvault-search")
        self.cache: OrderedDict[tuple, tuple[float, WebResults]] = OrderedDict()
        self.lock = Lock()

    def close(self) -> None:
        self.pool.shutdown(wait=False, cancel_futures=True)

    def search(self, request: LiveSearchRequest, settings: Settings) -> LiveSearchResponse:
        started = monotonic()
        deadline = started + self.budget
        queries = expand_queries(request.query, request.region)
        token = settings.github_token.get_secret_value()
        # The URL of a changed proxy and the presence of a token affect reachability.
        # The cache never contains the token itself.
        cache_key = (request.query.casefold(), request.region, request.section, settings.outbound_proxy, bool(token))
        cached = None if request.force_refresh else self._cached(cache_key)
        local_job = self.pool.submit(local_matches, self.repository, request, queries)
        if cached is None:
            tasks = tasks_for(request, queries, token)
            web = self._fetch(tasks, request, settings, deadline)
            if web.items:
                self._remember(cache_key, web)
        else:
            web = cached
        local = self._local_result(local_job, deadline)
        docs = self.repository.documentation_repos()
        labelled = [
            item.model_copy(update={"research_category": category_for(
                title=item.title, urls=(item.url,), summary=item.snippet, documentation_repos=docs,
            )}) for item in web.items
        ]
        if request.early_research:
            local = [item for item in local if item.research_category == "early"]
            labelled = [item for item in labelled if item.research_category == "early"]
        found_locally = set().union(*(item_identities(item) for item in local))
        web_only = [item for item in labelled if found_locally.isdisjoint(item_identities(item))]
        # Keep meaningful local matches at the top without hiding the live web
        # behind a large local vault.
        local_limit = min(len(local), max(request.limit // 3, request.limit - len(web_only)))
        items = [*local[:local_limit], *web_only[:request.limit - local_limit]]
        return LiveSearchResponse(
            query=request.query, expanded_queries=queries, duration_ms=round((monotonic() - started) * 1000),
            local_matches_count=sum(item.origin == "local_vault" for item in items),
            web_matches_count=sum(item.origin == "live_web" for item in items),
            sources_queried=web.sources, items=items,
        )

    def _cached(self, key: tuple) -> WebResults | None:
        with self.lock:
            entry = self.cache.get(key)
            if entry is None:
                return None
            expires, value = entry
            if expires <= monotonic():
                del self.cache[key]
                return None
            self.cache.move_to_end(key)
            return value

    def _remember(self, key: tuple, results: WebResults) -> None:
        with self.lock:
            self.cache[key] = (monotonic() + CACHE_TTL_SECONDS, results)
            self.cache.move_to_end(key)
            while len(self.cache) > CACHE_CAPACITY:
                self.cache.popitem(last=False)

    def _fetch(
        self, tasks: list[SearchTask], request: LiveSearchRequest, settings: Settings, deadline: float,
    ) -> WebResults:
        jobs = {self.pool.submit(self._provider, task, settings, deadline): task for task in tasks}
        pending = set(jobs)
        rows: dict[Future[list[SearchItem]], list[SearchItem]] = {}

        def gather(until: float) -> None:
            nonlocal pending
            while pending and (remaining := until - monotonic()) > 0:
                finished, pending = wait(pending, timeout=remaining, return_when=FIRST_COMPLETED)
                for job in finished:
                    rows[job] = job.result()

        fast_deadline = min(deadline, monotonic() + FAST_RESPONSE_SECONDS)
        gather(fast_deadline)
        items = combine_channels([rows[job] for job in jobs if job in rows], request)
        # Prefer a quick complete page. Keep the grace period when the requested
        # number of distinct results has not yet arrived.
        if pending and len(items) < max(25, request.limit):
            gather(deadline)
            items = combine_channels([rows[job] for job in jobs if job in rows], request)
        queried = list(dict.fromkeys(task.source for job, task in jobs.items() if job in rows or job.running()))
        for job in pending:
            job.cancel()
        counts: Counter[str] = Counter()
        outcomes: Counter[str] = Counter()
        for job, task in jobs.items():
            counts[task.source] += len(rows.get(job, ()))
            outcomes[task.source] += int(job not in rows)
        logger.info("Live search source hits=%s unfinished=%s unique=%d", dict(counts), dict(outcomes), len(items))
        return WebResults(items[:180], queried)

    def _provider(self, task: SearchTask, settings: Settings, deadline: float) -> list[SearchItem]:
        if monotonic() >= deadline:
            return []
        try:
            with open_fetcher(settings, self.transport) as fetcher:
                return task.fetch(fetcher.limited(max(0, deadline - monotonic())), task.query, PER_SOURCE_LIMIT)
        except (ValueError, TypeError, KeyError, RecursionError) as error:
            logger.debug("Live search source %s did not return usable data (%s)", task.source, type(error).__name__)
            return []

    @staticmethod
    def _local_result(job: Future[list[SearchItem]], deadline: float) -> list[SearchItem]:
        if not wait([job], timeout=max(0, deadline - monotonic())).done:
            job.cancel()
            return []
        return job.result()

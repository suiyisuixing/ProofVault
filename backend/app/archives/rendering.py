import csv
import json
import re
from io import StringIO
from urllib.parse import quote, urlsplit

from app.analytics.award_state import vitality_label
from app.analytics.noise_filter import RepositorySet, project_category

from app.archives.models import DailyArticleCard, DailyArticleLink
from app.audit.models import AuditDetail
from app.editorial import (
    SECTION_NAMES, article_language, article_paragraphs, award_headline, metric_name, plain, rule_article, valid_article_url,
)
from app.schemas import IntelligenceRecord, OutputLanguage

SOURCE_LABELS = ("公开资料", "Public sources")


def markdown_text(text: str) -> str:
    cleaned = re.sub(r"\](?=[\[(]|:)", "] ", plain(text))
    # Neutralize leftover tag openers, including fragments that span formatting boundaries.
    return re.sub(r"<(?=[A-Za-z!/?])", "&lt;", cleaned)


def markdown_link(label: str, url: str) -> str:
    label = markdown_text(label)
    if not valid_article_url(url):
        return label
    label = re.sub(r"\\+(?=[\[\]]|$)", "", label)
    label = re.sub(r"([\[\]])", r"\\\1", label)
    destination = quote(url, safe=":/?#[]@!$&'*+,;=%-._~")
    return f"[{label}]({destination})"


def make_article(record: IntelligenceRecord, default_language: OutputLanguage = "zh",
                 documentation_repos: RepositorySet = frozenset()) -> DailyArticleCard:
    language = record.output_language or default_language
    english = article_language(record, language) == "en"
    section = record.section
    paper, award, repo = record.paper, record.award, record.github
    title, body = record.editorial_title, record.editorial_body
    if not (title and body):
        title, body = rule_article(record, language)
    elif record.editorial_origin == "public_source" and record.sources:
        # Reformat legacy rule-generated excerpts without rewriting archived evidence.
        quote = record.sources[0].quote
        if (quote.lstrip().startswith(("{", "[{")) and "“" in body) or (
            len(quote) > 500 and body.endswith("”") and body.endswith(plain(quote)[:500] + "”")
        ):
            _, body = rule_article(record, language)
    highlights: list[str] = []
    metric_highlight_refs: dict[str, int] = {}
    links: dict[str, DailyArticleLink] = {}

    def link(label: str, url: str) -> None:
        if valid_article_url(url) and url not in links:
            links[url] = DailyArticleLink(label=plain(label), url=url, domain=urlsplit(url).hostname or "")

    badge = ""
    if paper:
        if paper.version:
            version = f"{paper.previous_version} → {paper.version}" if paper.is_updated and paper.previous_version else paper.version
            stamp = f" ({paper.updated_at})" if paper.updated_at else ""
            badge = f"{version}{stamp}" if paper.is_updated else ""
            highlights.append((f"Version {version}" if english else f"版本 {version}") + stamp)
        link(("Abstract" if english else "论文主页") + (f" ({paper.version})" if paper.version else ""), paper.abs_url)
        link("Full text PDF" if english else "PDF 全文", paper.pdf_url)
        link("Source repository" if english else "开源代码库", paper.code_url)
    if headline := award_headline(record):
        highlights.append(headline)
    if award.tier:
        highlights.append(vitality_label(record.vitality, english=english))
    if repo.url:
        if repo.stars or any(item.domain == "api.github.com" for item in record.sources):
            highlights.append(f"Stars {repo.stars}" + (f" ({plain(repo.stars_delta)})" if repo.stars_delta else ""))
        if repo.license:
            highlights.append(plain(repo.license))
        if section == "github":
            link("Repository" if english else "开源仓库", repo.url)
    for index, metric in enumerate(record.metrics):
        if len(highlights) >= 6:
            break
        text = plain(metric_name(metric.label, english) if language != "original" else metric.label)
        condition = f" ({plain(metric.evidence.condition)})" if metric.evidence and metric.evidence.condition else ""
        label = f"{text} {plain(metric.value)}{condition}"
        metric_highlight_refs.setdefault(label, index)
        highlights.append(label)
    for source in record.sources:
        link(source.title or source.domain, source.url)
    if repo.url:
        link("Repository" if english else "开源仓库", repo.url)
    return DailyArticleCard(
        id=record.id, section=section,
        section_label=(SECTION_NAMES[section] if section else SOURCE_LABELS)[int(english)], region=record.region,
        region_label=("China" if english else "国内") if record.region == "cn" else ("Global" if english else "海外"),
        title=plain(title) or record.name, primary_url=next(iter(links), ""),
        paragraphs=article_paragraphs(body), highlights=list(dict.fromkeys(highlights))[:6],
        metric_highlight_refs=metric_highlight_refs, editorial_origin=record.editorial_origin,
        sources=record.sources, metrics=record.metrics, unverified_metrics=record.unverified_metrics,
        links=list(links.values()), updated_badge=badge, timestamp=record.updated_at or record.created_at,
        research_category=project_category(record, documentation_repos),
        software_track=record.software_track, award_date=record.award_date, event_date=record.event_date,
        first_captured_at=record.first_captured_at, latest_activity_at=record.latest_activity_at, vitality=record.vitality,
        latest_commit_at=record.latest_commit_at, latest_release_at=record.latest_release_at,
        commits_30d=record.commits_30d, active_weeks_90d=record.active_weeks_90d,
        activity_observed_at=record.activity_observed_at, activity_limits=record.activity_limits,
        award_headline=headline,
    )


def render_articles(articles: list[DailyArticleCard], *, notes: dict[str, str] | None = None) -> list[str]:
    lines = []
    for i, item in enumerate(articles, 1):
        title = markdown_link(item.title, item.primary_url) if item.primary_url else markdown_text(item.title)
        english = item.section_label == (SECTION_NAMES[item.section] if item.section else SOURCE_LABELS)[1]
        lines.extend((f"## {i}. {title}", ""))
        if item.award_headline:
            lines.extend((markdown_text(item.award_headline), ""))
        dates = [(value, english_label if english else chinese) for value, chinese, english_label in (
            (item.event_date, "获奖/发布日", "Award/publication date"),
            (item.first_captured_at, "首次捕获日", "First captured"),
            (item.latest_commit_at, "最近观测提交", "Last observed commit"),
            (item.latest_release_at, "最近观测发版", "Last observed release"),
            (item.activity_observed_at, "观测时刻", "Observed at"),
        ) if value]
        if dates:
            lines.extend((" · ".join(f"{label} {markdown_text(value)}" for value, label in dates), ""))
        if item.activity_observed_at or item.activity_limits:
            labels = ("Commits in 30 days", "Weeks with commits in 90 days") if english else ("近 30 日提交", "近 90 日有提交的周数")
            unknown = "Unknown" if english else "待观测"
            counts = (item.commits_30d, item.active_weeks_90d)
            lines.extend((" · ".join(f"{label} {value if value is not None else unknown}" for label, value in zip(labels, counts)), ""))
        if item.activity_limits:
            prefix = "Observation limits" if english else "观测限制"
            lines.extend((prefix + " · " + " · ".join(map(markdown_text, item.activity_limits)), ""))
        if item.editorial_origin == "model_summary":
            lines.extend(("Model summary" if english else "模型概括", ""))
        for paragraph in item.paragraphs:
            lines.extend((markdown_text(paragraph), ""))
        highlights = [value for value in item.highlights if value != item.award_headline]
        if highlights:
            label = "Highlights: " if english else "重点数据："
            lines.extend((label + " · ".join(map(markdown_text, highlights)), ""))
        if item.links:
            label = "Links: " if english else "相关链接："
            lines.extend((label + " · ".join(markdown_link(link.label, link.url) for link in item.links), ""))
        if notes and (note := notes.get(item.id)):
            lines.extend(("Reading notes" if english else "研读批注", ""))
            lines.extend(f"    {line}" for line in note.splitlines())
            lines.append("")
    return lines


def render_audit(records: list[IntelligenceRecord], audits: list[AuditDetail], *, opened: bool = False,
                 english: bool = False) -> list[str]:
    heading = "Collection and verification history" if english else "运行与爬取记录"
    lines = ["<details open>" if opened else "<details>", f"<summary>{heading}</summary>", ""]
    for entry in reversed(audits):
        run = entry.summary
        query = " · ".join(dict.fromkeys(filter(None, (run.query, *entry.queries_executed))))
        counts = (f"Found {run.discovered_urls_count} URLs · Fetched {run.fetched_ok_count}" if english else
                  f"发现 URL {run.discovered_urls_count} · 抓取成功 {run.fetched_ok_count}")
        stats = (f"Rejected {run.rejected_count}, saved {run.added_count}, refreshed {run.updated_count}"
                 if english else f"拒收 {run.rejected_count} · 新增 {run.added_count} · 更新 {run.updated_count}")
        lines.append(f"- {markdown_text(run.started_at)} · {run.mode} · {run.status} · {counts} · {stats}")
        if query:
            lines.append("  - " + ("Search: " if english else "检索词：") + markdown_text(query))
        providers = list(dict.fromkeys(model for audit in entry.ai_audits for model in audit.attempted_providers))
        lines.append("  - " + ("Models: " if english else "模型：") +
                     markdown_text(" → ".join(providers) or run.ai_provider_used))
        for item in entry.url_logs:
            reason = markdown_text(item.reason)
            lines.append(f"  - {markdown_link(item.url, item.url)} · HTTP {item.http_code or '—'} · {item.outcome} · {reason}")
        rejected = sum(len(audit.rejected_hallucinations) for audit in entry.ai_audits)
        if rejected:
            lines.append(f"  - {'Rejected model suggestions: ' if english else '拦截模型候选：'}{rejected}")
    seen = set()
    if records:
        lines.extend(("", "Source excerpts" if english else "来源原文", ""))
    for record in records:
        for source in record.sources:
            identity = source.url, source.quote, source.fetched_at
            if identity in seen:
                continue
            seen.add(identity)
            cited = markdown_link(source.title or source.domain, source.url)
            lines.append(f"- {cited} · {markdown_text(source.status)} · {markdown_text(source.fetched_at)}")
            lines.append(f"  > {markdown_text(source.quote)}")
            if source.raw_sha256:
                lines.append(f"  > 本地原始快照 SHA-256 `{source.raw_sha256}` · {markdown_text(source.anchor)}")
    for record in records:
        for candidate in record.repository_candidates:
            verdict = {"matched": "匹配", "insufficient": "证据不足", "not_checked": "未检查", "fetch_failed": "采集失败"}
            lines.append(f"- {markdown_link(candidate.role, candidate.url)} · {verdict[candidate.status]} · "
                         f"{markdown_text(candidate.reason)}")
            if candidate.quote:
                lines.append(f"  > {markdown_text(candidate.quote)}")
    seen_metrics = set()
    for record in records:
        for metric in [*record.metrics, *record.unverified_metrics]:
            verdict = metric.evidence
            identity = (record.id, metric.label, metric.value, verdict.quote if verdict else "")
            if verdict is None or identity in seen_metrics:
                continue
            seen_metrics.add(identity)
            label = f"{record.name} · {metric.label} {metric.value}"
            if verdict.status != "matched":
                lines.append(f"- {markdown_text(label)} · {markdown_text(verdict.reason)}")
            elif 0 <= metric.ref_idx < len(record.sources):
                source = record.sources[metric.ref_idx]
                ref = markdown_link(verdict.anchor or source.title or source.domain, source.url)
                lines.append(f"- {markdown_text(label)} · {ref}")
                lines.append(f"  > {markdown_text(verdict.quote)}")
    lines.extend(("", "</details>"))
    return lines


def render_markdown(records: list[IntelligenceRecord], *, language: OutputLanguage = "zh", opened: bool = False) -> str:
    title = "ProofVault Intelligence Brief" if language == "en" else "ProofVault 科技情报核验简报"
    cards = [make_article(record, language) for record in records]
    return "\n".join([f"# {title}", "", *render_articles(cards, notes={r.id: r.curation.notes for r in records}),
                      *render_audit(records, [], opened=opened, english=language == "en")]).rstrip() + "\n"


def csv_cell(value: str | int) -> str | int:
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def render_csv(records: list[IntelligenceRecord], *, include_notes: bool = False) -> str:
    output = StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow((
        "项目ID", "项目名称", "赛区", "课题", "赛事全称", "奖项等级", "年份", "仓库链接",
        "Stars", "Forks", "Issues", "赛后活跃", "活跃判定", "获奖/发布日", "首次捕获日", "最新开发异动日",
        "最近观测提交", "最近观测发版", "近 30 日提交", "近 90 日有提交的周数", "活动观测时刻", "活动观测限制",
        "已确认归属的公开仓库", "仓库候选及归属判定", "来源序号", "来源标题", "来源链接",
        "抓取时间", "状态", "原文引文", "快照路径", "指标及判定", *(("研读批注",) if include_notes else ()),
    ))
    for record in records:
        for idx, source in enumerate(record.sources, start=1):
            metric_evidence = [
                metric.model_dump(by_alias=True)
                for metric in [*record.metrics, *record.unverified_metrics]
                if metric.ref_idx == idx - 1
            ]
            writer.writerow(map(csv_cell, (
                record.id, record.name, record.region, record.topic, record.award.event,
                record.award.tier, record.award.year, record.github.url, record.github.stars if record.github.has_repo else "",
                record.github.forks if record.github.has_repo else "", record.github.issues if record.github.has_repo else "", vitality_label(record.vitality), record.vitality,
                record.event_date, record.first_captured_at, record.latest_activity_at,
                record.latest_commit_at, record.latest_release_at,
                record.commits_30d if record.commits_30d is not None else "",
                record.active_weeks_90d if record.active_weeks_90d is not None else "",
                record.activity_observed_at, " · ".join(record.activity_limits), record.verified_repository_url,
                json.dumps([candidate.model_dump(by_alias=True) for candidate in record.repository_candidates], ensure_ascii=False),
                idx, source.title, source.url, source.fetched_at, source.status, source.quote,
                source.snapshot_path, json.dumps(metric_evidence, ensure_ascii=False), *((record.curation.notes,) if include_notes else ()),
            )))
    return "\ufeff" + output.getvalue()



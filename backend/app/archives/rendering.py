import csv
import re
from io import StringIO
from urllib.parse import quote, urlsplit

from app.analytics.award_state import vitality_label
from app.analytics.noise_filter import RepositorySet, project_category

from app.archives.models import DailyArticleCard, DailyArticleLink
from app.audit.models import AuditDetail
from app.editorial import (
    SECTION_NAMES, article_language, article_paragraphs, award_headline, metric_name, plain, rule_article, valid_article_url,
    wording_language,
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
    title, body = (record.editorial_title, record.editorial_body) if record.editorial_title and record.editorial_body else rule_article(record, language)
    highlights: list[str] = []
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
    for metric in record.metrics:
        if len(highlights) >= 6:
            break
        text = plain(metric_name(metric.label, english) if language != "original" else metric.label)
        if language != "original" and wording_language(text) != ("en" if english else "zh"):
            text = "Verified result" if english else "核验指标"
        highlights.append(f"{text} {plain(metric.value)}")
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
        links=list(links.values()), updated_badge=badge, timestamp=record.updated_at or record.created_at,
        research_category=project_category(record, documentation_repos),
        software_track=record.software_track, award_date=record.award_date, event_date=record.event_date,
        first_captured_at=record.first_captured_at, latest_activity_at=record.latest_activity_at, vitality=record.vitality,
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
            (item.latest_activity_at, "最新开发异动日", "Latest development activity"),
        ) if value]
        if dates:
            lines.extend((" · ".join(f"{label} {markdown_text(value)}" for value, label in dates), ""))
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
        "已确认归属的公开仓库", "来源序号", "来源标题", "来源链接",
        "抓取时间", "状态", "原文引文", "快照路径", *(("研读批注",) if include_notes else ()),
    ))
    for record in records:
        for idx, source in enumerate(record.sources, start=1):
            writer.writerow(map(csv_cell, (
                record.id, record.name, record.region, record.topic, record.award.event,
                record.award.tier, record.award.year, record.github.url, record.github.stars,
                record.github.forks, record.github.issues, vitality_label(record.vitality), record.vitality,
                record.event_date, record.first_captured_at, record.latest_activity_at, record.verified_repository_url,
                idx, source.title, source.url, source.fetched_at, source.status, source.quote,
                source.snapshot_path, *((record.curation.notes,) if include_notes else ()),
            )))
    return "\ufeff" + output.getvalue()



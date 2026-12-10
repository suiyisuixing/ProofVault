import re
from collections.abc import Mapping
from html import unescape

from app.award_evidence import verified_award
from app.connectors.common import ENGLISH_METRIC_LABEL, embedded_metric_only
from app.provenance_gate import (
    ProvenanceError, SnapshotStore, matching_source_texts, metric_occurs, normalize_text, repo_identity,
    validate_source_url,
)
from app.schemas import AwardInfo, IntelligenceRecord, OutputLanguage

SECTION_NAMES = {
    "papers": ("论文迭代", "Paper revisions"),
    "awards": ("比赛获奖", "Competition awards"),
    "github": ("GitHub 开源", "Open source"),
}
HAN = re.compile(r"[\u3400-\u9fff]")
LATIN = re.compile(r"[A-Za-z]")
NUMBER = re.compile(
    r"(?P<date>\d{4}(?:[-/]\d{1,2}[-/]\d{1,2}|\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日))"
    r"|(?P<version>v\d+(?:\.\d+)*)"
    r"|(?P<number>[+\-−]?(?:\d+(?:[.,]\d+)*|\.\d+)(?:\s*[%％])?)",
    re.I,
)
THOUSANDS = re.compile(r"^[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?%?$")
MARKDOWN_LINK = re.compile(r"!?\[([^\]\n]+)\]\([^)\n]*\)")
HTML_FRAGMENT = re.compile(r"<!--[\s\S]*?-->|<\?[\s\S]*?\?>|<![^>]*>|</?[A-Za-z][^>]*>")
HTML_ENTITY = re.compile(r"&(?:#[0-9]+|#x[0-9a-f]+|[a-z][a-z0-9]*);", re.I)
METRIC_NAMES = {
    "accuracy": "准确率", "precision": "精确率", "recall": "召回率",
    "latency": "延迟", "throughput": "吞吐量",
}
SENTENCE_BOUNDARY = re.compile(r"(?<=[。！？!?])|(?<=\.)\s+(?=\D)")
UNVERIFIED_NOTE = re.compile(
    r"[^：:]{0,45}(?:非(?:公告|报道|论文)正文|未经(?:核实|证实|验证)|虚构(?:数据|示例)|"
    r"(?:示例|演示)数据|仅供演示|(?:unverified|fabricated|synthetic|illustrative) (?:example|data))"
    r"[^：:]{0,24}[：:]", re.I,
)


def plain(value: str) -> str:
    value = HTML_FRAGMENT.sub("", HTML_ENTITY.sub(lambda match: unescape(match[0]), value))
    value = MARKDOWN_LINK.sub(r"\1", value)
    value = re.sub(r"(?m)^\s{0,3}(?:#{1,6}\s+|>\s+|[-*]\s+)", "", value)
    return normalize_text(value.replace("**", "").replace("\x60", "").replace(" | ", " · "))


def article_paragraphs(value: str) -> list[str]:
    return [clean for part in re.split(r"\n\s*\n", value) if (clean := plain(part))][:2]


def source_assertions(text: str) -> str:
    """Keep labelled examples out of factual comparisons without changing any source capture."""
    verified = []
    for line in text.splitlines():
        if UNVERIFIED_NOTE.match(line):
            continue
        cutoff = next((part.end() for part in SENTENCE_BOUNDARY.finditer(line)
                       if UNVERIFIED_NOTE.match(line, part.end())), len(line))
        verified.append(line[:cutoff])
    return normalize_text(" ".join(verified))


def classified_record(
    record: IntelligenceRecord, snapshots: SnapshotStore, captures: Mapping[str, str] | None = None,
) -> IntelligenceRecord:
    paper = record.section == "papers" or record.paper or any(
        source.domain in {"arxiv.org", "export.arxiv.org"} for source in record.sources
    )
    award = AwardInfo() if paper else verified_award(record, snapshots, captures)
    if paper:
        section = "papers"
    elif record.section == "github":
        section = "github"
    elif award.tier:
        section = "awards"
    else:
        repository = record.github.url or any(
            valid_article_url(source.url) and repo_identity(source.url) for source in record.sources
        )
        section = "github" if repository else None
    texts_by_source: dict[int, list[str]] = {}
    metrics = []
    for metric in record.metrics:
        index = metric.ref_idx
        if ENGLISH_METRIC_LABEL.fullmatch(metric.label) and 0 <= index < len(record.sources):
            if index not in texts_by_source:
                try:
                    originals = matching_source_texts(record.sources[index], snapshots, captures)
                except ProvenanceError:
                    originals = []
                texts_by_source[index] = list(map(normalize_text, originals))
            if embedded_metric_only(metric.label, metric.value, texts_by_source[index]):
                continue
        metrics.append(metric)
    if (section, award, metrics) == (record.section, record.award, record.metrics):
        return record
    classified = record.model_copy(update={"section": section, "award": award, "metrics": metrics})
    changes_award = award != record.award or (record.section == "awards" and section != "awards")
    if (changes_award or metrics != record.metrics) and (record.editorial_title or record.editorial_body):
        return editorial_record(classified, record.output_language or "zh")
    return classified


def wording_language(value: str) -> str:
    return "zh" if len(HAN.findall(value)) * 4 > len(LATIN.findall(value)) else "en"


def article_language(record: IntelligenceRecord, language: OutputLanguage) -> str:
    source = (record.sources[0].quote if record.sources else "") or record.summary
    return wording_language(source or record.name) if language == "original" else language


def metric_name(label: str, english: bool) -> str:
    if english:
        return next((name for name, translation in METRIC_NAMES.items() if label == translation), label)
    return METRIC_NAMES.get(label.casefold(), label)


def rule_facts(record: IntelligenceRecord, english: bool) -> list[str]:
    facts = []
    paper = record.paper
    if paper:
        if paper.version and paper.previous_version and paper.is_updated:
            facts.append(f"The arXiv paper moved from {paper.previous_version} to {paper.version}." if english else
                         f"这篇 arXiv 论文由 {paper.previous_version} 更新至 {paper.version}。")
        elif paper.version:
            facts.append(f"The paper is available as arXiv {paper.arxiv_id} {paper.version}." if english else
                         f"这篇论文已公开发布 arXiv {paper.arxiv_id} {paper.version} 版。")
        if stamp := (paper.updated_at if paper.is_updated else paper.published_at):
            facts.append(f"The version is dated {stamp}." if english else f"版本日期为 {stamp}。")
        note = plain(re.sub(r"^v\d+ → v\d+ 版本迭代(?:[：:]\s*|$)", "", paper.revision_note))
        if note:
            facts.append(f"The revision note reads “{note[:300].rstrip('。.!')}.”" if english else
                         f"修订说明写道“{note[:300].rstrip('。.!')}”。")
    award = record.award
    if award.tier:
        event = award.event or award.short_event
        if english:
            place = f" at {event}" if event else ""
            year = f" in {award.year}" if award.year else ""
            facts.append(f"The published results list the award as {award.tier}{place}{year}.")
        else:
            place = f"在{event}中" if event else ""
            year = f"{award.year} 年" if award.year else ""
            facts.append(f"获奖结果记载，该项目{year}{place}获得{award.tier}。")
    repo = record.github
    if repo.url:
        if repo.license:
            facts.append(f"The repository uses the {repo.license} license." if english else
                         f"仓库采用 {repo.license} 许可证。")
        if repo.stack:
            stack = (", " if english else "、").join(repo.stack[:5])
            facts.append(f"Its recorded tech stack includes {stack}." if english else f"已核验的技术栈包括 {stack}。")
        if repo.stars:
            facts.append(f"The snapshot records {repo.stars:,} stars." if english else
                         f"仓库快照记录了 {repo.stars:,} 颗星标。")
    if record.metrics:
        metrics = (", " if english else "，").join(
            f"{metric_name(metric.label, english)} {metric.value}" for metric in record.metrics[:3]
        )
        facts.append(f"The reported figures include {metrics}." if english else f"原文公布的指标包括 {metrics}。")
    return [plain(fact) for fact in facts]


def rule_article(record: IntelligenceRecord, language: OutputLanguage) -> tuple[str, str]:
    english = article_language(record, language) == "en"
    facts = rule_facts(record, english)
    name = plain(record.name)
    source = record.summary or (record.sources[0].quote if record.sources else "")
    original = plain(source_assertions(source))
    if original and language != "original" and wording_language(original) != ("en" if english else "zh"):
        original = (f"The original source states “{original[:500]}”" if english else
                    f"来源原文写道“{original[:500]}”")
    separator = " " if english else ""
    body = "\n\n".join(filter(None, (separator.join(facts), original[:800])))
    return name, body or name


def editorial_record(record: IntelligenceRecord, language: OutputLanguage) -> IntelligenceRecord:
    title, body = rule_article(record, language)
    return record.model_copy(update={
        "output_language": language, "editorial_title": title, "editorial_body": body,
    })


def numeric_values(text: str) -> set[str]:
    values = set()
    for match in NUMBER.finditer(text):
        if date := match["date"]:
            year, month, day = map(int, re.findall(r"\d+", date))
            values.update((f"{year:04}-{month:02}-{day:02}", str(year)))
        else:
            token = "".join(match[0].split()).replace("％", "%").replace("−", "-").lower()
            values.add(token.replace(",", "") if THOUSANDS.fullmatch(token) else token)
    return values


def editorial_numbers(record: IntelligenceRecord, texts: list[str]) -> set[str]:
    assertions = list(map(source_assertions, texts))
    values = [record.name, *assertions]
    values.extend(metric.value for metric in record.metrics
                  if 0 <= metric.ref_idx < len(assertions) and metric_occurs(metric.value, assertions[metric.ref_idx]))
    if record.github.url:
        values.extend(str(count) for count in (record.github.stars, record.github.forks, record.github.issues) if count)
    if record.award.tier:
        values.extend((record.award.year, record.award.tier))
    if paper := record.paper:
        values.extend((paper.arxiv_id, paper.version, paper.previous_version, paper.published_at, paper.updated_at))
    supported = set()
    for value in values:
        supported.update(numeric_values(value))
    return supported


def supported_editorial(record: IntelligenceRecord, model: dict, texts: list[str], language: OutputLanguage) -> tuple[str, str] | None:
    title = model.get("editorialTitle")
    body = model.get("editorialBody")
    if not isinstance(title, str) or not isinstance(body, str) or not any(texts):
        return None
    title, body = plain(title), "\n\n".join(article_paragraphs(body))
    if not title or len(title) > 220 or not 24 <= len(body) <= 1200 or re.search(r"https?://", title + body, re.I):
        return None
    expected = article_language(record, language)
    if wording_language(body) != expected:
        return None
    if numeric_values(f"{title} {body}") - editorial_numbers(record, texts):
        return None
    return title, body


def valid_article_url(url: str) -> str:
    if not url or any(char.isspace() or ord(char) < 32 for char in url):
        return ""
    try:
        parsed = validate_source_url(url)
        return url if "@" not in parsed.netloc else ""
    except ProvenanceError:
        return ""

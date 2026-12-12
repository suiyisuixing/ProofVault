import json
import re
from datetime import UTC, datetime
from collections.abc import Mapping
from html import unescape

from app.award_evidence import verified_award
from app.metric_grounding import (
    NEGATED, SENTENCES, measurements, metric_value, normalized,
)
from app.provenance_gate import (
    ProvenanceError, SnapshotStore, assertion_text, iso_utc, matching_source_texts, metric_evidence, normalize_text, repo_identity,
    validate_source_url,
)
from app.schemas import AwardInfo, IntelligenceRecord, MetricEvidence, OutputLanguage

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


def plain(value: str) -> str:
    value = HTML_FRAGMENT.sub("", HTML_ENTITY.sub(lambda match: unescape(match[0]), value))
    value = MARKDOWN_LINK.sub(r"\1", value)
    value = re.sub(r"(?m)^\s{0,3}(?:#{1,6}\s+|>\s+|[-*]\s+)", "", value)
    return normalize_text(value.replace("**", "").replace("\x60", "").replace(" | ", " · "))


def article_paragraphs(value: str) -> list[str]:
    return [clean for part in re.split(r"\n\s*\n", value) if (clean := plain(part))][:2]


def source_assertions(text: str) -> str:
    return normalize_text(assertion_text(text))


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
    metrics = []
    unresolved = {(item.label, item.value, item.ref_idx): item for item in record.unverified_metrics}
    texts_by_source: dict[int, list[str]] = {}
    for metric in record.metrics:
        index = metric.ref_idx
        if 0 <= index < len(record.sources) and index not in texts_by_source:
            try:
                texts_by_source[index] = matching_source_texts(record.sources[index], snapshots, captures)
            except ProvenanceError:
                texts_by_source[index] = []
        quote = metric.evidence.quote if metric.evidence else ""
        bindings = [
            proof for text in texts_by_source.get(index, [])
            if (proof := metric_evidence(record, metric, text, quote=quote))
        ]
        key = metric.label, metric.value, index
        if bindings and len({item.quote for item in bindings}) == 1:
            metrics.append(metric.model_copy(update={"evidence": bindings[-1]}))
            unresolved.pop(key, None)
        elif key not in unresolved:
            unresolved[key] = metric.model_copy(update={"evidence": MetricEvidence(
                status="insufficient_evidence", origin="legacy", subject=record.name,
                reason="旧版待复核：无法在同一原文中绑定主体、指标、数值和测量条件",
                checked_at=iso_utc(datetime.now(UTC)),
            )})
    reviewed = list(unresolved.values())
    changes_award = award != record.award or (record.section == "awards" and section != "awards")
    classified = record.model_copy(update={
        "section": section, "award": award, "metrics": metrics, "unverified_metrics": reviewed,
    })
    fields = {field: getattr(record, field) for field in ("summary", "subtitle")}
    review_fields = {key: value for key, value in fields.items() if CHECK_PROSE.search(value)}
    review_editorial = record.editorial_origin != "public_source" and (record.editorial_title or record.editorial_body)
    if review_editorial or review_fields:
        for index, source in enumerate(record.sources):
            if index not in texts_by_source:
                try:
                    texts_by_source[index] = matching_source_texts(source, snapshots, captures)
                except ProvenanceError:
                    pass
        texts = [text for originals in texts_by_source.values() for text in originals]
        for field, value in review_fields.items():
            if not any(extractive_prose(value, text) for text in texts) and (
                not supported_narrative(classified, value, texts)
            ):
                source = record.sources[0].quote if record.sources and texts_by_source.get(0) else ""
                fields[field] = source_assertions(source)[:220 if field == "summary" else 120]
        if fields["summary"] != record.summary:
            fields["summary_origin"] = "public_source"
        classified = classified.model_copy(update=fields)
        if review_editorial and (record.editorial_origin is None or not supported_editorial(classified, {
            "editorialTitle": record.editorial_title, "editorialBody": record.editorial_body,
        }, texts, record.output_language or "zh")):
            return editorial_record(classified, record.output_language or "zh")
    if changes_award or reviewed != record.unverified_metrics:
        if record.editorial_title or record.editorial_body:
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


def award_headline(record: IntelligenceRecord) -> str:
    award = record.award
    return " · ".join(filter(None, (plain(award.event or award.short_event), plain(award.tier)))) if award.tier else ""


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
            f"{metric_name(metric.label, english)} {metric.value}"
            + (f" ({metric.evidence.condition})" if metric.evidence and metric.evidence.condition else "")
            for metric in record.metrics[:3]
        )
        facts.append(f"The reported figures include {metrics}." if english else f"原文公布的指标包括 {metrics}。")
    return [plain(fact) for fact in facts]


def source_excerpt(source: str) -> str:
    """Keep API metadata in the evidence drawer, not in the reading view."""
    if source.lstrip().startswith(("{", "[{")):
        try:
            payload = json.loads(source)
        except (ValueError, RecursionError):
            return ""
        if not isinstance(payload, dict):
            return ""
        source = next((text for field in ("description", "summary", "abstract")
                       if isinstance(text := payload.get(field), str) and text.strip()), "")
    prose = plain(source_assertions(source))
    if len(prose) <= 500:
        return prose
    prefix = prose[:500]
    endings = list(re.finditer(r"[。！？]|[.!?](?=\s)", prefix))
    if endings:
        prefix = prefix[:endings[-1].end()]
    elif prefix[-1].isascii() and prose[500].isalnum() and " " in prefix:
        prefix = prefix.rsplit(" ", 1)[0]
    return prefix.rstrip() + "…"


def rule_article(record: IntelligenceRecord, language: OutputLanguage) -> tuple[str, str]:
    english = article_language(record, language) == "en"
    facts = rule_facts(record, english)
    name = plain(record.name)
    source = record.sources[0].quote if record.sources else record.summary
    original = source_excerpt(source)
    if original:
        original = f"The original source states “{original}”" if english else f"来源原文写道“{original}”"
    separator = " " if english else ""
    body = "\n\n".join(filter(None, (separator.join(facts), original)))
    return name, body or name


def editorial_record(record: IntelligenceRecord, language: OutputLanguage) -> IntelligenceRecord:
    title, body = rule_article(record, language)
    return record.model_copy(update={
        "output_language": language, "editorial_title": title, "editorial_body": body, "editorial_origin": "public_source",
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


def extractive_prose(value: str, source: str) -> bool:
    value = normalize_text(value)
    if source_assertions(source).startswith(value):
        return True
    if source.lstrip().startswith("{"):
        try:
            metadata = json.loads(source)
        except ValueError:
            return False
        return isinstance(metadata, dict) and any(
            isinstance(passage := metadata.get(field), str) and normalize_text(passage).startswith(value)
            for field in ("description", "summary", "abstract")
        )
    return False


CHECK_PROSE = re.compile(
    r"签约|签署|发布|召回率|准确率|精确率|未披露|"
    r"\b(?:recall|accuracy|precision|unsigned|signed|contracts?|launch(?:ed|es)?|publish(?:ed|es)?)\b", re.I,
)
NEUTRAL_TITLE = re.compile(
    r"(?:公开的?评测结果|公开核验资料|public (?:benchmark|evaluation) results|published evaluation results)", re.I
)
METRIC_FRAME = re.compile(
    r"\b(?:the|a|an|this|its|had|has|measured|achieved|reported|obtained|reached|recorded|shows?|found|"
    r"was|is|were|published|evaluation|results?|report|documents?|verified|figure|score)\b"
    r"|这份报告|披露了?|公布了?|报告了?|原文|记录了?|说明了?|并附带公开的核验资料|上的评测结果|"
    r"在|中|上|的|为|核验|实现|测得|获得|达到|结果|显示|本项目", re.I,
)


def narrative_parts(text: str) -> list[str]:
    return [plain(match[0]) for match in SENTENCES.finditer(text) if plain(match[0])]


def narrative_key(text: str) -> str:
    return normalized(text).strip(" .。!！?？")


def condition_key(text: str) -> str:
    value = normalized(text)
    value = re.sub(r"^(?:on|using|with|under|in)\s+", "", value)
    value = re.sub(r"^(?:the|a|an)\s+", "", value)
    value = value.removeprefix("在").removesuffix("上").removesuffix("中")
    if value in {"公开语料库", "published evaluation corpus"}:
        return "published evaluation corpus"
    if value in {"独立评测", "independent evaluation"}:
        return "independent evaluation"
    return value


def measurement_prose(record: IntelligenceRecord, statement: str, texts: list[str]) -> bool:
    if NEGATED.search(statement):
        return False
    claims = list(measurements(statement, record.name, allow_implicit=True))
    if not claims or any(claim.attribution != "project" for claim in claims):
        return False
    proofs = [
        item for text in texts for item in measurements(assertion_text(text), record.name, allow_implicit=True)
        if item.attribution == "project"
    ]
    for claim in claims:
        if not any(
            proof.metric == claim.metric and metric_value(proof.value) == metric_value(claim.value)
            and condition_key(proof.condition) == condition_key(claim.condition)
            for proof in proofs
        ):
            return False
    residual = normalized(statement)
    residual = residual.replace(normalized(record.name), "")
    for claim in claims:
        for fragment in (claim.label, claim.value, claim.condition):
            if fragment:
                residual = residual.replace(normalized(fragment), "", 1)
    return not re.sub(r"[\s.,:;!?，。：；！？]+", "", METRIC_FRAME.sub("", residual))


def metadata_prose(record: IntelligenceRecord, statement: str) -> bool:
    cleaned = narrative_key(statement)
    name = re.escape(normalized(record.name))
    if record.github.url:
        for label, count in (("stars", record.github.stars), ("forks", record.github.forks), ("issues", record.github.issues)):
            if count and re.fullmatch(
                rf"(?:the repository|{name}) (?:reaches|has|records|recorded) (?:{count}|{count:,}) {label}", cleaned,
            ):
                return True
    if paper := record.paper:
        identifier = re.escape(normalized(paper.arxiv_id))
        old, new = re.escape(normalized(paper.previous_version)), re.escape(normalized(paper.version))
        if paper.is_updated and old and new and re.fullmatch(
            rf"arxiv {identifier} 从 {old} 更新至 {new}", cleaned,
        ):
            return True
        stamp = paper.updated_at if paper.is_updated else paper.published_at
        if stamp and numeric_values(cleaned) == numeric_values(stamp):
            return bool(re.fullmatch(r"这篇论文于 [0-9年月日 -]+(?:更新|发布)", cleaned))
    return False


def supported_narrative(record: IntelligenceRecord, text: str, texts: list[str], *, title: bool = False) -> bool:
    # Resolve context before splitting the source. A sentence quoted verbatim
    # may have been retracted by the very next sentence.
    original = set()
    for source in texts:
        body = assertion_text(source)
        disputed = {
            narrative_key(plain(metric.quote)) for metric in measurements(body, record.name, allow_implicit=True)
            if metric.attribution == "unresolved"
        }
        original.update({narrative_key(part) for part in narrative_parts(body)} - disputed)
    statements = narrative_parts(text)
    if not statements:
        return False
    if title and (narrative_key(text) == narrative_key(record.name) or NEUTRAL_TITLE.fullmatch(narrative_key(text))):
        return True
    for statement in statements:
        if narrative_key(statement) in original or metadata_prose(record, statement) or measurement_prose(record, statement, texts):
            continue
        # A sourced paper date can introduce a separately grounded measurement.
        first, sep, rest = statement.partition("，")
        if sep and metadata_prose(record, first) and measurement_prose(record, rest, texts):
            continue
        return False
    return True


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
    citations = model.get("editorialEvidence")
    if isinstance(citations, list):
        cited = [
            texts[evidence["refIdx"]] for evidence in citations if isinstance(evidence, dict)
            and type(evidence.get("refIdx")) is int and 0 <= evidence["refIdx"] < len(texts)
            and isinstance(evidence.get("quote"), str) and 10 <= len(evidence["quote"]) <= 600
            and normalize_text(evidence["quote"]) in source_assertions(texts[evidence["refIdx"]])
        ]
        texts = cited or texts
    return (title, body) if supported_narrative(record, title, texts, title=True) and (
        supported_narrative(record, body, texts)
    ) else None


def valid_article_url(url: str) -> str:
    if not url or any(char.isspace() or ord(char) < 32 for char in url):
        return ""
    try:
        parsed = validate_source_url(url)
        return url if "@" not in parsed.netloc else ""
    except ProvenanceError:
        return ""

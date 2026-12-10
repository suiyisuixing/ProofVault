import re

from app.provenance_gate import ProvenanceError, normalize_text, validate_source_url
from app.schemas import ConcreteSection, IntelligenceRecord, OutputLanguage

SECTION_NAMES = {
    "papers": ("论文迭代", "Paper revisions"),
    "awards": ("比赛获奖", "Competition awards"),
    "github": ("GitHub 开源", "Open source"),
}
HAN = re.compile(r"[\u3400-\u9fff]")
LATIN = re.compile(r"[A-Za-z]")
NUMBER = re.compile(r"[-+−]?\d+(?:[.,]\d+)*(?:\s*[%％])?")
MARKDOWN_LINK = re.compile(r"!?\[([^\]\n]+)\]\(https?://[^)\n]+\)")


def plain(value: str) -> str:
    value = MARKDOWN_LINK.sub(r"\1", value)
    value = re.sub(r"</?[A-Za-z][^>\n]{0,300}>", "", value)
    value = re.sub(r"(?m)^\s{0,3}(?:#{1,6}\s+|>\s+|[-*]\s+)", "", value)
    return normalize_text(value.replace("**", "").replace("__", "").replace("\x60", "").replace(" | ", " · "))


def article_paragraphs(value: str) -> list[str]:
    return [clean for part in re.split(r"\n\s*\n", value) if (clean := plain(part))][:2]


def record_section(record: IntelligenceRecord) -> ConcreteSection:
    if record.section is not None:
        return record.section
    if record.paper or any(source.domain in {"arxiv.org", "export.arxiv.org"} for source in record.sources):
        return "papers"
    return "awards" if (record.award.event or record.award.tier or not record.github.has_repo) else "github"


def wording_language(value: str) -> str:
    return "zh" if len(HAN.findall(value)) * 4 > len(LATIN.findall(value)) else "en"


def article_language(record: IntelligenceRecord, language: OutputLanguage) -> str:
    source = record.summary or (record.sources[0].quote if record.sources else "")
    return wording_language(source or record.name) if language == "original" else language


def rule_article(record: IntelligenceRecord, language: OutputLanguage) -> tuple[str, str]:
    expected = article_language(record, language)
    section = record_section(record)
    name = plain(record.name)
    original = "\n\n".join(article_paragraphs(record.summary or (record.sources[0].quote if record.sources else "")))
    if original and (language == "original" or expected == wording_language(original)):
        return name, original[:1000]
    paper = record.paper
    if expected == "en":
        if paper:
            published = f"It was first published on {paper.published_at}. " if paper.published_at else ""
            return f"arXiv {paper.arxiv_id} · Research update", (
                (f"This arXiv paper is available in version {paper.version}. " if paper.version else "")
                + published
                + "The original abstract and full text of this arXiv paper are linked below."
            )
        if section == "papers":
            return f"{name} · Research paper", "The original research source is linked below."
        if section == "github":
            license_note = f" Its recorded license is {record.github.license}." if record.github.license else ""
            return f"{record.github.repo if record.github.url else name} · Open-source project", (
                "This entry gathers the original references and verified figures for the open-source project."
                + license_note
            )
        year = f" The record lists the award year as {record.award.year}." if record.award.year else ""
        return f"{name} · Competition entry", "The linked competition source gives the original information about this entry." + year
    if paper:
        authors = f"作者包括{'、'.join(paper.authors[:3])}。" if paper.authors else ""
        published = f"首次发表日期为 {paper.published_at}。" if paper.published_at else ""
        return f"arXiv {paper.arxiv_id} · 论文动态", (
            (f"这篇论文已公开发布 {paper.version} 版。" if paper.version else "")
            + authors + published
            + "论文主页列有摘要、作者等信息，可通过下方链接阅读全文。"
        )
    if section == "papers":
        return f"{name} · 论文动态", "可通过下方链接查阅这篇论文的原始来源。"
    if section == "github":
        license_note = f"仓库采用 {record.github.license} 许可证。" if record.github.license else ""
        return f"{record.github.repo if record.github.url else name} · 开源项目", (
            license_note + "下方汇总了这个开源项目的可核验信息和原始来源。"
        )
    award_note = " · ".join(filter(None, (record.award.year, record.award.event, record.award.tier)))
    return f"{name} · 赛事项目", (
        (f"赛事来源记录了{award_note}。" if award_note else "")
        + "下方汇总了这条赛事项目的来源与可核验信息。原始页面可直接打开查阅。"
    )


def editorial_record(record: IntelligenceRecord, language: OutputLanguage) -> IntelligenceRecord:
    title, body = rule_article(record, language)
    return record.model_copy(update={
        "section": record_section(record), "output_language": language, "editorial_title": title, "editorial_body": body,
    })


def supported_editorial(record: IntelligenceRecord, model: dict, evidence: list[str], language: OutputLanguage) -> tuple[str, str] | None:
    title = model.get("editorialTitle")
    body = model.get("editorialBody")
    if not isinstance(title, str) or not isinstance(body, str) or not evidence:
        return None
    title, body = plain(title), "\n\n".join(article_paragraphs(body))
    if not title or len(title) > 220 or not 24 <= len(body) <= 1200 or re.search(r"https?://", title + body, re.I):
        return None
    expected = article_language(record, language)
    if wording_language(body) != expected:
        return None
    source = " ".join([record.name, *evidence])
    numeric_values = lambda value: {item.replace(" ", "").replace("％", "%") for item in NUMBER.findall(value)}
    if numeric_values(f"{title} {body}") - numeric_values(source):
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

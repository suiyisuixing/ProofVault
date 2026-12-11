import json
import re
from collections.abc import Mapping
from urllib.parse import urljoin, urlsplit

from app.provenance_gate import ProvenanceError, SnapshotStore, assertion_text, matching_source_texts, normalize_text
from app.analytics.award_state import witnessed_day
from app.schemas import AwardInfo, IntelligenceRecord

CN_PRIZE = r"(?:全国|国家级|省级)?(?:特等奖|[一二三四五]等奖|[金银铜]奖|总冠军|冠军|亚军|季军|优秀奖|优胜奖|最佳[\w]{1,14}奖|第[一二三123]名)"
EN_PRIZE = (
    r"(?:(?:grand|first|second|third|[123](?:st|nd|rd))\s+(?:prize|place)(?:\s+winner)?"
    r"|(?:gold|silver|bronze)\s+(?:medal|award)|honou?rable mention|winner|champion)\b"
)
UNCONFIRMED = re.compile(
    r"拟(?:获|授奖|授予|评为)|提名|入围|有望|有机会|未获|将(?:要)?(?:获|授予|评出)|奖项设置"
    r"|\b(?:nominated|nominee|shortlist(?:ed)?|eligible|hypothetical|could win|will win|would win|did not win)\b",
    re.I,
)
RESULTS = re.compile(r"获奖(?:名单|公示|结果|等级|等次)|(?:评审|竞赛|大赛)结果|award(?:s)? results|list of winners", re.I)
CLAUSE = re.compile(r"[\r\n。；！？;!?]+|(?<=\.)\s+")
COLUMNS = re.compile(r"\s{2,}|[|\t]+")
DEVPOST_HOSTS = {"devpost.com", "www.devpost.com"}
DEVPOST_GALLERIES = {"/software", "/software/search"}
OFFICIAL_NAME_HEADERS = {
    "作品名称", "项目名称", "创业项目名称", "参赛作品", "参赛项目", "作品名", "项目名", "获奖作品", "获奖项目",
    "队伍名称", "团队名称",
}
OFFICIAL_PRIZE_HEADERS = {
    "获奖等级", "获奖等次", "获奖情况", "奖项", "奖级", "奖项名称", "奖项等级", "获奖奖项", "获奖级别", "获奖结果",
}
OFFICIAL_ROW_ANCHOR = re.compile(r"(?:page=[1-9]\d*|table=[1-9]\d*|sheet=[^&]+)&row=[1-9]\d*")


def award_columns(cells: list[str]) -> tuple[int, int] | None:
    name = next((i for i, cell in enumerate(cells) if cell in {"作品名称", "项目名称", "参赛作品", "作品名"}), None)
    prize = next((i for i, cell in enumerate(cells) if cell in {"获奖等级", "获奖等次", "获奖情况", "奖项", "奖级"}), None)
    return (name, prize) if name is not None and prize is not None else None


def official_award_columns(cells: tuple[str, ...]) -> tuple[int, int | None] | None:
    headers = [value.replace(" ", "").rstrip("：:") for value in cells]
    name = next((idx for idx, header in enumerate(headers) if header in OFFICIAL_NAME_HEADERS), None)
    prize = next((idx for idx, header in enumerate(headers) if header in OFFICIAL_PRIZE_HEADERS), None)
    return (name, prize) if name is not None else None


def official_prize(value: str) -> str:
    value = normalize_text(value)
    match = re.fullmatch(rf"(?:(?:拟授|拟获|拟评为)\s*)?({CN_PRIZE})(?:\s*[（(][^）)]{{1,30}}[）)])?", value)
    return match[1] if match else ""


def anchored_official_award(source_url: str, title: str, quote: str, text: str, project: str) -> str:
    if not OFFICIAL_ROW_ANCHOR.fullmatch(urlsplit(source_url).fragment):
        return ""
    from app.connectors.cn_sources.official_awards import award_status, official_host

    lines = text.splitlines()
    if not official_host(source_url) or len(lines) != 4 or lines[0] != title or award_status(title) != "final":
        return ""
    if normalize_text(lines[3])[:600].rstrip() != normalize_text(quote):
        return ""
    if columns := official_award_columns(tuple(lines[2].split("\t"))):
        name_idx, prize_idx = columns
        cells = lines[3].split("\t")
        if len(cells) > name_idx and cells[name_idx].casefold() == project:
            prize = lines[1] if prize_idx is None else cells[prize_idx] if prize_idx < len(cells) else ""
            if not UNCONFIRMED.search(prize) and not prize.startswith(("拟授", "拟获", "拟评")):
                return official_prize(prize)
    return ""


def award_patterns(project: str) -> tuple[re.Pattern, ...]:
    name = re.escape(project)
    subject = rf'(?<![A-Za-z0-9_-])[《“"]?{name}[》”"]?(?![A-Za-z0-9_-])'
    cn_subject = subject + r"\s*(?:项目|作品|团队)?\s*"
    return tuple(re.compile(pattern, re.I) for pattern in (
        rf"{cn_subject}(?:[,，]\s*)?(?:(?:在|于)[^，,。；]{{1,50}}?(?:中|上|决赛))?"
        rf"(?:荣获|斩获|荣膺|获得了?|夺得|赢得|获)\s*(?P<tier>{CN_PRIZE})",
        rf"(?:授予|颁予|颁发给)\s*{cn_subject}(?P<tier>{CN_PRIZE})",
        rf"(?:作品|项目)名称\s*[:：]\s*{cn_subject}[\s|,，]+"
        rf"(?:获奖(?:等级|等次|结果)|奖项)\s*[:：]\s*(?P<tier>{CN_PRIZE})",
        rf"{subject}\s+(?:(?:project|team)\s+)?(?:won|was awarded|earned|received)\s+"
        rf"(?:(?:the|a|an)\s+)?(?P<tier>{EN_PRIZE})",
        rf"{subject}\s+(?:placed|finished)\s+(?P<tier>(?:first|second|third))\s+(?:at|in)\s+"
        rf"[^,;]{{1,80}}\b(?:competition|contest|hackathon|tournament|challenge)\b",
        rf"^(?:[-*]\s*)?(?P<tier>{EN_PRIZE})\s*[:：]\s*{subject}(?=\s*(?:$|[,，|]))",
    ))


def devpost_award(source_url: str, quote: str, text: str, project: str) -> str:
    url = urlsplit(source_url)
    if url.scheme != "https" or url.hostname not in DEVPOST_HOSTS:
        return ""
    path = url.path.rstrip("/")
    if path in DEVPOST_GALLERIES:
        # The search connector saves the exact selected JSON fields, or the visible card text.
        if quote.startswith("{"):
            try:
                row = json.loads(quote)
            except (ValueError, RecursionError):
                return ""
            if not isinstance(row, dict) or row.get("winner") is not True:
                return ""
            name, link = row.get("name"), row.get("url")
            if isinstance(name, str) and normalize_text(name).casefold() == project and isinstance(link, str):
                try:
                    target = urlsplit(urljoin(source_url, link))
                except ValueError:
                    return ""
                if (target.scheme == "https" and target.hostname in DEVPOST_HOSTS
                        and target.path.rstrip("/") not in DEVPOST_GALLERIES
                        and re.fullmatch(r"/software/[\w-]+/?", target.path)):
                    return "Winner"
        elif match := re.fullmatch(rf"{re.escape(project)}\s+({EN_PRIZE})", quote, re.I):
            return match[1]
    elif re.fullmatch(r"/software/[\w-]+", path):
        # The project connector appends the original project title, event and prize badge as a block.
        lines = text.splitlines()
        if len(lines) >= 4 and not lines[-4] and normalize_text(lines[-3]).casefold() == project:
            badge = normalize_text(lines[-1])
            if badge.startswith("Winner ") and len(badge) <= 187:
                # The submission's award list carries a winner marker and the
                # organizer-assigned prize label in the same result row.
                return badge.removeprefix("Winner ")
            if re.fullmatch(EN_PRIZE, badge, re.I):
                return badge
    return ""


def award_tier_in_text(
    patterns: tuple[re.Pattern, ...], project: str, source_url: str, title: str, quote: str, text: str,
) -> str:
    if UNCONFIRMED.search(title):
        return ""
    if OFFICIAL_ROW_ANCHOR.fullmatch(urlsplit(source_url).fragment):
        return anchored_official_award(source_url, title, quote, text, project)
    if tier := devpost_award(source_url, normalize_text(quote), text, project):
        return tier
    # HTML result tables are captured as their original headers and one tab-separated row.
    lines = text.splitlines()
    if len(lines) == 3 and "\t" in lines[1] and not UNCONFIRMED.search(text):
        columns = award_columns(lines[1].split("\t"))
        row = lines[2].split("\t")
        if columns and len(row) > max(columns) and normalize_text(quote) == normalize_text(lines[2]):
            name, prize = (row[index] for index in columns)
            if name.casefold() == project and re.fullmatch(CN_PRIZE, prize):
                return prize
    for clause in CLAUSE.split(text):
        clause = normalize_text(clause)
        if project not in clause.casefold() or UNCONFIRMED.search(clause):
            continue
        for pattern in patterns:
            if match := pattern.search(clause):
                tier = match["tier"]
                return f"{tier} place" if tier.casefold() in {"first", "second", "third"} else tier
    url = urlsplit(source_url)
    if url.path.lower().endswith(".pdf") and re.fullmatch(r"page=[1-9]\d*", url.fragment) and (
        RESULTS.search(title) or RESULTS.search(text)
    ):
        for row in text.splitlines():
            if UNCONFIRMED.search(row):
                continue
            cells = [normalize_text(cell) for cell in COLUMNS.split(row.strip())]
            if project in {cell.strip('《》“”"').casefold() for cell in cells}:
                for cell in cells:
                    if re.fullmatch(rf"{CN_PRIZE}|{EN_PRIZE}", cell, re.I):
                        return cell
    return ""


def verified_award(
    record: IntelligenceRecord, snapshots: SnapshotStore, captures: Mapping[str, str] | None = None,
) -> AwardInfo:
    project = normalize_text(record.name)
    if not project:
        return AwardInfo()
    patterns = award_patterns(project)
    for source in record.sources:
        try:
            texts = matching_source_texts(source, snapshots, captures)
        except ProvenanceError:
            continue
        for text in texts:
            text = assertion_text(text)
            if tier := award_tier_in_text(patterns, project.casefold(), source.url, source.title, source.quote, text):
                context = normalize_text(f"{source.title}\n{text}").casefold()
                return AwardInfo(tier=tier, **{
                    field: value for field, value in record.award.model_dump(exclude={"tier"}).items()
                    if value.strip() and (witnessed_day(value, context) if field == "date" and OFFICIAL_ROW_ANCHOR.fullmatch(urlsplit(source.url).fragment)
                                          else field != "date" and normalize_text(value).casefold() in context)
                })
    return AwardInfo()

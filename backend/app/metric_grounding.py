"""Read measurement claims from local source text without borrowing nearby numbers."""
from dataclasses import dataclass
import re
import unicodedata
from collections.abc import Iterator


LABELS = {
    "accuracy": ("accuracy", "准确率"),
    "precision": ("precision", "精确率", "查准率"),
    "recall": ("recall", "召回率", "查全率"),
    "f1": (r"F1(?:[- ]score)?",),
    "latency": ("latency", "延迟"),
    "throughput": ("throughput", "吞吐量"),
    "return": ("实际收益", "[负正]收益", "收益率?", "return"),
    "citations": ('"cited_by_count"', "OpenAlex 引用数"),
}
LABEL = "|".join(alias for aliases in LABELS.values() for alias in aliases)
LABEL = rf"(?<![A-Za-z0-9_])(?:{LABEL})(?![A-Za-z0-9_])"
VALUE = r"[+−-]?(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)(?:\s*(?:%|％|ms|µs|μs|ns|s|秒|毫秒|x|倍|Hz|kHz|fps|req/s|MB/s|GB/s|MB|GB|tokens/s))?"
NUMBER_START = r"(?<![\d.+−-])(?<!\d,)"
NUMBER_END = r"(?![A-Za-z0-9_%％/]|[.,]\d)"
MEASUREMENT = re.compile(
    rf"(?P<label>{LABEL})\s*(?:score\s*)?(?:[:：=]|约为|为|达到|是|of\b|is\b|was\b|reached\b|(?P<correction>to\b))?\s*"
    rf"(?P<value>{NUMBER_START}{VALUE}){NUMBER_END}"
    rf"|(?P<reverse_value>{NUMBER_START}{VALUE}){NUMBER_END}\s+(?P<reverse_label>{LABEL})", re.I,
)
SENTENCES = re.compile(r"[^。！？!?\n]+?(?:[。！？!?]|\.(?=\s+[^0-9]|$)|(?=\n|$))")
CLAUSES = re.compile(r"[,，;；](?!\d)|(?<!不)但(?:是)?|\bbut\b", re.I)
OTHER = re.compile(r"\b(?:baseline|control group|comparison group|competitor|third.party|dependency)\b|对照组|对比组|基线|竞品|第三方|依赖库", re.I)
NEGATED = re.compile(r"\b(?:not|never|no longer|cannot|without|didn.t|hasn.t|haven.t|hadn.t|isn.t|wasn.t|unreleased|unsigned|failed to)\b|尚未|未曾|没有|不曾|未|未能|并非|否认|不具备", re.I)
HYPOTHETICAL = re.compile(
    r"\b(?:would|could|might|will|if|whether|hypothetical|targets?|goals?|plans?|planned|"
    r"expect(?:s|ed)?|aim(?:s|ed)?|aspire[sd]?|hopes?|up to|rumou?red|alleged(?:ly)?)\b"
    r"|假设|假如|如果|若能|预期|预计|计划|力争|争取|希望|目标(?!检测|识别|跟踪|分类)|有望|最多|拟达到|网传|据传|传言|是否", re.I,
)
RETRACTION = re.compile(
    r"否认|撤回|撤销|辟谣|不实|有误|不属实|误报|不准确|未经证实"
    r"|\b(?:den(?:y|ies|ied)|retract(?:s|ed)?|withdrew|withdrawn|refut(?:e|es|ed)|incorrect|inaccurate|false)\b", re.I,
)
CORRECTION = re.compile(r"更正|修正为|纠正|\b(?:correct(?:ed|s|ion)|revised to)\b", re.I)
REFERENCE = re.compile(
    r"(?:这|该|那|上述|此前|此|前述)(?:一|个|项|种|条)?(?:说法|数据|结果|数字|数值|指标|成绩|消息|报道|声明|传闻)"
    r"|(?:只|仅)是(?:预测|预期|目标|计划)|\b(?:this|that|it|these|the (?:claim|figure|result|number|report))\b", re.I,
)
FOLLOWUP_ACTOR = re.compile(
    r"^(?:(?:the|its|our|their) (?:team|authors?|researchers?|developers?|company)\b|they\b|it\b|this\b|that\b|these\b"
    r"|(?:本|该|其|项目|研究|开发)?团队|官方|作者|研究人员|开发者|这|该|上述|此|仅是|只是)", re.I,
)
METRIC_NAME = re.compile(LABEL, re.I)
TARGET_REFERENCE = re.compile(
    r"(?:这|那|该|仅是|只是).{0,30}(?:预测|预期|目标|计划)|"
    r"\b(?:this|that|it|the figure) (?:is|was|remains) .{0,25}(?:target|goal|forecast|projection)\b", re.I,
)
ABOUT = re.compile(r"\b(?:about|for|of)\s+(?P<name>[A-Z][\w.-]*)")
GENERIC_EDITORIAL_SUBJECT = re.compile(
    r"^(?:(?:the|our|this|its)\s+(?:(?:published|independent|reported|held.out|verified|public|internal)\s+)*"
    r"(?:report|evaluation|repository|project|paper|team|model|software|tool|results?|system|performance|benchmark)|"
    r"(?:本|该|此|我们(?:的)?)(?:项目|团队|模型|系统|论文|方法|研究|工具))", re.I
)
FOREIGN_CJK = re.compile(r"([\u3400-\u9fffA-Za-z0-9_-]{1,40})的\s*$")
FOREIGN_EN = re.compile(r"([A-Za-z0-9_ -]{1,60})[’']s\s*$", re.I)
METHOD_CONTEXT = re.compile(
    r"\b(?:evaluation|corpus|data ?set|test set|benchmark|fold|split|test|validation|trial|experiment|under|hardware)\b|数据集|测试集|语料|评测|实验|验证|条件|设备|上测得|基准", re.I,
)
CONDITION = re.compile(
    r"\b(?:on|using|with|under|in)\s+(?:[a-z0-9_-]+\s+){0,6}"
    r"(?:test set|data ?set|evaluation corpus|benchmark|validation (?:split|set)|verification set|test split|evaluation|trial|fold)\b"
    r"|\b(?:on|using)\s+(?-i:[A-Z][A-Za-z0-9_-]+)\b"
    r"|(?:在|于|使用|采用|基于)[\u3400-\u9fffA-Za-z0-9_-]{0,25}"
    r"(?:数据集|测试集|验证集|训练集|公开语料库|独立评测|实验条件|评测集)(?:上|中)?"
    r"|公开语料库|独立评测", re.I,
)
NAMED_EN = re.compile(
    r"(?:^|[,:]\s*|\bfor\s+)(?:(?:model|team|project|system)\s+)?"
    r"(?P<name>[A-Z][\w.-]*(?:\s+[A-Z][\w.-]*){0,3})\s+"
    r"(?i:achieves?|achieved|reports?|reported|obtained|measured|scores?|scored|reached|has|had)\b"
)
REPORTED_BY_EN = re.compile(r"\b(?:for|by|of)\s+(?:(?:model|team|project)\s+)?(?P<name>[A-Z][\w.-]*)")
SECTION_NAME = re.compile(r"(?:[A-Z][\w.-]*(?:\s+[A-Z][\w.-]*){0,5}|[\u3400-\u9fff]{2,14})")
GENERIC_HEADING = re.compile(
    r"overview|introduction|summary|benchmark(?:s)?|(?:test|evaluation|benchmark)?\s*results?|"
    r"介绍|简介|概述|效果|论文摘要|性能|指标|结果|测评|评测|实验|测试|方法|数据集", re.I,
)
OPEN_ALEX = '"cited_by_count"'


@dataclass(frozen=True)
class Measurement:
    metric: str
    label: str
    value: str
    quote: str
    line: int
    condition: str
    attribution: str


def normalized(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).split()).casefold()


def metric_value(value: str) -> str:
    return re.sub(r"\s+", "", normalized(value)).replace(",", "").replace("−", "-")


def metric_label(label: str) -> tuple[str, str]:
    label = normalized(label)
    for metric, aliases in LABELS.items():
        pattern = r"(?<![A-Za-z0-9_])(?:" + "|".join(aliases) + r")(?![A-Za-z0-9_])"
        if match := re.search(pattern, label, re.I):
            return metric, (label[:match.start()] + label[match.end():]).strip()
    return "", label


def named_in(name: str, text: str) -> bool:
    variants = [normalized(name), normalized(name).rsplit("/", 1)[-1]]
    content = normalized(text)
    return any(
        re.search(rf"(?<![a-z0-9_]){re.escape(value)}(?![a-z0-9_])", content)
        for value in set(variants) if len(value) >= 2
    )


def foreign_subject(left: str, name: str) -> bool:
    if match := FOREIGN_CJK.search(left):
        phrase = match[1]
        if not (named_in(name, phrase) or METHOD_CONTEXT.search(phrase) or GENERIC_EDITORIAL_SUBJECT.match(phrase)):
            return True
    if match := FOREIGN_EN.search(left):
        phrase = match[1].strip()
        if not (named_in(name, phrase) or GENERIC_EDITORIAL_SUBJECT.match(phrase)):
            return True
    return any(not named_in(name, match["name"]) for match in NAMED_EN.finditer(left))


def qualifies_previous(following: str, name: str, metric: str, value: str) -> bool:
    """A retraction must point back to this measurement, not another team's result."""
    following = following.lstrip(" \t”’」』\"")
    passage = SENTENCES.match(following)
    if not passage:
        return False
    clause = re.sub(r"^(?:随后|然而|后续|但是?|不过|后来|(?:later|but)\s+)", "", passage[0], flags=re.I).strip()
    clause = CLAUSES.split(clause, maxsplit=1)[0]
    corrected = CORRECTION.search(clause)
    if not (corrected or RETRACTION.search(clause) or HYPOTHETICAL.search(clause)):
        return False
    if not (named_in(name, clause) or FOLLOWUP_ACTOR.match(clause)
            or RETRACTION.match(clause) or CORRECTION.match(clause)):
        return False
    labels = set()
    for label in METRIC_NAME.finditer(clause):
        if foreign_subject(clause[:label.start()], name):
            return False
        labels.add(metric_label(label[0])[0])
    if any(not named_in(name, match["name"]) for match in ABOUT.finditer(clause)):
        return False
    if labels and metric not in labels:
        return False
    if corrected:
        # A correction gives the replacement value, not necessarily the old one.
        return bool(labels or REFERENCE.search(clause) or re.search(r"更正为|修正为|corrected to", clause, re.I))
    if not RETRACTION.search(clause):
        return bool(TARGET_REFERENCE.search(clause) and not labels)
    figures = {metric_value(number) for number in re.findall(VALUE, METRIC_NAME.sub("", clause), re.I)}
    if figures and metric_value(value) not in figures:
        return False
    return bool(labels or REFERENCE.search(clause) or figures)


def measurements(text: str, name: str, *, allow_implicit: bool) -> Iterator[Measurement]:
    section_allows_project = allow_implicit
    lines = text.splitlines()
    for line_no, line in enumerate(lines, start=1):
        heading = line.strip().strip("#:： ")
        if SECTION_NAME.fullmatch(heading) and not GENERIC_HEADING.search(heading):
            section_allows_project = named_in(name, heading)
        for sentence_match in SENTENCES.finditer(line):
            sentence = sentence_match[0].strip()
            for match in MEASUREMENT.finditer(sentence):
                label = match["label"] or match["reverse_label"]
                value = match["value"] or match["reverse_value"]
                metric, _ = metric_label(label)
                previous = list(CLAUSES.finditer(sentence, 0, match.start()))
                start = previous[-1].end() if previous else 0
                stop = CLAUSES.search(sentence, match.end())
                end = stop.start() if stop else len(sentence)
                clause = sentence[start:end]
                before = sentence[start:match.start()].strip()
                after = sentence[match.end():end]
                context = f"{before} {after}"
                prefix = sentence[:start].strip().rstrip(",，;；")
                condition_match = CONDITION.search(" ".join(context.split()))
                if condition_match is None and previous:
                    prior_start = previous[-2].end() if len(previous) > 1 else 0
                    prior = prefix[prior_start:].strip()
                    if not OTHER.search(prior) and not MEASUREMENT.search(prior):
                        condition_match = CONDITION.search(prior)
                condition = condition_match[0] if condition_match else ""
                implicit = not named_in(name, clause)
                explicit = not implicit or (
                    named_in(name, sentence[:start])
                    and not OTHER.search(sentence[:start])
                    and not foreign_subject(before, name)
                )
                # Keep the neighbouring qualification in scope even if an excerpt
                # or a paragraph break separates it from the figure it retracts.
                following = (sentence[stop.end():] if stop else line[sentence_match.end():sentence_match.end() + 800]).strip()
                if not following and line_no < len(lines):
                    following = lines[line_no].strip()
                negative = (
                    clause.rstrip().endswith(("?", "？")) or NEGATED.search(clause)
                    or HYPOTHETICAL.search(clause) or RETRACTION.search(clause)
                    or (match["correction"] and not CORRECTION.search(before))
                    or qualifies_previous(following, name, metric, value)
                )
                external = OTHER.search(clause) or foreign_subject(before, name) or any(
                    not named_in(name, reporter["name"]) for reporter in REPORTED_BY_EN.finditer(after)
                )
                attributed = not (negative or external) and (explicit or section_allows_project)
                quote = " ".join(sentence.split())
                if len(quote) <= 800:
                    display = "OpenAlex 引用数" if label == OPEN_ALEX else label
                    yield Measurement(metric, display, value, quote, line_no, condition,
                                      "project" if attributed else "unresolved")


def bound_measurement(
    label: str, value: str, text: str, name: str, *, allow_implicit: bool, quote: str = "",
) -> Measurement | None:
    metric, qualifier = metric_label(label)
    if not metric:
        return None
    if label.startswith("负") and not metric_value(value).startswith("-"):
        return None
    if label.startswith("正") and metric_value(value).startswith("-"):
        return None
    candidates = {}
    for candidate in measurements(text, name, allow_implicit=allow_implicit):
        if candidate.attribution != "project" or candidate.metric != metric:
            continue
        if metric_value(candidate.value) != metric_value(value):
            continue
        if qualifier and qualifier not in normalized(candidate.quote):
            continue
        if quote and normalized(candidate.quote) not in normalized(quote):
            continue
        candidates.setdefault((candidate.quote, candidate.condition), candidate)
    return next(iter(candidates.values())) if len(candidates) == 1 else None

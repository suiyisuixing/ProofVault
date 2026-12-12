from datetime import date
from html import escape
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app.analytics.award_state import VITALITY_LABELS, observed_timestamp, vitality_label
from app.analytics.claim_models import CLAIM_LABELS, ClaimDecision
from app.analytics.diligence_models import DiligenceReport
from app.connectors.common import valid_link
from app.workspace.batch_models import BatchReport, BatchRow


STYLE = """
:root{color-scheme:light;--ink:#19252c;--subtle:#566472;--accent:#176448;--paper:#f3f5f4;
--surface:#fff;--line:#dce3df;--wash:#f7f9f8;--positive:#166044;--positive-bg:#e8f3ec;
--attention:#835224;--attention-bg:#fbf0df;--danger:#963f3f;--danger-bg:#faeeee}
*{box-sizing:border-box}
body{margin:0;background:var(--paper);color:var(--ink);font:15px/1.6 -apple-system,BlinkMacSystemFont,
"PingFang SC","Microsoft YaHei","Noto Sans CJK SC",system-ui,sans-serif}
main{max-width:1200px;margin:0 auto;padding:clamp(16px,4vw,48px) clamp(16px,4vw,48px) 46px}
h1,h2,h3,p{margin:0}h1,h2,h3{line-height:1.25}
h1{font-size:clamp(28px,4vw,48px);font-weight:700;letter-spacing:-.035em;overflow-wrap:anywhere}
h2{font-size:20px;letter-spacing:-.01em}h3{font-size:15px}
p,dd,td,summary,code,a{overflow-wrap:anywhere}
a{color:var(--accent);font-weight:620;text-underline-offset:.22em}
:focus-visible{outline:2px solid var(--accent);outline-offset:4px;border-radius:2px}
.brandline{display:flex;flex-wrap:wrap;gap:12px;justify-content:space-between;align-items:center;
border-bottom:1px solid var(--line);padding-bottom:14px;margin-bottom:26px;font-size:13px}
.brand{color:var(--ink);font-weight:700}.meta,.muted{color:var(--subtle)}.meta{font-size:13px}
.memo-header{background:var(--surface);border:1px solid var(--line);border-top:3px solid var(--accent);
border-radius:12px;padding:clamp(18px,3.4vw,36px)}
.memo-header .meta{margin-bottom:9px}
.memo-header .context{margin-top:12px;color:var(--subtle);max-width:75ch}
.section{margin-top:25px}.section h2{margin-bottom:13px}
.strip{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:8px;margin:14px 0 0}
.strip div{min-width:0;border:1px solid var(--line);border-radius:8px;background:var(--wash);padding:12px}
.strip dt,.decision dt{font-size:12px;color:var(--subtle);font-weight:600}
.strip dd,.decision dd{margin:4px 0 0;font-weight:650;line-height:1.45}
.matrix dd{font-size:28px;font-variant-numeric:tabular-nums;letter-spacing:-.035em}
.matrix .positive dd{color:var(--positive)}
.matrix .danger dd{color:var(--danger)}
.matrix .attention dd{color:var(--attention)}
.decision{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:10px;margin:14px 0 0}
.decision div{min-width:0;border-top:1px solid var(--line);padding-top:9px}
.pill{display:inline-block;border-radius:5px;background:#eef2f2;color:#45515d;padding:4px 8px;
font-size:12px;font-weight:650;line-height:1.42}
.pill.positive{color:var(--positive);background:var(--positive-bg)}
.pill.attention{color:var(--attention);background:var(--attention-bg)}
.pill.danger{color:var(--danger);background:var(--danger-bg)}
.links{display:flex;flex-wrap:wrap;gap:13px;margin-top:13px;font-size:13px}
.table{overflow:auto;background:var(--surface);border:1px solid var(--line);border-radius:10px}
table{border-collapse:collapse;width:100%;min-width:670px}
thead{background:#eef3f0;color:#465761;font-size:12px;letter-spacing:.01em}
th,td{text-align:left;vertical-align:top;padding:11px 14px}
th:last-child,td:last-child:not([colspan]){white-space:nowrap}
tbody th{font-weight:700;min-width:155px}
tbody+tbody{border-top:1px solid var(--line)}
.row-details td{padding-top:0;padding-bottom:11px}
.row-details summary{padding:7px 10px;font-size:13px}
details{border:1px solid var(--line);border-radius:8px;background:var(--surface);margin-top:9px}
summary{padding:12px 15px;color:var(--accent);cursor:pointer;font-weight:650;line-height:1.4}
summary::marker{color:var(--accent)}summary:hover{background:var(--wash)}
details[open]>summary{border-bottom:1px solid var(--line)}
.audit{padding:13px 15px}.audit h3{margin-top:14px;margin-bottom:8px}
.audit p+p{margin-top:8px}.audit ul{margin:8px 0;padding-left:20px}.audit li+li{margin-top:5px}
.audit article{background:var(--wash);border:1px solid var(--line);border-radius:8px;
padding:11px;margin:8px 0;scroll-margin-top:12px}
.audit article:target{outline:2px solid var(--accent)}
.audit article h3{margin:0 0 4px}.audit code{font-size:12px;word-break:break-all}
blockquote{border-left:3px solid #9fbcad;margin:9px 0;padding-left:10px;overflow-wrap:anywhere}
.citation{display:inline-block;margin-left:4px;font-size:12px}
.empty{padding:16px;color:var(--subtle)}
@media(max-width:620px){.strip,.decision{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media print{body{background:#fff}main{max-width:none;padding:0}.table{overflow:visible}
table{min-width:0}.memo-header,.table{border-color:#aaa}summary{break-after:avoid}
.memo-header,.strip div,.audit article{break-inside:avoid}}
"""

TONE = {
    "recent_post_award_maintenance": "positive",
    "confirmed_post_award_active": "neutral",
    "pre_award_only_stalled": "neutral",
    "same_day_timing_unknown": "attention",
    "recent_activity_award_date_unknown": "attention",
    "no_public_repo_found": "neutral",
    "insufficient_evidence": "attention",
}
LICENSE_LABELS = {
    "permissive": "宽松协议",
    "copyleft": "保留传染性义务",
    "restricted": "使用受限",
    "review": "协议需复核",
    "unknown": "协议未声明",
}
SOURCE_LABELS = {
    "notice": "公告",
    "attachment": "原始附件",
    "feed": "订阅条目",
    "rendered": "渲染网页",
    "repository": "代码仓",
    "demo": "原始记录",
}
CREDENTIAL_NAME = re.compile(r"token|secret|signature|api[-_]?key|auth|password|credential", re.I)
ISO_SUBSECOND = re.compile(r"(?<!\w)(\d{4}-\d{2}-\d{2})T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})")


def clean_query(value: str) -> str:
    return urlencode([(name, val) for name, val in parse_qsl(value, keep_blank_values=True)
                      if not CREDENTIAL_NAME.search(name)])


def public_link(value: str, label: str, *, business: bool = False) -> str:
    url = valid_link(value)
    if not url:
        return "" if business else escape(label)
    parts = urlsplit(url)
    if parts.scheme != "https" or (business and (parts.hostname or "").startswith("api.")):
        return "" if business else escape(label)
    fragment = clean_query(parts.fragment) if "=" in parts.fragment else parts.fragment
    clean = urlunsplit(parts._replace(query=clean_query(parts.query), fragment=fragment))
    return f'<a href="{escape(clean, quote=True)}" rel="noopener noreferrer">{escape(label)}</a>'


def clean_display(value: str) -> str:
    return ISO_SUBSECOND.sub(r"\1", value)


def calendar(value: str) -> str:
    # Preserve source-local dates on announcements and dated award lists.
    candidate = clean_display(value)
    if re.fullmatch(r"\d{4}(?:-\d{2})?", candidate):
        return candidate
    try:
        return date.fromisoformat(candidate).isoformat()
    except ValueError:
        return candidate[:10] if observed_timestamp(value) else "待核验"


def capture_time(value: str) -> str:
    if stamp := observed_timestamp(value):
        return stamp.strftime("%Y-%m-%d %H:%M:%S UTC")
    return calendar(value)


def anchor_text(value: str) -> str:
    fields = {key: val for key, val in parse_qsl(value) if not CREDENTIAL_NAME.search(key)}
    parts = []
    if "sheet" in fields:
        parts.append(f'{fields["sheet"]} 工作表')
    if "page" in fields:
        parts.append(f'第 {fields["page"]} 页')
    if "row" in fields:
        parts.append(f'第 {fields["row"]} 行')
    if fields:
        return " · ".join(parts) or urlencode(fields)
    return "" if "=" in value else value


def stats(rows: list[tuple[str, str | int, str]], *, matrix: bool = False) -> str:
    values = "".join(f'<div class="{tone}"><dt>{escape(key)}</dt><dd>{escape(str(value))}</dd></div>'
                     for key, value, tone in rows)
    return f'<dl class="strip{" matrix" if matrix else ""}">{values}</dl>'


def document(title: str, header: str, content: str) -> str:
    policy = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"
    return (
        f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<meta http-equiv="Content-Security-Policy" content="{policy}"><meta name="referrer" content="no-referrer">'
        f'<title>{escape(title)}</title><style>{STYLE}</style></head><body><main>'
        '<div class="brandline"><span class="brand">ProofVault · 证源库</span><span class="meta">单文件离线报告</span></div>'
        f'<header class="memo-header">{header}</header>{content}</main></body></html>'
    )


def evidence_cards(report: DiligenceReport, prefix: str) -> str:
    parts = []
    for i, proof in enumerate(report.evidence, start=1):
        excerpt = f"<blockquote>{escape(proof.quote)}</blockquote>" if proof.quote else ""
        base, _, existing_anchor = proof.url.partition("#")
        anchor = proof.anchor or existing_anchor
        origin = f"{base}#{anchor}" if anchor and not anchor.startswith("JSON ") else base
        anchor_label = f" · {escape(anchor_text(proof.anchor))}" if proof.anchor else ""
        fingerprint = f'<p class="meta">SHA-256 <code>{escape(proof.sha256)}</code></p>' if proof.sha256 else ""
        parts.append(
            f'<article id="{prefix}-evidence-{i}"><h3>{i}. {escape(proof.label)}</h3>'
            f'<p class="meta">{SOURCE_LABELS[proof.kind]}{anchor_label} · {public_link(origin, "跳转公开来源")} '
            f'· HTTP {proof.http_status} · 捕获 {escape(capture_time(proof.fetched_at))}</p>{excerpt}{fingerprint}</article>'
        )
    return "".join(parts) or '<p class="muted">暂无已保存的来源摘录。</p>'


def report_section(report: DiligenceReport, prefix: str) -> str:
    refs = {proof.sha256: i for i, proof in enumerate(report.evidence, start=1) if proof.sha256}

    locations = {(p.sha256, p.url, p.anchor): i for i, p in enumerate(report.evidence, start=1) if p.sha256}

    def cite_numbers(numbers) -> str:
        return " ".join(f'<a class="citation" href="#{prefix}-evidence-{i}">证据 {i}</a>'
                        for i in dict.fromkeys(numbers) if i)

    def citations(hashes: list[str]) -> str:
        return cite_numbers(refs.get(digest) for digest in hashes)

    def claim_citations(claim: ClaimDecision) -> str:
        # Identical content can occur at different endpoints or at several rows of one document.
        return cite_numbers(locations.get((p.sha256, p.url, p.anchor)) or locations.get((p.sha256, p.url, ""))
                            for p in claim.evidence)

    decisions = {decision.value: decision for decision in report.claims}
    associations = "".join(f'<li>{CLAIM_LABELS[decisions[link.url].verdict] if link.url in decisions else "旧版待复核"} · '
                           f'{public_link(link.url, link.title or "打开对应公开记录")} · {escape(link.reason)} '
                           f'{citations([link.evidence_sha256])}</li>' for link in report.related)
    signals = "".join(f"<li>{escape(signal.label)} · {escape(clean_display(signal.value))} · {escape(clean_display(signal.detail))} "
                      f'{public_link(signal.url, "打开对应公开记录") if signal.url else ""} {citations(signal.evidence)}</li>'
                      for signal in report.signals)
    def claim_line(claim: ClaimDecision) -> str:
        proof_locations = "".join(
            f'<li>{escape(anchor_text(proof.anchor))}'
            f'{f"<blockquote>{escape(proof.quote)}</blockquote>" if proof.quote else ""}</li>'
            for proof in claim.evidence if proof.anchor or proof.quote
        )
        return (
            f'<li>{escape(claim.label or claim.kind)} · {CLAIM_LABELS[claim.verdict]} · {escape(clean_display(claim.value))} '
            f'· {escape(claim.reason)} · 判定 {escape(capture_time(claim.decided_at))} '
            f'{claim_citations(claim)}'
            f'{f"<ul>{proof_locations}</ul>" if proof_locations else ""}</li>'
        )

    claims = "".join(map(claim_line, report.claims))
    if not claims:
        claims = "<li>旧版待复核</li>"
    questions = "".join(f"<li>{escape(question)}</li>" for question in report.questions)
    members = "".join(f"<li>{escape(member.name)} · {escape(member.role)} {escape(member.affiliation)} "
                      f"{citations([member.evidence_sha256])}</li>" for member in report.team)
    coverage = ('<p class="muted">公开仓库观测待核验</p>'
                if report.kind != "article" and not report.observed_repository else "")
    return (
        (f'<h3>团队与归属</h3><ul>{members}{associations}</ul>' if members or associations else "")
        + (f'<h3>公开观测摘录</h3><ul>{signals}</ul>' if signals else "")
        + f'<h3>声明判定</h3><ul>{claims}</ul>'
        + coverage
        + (f'<h3>待人工核验</h3><ul>{questions}</ul>' if questions else "")
        + f'<h3>证据摘录与快照指纹</h3>{evidence_cards(report, prefix)}'
    )


def license_text(report: DiligenceReport) -> str:
    seen = report.investor_signals
    license_name = report.facts.license or (seen.license if seen else "")
    review = report.facts.license_review
    if review == "unknown" and seen:
        review = seen.license_review
    if not license_name or license_name.upper() in {"NOASSERTION", "NONE"}:
        return "协议未声明"
    label = LICENSE_LABELS.get(review, "协议需复核") if review != "unknown" else "协议需复核"
    return f"{license_name} · {label}"


def report_headline(report: DiligenceReport) -> str:
    award = " · ".join(filter(None, (report.award_event, report.award_tier)))
    if report.award_status == "provisional":
        award = f"拟授奖公示 · {award}" if award else "拟授奖公示"
    elif award:
        decision = next((claim for claim in report.claims if claim.kind == "award"), None)
        verdict = CLAIM_LABELS[decision.verdict] if decision else "旧版待复核"
        award = f"{verdict} · {award}"
    return clean_display(award)


def decision_dates(report: DiligenceReport) -> str:
    values = [
        ("获奖/发布日", report.event_date or report.award_date),
        ("最近提交", report.facts.latest_commit_at),
        ("最近发版", report.facts.latest_release_at),
        ("首次捕获日", report.first_captured_at or report.captured_at),
    ]
    return '<dl class="decision">' + "".join(
        f"<div><dt>{label}</dt><dd>{escape(calendar(day))}</dd></div>" for label, day in values
    ) + "</dl>"


def single_brief(report: DiligenceReport) -> str:
    seen = report.investor_signals
    stars = report.facts.stars if report.facts.stars is not None else seen.stars if seen else None
    commits = report.facts.commits_30d if report.facts.commits_30d is not None else seen.commit_count_30d if seen else None
    snapshots = len({proof.sha256 for proof in report.evidence if re.fullmatch(r"[a-f0-9]{64}", proof.sha256)})
    if report.kind == "article":
        fields = [("公众号", report.publisher or "待核验", "neutral")]
    else:
        fields = [
            ("赛后开发判断", vitality_label(report.vitality) if report.claims else "旧版待复核",
             TONE.get(report.vitality, "attention") if report.claims else "attention"),
            ("工程形态", report.shape, "neutral"),
            ("商用协议", license_text(report), "neutral"),
        ]
    fields.append(("已留存快照", f"{snapshots} 份", "neutral"))
    if stars is not None:
        fields.append(("星标", f"{stars:,}", "neutral"))
    if report.kind in {"repository", "award"}:
        weeks = report.facts.active_weeks_90d
        fields.append(("近 30 天提交", f"{commits:,}" if commits is not None else "覆盖不足", "neutral"))
        fields.append(("近 90 天有提交的周数", f"{weeks:,}" if weeks is not None else "覆盖不足", "neutral"))
    identity = " · ".join(filter(None, (report_headline(report), clean_display(report.award_institution))))
    description = f'<p class="context">{escape(clean_display(report.description))}</p>' if report.description else ""
    header = (
        '<p class="meta">项目尽调备忘录</p>'
        f'<h1>{escape(clean_display(report.title))}</h1>'
        + (f'<p class="context">{escape(identity)}</p>' if identity else "")
        + description
    )
    source_label = {"repository": "开源代码仓", "paper": "论文原文", "award": "赛事项目页", "article": "文章原文"}
    links = {report.url: public_link(report.url, source_label[report.kind], business=True)}
    for item in report.related:
        if any(claim.verdict == "match" and claim.value == item.url for claim in report.claims):
            label = {"repository": "开源代码仓", "paper": "论文原文", "award": "赛事获奖公告", "demo": "演示视频"}
            links.setdefault(item.url, public_link(item.url, label[item.kind], business=True))
    direct = "".join(list(filter(None, links.values()))[:3])
    return document(
        f"{clean_display(report.title)} · 调查简报", header,
        f'<section class="section"><h2>执行摘要</h2>{stats(fields)}{decision_dates(report)}'
        + (f'<p class="muted">{escape(" · ".join(report.facts.activity_limits))}</p>' if report.facts.activity_limits else "")
        + (f'<div class="links">{direct}</div>' if direct else "")
        + '</section><section class="section"><h2>核验证据</h2>'
        f'<details><summary>展开核验铁证</summary><div class="audit">{report_section(report, "project")}</div></details></section>',
    )


def table_row(row: BatchRow, index: int) -> str:
    report = row.report
    evaluation = row.status
    if row.check_status == "unchecked":
        label, tone = row.check_reason or "未纳入软件核验", "neutral"
    elif row.check_status == "failed":
        label, tone = "采集失败", "attention"
    elif evaluation in VITALITY_LABELS:
        label, tone = vitality_label(evaluation), TONE.get(evaluation, "neutral")
    else:
        label, tone = "待人工复核", "attention"
    award = clean_display(row.award) or "未声明"
    decision = row.award_claim
    award_labels = {"match": ("奖项匹配", "positive"), "conflict": ("奖项冲突", "danger"),
                    "insufficient": ("奖项待复核", "attention"), "unchecked": ("未检查", "neutral"),
                    "failed": ("采集失败", "attention")}
    award_label, award_tone = award_labels[decision.verdict]
    lead_link = "<br>".join(public_link(url, "查看已归属仓库", business=True) for url in row.repository_urls) or "—"
    origin = f'<p class="meta">原名单定位 · {escape(anchor_text(row.anchor))}</p>'
    if row.original_text:
        origin += f'<p class="meta">用户输入</p><blockquote>{escape(row.original_text)}</blockquote>'
    verdict = f'<h3>输入声明判定</h3><p>{escape(award_label)} · {escape(decision.reason)}'
    verdict += f' · {escape(capture_time(decision.decided_at))}</p>' if decision.decided_at else "</p>"
    for proof in decision.evidence:
        target = proof.url.split("#", 1)[0] + (f"#{proof.anchor}" if proof.anchor else "")
        verdict += (f'<p>{public_link(target, "定位公开来源")} · {escape(anchor_text(proof.anchor))}</p>'
                    f'<blockquote>{escape(proof.quote)}</blockquote>')
    if row.links:
        origin += '<h3>名单附带来源</h3><ul>' + ''.join(
            f'<li>{public_link(link.url, link.kind)} · {escape(link.reason)}</li>' for link in row.links
        ) + '</ul>'
    if report:
        description = f'<p>{escape(clean_display(report.description))}</p>' if report.description else ""
        audit = '<h3>本次查询的独立公开发现</h3>' + description + decision_dates(report) + report_section(report, f"row-{index}")
    else:
        audit = '<p class="muted">暂无可复查的项目证据。</p>'
    return (
        f'<tbody id="project-{index}"><tr><th scope="row">{escape(clean_display(row.title))}</th>'
        f'<td>{escape(clean_display(row.institution)) or "—"}</td><td>{escape(award)} '
        f'<span class="pill {award_tone}">{award_label}</span></td>'
        f'<td><span class="pill {tone}">{label}</span></td><td>{lead_link}</td></tr>'
        '<tr class="row-details"><td colspan="5"><details>'
        f'<summary aria-label="展开核验铁证 · {escape(clean_display(row.title), quote=True)}">展开核验铁证</summary>'
        f'<div class="audit">{origin}{verdict}{audit}</div></details></td></tr></tbody>'
    )


def batch_brief(batch: BatchReport) -> str:
    totals = batch.totals
    counts = stats([
        ("名单原始行", totals.total, "neutral"), ("有效行", totals.valid, "neutral"),
        ("重复行", totals.duplicate, "neutral"), ("排除行", totals.excluded, "neutral"),
        ("软件类核验范围", totals.software, "neutral"), ("分类未知", totals.unknown, "attention"),
        ("独立项目", totals.independent_projects, "neutral"),
        ("已确认归属的独立公开仓", totals.verified_repositories, "neutral"),
        ("奖项匹配", totals.award_matches, "positive"), ("奖项冲突", totals.award_conflicts, "danger"),
        ("待复核行", totals.awaiting_review, "attention"), ("采集失败行", totals.failed, "attention"),
        ("赛后曾有开发记录的项目", totals.post_award_active, "neutral"),
        ("近期有维护记录的项目", totals.recent_maintenance, "positive"),
        ("仅观测到赛前活动的项目", totals.stalled, "neutral"),
    ], matrix=True)
    title = "名单穿透核验总表"
    header = (
        '<p class="meta">批量尽调备忘录</p>'
        f'<h1>{title}</h1><p class="context">{escape(clean_display(batch.input_filename))} · '
        f'{escape(calendar(batch.captured_at))} 捕获</p>'
    )
    rows = "".join(table_row(row, index) for index, row in enumerate(batch.rows, start=1))
    table = (
        '<div class="table" role="region" aria-label="项目核验总表" tabindex="0">'
        '<table><thead><tr><th scope="col">项目</th><th scope="col">团队 / 高校</th>'
        '<th scope="col">赛事与奖级</th><th scope="col">赛后开发判断</th>'
        f'<th scope="col">公开代码</th></tr></thead>{rows}</table></div>'
    )
    if not rows:
        table = '<p class="empty">本批名单暂无可展示的项目。</p>'
    fingerprint = (
        '<details><summary>查看名单原件指纹</summary><div class="audit">'
        f'<p class="meta">捕获 {escape(capture_time(batch.captured_at))}</p>'
        f'<p>SHA-256 <code>{escape(batch.input_sha256)}</code></p></div></details>'
    )
    summary = (
        f'共收到 {totals.total} 行，覆盖 {totals.independent_projects} 个独立项目。'
        f'确认 {totals.verified_repositories} 个独立公开仓归属。'
        f'{totals.award_matches} 条输入奖项匹配。{totals.awaiting_review} 行待复核。'
    )
    return document(title, header, f'<section class="section"><h2>执行摘要</h2><p class="muted">{summary}</p>{counts}</section>'
                    f'<section class="section"><h2>项目核验</h2>{table}{fingerprint}</section>')

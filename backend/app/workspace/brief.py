from html import escape
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app.analytics.award_state import vitality_label
from app.analytics.diligence_models import DiligenceReport
from app.connectors.common import valid_link
from app.workspace.batch_models import BatchReport

STYLE = """
:root{color-scheme:light dark;--ink:#172525;--paper:#faf8f1;--line:#cad2ca;--label:#225844}
@media(prefers-color-scheme:dark){:root{--ink:#edf0e7;--paper:#101918;--line:#445853;--label:#a3d4be}}
*{box-sizing:border-box}body{margin:0;background:var(--paper);color:var(--ink);font:16px/1.65 system-ui,sans-serif}main{max-width:1040px;margin:0 auto;padding:clamp(16px,4vw,60px)}h1,h2,h3{line-height:1.25}h1{font-size:clamp(26px,4vw,46px)}h2{margin-top:2em}a{color:var(--label);text-underline-offset:.18em}code{overflow-wrap:anywhere;font-size:.84em}dl{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px;margin:18px 0}dl div{border-top:1px solid var(--line);padding:10px 0}dt{font-weight:600}dd{margin:0}section{margin:1.5rem 0}article{border-top:1px solid var(--line);padding:16px 0}blockquote{border-left:2px solid var(--line);margin:14px 0;padding-left:12px;overflow-wrap:anywhere}details{padding:.6rem 0}summary{cursor:pointer}table{border-collapse:collapse;width:100%;min-width:590px}th,td{padding:.5rem;text-align:left;vertical-align:top;border-bottom:1px solid var(--line)}.table{overflow:auto}.muted{font-size:.9em}@media print{details{display:block}main{padding:0}.table{overflow:visible}}
"""


def public_link(value: str, label: str) -> str:
    url = valid_link(value)
    if not url or urlsplit(url).scheme != "https":
        return escape(label)
    parts = urlsplit(url)
    kept = [(name, val) for name, val in parse_qsl(parts.query, keep_blank_values=True)
            if not any(word in name.casefold() for word in ("token", "secret", "signature", "api_key", "apikey", "auth", "password"))]
    clean = urlunsplit(parts._replace(query=urlencode(kept)))
    return f'<a href="{escape(clean, quote=True)}" rel="noopener noreferrer">{escape(label)}</a>'


def stats(rows: list[tuple[str, str | int]]) -> str:
    return "<dl>" + "".join(f"<div><dt>{escape(key)}</dt><dd>{escape(str(value))}</dd></div>" for key, value in rows) + "</dl>"


def document(title: str, body: str) -> str:
    policy = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"
    return (f'<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<meta http-equiv="Content-Security-Policy" content="{policy}"><meta name="referrer" content="no-referrer">'
            f'<title>{escape(title)}</title><style>{STYLE}</style><body><main><h1>{escape(title)}</h1>{body}</main></body></html>')


def evidence_cards(report: DiligenceReport, prefix: str) -> str:
    parts = []
    for i, proof in enumerate(report.evidence, start=1):
        excerpt = f"<blockquote>{escape(proof.quote)}</blockquote>" if proof.quote else ""
        anchor = f" · {escape(proof.anchor)}" if proof.anchor else ""
        base = proof.url.split("#", 1)[0]
        origin = f"{base}#{proof.anchor}" if proof.anchor else base
        parts.append(f'<article id="{prefix}-evidence-{i}"><h3>{i}. {escape(proof.label)}</h3>'
                     f'<p>{public_link(origin, "跳转公开来源")}{anchor} · HTTP {proof.http_status} · 捕获 {escape(proof.fetched_at)}</p>'
                     f'{excerpt}<p>SHA-256 <code>{escape(proof.sha256)}</code></p></article>')
    return "".join(parts)


def report_section(report: DiligenceReport, prefix: str) -> str:
    if report.kind == "article":
        article_fields = [("公众号", report.publisher), ("首次捕获日", report.first_captured_at or report.captured_at)]
        return (stats(article_fields) + f"<p>{escape(report.description)}</p>"
                + "<h2>证据摘录与快照指纹</h2>" + evidence_cards(report, prefix))
    fields = [("赛后活动状态", vitality_label(report.vitality)),
              ("赛事与奖级", " · ".join(filter(None, (report.award_event, report.award_tier))) or "待核验"),
              ("获奖/发布日", report.event_date or report.award_date or "待核验"),
              ("首次捕获日", report.first_captured_at or report.captured_at),
              ("最新开发异动日", report.latest_activity_at or "待核验")]
    if report.award_status == "provisional":
        fields.append(("奖项性质", "拟授奖公示"))
    if report.award_institution:
        fields.append(("机构", report.award_institution))
    refs = {proof.sha256: i for i, proof in enumerate(report.evidence, start=1)}

    def citations(hashes: list[str]) -> str:
        return " ".join(f'<a href="#{prefix}-evidence-{refs[digest]}">证据 {refs[digest]}</a>' for digest in hashes if digest in refs)

    associations = "".join(f'<li>{"已核验归属" if link.status == "verified" else "候选待人工核实"} · '
                           f'{public_link(link.url, link.title or link.url)} · {escape(link.reason)} '
                           f'{citations([link.evidence_sha256])}</li>' for link in report.related)
    signals = "".join(f"<li>{escape(signal.label)} · {escape(signal.value)} · {escape(signal.detail)} "
                      f'{public_link(signal.url, "打开对应公开记录") if signal.url else ""} {citations(signal.evidence)}</li>'
                      for signal in report.signals)
    unknown = "".join(f"<li>{escape(question)}</li>" for question in report.questions)
    members = "".join(f"<li>{escape(member.name)} · {escape(member.role)} {escape(member.affiliation)} "
                      f"{citations([member.evidence_sha256])}</li>" for member in report.team)
    context = f"<p>{escape(report.description)}</p>" if report.description else ""
    coverage = "" if report.observed_repository else "<p>公开仓库观测待核验</p>"
    return (stats(fields) + context + f'<h2>项目归属</h2><ul>{associations or "<li>暂无可验证的关联来源</li>"}</ul>'
            + (f"<ul>{members}</ul>" if members else "") + f'<h2>事实与信号</h2>{coverage}<ul>{signals}</ul>'
            + f'<h2>待核验事项</h2><ul>{unknown}</ul><h2>证据摘录与快照指纹</h2>{evidence_cards(report, prefix)}')


def single_brief(report: DiligenceReport) -> str:
    return document(f"{report.title} · 调查简报", report_section(report, "project"))


def batch_brief(batch: BatchReport) -> str:
    totals = batch.totals
    counts = stats([("名单总数", totals.total), ("软件类目标数", totals.software), ("确认归属公开仓", totals.verified_repositories),
                    ("确认赛后活跃", totals.post_award_active), ("仅赛前提交 / 赛后停更", totals.stalled),
                    ("未找到公开仓或证据不足", totals.unresolved)])
    rows, reports = [], []
    for i, row in enumerate(batch.rows, start=1):
        label = vitality_label(row.report.vitality) if row.report else (row.error or "尚未核验" if row.software_track == "software" else "未纳入软件核验")
        target = f'<a href="#project-{i}">{escape(row.title)}</a>' if row.report else escape(row.title)
        link = public_link(row.repository_url, "已核验仓库") if row.repository_url else "—"
        rows.append(f"<tr><td>{target}</td><td>{escape(row.institution)}</td><td>{escape(row.award)}</td>"
                    f"<td>{escape(row.anchor)}</td><td>{escape(label)}</td><td>{link}</td></tr>")
        if row.report:
            reports.append(f'<section id="project-{i}"><h2>{escape(row.title)}</h2>{report_section(row.report, f"row-{i}")}</section>')
    table = ("<div class=table><table><thead><tr><th>作品</th><th>机构</th><th>原名单奖项</th><th>行位</th>"
             "<th>核验状态</th><th>仓库</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table></div>")
    return document("名单穿透核验总表", f'<p>输入 {escape(batch.input_filename)} · {escape(batch.captured_at)} · '
                    f'SHA-256 <code>{escape(batch.input_sha256)}</code></p>{counts}{table}' + "".join(reports))

import csv
import html
import re
from io import StringIO
from urllib.parse import quote

from app.schemas import IntelligenceRecord


def markdown_text(text: str) -> str:
    escaped = html.escape(" ".join(text.split()), quote=False)
    return re.sub(r"([\\*_\[\]|`])", r"\\\1", escaped)


def markdown_link(label: str, url: str) -> str:
    destination = quote(url, safe=":/?#[]@!$&'*+,;=%-._~")
    return f"[{markdown_text(label)}]({destination})"


def render_markdown(records: list[IntelligenceRecord]) -> str:
    lines = [
        "# ProofVault 科技情报核验简报",
        "",
        f"共 {len(records)} 项。",
        "",
        "| 项目 | 赛区 | 赛事奖项 | Stars（增速） | 赛后活跃 | 开源协议 | 技术栈 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for record in records:
        award, repo = record.award, record.github
        cells = [
            record.name, record.region_label,
            " ".join(filter(None, (award.short_event or award.event, award.tier, award.year))) or "待核验",
            (f"{repo.stars}（{repo.stars_delta}）" if repo.stars_delta else str(repo.stars)) if repo.url else "—",
            ("是" if repo.post_award_active else "否") if repo.url else "—", repo.license, "、".join(repo.stack),
        ]
        lines.append("| " + " | ".join(map(markdown_text, cells)) + " |")
    lines.extend(("", "## 项目档案与原文证据", ""))
    for record in records:
        award, repo = record.award, record.github
        lines.append(f"### {markdown_text(record.name)}")
        lines.append("")
        lines.append(markdown_text(record.summary))
        lines.append("")
        lines.append("- 获奖明细")
        for label, value in (
            ("赛事", award.event or award.short_event), ("赛道", award.track),
            ("等级", award.tier), ("年份", award.year), ("组织", award.org),
        ):
            lines.append(f"  - {label} · {markdown_text(value) if value else '待核验'}")
        repo_label = markdown_link(repo.repo, repo.url) if repo.url else markdown_text(repo.repo)
        lines.append(f"- 代码仓库 · {repo_label}")
        if repo.url:
            lines.extend([
                f"  - Stars {repo.stars} · Forks {repo.forks} · Issues {repo.issues}",
                f"  - 开源协议 · {markdown_text(repo.license) or '待核验'}",
                f"  - 最近提交 · {markdown_text(repo.last_commit_iso or repo.last_commit) or '待核验'}",
                f"  - 活跃度 · {markdown_text(repo.vitality_note)}",
            ])
        if record.metrics:
            lines.append("- 已核验量化指标")
            for metric in record.metrics:
                lines.append(
                    f"  - {markdown_text(metric.label)} · {markdown_text(metric.value)}"
                    f" · 对应出处 {metric.ref_idx + 1}"
                )
        lines.extend(("", "原文证据", ""))
        for idx, source in enumerate(record.sources, start=1):
            prefix = f"{idx}. "
            indent = " " * len(prefix)
            lines.extend((
                f"{prefix}{markdown_link(source.title or f'出处 {idx}', source.url)}"
                f" · {markdown_text(source.status)} · {markdown_text(source.fetched_at)}",
                "",
                f"{indent}> {markdown_text(source.quote)}",
                "",
            ))
    return "\n".join(lines)


def csv_cell(value: str | int) -> str | int:
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def render_csv(records: list[IntelligenceRecord]) -> str:
    output = StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow((
        "项目ID", "项目名称", "赛区", "课题", "赛事全称", "奖项等级", "年份", "仓库链接",
        "Stars", "Forks", "Issues", "赛后活跃", "来源序号", "来源标题", "来源链接",
        "抓取时间", "状态", "原文引文", "快照路径",
    ))
    for record in records:
        for idx, source in enumerate(record.sources, start=1):
            writer.writerow(map(csv_cell, (
                record.id, record.name, record.region, record.topic, record.award.event,
                record.award.tier, record.award.year, record.github.url, record.github.stars,
                record.github.forks, record.github.issues, "是" if record.github.post_award_active else "否",
                idx, source.title, source.url, source.fetched_at, source.status, source.quote,
                source.snapshot_path,
            )))
    return "\ufeff" + output.getvalue()



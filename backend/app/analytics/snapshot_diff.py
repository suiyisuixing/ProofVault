"""Generate reproducible changes from dated, frozen observations."""
from dataclasses import dataclass
from datetime import timedelta
from difflib import unified_diff

from pydantic import Field

from app.provenance_gate import parse_timestamp
from app.schemas import WireModel


class Observation(WireModel):
    observed_at: str
    sha256: str
    observed_repository: str = ""
    stars: int | None = None
    latest_commit_at: str = ""
    latest_release: str | None = None
    latest_release_kind: str = ""
    license: str = ""
    readme_sha256: str = ""
    readme_signals: list[str] = Field(default_factory=list)


class Change(WireModel):
    kind: str
    title: str
    detail: str
    observed_at: str
    window: str
    previous_value: str
    current_value: str
    before_sha256: str
    after_sha256: str
    priority: int
    previous_observed_at: str = ""
    text_diff: str = ""


@dataclass(frozen=True)
class Baseline:
    label: str
    observation: Observation


def baselines(current: Observation, history: list[Observation]) -> list[Baseline]:
    captured = parse_timestamp(current.observed_at)
    earlier = sorted(
        (entry for entry in history if entry.observed_repository == current.observed_repository
         and parse_timestamp(entry.observed_at) < captured),
        key=lambda entry: parse_timestamp(entry.observed_at), reverse=True,
    )
    if not earlier:
        return []
    matched = [Baseline("previous", earlier[0])]
    for days, tolerance in ((7, 2), (30, 7)):
        target = captured - timedelta(days=days)
        row = next((entry for entry in earlier
                    if target - timedelta(days=tolerance) <= parse_timestamp(entry.observed_at) <= target), None)
        if row:
            matched.append(Baseline(f"{days}d", row))
    return matched


def markdown_changes(previous: bytes | None, current: bytes | None) -> str:
    if previous is None or current is None or previous == current:
        return ""
    old_lines = previous.decode("utf-8", "replace").splitlines()[:800]
    new_lines = current.decode("utf-8", "replace").splitlines()[:800]
    return "\n".join(unified_diff(old_lines, new_lines, fromfile="before", tofile="after", n=1))[:4500]


def compare(current: Observation, history: list[Observation], *, read_blob=None) -> list[Change]:
    changes = []
    now = parse_timestamp(current.observed_at)
    for baseline in baselines(current, history):
        old = baseline.observation
        old_time = parse_timestamp(old.observed_at)
        days = (now - old_time).total_seconds() / 86400

        def event(kind: str, title: str, detail: str, before: str, after: str, priority: int,
                  text_diff: str = "") -> None:
            changes.append(Change(
                kind=kind, title=title, detail=detail, observed_at=current.observed_at,
                window=baseline.label, previous_value=before, current_value=after, priority=priority,
                before_sha256=old.sha256, after_sha256=current.sha256,
                previous_observed_at=old.observed_at, text_diff=text_diff,
            ))

        if old.stars is not None and current.stars is not None:
            gained = current.stars - old.stars
            if days >= 0.25 and gained >= 10 and gained / days >= 10 and (
                gained >= 100 or gained >= max(1, old.stars) * 0.1
            ):
                event("stars_spike", "星标加速", f"{days:.2f} 天净增 {gained}，日均 {gained / days:.1f}",
                      str(old.stars), str(current.stars), 80)

        # Structural events should only be issued once at the first observation of a change.
        if baseline.label != "previous":
            continue
        if old.latest_release is not None and current.latest_release and current.latest_release != old.latest_release:
            label = "新增公开预发布" if current.latest_release_kind == "prerelease" else "公开版本标签变化"
            event("release", label, "公开 Release 标识变化", old.latest_release or "尚无版本",
                  current.latest_release, 70)
        if old.license and current.license and old.license != current.license:
            event("license", "许可证变化", "核对新条款及历史版本的适用范围", old.license, current.license, 100)
        if old.latest_commit_at and current.latest_commit_at:
            old_commit = parse_timestamp(old.latest_commit_at)
            commit = parse_timestamp(current.latest_commit_at)
            if old_commit < commit <= now:
                event("commit", "观察到代码迭代", "默认分支最新提交时间推进",
                      old.latest_commit_at, current.latest_commit_at, 45)
            elif old_commit == commit and commit <= now:
                old_age, age = (old_time - commit).days, (now - commit).days
                crossed = [threshold for threshold in (30, 60) if old_age < threshold <= age]
                if crossed:
                    event("stale", "持续未观察到新提交", f"默认分支已跨过 {crossed[-1]} 天阈值",
                          f"{old_age} 天", f"{age} 天", 60)
        if old.readme_sha256 and current.readme_sha256 and old.readme_sha256 != current.readme_sha256:
            added = sorted(set(current.readme_signals) - set(old.readme_signals))
            diff = markdown_changes(read_blob(old.readme_sha256), read_blob(current.readme_sha256)) if read_blob else ""
            if added:
                event("commercial", "公开文档新增商业化线索", "仅记录文档中新出现的公开入口",
                      " · ".join(old.readme_signals) or "该次文档未观测到", " · ".join(added), 65, diff)
            elif diff:
                event("readme", "README 更新", "比较两份冻结文本的前 800 行",
                      old.readme_sha256, current.readme_sha256, 20, diff)
    return sorted(changes, key=lambda change: change.priority, reverse=True)

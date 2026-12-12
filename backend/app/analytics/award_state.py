from datetime import UTC, date, datetime, timedelta
import re
from typing import Literal, TypeAlias


Vitality: TypeAlias = Literal[
    "recent_post_award_maintenance",
    "confirmed_post_award_active",
    "pre_award_only_stalled",
    "same_day_timing_unknown",
    "recent_activity_award_date_unknown",
    "no_public_repo_found",
    "insufficient_evidence",
]

VITALITY_LABELS: dict[Vitality, tuple[str, str]] = {
    "recent_post_award_maintenance": ("赛后近期有多周提交", "Recent post-award commits across multiple weeks"),
    "confirmed_post_award_active": ("赛后曾有开发记录", "Recorded development after the award"),
    "pre_award_only_stalled": ("仅观测到赛前或获奖时活动", "Observed activity on or before the award time"),
    "same_day_timing_unknown": ("活动与获奖同日 · 先后未知", "Same-day activity · order unknown"),
    "recent_activity_award_date_unknown": ("近期有提交 · 缺获奖基准日", "Recent commits · award date unverified"),
    "no_public_repo_found": ("未找到公开仓库", "No public repository found"),
    "insufficient_evidence": ("证据不足 / 候选待人工核实", "Insufficient evidence · manual verification required"),
}

LEGACY_ACTIVITY_LIMIT = "旧版待复核：未保留提交观测窗口"
AWARD_DATE_LIMIT = "缺少可比较的获奖基准日"
COMMIT_OBSERVATION_FAILED = "默认分支提交采集失败"
RELEASE_OBSERVATION_FAILED = "公开发版采集失败"


def vitality_label(status: Vitality, *, english: bool = False) -> str:
    return VITALITY_LABELS[status][english]


def observed_timestamp(value: str) -> datetime | None:
    if not value or ("T" not in value and " " not in value):
        return None
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.astimezone(UTC) if stamp.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def valid_award_date(value: str) -> str:
    if observed_timestamp(value):
        return value
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return ""
    return value if parsed.isoformat() == value else ""


def witnessed_day(value: str, context: str) -> bool:
    if not valid_award_date(value):
        return False
    if observed_timestamp(value):
        return value in context
    day = date.fromisoformat(value)
    pattern = rf"(?<!\d){day.year}\s*[-./年]\s*0?{day.month}\s*[-./月]\s*0?{day.day}(?!\d)"
    return bool(re.search(pattern, context))


def latest_observed_activity(*values: str, observed_at: datetime) -> str:
    current = observed_at.replace(tzinfo=observed_at.tzinfo or UTC).astimezone(UTC)
    activities = [(stamp, value) for value in values if (stamp := observed_timestamp(value)) and stamp <= current]
    return max(activities)[1] if activities else ""


def award_relation(value: str, award_date: str, *, observed_at: datetime) -> Literal[
    "after", "before_or_at", "same_day_unknown", "award_date_unknown", "unobserved", "invalid_time",
]:
    if not value:
        return "unobserved"
    activity = observed_timestamp(value)
    if not activity or activity > observed_at:
        return "invalid_time"
    if awarded_at := observed_timestamp(award_date):
        if awarded_at > observed_at:
            return "invalid_time"
        return "after" if activity > awarded_at else "before_or_at"
    if not valid_award_date(award_date):
        return "invalid_time" if "T" in award_date or " " in award_date else "award_date_unknown"
    calendar_day = date.fromisoformat(award_date)
    if calendar_day > observed_at.date():
        return "invalid_time"
    activity_day = datetime.fromisoformat(value).date()
    if (activity_day - calendar_day).days * (activity.date() - calendar_day).days <= 0:
        # Only the calendar day is documented. A local/UTC day boundary
        # can make even the apparent day of the repository activity ambiguous.
        return "same_day_unknown"
    return "after" if activity_day > calendar_day else "before_or_at"


def assess_vitality(*, repository_found: bool, repository_verified: bool, award_date: str,
                    last_activity_at: str, observed_at: datetime, latest_release_at: str = "",
                    commit_count_30d: int | None = None, post_award_weeks_90d: int | None = None,
                    window_observed_at: str = "") -> Vitality:
    if not repository_found:
        return "no_public_repo_found"
    if not repository_verified:
        return "insufficient_evidence"
    current = observed_at.replace(tzinfo=observed_at.tzinfo or UTC).astimezone(UTC)
    commit = award_relation(last_activity_at, award_date, observed_at=current)
    release = award_relation(latest_release_at, award_date, observed_at=current)
    if commit == "after":
        stamp = observed_timestamp(last_activity_at)
        window = observed_timestamp(window_observed_at)
        if (stamp and window and stamp <= window <= current and current - window <= timedelta(days=1)
                and current - stamp <= timedelta(days=30) and commit_count_30d and (post_award_weeks_90d or 0) >= 2):
            return "recent_post_award_maintenance"
    if "after" in (commit, release):
        return "confirmed_post_award_active"
    if "same_day_unknown" in (commit, release):
        return "same_day_timing_unknown"
    if "invalid_time" in (commit, release):
        return "insufficient_evidence"
    if "before_or_at" in (commit, release):
        return "pre_award_only_stalled"
    if commit == "award_date_unknown" and (stamp := observed_timestamp(last_activity_at)):
        if current - stamp <= timedelta(days=90):
            return "recent_activity_award_date_unknown"
    return "insufficient_evidence"

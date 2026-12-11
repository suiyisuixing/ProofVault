from datetime import UTC, date, datetime, timedelta
import re
from typing import Literal, TypeAlias


Vitality: TypeAlias = Literal[
    "confirmed_post_award_active",
    "pre_award_only_stalled",
    "recent_activity_award_date_unknown",
    "no_public_repo_found",
    "insufficient_evidence",
]

VITALITY_LABELS: dict[Vitality, tuple[str, str]] = {
    "confirmed_post_award_active": ("确认赛后活跃", "Verified post-award development"),
    "pre_award_only_stalled": ("仅赛前提交 / 赛后停更", "Only development before or during the award window"),
    "recent_activity_award_date_unknown": ("近期有提交 · 缺获奖基准日", "Recent commits · award date unverified"),
    "no_public_repo_found": ("未找到公开仓库", "No public repository found"),
    "insufficient_evidence": ("证据不足 / 候选待人工核实", "Insufficient evidence · manual verification required"),
}


def vitality_label(status: Vitality, *, english: bool = False) -> str:
    return VITALITY_LABELS[status][english]


def observed_timestamp(value: str) -> datetime | None:
    if not value or ("T" not in value and " " not in value):
        return None
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.replace(tzinfo=stamp.tzinfo or UTC).astimezone(UTC)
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


def assess_vitality(*, repository_found: bool, repository_verified: bool, award_date: str,
                    last_activity_at: str, observed_at: datetime) -> Vitality:
    if not repository_found:
        return "no_public_repo_found"
    if not repository_verified:
        return "insufficient_evidence"
    activity = observed_timestamp(last_activity_at)
    current = observed_at.replace(tzinfo=observed_at.tzinfo or UTC).astimezone(UTC)
    if not activity or activity > current:
        return "insufficient_evidence"
    if awarded_at := observed_timestamp(award_date):
        if awarded_at > current:
            return "insufficient_evidence"
        after_award = activity > awarded_at
    elif valid_award_date(award_date):
        # A date-only result includes the whole calendar day. Compare in the
        # repository timestamp's stated zone to avoid granting same-day credit.
        calendar_day = date.fromisoformat(award_date)
        if calendar_day > current.date():
            return "insufficient_evidence"
        after_award = datetime.fromisoformat(last_activity_at).date() > calendar_day
    else:
        return "recent_activity_award_date_unknown" if current - activity <= timedelta(days=90) else "insufficient_evidence"
    return "confirmed_post_award_active" if after_award else "pre_award_only_stalled"

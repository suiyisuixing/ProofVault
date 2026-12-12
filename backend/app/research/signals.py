from datetime import UTC, datetime, timedelta

from app.analytics.award_state import (
    AWARD_DATE_LIMIT, COMMIT_OBSERVATION_FAILED, LEGACY_ACTIVITY_LIMIT, assess_vitality, award_relation,
    latest_observed_activity, observed_timestamp, valid_award_date,
)
from app.research.models import Association, InvestorSignals, Observation, ResearchItem


def license_review(identifier: str) -> str:
    license_id = identifier.strip().upper()
    if license_id in {"", "NOASSERTION", "OTHER", "UNLICENSED", "NONE"}:
        return "unknown"
    if license_id in {"MIT", "APACHE-2.0", "BSD-2-CLAUSE", "BSD-3-CLAUSE", "ISC", "0BSD"}:
        return "permissive"
    if license_id.startswith(("GPL-", "AGPL-", "LGPL-", "MPL-", "EPL-")):
        return "copyleft"
    if license_id.startswith(("CC-BY-NC", "BUSL-", "SSPL-")):
        return "restricted"
    return "review"


def timestamp(value: str) -> datetime | None:
    return observed_timestamp(value)


def star_delta(observations: list[Observation], days: int, tolerance: timedelta) -> int | None:
    latest = observations[0]
    now = timestamp(latest.observed_at)
    if now is None or latest.stars is None:
        return None
    cutoff = now - timedelta(days=days)
    for earlier in observations[1:]:
        stamp = timestamp(earlier.observed_at)
        if stamp and earlier.stars is not None and cutoff - tolerance <= stamp <= cutoff:
            return latest.stars - earlier.stars
    return None


def verified_links(associations: list[Association]) -> set[str]:
    return {row.kind for row in associations if row.status == "verified"}


def calculate_signals(item: ResearchItem, observations: list[Observation], *, now: datetime | None = None) -> InvestorSignals:
    links = verified_links(item.associations)
    evidence_count = int(any(row.sha256 for row in item.evidence))
    evidence_count += int(item.status == "confirmed") + int("repository" in links) + int("demo" in links)
    repository_verified = "repository" in links
    current = (now or datetime.now(UTC)).astimezone(UTC)
    latest = observations[0] if observations and repository_verified else None
    observed = timestamp(latest.observed_at) if latest else None
    award_date = item.award_date if item.status == "confirmed" else ""
    limits = []
    if repository_verified and not valid_award_date(award_date):
        limits.append(AWARD_DATE_LIMIT)
    if latest and (not observed or observed > current):
        limits.append("观测时刻缺少有效时区或晚于当前时间")
        latest, observed = None, None
    if not latest and repository_verified:
        limits.append(COMMIT_OBSERVATION_FAILED)
    counts_evidence = latest.recent_commit_evidence if latest else []
    count = latest.commit_count_30d if latest and counts_evidence else None
    weeks = latest.active_weeks_90d if latest and counts_evidence else None
    post_award_weeks = None
    if latest and observed and weeks is not None and len(latest.commit_week_latest_at) == weeks:
        post_award_weeks = sum(award_relation(stamp, award_date, observed_at=observed) == "after"
                               for stamp in latest.commit_week_latest_at)
    commit = latest_observed_activity(latest.latest_commit_at, observed_at=observed) if latest and observed else ""
    release = latest_observed_activity(latest.latest_release_at, observed_at=observed) if latest and observed else ""
    if latest:
        limits.extend(latest.activity_limits)
        if any(a and not b for a, b in ((latest.latest_commit_at, commit), (latest.latest_release_at, release))):
            limits.append("活动时刻缺少有效时区或晚于观测时刻")
        if not latest.activity_limits and not counts_evidence:
            limits.append(LEGACY_ACTIVITY_LIMIT)
    activity = latest_observed_activity(commit, release, observed_at=current)
    vitality = assess_vitality(
        repository_found=any(row.kind == "repository" for row in item.associations),
        repository_verified=repository_verified, award_date=award_date,
        last_activity_at=commit, latest_release_at=release, observed_at=current,
        commit_count_30d=count, post_award_weeks_90d=post_award_weeks, window_observed_at=latest.observed_at if latest else "",
    )
    if not latest:
        return InvestorSignals(evidence_count=evidence_count, vitality=vitality, activity_limits=limits)
    comparable = sum(row.stars is not None and (stamp := timestamp(row.observed_at)) is not None and stamp <= current
                     for row in observations)
    return InvestorSignals(
        stars=latest.stars, delta_24h=star_delta(observations, 1, timedelta(hours=6)),
        delta_7d=star_delta(observations, 7, timedelta(days=2)),
        observation="history" if comparable > 1 else "baseline" if comparable == 1 else "none",
        observed_at=latest.observed_at, latest_commit_at=commit, latest_release_at=release,
        latest_activity_at=activity, vitality=vitality, license=latest.license, license_review=license_review(latest.license),
        evidence_count=evidence_count, commit_count_30d=count, active_weeks_90d=weeks,
        recent_commit_evidence=counts_evidence, post_award_weeks_90d=post_award_weeks, activity_limits=list(dict.fromkeys(limits)),
    )

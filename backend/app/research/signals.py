from datetime import UTC, datetime, timedelta

from app.analytics.award_state import assess_vitality, latest_observed_activity
from app.provenance_gate import parse_timestamp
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
    try:
        return parse_timestamp(value) if value else None
    except (ValueError, OverflowError):
        return None


def star_delta(observations: list[Observation], days: int, tolerance: timedelta) -> int | None:
    latest = observations[0]
    now = parse_timestamp(latest.observed_at)
    if latest.stars is None:
        return None
    cutoff = now - timedelta(days=days)
    for earlier in observations[1:]:
        stamp = parse_timestamp(earlier.observed_at)
        if earlier.stars is not None and cutoff - tolerance <= stamp <= cutoff:
            return latest.stars - earlier.stars
    return None


def verified_links(associations: list[Association]) -> set[str]:
    return {row.kind for row in associations if row.status == "verified"}


def calculate_signals(item: ResearchItem, observations: list[Observation], *, now: datetime | None = None) -> InvestorSignals:
    links = verified_links(item.associations)
    evidence_count = int(any(row.sha256 for row in item.evidence))
    evidence_count += int(item.status == "confirmed") + int("repository" in links) + int("demo" in links)
    repository_verified = "repository" in links
    latest = observations[0] if observations and repository_verified else None
    observed = timestamp(latest.observed_at) if latest else None
    activity = latest_observed_activity(latest.latest_commit_at, latest.latest_release_at,
                                        observed_at=observed) if latest and observed else ""
    award_date = item.award_date if item.status == "confirmed" else ""
    commit = latest_observed_activity(latest.latest_commit_at, observed_at=observed) if latest and observed else ""
    vitality = assess_vitality(
        repository_found=any(row.kind == "repository" for row in item.associations),
        repository_verified=repository_verified, award_date=award_date,
        last_activity_at=activity if award_date else commit,
        observed_at=now or datetime.now(UTC),
    )
    if not latest or not observed:
        return InvestorSignals(evidence_count=evidence_count, vitality=vitality)
    comparable = sum(row.stars is not None for row in observations)
    return InvestorSignals(
        stars=latest.stars, delta_24h=star_delta(observations, 1, timedelta(hours=6)),
        delta_7d=star_delta(observations, 7, timedelta(days=2)),
        observation="history" if comparable > 1 else "baseline" if comparable == 1 else "none",
        observed_at=latest.observed_at, latest_commit_at=commit, latest_activity_at=activity, vitality=vitality,
        license=latest.license, license_review=license_review(latest.license),
        evidence_count=evidence_count, commit_count_30d=latest.commit_count_30d,
    )

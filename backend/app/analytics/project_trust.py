import base64
import binascii
import json
import re
import sqlite3
from datetime import UTC, datetime
from urllib.parse import urlsplit

from app.analytics.award_state import (
    assess_vitality, latest_observed_activity, observed_timestamp, valid_award_date, vitality_label,
)
from app.analytics.software_track import classify_software
from app.analytics.diligence_models import DiligenceReport
from app.provenance_gate import ProvenanceError, SnapshotStore, assertion_text, matching_source_texts, repo_identity
from app.research.models import Association, InvestorSignals, ResearchItem
from app.schemas import GithubTelemetry, IntelligenceRecord


def repository_key(url: str) -> tuple[str, str, str] | None:
    try:
        identity = repo_identity(url)
    except ValueError:
        return None
    return tuple(part.casefold() for part in identity) if identity else None


def repository_endpoint(url: str) -> tuple[str, str, str] | None:
    endpoint = urlsplit(url)
    if endpoint.path.rstrip("/").endswith(("/commits", "/releases", "/readme")):
        url = endpoint._replace(path=endpoint.path.rstrip("/").rsplit("/", 1)[0], query="").geturl()
    return repository_key(url)


def source_copy(source, snapshots):
    try:
        matches = matching_source_texts(source, snapshots)
        raw = snapshots.read_blob(source.raw_sha256) if source.raw_sha256 else None
    except ProvenanceError:
        return ""
    if raw and not raw.startswith((b"%PDF-", b"PK\x03\x04")):
        return assertion_text(matches[-1]) + "\n" + raw.decode("utf-8", "replace")
    return assertion_text(matches[-1])


def identity_words(value: str) -> str:
    return "".join(character for character in value.casefold() if character.isalnum())


def source_coordinates(value: str) -> tuple[str, str, str, str]:
    parts = urlsplit(value)
    anchor = parts.fragment if parts.fragment.startswith(("page=", "table=", "sheet=")) else ""
    return (parts.hostname or "").removeprefix("www."), parts.path.rstrip("/"), parts.query, anchor


def association_matches(proof, link, official_url: str, snapshots: SnapshotStore) -> bool:
    if source_coordinates(proof.url) == source_coordinates(link.url):
        return True
    if (link.kind != "repository" or not urlsplit(proof.url).path.endswith("/readme")
            or not repository_key(link.url) or repository_endpoint(proof.url) != repository_key(link.url)):
        return False
    try:
        raw = snapshots.read_blob(proof.sha256)
        payload = json.loads(raw or b"")
        if not isinstance(payload, dict) or payload.get("encoding") != "base64":
            return False
        body = base64.b64decode(payload["content"].replace("\n", ""), validate=True).decode("utf-8")
    except (ValueError, TypeError, AttributeError, KeyError, RecursionError, binascii.Error):
        return False
    official = source_coordinates(official_url)[:2]
    return any(source_coordinates(url.rstrip(".,;"))[:2] == official
               for url in re.findall(r"https://[^\s)\]<>]+", body))


def workspace_award_review(db: sqlite3.Connection, record: IntelligenceRecord,
                           snapshots: SnapshotStore) -> ResearchItem | None:
    """Reuse a completed proof chain only for the same official entry and exact work."""
    sources = {source_coordinates(source.url) for source in record.sources if not repository_key(source.url)}
    rows = db.execute(
        """
        SELECT json_extract(entry_json, '$.report') FROM workspace_entries
        WHERE json_extract(entry_json, '$.report.kind') = 'award'
          AND json_extract(entry_json, '$.report.awardStatus') = 'confirmed'
          AND lower(json_extract(entry_json, '$.report.title')) = lower(?)
        ORDER BY json_extract(entry_json, '$.report.capturedAt') DESC
        """,
        (record.name,),
    )
    for value, in rows:
        report = DiligenceReport.model_validate_json(value)
        if source_coordinates(report.url) not in sources:
            continue
        proofs = {}
        for proof in report.evidence:
            try:
                if snapshots.read_blob(proof.sha256):
                    proofs[proof.sha256] = proof
            except ProvenanceError:
                continue
        if not any(
            source_coordinates(proof.url + ("#" + proof.anchor if proof.anchor and "#" not in proof.url else ""))
            == source_coordinates(report.url) for proof in proofs.values()
        ):
            continue
        affiliations = []
        for link in report.related:
            if link.kind not in {"repository", "demo"}:
                continue
            proof = proofs.get(link.evidence_sha256)
            matched = proof and association_matches(proof, link, report.url, snapshots)
            status = "verified" if link.status == "verified" and matched else "candidate"
            affiliations.append(Association(url=link.url, title=link.title, kind=link.kind, status=status,
                                            reason=link.reason))
        observed_key = repository_key(report.observed_repository)
        observed = observed_key is not None and any(
            proof.kind == "repository" and repository_endpoint(proof.url) == observed_key
            and urlsplit(proof.url).path.rstrip("/").endswith(("/commits", "/releases"))
            for proof in proofs.values()
        )
        values = report.investor_signals if observed and report.investor_signals else InvestorSignals(
            latest_commit_at=report.facts.latest_commit_at if observed else "",
            latest_activity_at=report.latest_activity_at if observed else "",
        )
        return ResearchItem(
            id=record.id, project_id=record.id, title=report.title, region=record.region, status="confirmed",
            captured_at=report.first_captured_at or report.captured_at, award_date=report.award_date,
            event=report.award_event, tier=report.award_tier, institution=report.award_institution,
            software_track=report.software_track, evidence=list(proofs.values()), associations=affiliations,
            signals=values,
        )
    return None


def public_repository_facts(record: IntelligenceRecord, snapshots: SnapshotStore) -> tuple[bool, str]:
    github = record.github
    key = repository_key(github.url)
    if key is None:
        return False, ""
    repository_sources = []
    award_sources = []
    for source in record.sources:
        if repository_endpoint(source.url) == key:
            repository_sources.append((source, source_copy(source, snapshots)))
        elif record.award.tier and (text := source_copy(source, snapshots)):
            if identity_words(record.name) in identity_words(text) and record.award.tier.casefold() in text.casefold():
                award_sources.append((source, text))

    project = identity_words(record.name)
    organization = identity_words(record.award.org)
    verified = False
    if any(text for _, text in repository_sources):
        if not record.award.tier:
            verified = True
        else:
            for award_source, award_text in award_sources:
                mentions_repo = any(repository_key(match.rstrip(").>,؛，。")) == key for match in
                                    re.findall(r"https?://[^\s<>'\"]+", award_text, flags=re.I))
                for _, project_text in repository_sources:
                    candidate = identity_words(project_text)
                    if not project or project not in candidate:
                        continue
                    evidence_name = (len(organization) >= 4 and organization in identity_words(award_text)
                                     and organization in candidate)
                    if evidence_name or (mentions_repo and award_source.url.split("#", 1)[0] in project_text):
                        verified = True
                        break
                if verified:
                    break

    activity = ""
    if github.last_commit_iso and any(
        github.last_commit_iso in text and (urlsplit(source.url).path.rstrip("/").endswith("/commits")
                                           or github.last_commit_iso in text.splitlines())
        for source, text in repository_sources
    ):
        activity = github.last_commit_iso
    return verified, activity


def project_trust(record: IntelligenceRecord, snapshots: SnapshotStore, *, now: datetime | None = None,
                  review: ResearchItem | None = None) -> IntelligenceRecord:
    now = now or datetime.now(UTC)
    award, github = record.award, record.github
    if not repository_key(github.url):
        github = GithubTelemetry()
    verified, commit = public_repository_facts(record, snapshots)
    activity = latest_observed_activity(commit, observed_at=now)
    proof_commit = activity
    award_date = valid_award_date(award.date)
    publication = award.published_at
    first_capture = record.created_at
    verified_url = github.url if verified else ""
    repository_found = bool(repository_key(github.url))
    track = classify_software(record.name, award.track, record.summary)
    if review and review.status == "confirmed" and record.id == review.project_id:
        repositories = [link for link in review.associations if link.kind == "repository"]
        trusted = next((link for link in repositories if link.status == "verified"), None)
        repository_found = repository_found or bool(repositories)
        if trusted:
            verified = True
            verified_url = trusted.url
            reviewed_commit = review.signals.latest_commit_at
            reviewed_activity = review.signals.latest_activity_at
            if repository_key(github.url) != repository_key(trusted.url):
                activity = ""
                proof_commit = ""
            else:
                commit = latest_observed_activity(commit, reviewed_commit, observed_at=now)
            proof_commit = latest_observed_activity(proof_commit, reviewed_commit, observed_at=now)
            activity = latest_observed_activity(activity, reviewed_activity, observed_at=now)
        award_date = review.award_date or award_date
        publication = review.published_at or publication
        if award.tier.casefold() in {"", "winner"} and review.tier:
            award = award.model_copy(update={"tier": review.tier, "event": review.event or award.event})
        if track == "unknown":
            track = review.software_track
        captures = [(stamp, value) for value in (first_capture, review.captured_at) if (stamp := observed_timestamp(value))]
        if captures:
            first_capture = min(captures)[1]

    vitality = assess_vitality(repository_found=repository_found, repository_verified=verified, award_date=award_date,
                               last_activity_at=activity if award_date else proof_commit, observed_at=now)
    last_commit = "未核验" if repository_found else ""
    if verified_stamp := observed_timestamp(commit):
        days = (now.astimezone(UTC) - verified_stamp).days
        if days >= 0:
            last_commit = "24 小时内" if not days else f"{days} 天前"
    github = github.model_copy(update={
        "has_repo": bool(repository_key(github.url)),
        "last_commit": last_commit,
        "last_commit_iso": commit if last_commit not in {"", "未核验"} else "",
        "post_award_active": vitality == "confirmed_post_award_active",
        "vitality_note": vitality_label(vitality),
    })
    event_date = (record.paper.published_at if record.paper else "") or award_date or award.year or publication
    return record.model_copy(update={
        "award_date": award_date, "event_date": event_date, "first_captured_at": first_capture,
        "latest_activity_at": activity if not award.tier or verified else "", "github": github,
        "vitality": vitality, "software_track": track, "verified_repository_url": verified_url, "award": award,
    })

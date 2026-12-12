import json
import unicodedata
from collections import defaultdict
from datetime import timedelta
from urllib.parse import urlsplit

from app.provenance_gate import SnapshotStore, metric_evidence, metric_occurs, normalize_text, parse_timestamp, repo_identity
from app.schemas import CurationInfo, GithubTelemetry, IntelligenceRecord, MetricItem, SourceEvidence


def project_name_key(name: str) -> str:
    return "".join(char for char in unicodedata.normalize("NFKC", name).casefold() if char.isalnum())


def project_repo_key(url: str) -> str:
    try:
        identity = repo_identity(url)
    except ValueError:
        return ""
    return "/".join(identity).casefold() if identity else ""


def is_github_search_source(url: str) -> bool:
    parts = urlsplit(url)
    return (parts.scheme == "https" and parts.hostname == "api.github.com" and parts.port in {None, 443}
            and parts.path == "/search/repositories")


def observation_source(record: IntelligenceRecord) -> SourceEvidence | None:
    key = project_repo_key(record.github.url)
    name_field = '"full_name": ' + json.dumps(record.github.repo)
    return next(
        (source for source in record.sources if '"stargazers_count"' in source.quote and (
            ("/repos/" in source.url and project_repo_key(source.url) == key)
            or (key.startswith("github.com/") and is_github_search_source(source.url)
                and name_field.casefold() in source.quote.casefold())
        )), None,
    )


def merge_telemetry(previous: IntelligenceRecord, incoming: IntelligenceRecord) -> GithubTelemetry:
    old, new = previous.github, incoming.github
    if not new.url:
        return old
    if project_repo_key(old.url) != project_repo_key(new.url):
        return new
    old_sample, new_sample = observation_source(previous), observation_source(incoming)
    if old_sample and not new_sample:
        return old.model_copy(update={"last_commit_iso": new.last_commit_iso or old.last_commit_iso})
    delta = new.stars_delta or old.stars_delta
    if old_sample and new_sample:
        age = parse_timestamp(new_sample.fetched_at) - parse_timestamp(old_sample.fetched_at)
        if timedelta(0) < age <= timedelta(days=30):
            window = f"{age.days} 天" if age.days else "同日"
            delta = f"{new.stars - old.stars:+d} / {window}（公开星标观测）"
    return new.model_copy(update={
        "stars_delta": delta,
        "last_commit_iso": new.last_commit_iso or old.last_commit_iso,
        "license": new.license or old.license,
        "stack": new.stack or old.stack,
    })


def merge_curation(old: CurationInfo, new: CurationInfo) -> CurationInfo:
    notes = dict.fromkeys(text for text in (old.notes, new.notes) if text)
    return CurationInfo(
        bookmarked=old.bookmarked or new.bookmarked,
        rating=max(old.rating, new.rating),
        notes="\n\n".join(notes),
        tags=list(dict.fromkeys([*old.tags, *new.tags])),
    )


def metric_key(metric: MetricItem) -> tuple[str, str]:
    return normalize_text(metric.label).casefold(), normalize_text(metric.value)


def merge_evidence(
    previous: IntelligenceRecord, incoming: IntelligenceRecord, snapshots: SnapshotStore,
) -> tuple[list[SourceEvidence], list[MetricItem]]:
    sources = list(previous.sources)
    locations = {source.url: idx for idx, source in enumerate(sources)}
    def conditioned_key(metric: MetricItem) -> tuple[str, str, str]:
        return (*metric_key(metric), normalize_text(metric.evidence.condition).casefold() if metric.evidence else "")

    retained: dict[tuple[str, str, str], MetricItem] = {}
    for metric in previous.metrics:
        retained.setdefault(conditioned_key(metric), metric)
    metrics = list(retained.values())
    existing_keys = set(retained)
    by_source: dict[int, list[MetricItem]] = defaultdict(list)
    for metric in incoming.metrics:
        by_source[metric.ref_idx].append(metric)

    def include(metric: MetricItem) -> bool:
        key = conditioned_key(metric)
        if key in existing_keys:
            return False
        # A legacy duplicate carries no condition. Keep the existing anchored variant.
        return bool(key[2]) or not any(old[:2] == key[:2] for old in existing_keys)

    for idx, source in enumerate(incoming.sources):
        position = locations.get(source.url)
        if position is None:
            position = locations[source.url] = len(sources)
            sources.append(source)
            for metric in by_source[idx]:
                if include(metric):
                    metrics.append(metric.model_copy(update={"ref_idx": position}))
                    existing_keys.add(conditioned_key(metric))
            continue
        older = sources[position]
        old_metrics = [metric for metric in metrics if metric.ref_idx == position]
        versions = snapshots.read_captures(source.url)

        def supports(record: IntelligenceRecord, metric: MetricItem, text: str) -> bool:
            if metric.evidence:
                return metric_evidence(record, metric, text, quote=metric.evidence.quote) is not None
            return metric_occurs(metric.value, normalize_text(text))

        def matching_versions(quote: str) -> list[str]:
            span = normalize_text(quote)
            return [
                text for text in versions if span in normalize_text(text)
                and all(supports(previous, metric, text) for metric in old_metrics)
            ]

        suitable = matching_versions(source.quote)
        if suitable:
            sources[position] = source
        else:
            suitable = matching_versions(older.quote)
        for metric in by_source[idx]:
            matches = [text for text in suitable if supports(incoming, metric, text)]
            if matches and include(metric):
                metrics.append(metric.model_copy(update={"ref_idx": position}))
                suitable = matches
                existing_keys.add(conditioned_key(metric))
    return sources, metrics


def combine_project(previous: IntelligenceRecord, incoming: IntelligenceRecord,
                    snapshots: SnapshotStore) -> IntelligenceRecord:
    sources, metrics = merge_evidence(previous, incoming, snapshots)
    source_positions = {entry.url: idx for idx, entry in enumerate(sources)}
    unresolved = list(previous.unverified_metrics)
    for metric in incoming.unverified_metrics:
        if 0 <= metric.ref_idx < len(incoming.sources):
            position = source_positions[incoming.sources[metric.ref_idx].url]
            unresolved.append(metric.model_copy(update={"ref_idx": position}))
    award = previous.award
    if not award.tier and (incoming.award.tier or not award.event):
        award = incoming.award
    elif (
        award.tier and normalize_text(award.tier).casefold() == normalize_text(incoming.award.tier).casefold()
        and (not award.event or not incoming.award.event
             or normalize_text(award.event).casefold() == normalize_text(incoming.award.event).casefold())
    ):
        award = award.model_copy(update={
            field: value for field, value in incoming.award.model_dump().items()
            if value and not getattr(award, field)
        })
    return previous.model_copy(update={
        "subtitle": previous.subtitle or incoming.subtitle,
        "summary": previous.summary or incoming.summary,
        "summary_origin": previous.summary_origin if previous.summary else incoming.summary_origin,
        "section": incoming.section or previous.section,
        "output_language": incoming.output_language or previous.output_language,
        "editorial_title": incoming.editorial_title or previous.editorial_title,
        "editorial_body": incoming.editorial_body or previous.editorial_body,
        "editorial_origin": incoming.editorial_origin if incoming.editorial_body else previous.editorial_origin,
        "unverified_metrics": list({
            (metric.label, metric.value, metric.ref_idx): metric
            for metric in unresolved
        }.values()),
        "demo_url": previous.demo_url or incoming.demo_url,
        "video_url": previous.video_url or incoming.video_url,
        "award": award,
        "curation": merge_curation(previous.curation, incoming.curation),
        "github": merge_telemetry(previous, incoming),
        "sources": sources,
        "metrics": metrics,
    })

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING

import httpx

from app.audit.models import AiAudit
from app.audit.store import Redactor
from app.config import Settings
from app.editorial import classified_record, editorial_record, source_assertions, supported_editorial, supported_narrative
from app.schemas import OutputLanguage
from app.metric_grounding import MEASUREMENT, measurements, metric_label, metric_value
from app.extractor.providers import request_refinement
from app.provenance_gate import (
    ProvenanceError, SnapshotStore, assertion_text, matching_source_texts, metric_can_infer_subject, metric_evidence, metric_occurs, normalize_text,
    validate_record,
)
from app.schemas import AwardInfo, IntelligenceRecord, MetricItem, SourceEvidence

if TYPE_CHECKING:
    from app.extractor.providers import ProviderResponse

AWARD_FIELDS = {
    "shortEvent": "short_event", "event": "event", "track": "track",
    "tier": "tier", "year": "year", "org": "org",
}


def record_with_rule_metrics(record: IntelligenceRecord, captures: Mapping[str, str]) -> IntelligenceRecord:
    metrics = list(record.metrics)
    seen = {
        (metric_label(item.label)[0], metric_value(item.value), item.ref_idx, item.evidence.condition if item.evidence else "")
        for item in metrics
    }
    for idx, source in enumerate(record.sources):
        raw = captures.get(source.url, "")
        for item in measurements(assertion_text(raw), record.name, allow_implicit=metric_can_infer_subject(record, idx)):
            key = item.metric, metric_value(item.value), idx, item.condition
            if item.attribution != "project" or key in seen:
                continue
            metric = MetricItem(label=item.label, value=item.value, ref_idx=idx)
            if evidence := metric_evidence(record, metric, raw, quote=item.quote):
                metrics.append(metric.model_copy(update={"evidence": evidence}))
                seen.add(key)
    return record.model_copy(update={"metrics": metrics})


def proposed_text(value: object, max_length: int) -> str:
    if not isinstance(value, str):
        return ""
    text = normalize_text(value)
    return text if 0 < len(text) <= max_length and "\x00" not in text else ""


def source_index(value: object, count: int) -> int | None:
    return value if type(value) is int and 0 <= value < count else None


def checked_quote(value: object, text: str) -> str:
    if not isinstance(value, str) or not 10 <= len(value.strip()) <= 600:
        return ""
    clean = normalize_text(value)
    return clean if len(clean) >= 10 and clean in text else ""


def checked_reference(value: object, texts: list[str]) -> tuple[int, str] | None:
    if not isinstance(value, dict):
        return None
    idx = source_index(value.get("refIdx"), len(texts))
    if idx is None:
        return None
    span = checked_quote(value.get("quote"), texts[idx])
    return (idx, span) if span else None


def bounded_context(record: IntelligenceRecord, texts: list[str]) -> str:
    width = min(4000, max(600, 24000 // len(record.sources)))
    sources = [
        {"refIdx": idx, "quote": source.quote, "snapshot": texts[idx][:width]}
        for idx, source in enumerate(record.sources)
        if texts[idx]
    ]
    return json.dumps({"sources": sources}, ensure_ascii=False)


def refine_metrics_and_quotes(
    record: IntelligenceRecord, model: dict, texts: list[str], originals: list[str],
    audit: AiAudit | None = None,
) -> tuple[list[MetricItem], list[SourceEvidence]]:
    metrics = list(record.metrics)
    seen = {
        (metric_label(metric.label)[0], metric_value(metric.value), metric.ref_idx,
         metric.evidence.condition if metric.evidence else "")
        for metric in metrics
    }
    quotes: dict[int, list[tuple[str, str]]] = defaultdict(list)
    for number, suggestion in enumerate(model.get("quotes", []) if isinstance(model.get("quotes"), list) else []):
        quote = suggestion.get("quote") if isinstance(suggestion, dict) else suggestion
        field = f"quotes[{number}]: {str(quote)[:600]}"
        if reference := checked_reference(suggestion, texts):
            quotes[reference[0]].append((reference[1], field))
        elif audit:
            audit.rejected_hallucinations.append(f"{field}（引文或出处未在快照原文命中）")
    for number, entry in enumerate(model.get("metrics", []) if isinstance(model.get("metrics"), list) else []):
        if not isinstance(entry, dict):
            if audit:
                audit.rejected_hallucinations.append(f"metrics[{number}]（无可核验的数值或出处）")
            continue
        idx = source_index(entry.get("refIdx"), len(texts))
        label = proposed_text(entry.get("label"), 120)
        value = proposed_text(entry.get("value"), 100)
        span = checked_quote(entry.get("quote"), texts[idx]) if idx is not None and entry.get("quote") else ""
        metric = MetricItem(label=label, value=value, ref_idx=idx) if idx is not None and label and value else None
        evidence = metric_evidence(record, metric, originals[idx], quote=span) if metric and (
            span or not entry.get("quote")
        ) else None
        if not evidence:
            if audit:
                audit.rejected_hallucinations.append(
                    f"metrics[{number}]: {label} {value}（原文不支持同一主体、指标、数值、单位及条件）"
                )
            continue
        key = evidence.metric, metric_value(value), idx, evidence.condition
        if span:
            quotes[idx].append((span, ""))
        if audit:
            audit.accepted_fields.append(f"metrics[{number}]: {label} {value}")
        if key not in seen:
            metrics.append(metric.model_copy(update={"evidence": evidence}))
            seen.add(key)

    values_by_source: dict[int, list[str]] = defaultdict(list)
    for metric in metrics:
        values_by_source[metric.ref_idx].append(metric.value)
    sources = list(record.sources)
    for idx, candidates in quotes.items():
        for choice, field in candidates:
            if MEASUREMENT.search(choice) and not supported_narrative(record, choice, [originals[idx]]):
                if audit and field:
                    audit.rejected_hallucinations.append(f"{field}（节选缺少完整的指标判定语境）")
                continue
            if all(metric_occurs(value, choice) for value in values_by_source[idx]):
                sources[idx] = sources[idx].model_copy(update={"quote": choice})
                if audit and field:
                    audit.accepted_fields.append(field)
                break
            if audit and field:
                audit.rejected_hallucinations.append(f"{field}（无法保留该来源已核验的全部数值）")
    return metrics, sources


def refine_prose(
    record: IntelligenceRecord, model: dict, field: str, texts: list[str], originals: list[str], previous: str, limit: int,
) -> str:
    text = proposed_text(model.get(field), limit)
    if not text:
        return previous
    reference = checked_reference(model.get(f"{field}Evidence"), texts)
    if reference:
        idx, quote = reference
        originals = [originals[idx]] if normalize_text(quote) in source_assertions(originals[idx]) else []
    return text if supported_narrative(record, text, originals) else previous


def refine_award(old: AwardInfo, entry: object, texts: list[str]) -> AwardInfo:
    if not isinstance(entry, dict):
        return old
    if "quote" in entry and entry["quote"] not in ("", None):
        reference = checked_reference(entry, texts)
        if reference is None:
            return old
        texts = [reference[1]]
    elif "refIdx" in entry:
        idx = source_index(entry["refIdx"], len(texts))
        if idx is None:
            return old
        texts = [texts[idx]]
    values = {
        target: value for alias, target in AWARD_FIELDS.items()
        if (value := proposed_text(entry.get(alias), 200))
    }
    if "year" in values and not re.fullmatch(r"(?:19|20)\d{2}", values["year"]):
        del values["year"]

    current = old.model_dump()
    best: dict[str, str] = {}
    for text in texts:
        if any(current[field] and current[field].casefold() not in text.casefold() for field in ("tier", "event")):
            continue
        supported = {
            field: value for field, value in values.items()
            if (metric_occurs(value, text) if field == "year" else value.casefold() in text.casefold())
        }
        if not any(current[field] or supported.get(field) for field in ("tier", "event")):
            continue
        updates = {field: value for field, value in supported.items() if not current[field]}
        if len(updates) > len(best):
            best = updates
    return old.model_copy(update=best) if best else old


def refine_record(
    record: IntelligenceRecord,
    captures: Mapping[str, str],
    settings: Settings,
    snapshots: SnapshotStore,
    transport: httpx.BaseTransport | None = None,
    *, audit: AiAudit | None = None, language: OutputLanguage | None = None,
    on_response: Callable[[ProviderResponse], None] | None = None,
) -> IntelligenceRecord:
    language = language or settings.output_language
    record = classified_record(record, snapshots, captures)
    record = editorial_record(record, language)
    if not settings.llm_configured:
        if audit:
            audit.note = "未调用模型，使用本地确定性规则和已核验原文。"
        return record
    # Only already verified source captures can enter the model context.
    validate_record(record, snapshots, captures)
    source_texts = [captures[source.url] if source.url in captures else matching_source_texts(source, snapshots)[-1]
                    for source in record.sources]
    texts = list(map(normalize_text, source_texts))
    assertions = list(map(source_assertions, source_texts))
    redactor = Redactor(settings)
    context = redactor.text(bounded_context(record, texts))
    result = request_refinement(
        settings, context, transport, on_attempt=audit.attempted_providers.append if audit else None,
        language=language, on_response=on_response,
    )
    if result is None:
        if audit and audit.attempted_providers:
            audit.active_provider = "rules_fallback"
            audit.status = "fallback_rules"
            audit.note = "模型未返回可用 JSON，沿用原文规则。\n模型输入\n" + context
        return record
    metrics, sources = refine_metrics_and_quotes(record, result, texts, source_texts, audit)
    award = refine_award(record.award, result.get("award"), assertions) if record.award.tier else record.award
    summary = refine_prose(record, result, "summary", texts, source_texts, record.summary, 220)
    subtitle = refine_prose(record, result, "subtitle", texts, source_texts, record.subtitle, 120)
    if audit:
        for name, retained in (("summary", summary), ("subtitle", subtitle)):
            proposed = result.get(name)
            if isinstance(proposed, str) and proposed:
                if normalize_text(proposed) == retained:
                    audit.accepted_fields.append(name)
                else:
                    audit.rejected_hallucinations.append(f"{name}: {proposed[:220]}（声明或引文缺少原文支撑）")
        proposed_award = result.get("award")
        if isinstance(proposed_award, dict):
            for alias, field in AWARD_FIELDS.items():
                if proposed := proposed_text(proposed_award.get(alias), 200):
                    if proposed == getattr(award, field):
                        audit.accepted_fields.append(f"award.{alias}: {proposed}")
                    else:
                        audit.rejected_hallucinations.append(
                            f"award.{alias}: {proposed}（未命中对应快照或与已核验奖项不一致）"
                        )
        audit.note = "模型输入\n" + context + "\n模型输出\n" + redactor.text(json.dumps(result, ensure_ascii=False))
    refined = record.model_copy(update={
        "summary": summary, "subtitle": subtitle, "award": award,
        "summary_origin": "model_summary" if summary != record.summary else record.summary_origin,
        "sources": sources, "metrics": metrics,
    })
    if editorial := supported_editorial(record, result, source_texts, language):
        title, body = editorial
        refined = refined.model_copy(update={"editorial_title": redactor.text(title), "editorial_body": redactor.text(body), "editorial_origin": "model_summary"})
        if audit:
            audit.accepted_fields.extend(("editorialTitle", "editorialBody"))
    elif audit and (result.get("editorialTitle") or result.get("editorialBody")):
        audit.rejected_hallucinations.append("editorial：缺少有效原文、数字或目标语言支持")
    try:
        validate_record(refined, snapshots, captures)
    except ProvenanceError:
        if audit:
            audit.active_provider = "rules_fallback"
            audit.status = "fallback_rules"
            audit.accepted_fields.clear()
            audit.note = "最终原文闸门拒绝模型变更，沿用确定性规则。\n" + audit.note
        return record
    if audit:
        audit.active_provider = audit.attempted_providers[-1].split(":", 1)[0]
        audit.status = "refined"
    return refined

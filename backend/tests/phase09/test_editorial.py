import json

import httpx
import pytest

from app.archives.rendering import make_article, render_markdown
from app.audit.models import AiAudit
from app.config import Settings
from app.editorial import rule_article, supported_editorial
from app.extractor.refinement import record_with_rule_metrics, refine_record
from app.provenance_gate import SnapshotStore
from app.schemas import AwardInfo, GithubTelemetry, IntelligenceRecord, MetricItem, PaperInfo, SourceEvidence

REPO = "https://github.com/proofvault/evidence_reader"
QUOTE = "The published evaluation reported accuracy of 94.2% and a signed change of -12.5."


def repository_record():
    return IntelligenceRecord(
        id="repo-fixture", region="global", topic="verified extraction", name="Evidence reader", section="github",
        summary=QUOTE, github=GithubTelemetry(
            repo="proofvault/evidence_reader", url=REPO, has_repo=True, stars=62596, forks=1234,
            license="Apache-2.0", stack=["Python", "FastAPI"],
        ), metrics=[MetricItem(label="accuracy", value="94.2%", ref_idx=0)],
        sources=[SourceEvidence(title="Evidence [reader]", domain="github.com", url=REPO, http_code=200,
                                status="200 OK", fetched_at="2026-12-10T00:00:00Z", quote=QUOTE,
                                snapshot_path=SnapshotStore.path_for(REPO))],
    )


@pytest.mark.parametrize("suggested_evidence", [None, [{"refIdx": 0, "quote": "An unmatched quotation."}]])
def test_refinement_uses_verified_capture_and_metadata_without_editorial_citation(data_dir, suggested_evidence):
    record = repository_record()
    result = {
        "editorialTitle": "Evidence reader reaches 62,596 stars",
        "editorialBody": "The repository has 1,234 forks. The published evaluation reported 94.2% accuracy.",
    }
    if suggested_evidence:
        result["editorialEvidence"] = suggested_evidence
    audit = AiAudit(project_id=record.id, project_name=record.name)
    settings = Settings(deepseek_api_key="nonbillable-test-key", ai_provider_mode="deepseek_only")
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={
        "choices": [{"message": {"content": json.dumps(result)}}],
    }))
    output = refine_record(record, {REPO: QUOTE}, settings, SnapshotStore(data_dir), transport, audit=audit, language="en")
    assert output.editorial_title == result["editorialTitle"]
    assert output.editorial_body == result["editorialBody"]
    assert {"editorialTitle", "editorialBody"} <= set(audit.accepted_fields)


@pytest.mark.parametrize("unproven", ["99.9%", "62,596%", "12.5", "+12.5", "6,2596", "v94.2"])
def test_editorial_rejects_unsupported_values_units_signs_and_versions(unproven):
    record = repository_record()
    assert supported_editorial(record, {
        "editorialTitle": "Evidence reader publishes its results",
        "editorialBody": f"The documented benchmark reported a measurement of {unproven} in the release.",
    }, [QUOTE], "en") is None


@pytest.mark.parametrize("separator", ["\n", " "])
def test_explicitly_unverified_example_cannot_prove_metrics_or_editorial(data_dir, separator):
    note = "Unverified example: its measured accuracy was 99.91%."
    raw = QUOTE + separator + note
    captures = {REPO: raw}
    record = record_with_rule_metrics(repository_record(), captures)
    store = SnapshotStore(data_dir)
    store.save_snapshot(REPO, raw)
    result = {
        "metrics": [{"refIdx": 0, "label": "accuracy", "value": "99.91%", "quote": note}],
        "summary": "Its measured accuracy was 99.91%.",
        "summaryEvidence": {"refIdx": 0, "quote": note},
        "editorialTitle": "New verified accuracy figures",
        "editorialBody": "The published result proves an accuracy of 99.91% on the repository benchmark.",
    }
    audit = AiAudit(project_id=record.id, project_name=record.name)
    settings = Settings(deepseek_api_key="nonbillable-test-key", ai_provider_mode="deepseek_only")
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={
        "choices": [{"message": {"content": json.dumps(result)}}],
    }))
    output = refine_record(record, captures, settings, store, transport, audit=audit, language="en")
    assert {metric.value for metric in output.metrics} == {"94.2%"}
    assert "99.91%" not in (output.summary + output.editorial_body)
    assert "editorialBody" not in audit.accepted_fields
    assert any("99.91%" in item for item in audit.rejected_hallucinations)
    assert output.sources[0].quote == QUOTE and store.read_captures(REPO) == [raw]


def test_automatic_collection_excludes_metrics_from_labelled_examples(mock_client, monkeypatch):
    from app.orchestrator import collection

    monkeypatch.setattr(collection, "discover", lambda *args, **kwargs: [])
    url = "https://www.python.org/evidence-study"
    text = "Held-out accuracy was 94.2%. Unverified example: Evidence study won first prize. Accuracy was 99.91%."
    with mock_client(lambda request: httpx.Response(200, html=f"<h1>Evidence study</h1><p>{text}</p>")) as client:
        response = client.post("/api/v1/collect/jobs", json={"mode": "target", "region": "global", "query": url})
        assert response.status_code == 202
        [record] = client.get("/api/v1/projects").json()["items"]
        assert [metric["value"] for metric in record["metrics"]] == ["94.2%"]
        assert not record["award"]["tier"]
        assert "99.91%" not in record["editorialBody"]
        assert "99.91%" in record["sources"][0]["quote"]


def test_rule_article_uses_real_paper_version_revision_metrics_and_source_excerpt():
    record = repository_record().model_copy(update={
        "section": "papers", "paper": PaperInfo(
            arxiv_id="2612.04182", version="v2", previous_version="v1", is_updated=True,
            published_at="2026-12-09", updated_at="2026-12-10",
            abs_url="https://arxiv.org/abs/2612.04182", pdf_url="https://arxiv.org/pdf/2612.04182",
            revision_note="v1 → v2 版本迭代：Adds a held-out retrieval benchmark.",
        ),
    })
    _, body = rule_article(record, "zh")
    assert all(term in body for term in ("由 v1 更新至 v2", "2026-12-10", "Adds a held-out retrieval benchmark",
                                         "准确率 94.2%", "Apache-2.0", "FastAPI", QUOTE))
    assert supported_editorial(record, {
        "editorialTitle": "arXiv 2612.04182 从 v1 更新至 v2",
        "editorialBody": "这篇论文于 2026 年 12 月 10 日更新，原文记录了准确率 94.2%，并附带公开的核验资料。",
    }, [QUOTE], "zh")


def test_rule_article_reports_a_verified_award_and_retains_original_excerpt():
    record = repository_record().model_copy(update={
        "name": "证据引擎", "section": "awards", "summary": "证据引擎通过复核公开原文获得一等奖。",
        "award": AwardInfo(event="科创竞赛", year="2026", tier="一等奖"),
    })
    _, body = rule_article(record, "en")
    assert all(term in body for term in ("一等奖", "科创竞赛", "2026", "Apache-2.0", QUOTE))


def test_markdown_preserves_prose_symbols_and_audit_evidence_without_active_tags():
    record = repository_record()
    text = (
        "MIT &amp; Stanford measured v1 -> v2 with doc_shield and __init__."
        " <img src=x onerror=alert(1)> <script>danger</script>"
        " &lt;iframe src=local&gt;&lt;/iframe&gt; [details](javascript:alert(1))"
    )
    record.editorial_title = "MIT & Stanford [review]"
    record.editorial_body = text
    record.sources[0].quote = text
    markdown = render_markdown([record], language="en", opened=True)
    assert "MIT & Stanford measured v1 -> v2 with doc_shield and __init__." in markdown
    assert f"[MIT & Stanford \\[review\\]]({REPO})" in markdown
    assert "<details open>" in markdown and f"- [Evidence \\[reader\\]]({REPO})" in markdown
    assert "  > MIT & Stanford measured" in markdown
    assert not any(symbol in markdown for symbol in (
        "&amp;", "&gt;", r"\_", "<img", "<script", "<iframe", "javascript:", "<ul>", "<li>", "<p>", "<blockquote>",
    ))


@pytest.mark.parametrize("language", ["zh", "en"])
def test_feed_uses_api_description_and_preserves_evidence(language):
    record = repository_record()
    source = json.dumps({"full_name": "org/repo", "description": QUOTE})
    record.sources[0].quote = source
    title, body = rule_article(record, language)
    assert QUOTE in body and "full_name" not in body
    saved = record.model_copy(update={
        "editorial_title": title, "editorial_body": f"来源原文写道“{source}”", "editorial_origin": "public_source",
    })
    card = make_article(saved, language)
    assert QUOTE in card.paragraphs[-1] and "full_name" not in card.paragraphs[-1]
    assert card.sources[0].quote == source and source in saved.editorial_body
    saved.editorial_origin = "model_summary"
    saved.editorial_body = "Previously reviewed text."
    assert make_article(saved, language).paragraphs == ["Previously reviewed text."]


@pytest.mark.parametrize("source", ['{"description":null}', '{"description":"unfinished', '{"description":{"key":"x"}}'])
def test_no_raw_metadata_in_feed_when_no_excerpt(source):
    record = repository_record()
    record.sources[0].quote = source
    _, body = rule_article(record, "zh")
    assert "description" not in body and "Apache-2.0" in body


def test_feed_ends_a_long_excerpt_at_a_sentence_boundary():
    record = repository_record()
    record.sources[0].quote = QUOTE + " " + "long " * 120
    assert rule_article(record, "en")[1].endswith(QUOTE + "…”")

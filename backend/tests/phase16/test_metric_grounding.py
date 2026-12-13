import json

import httpx
import pytest
from authorized_client import AuthorizedClient as TestClient

from app.archives.rendering import render_markdown
from app.main import create_app

URL = "https://www.python.org/proof-fixture"


@pytest.mark.parametrize(("title", "text", "missing"), [
    ("青松", "对照组松鼠模型的准确率为 97.8%。青松尚未公布测试结果。", "97.8%"),
    ("Cedar", "The Squirrel baseline achieved 97.8% accuracy. Cedar has not released results.", "97.8%"),
    ("Cedar", "Maple's accuracy was 97.8%. Cedar did not publish any evaluation.", "97.8%"),
    ("青松", "枫树的准确率为 97.8%。青松尚未公布测试结果。", "97.8%"),
])
def test_manual_rule_metrics_exclude_other_subjects(title, text, missing):
    transport = httpx.MockTransport(lambda _: httpx.Response(200, html=f"<main><h1>{title}</h1><p>{text}</p></main>"))
    with TestClient(create_app(enable_scheduler=False, outbound_transport=transport)) as client:
        result = client.post("/api/v1/projects/manual", json={"url": URL})
        assert result.status_code == 200
        body = result.json()
        assert body["metrics"] == []
        assert missing not in body["editorialBody"].split("\n\n")[0] or "原文" in body["editorialBody"]
        record = client.app.state.repository.get_project(body["id"])
        assert "重点数据" not in render_markdown([record])
        assert missing in body["sources"][0]["quote"]


@pytest.mark.parametrize("model", [False, True])
def test_bound_metric_survives_renaming_and_polarity_reversal(model):
    original = "青松在公开测试集上的召回率为 91.2%，团队尚未对外发布软件，也未签署商业合同。"
    model_response = {
        "metrics": [
            {"label": "准确率", "value": "91.2%", "refIdx": 0, "quote": original},
            {"label": "召回率", "value": "91.2%", "refIdx": 0, "quote": original},
        ],
        "summary": "青松团队已完成商业签约。",
        "summaryEvidence": {"refIdx": 0, "quote": original},
        "editorialTitle": "青松已完成商业签约",
        "editorialBody": "青松在公开测试集上实现准确率 91.2%，并且团队已经签署商业合同。",
        "editorialEvidence": [{"refIdx": 0, "quote": original}],
    }
    outbound = httpx.MockTransport(lambda _: httpx.Response(200, html=f"<main><h1>青松</h1><p>{original}</p></main>"))
    models = httpx.MockTransport(lambda _: httpx.Response(200, json={
        "choices": [{"message": {"content": json.dumps(model_response)}}],
    }))
    with TestClient(create_app(enable_scheduler=False, outbound_transport=outbound, model_transport=models)) as client:
        if model:
            assert client.put("/api/v1/settings", json={
                "deepseekApiKey": "synthetic-transport-only", "aiProviderMode": "deepseek_only",
            }).status_code == 200
        result = client.post("/api/v1/projects/manual", json={"url": URL})
        assert result.status_code == 200, result.text
        record = result.json()
        [metric] = record["metrics"]
        assert (metric["label"], metric["value"]) == ("召回率", "91.2%")
        assert metric["evidence"]["subject"] == "青松"
        assert "公开测试集" in metric["evidence"]["condition"]
        assert "召回率为 91.2%" in metric["evidence"]["quote"]
        assert "已完成商业签约" not in record["summary"] + record["editorialTitle"]
        assert "准确率 91.2%" not in record["editorialBody"]
        assert "尚未对外发布软件" in record["editorialBody"]


def test_same_number_different_subject_metric_and_condition():
    text = "On the public test set, Cedar achieved recall of 91.2%. Maple's accuracy was 91.2%."
    outbound = httpx.MockTransport(lambda _: httpx.Response(200, html=f"<h1>Cedar</h1><p>{text}</p>"))
    answer = {
        "metrics": [{"label": "accuracy", "value": "91.2%", "refIdx": 0}],
        "editorialTitle": "Cedar's private evaluation",
        "editorialBody": "Cedar achieved 91.2% recall on the private test set.",
    }
    models = httpx.MockTransport(lambda _: httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(answer)}}]}))
    with TestClient(create_app(enable_scheduler=False, outbound_transport=outbound, model_transport=models)) as client:
        client.put("/api/v1/settings", json={"deepseekApiKey": "synthetic-model", "aiProviderMode": "deepseek_only"})
        result = client.post("/api/v1/projects/manual", json={"url": URL})
        assert result.status_code == 200, result.text
        record = result.json()
        assert [(metric["label"], metric["value"]) for metric in record["metrics"]] == [("recall", "91.2%")]
        assert "private" not in record["editorialTitle"] + record["editorialBody"]
        assert record["metrics"][0]["evidence"]["quote"].startswith("On the public test set")


def test_partial_model_quote_cannot_remove_negation():
    text = ("青松的召回率为 91.2%。"
            "青松尚未签署商业合同，也未公开发布软件。")
    answer = {
        "summary": "签署商业合同，也未公开发布软件。",
        "summaryEvidence": {"refIdx": 0, "quote": "签署商业合同，也未公开发布软件。"},
        "editorialTitle": "青松",
        "editorialBody": "签署商业合同，也未公开发布软件。",
        "editorialEvidence": [{"refIdx": 0, "quote": "签署商业合同，也未公开发布软件。"}],
    }
    outbound = httpx.MockTransport(lambda _: httpx.Response(200, html=f"<h1>青松</h1><p>{text}</p>"))
    models = httpx.MockTransport(lambda _: httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(answer)}}]}))
    with TestClient(create_app(enable_scheduler=False, outbound_transport=outbound, model_transport=models)) as client:
        client.put("/api/v1/settings", json={"deepseekApiKey": "synthetic-model", "aiProviderMode": "deepseek_only"})
        result = client.post("/api/v1/projects/manual", json={"url": URL})
        assert result.status_code == 200, result.text
        assert "青松尚未签署商业合同" in result.json()["summary"]
        assert result.json()["editorialOrigin"] == "public_source"


def test_legacy_wrong_label_remains_reviewable_after_restart(data_dir):
    import csv
    import io
    from app.provenance_gate import SnapshotStore
    from app.schemas import CurationInfo, IntelligenceRecord, MetricItem, SourceEvidence

    quote = "青松在公开测试集上的召回率为 91.2%，目前尚未商业签约。"
    source = SourceEvidence(title="青松", url=URL, domain="www.python.org", http_code=200,
                            status="200 OK", fetched_at="2026-12-12T05:00:00Z", quote=quote,
                            snapshot_path=SnapshotStore.path_for(URL))
    record = IntelligenceRecord(
        id="legacy-metric", region="global", name="青松", topic="测试", sources=[source],
        curation=CurationInfo(notes="synthetic note", bookmarked=True),
        metrics=[MetricItem(label="准确率", value="91.2%", ref_idx=0)],
        editorial_title="青松已完成商业签约", editorial_body="青松的准确率是 91.2%，现已完成商业签约。",
    )
    legacy_json = record.model_dump_json(by_alias=True)
    app = create_app(enable_scheduler=False, outbound_transport=httpx.MockTransport(lambda _: httpx.Response(503)))
    with TestClient(app):
        repository = app.state.repository
        repository.upsert_project(record, captures={URL: quote})
        with repository.db.transaction(write=True) as connection:
            connection.execute("UPDATE projects SET record_json = ? WHERE id = ?", (legacy_json, record.id))
    saved_bytes = (data_dir / source.snapshot_path).read_bytes()
    for _ in range(2):
        with TestClient(app) as client:
            item = client.get(f"/api/v1/projects/{record.id}").json()
            assert not item["metrics"] and item["unverifiedMetrics"][0]["evidence"]["status"] == "insufficient_evidence"
            assert "已完成商业签约" not in item["editorialTitle"] + item["editorialBody"]
            assert item["curation"]["notes"] == "synthetic note"
            md = client.post("/api/v1/export", json={"format": "markdown", "projectIds": [record.id]}).json()["content"]
            assert "旧版待复核" in md and "重点数据" not in md
            packet = client.post("/api/v1/export", json={"format": "csv", "projectIds": [record.id]}).json()["content"]
            [row] = list(csv.DictReader(io.StringIO(packet.lstrip("\ufeff"))))
            [metric] = json.loads(row["指标及判定"])
            assert metric["evidence"]["status"] == "insufficient_evidence"
            with app.state.repository.db.transaction() as connection:
                assert connection.execute("SELECT record_json FROM projects WHERE id = ?", (record.id,)).fetchone()[0] == legacy_json
    assert (data_dir / source.snapshot_path).read_bytes() == saved_bytes


def test_project_heading_and_measured_conditions_are_kept_separate():
    html = (
        "<h1>Cedar</h1><h2>Maple</h2><p>Accuracy 91.2% on the public test set.</p>"
        "<h2>Cedar</h2><p>Recall 91.2% on the public test set.</p>"
        "<p>Recall 91.2% on the private test set.</p>"
    )
    outbound = httpx.MockTransport(lambda _: httpx.Response(200, html=html))
    with TestClient(create_app(enable_scheduler=False, outbound_transport=outbound)) as client:
        result = client.post("/api/v1/projects/manual", json={"url": URL})
        assert result.status_code == 200, result.text
        metrics = result.json()["metrics"]
        assert len(metrics) == 2
        assert {item["label"] for item in metrics} == {"Recall"}
        assert {item["evidence"]["condition"] for item in metrics} == {
            "on the public test set", "on the private test set",
        }


def test_archive_card_uses_its_historical_metric_evidence_not_the_current_project():
    from app.schemas import MetricItem

    quote = "Cedar reported recall of 91.2% on the public test set."
    outbound = httpx.MockTransport(lambda _: httpx.Response(200, html=f"<h1>Cedar</h1><p>{quote}</p>"))
    with TestClient(create_app(enable_scheduler=False, outbound_transport=outbound)) as client:
        result = client.post("/api/v1/projects/manual", json={"url": URL})
        assert result.status_code == 200, result.text
        project = client.app.state.repository.get_project(result.json()["id"])
        revised = quote.replace("91.2%", "93.7%")
        new_source = project.sources[0].model_copy(update={"quote": revised})
        new_metric = MetricItem(label="recall", value="93.7%", ref_idx=0)
        client.app.state.repository.upsert_project(
            project.model_copy(update={"sources": [new_source], "metrics": [new_metric]}), captures={URL: revised},
        )
        assert client.get(f"/api/v1/projects/{project.id}").json()["metrics"][0]["value"] == "93.7%"
        [day] = client.get("/api/v1/archives/daily").json()["items"]
        [card] = client.get("/api/v1/archives/daily/" + day["date"]).json()["articles"]
        [highlight] = card["highlights"]
        metric = card["metrics"][card["metricHighlightRefs"][highlight]]
        assert metric["value"] == "91.2%" and metric["evidence"]["quote"] == quote
        assert "91.2%" in card["sources"][0]["quote"]

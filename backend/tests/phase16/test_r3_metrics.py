"""Targets, quoted claims and retractions must not turn into published results."""
import csv
import io
import json

import httpx
import pytest
from authorized_client import AuthorizedClient as TestClient

from app.main import create_app
from app.metric_grounding import measurements


@pytest.mark.parametrize(("name", "text", "verified"), [
    ("青松", "青松计划使准确率达到 95%。", []),
    ("青松", "青松的准确率为 95%？团队否认了这一说法。", []),
    ("青松", "青松的准确率为 95%。\n团队否认了这一说法。更正后青松的准确率为 86%。", ["86%"]),
    ("青松", "青松的准确率为 95%，但团队否认了这一说法。", []),
    ("Cedar", "Cedar reported 95% accuracy, but the team withdrew this claim.", []),
    ("青松", "网传“青松的准确率为 95%”，团队随后澄清该数据不实。", []),
    ("青松", "青松的准确率为 95%，这只是目标。实测准确率为 88%。", ["88%"]),
    ("青松", "青松的目标是准确率为 95%，实测准确率为 87%。", ["87%"]),
    ("青松", "青松的准确率为 95%。枫树团队否认了这一说法。", ["95%"]),
    ("青松", "青松的准确率为 95%。团队否认了召回率为 95% 的说法。", ["95%"]),
    ("青松", "青松的准确率为 95%。团队否认了准确率为 99% 的说法。", ["95%"]),
    ("青松", "青松的准确率为 95%。团队否认已签署商业合同。", ["95%"]),
    ("青松", "青松的准确率为 95%。团队更正为准确率 86%。", ["86%"]),
    ("青松", "青松的准确率为 92%。这只是团队下一阶段的目标。", []),
    ("青松", "青松计划使准确率达到 95%但实际测得准确率为 85%。", ["85%"]),
    ("青松", "青松的准确率为 95%。随后枫树团队否认了这一说法。", ["95%"]),
    ("青松", "青松的准确率为 95%。团队否认了枫树的准确率为 95% 的说法。", ["95%"]),
    ("Cedar", "Cedar reported accuracy of 95%. It will launch next week.", ["95%"]),
    ("Cedar", "Cedar reported accuracy of 95%. This is only a target.", []),
    ("Cedar", "Cedar reported accuracy of 95%. The team denied the claim about Maple.", ["95%"]),
    ("Cedar", "Cedar plans to achieve 95% accuracy, but its measured accuracy was 88%.", ["88%"]),
    ("Cedar", "If Cedar reaches 95% accuracy, it will launch.", []),
    ("Cedar", "Cedar achieved 95% accuracy. The team later retracted this figure.", []),
    ("Cedar", "Cedar achieved 95% accuracy. Maple denied this claim.", ["95%"]),
    ("Cedar", "Cedar reported 95% accuracy. The team denied a 95% recall claim.", ["95%"]),
    ("Cedar", "Cedar achieved 95% accuracy. The team corrected the accuracy to 88%.", ["88%"]),
    ("Cedar", "Cedar aimed for 95% accuracy. Cedar measured 92% accuracy on the public test set.", ["92%"]),
    ("Cedar", "Cedar reported 95% accuracy. Its team denied signing a contract.", ["95%"]),
])
def test_measurement_scope(name, text, verified):
    assert [item.value for item in measurements(text, name, allow_implicit=True)
            if item.attribution == "project"] == verified


@pytest.mark.parametrize("model", [False, True])
@pytest.mark.parametrize(("slug", "text", "verified"), [
    ("plan", "青松计划使准确率达到 95%。", False),
    ("question", "青松的准确率为 95%？团队否认了这一说法。", False),
    ("withdrawn", "青松的准确率为 95%。团队随后撤回了这一数据。", False),
    ("measured", "青松在公开测试集上的准确率为 95%。", True),
])
def test_r3_import_detail_archive_and_exports(slug, text, verified, model):
    url = f"https://www.python.org/measurements/{slug}"
    excerpt = text if verified else text.split("团队")[0].replace("？", "")
    model_result = {
        "summary": "青松的准确率为 95%。",
        "summaryEvidence": {"refIdx": 0, "quote": excerpt},
        "quotes": [{"refIdx": 0, "quote": excerpt}],
        "metrics": [{"label": "准确率", "value": "95%", "refIdx": 0, "quote": excerpt}],
    }
    requests = []

    def respond(request):
        requests.append(1)
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(model_result)}}]})

    source = httpx.MockTransport(lambda _: httpx.Response(200, html=f"<h1>青松</h1><p>{text}</p>"))
    with TestClient(create_app(enable_scheduler=False, outbound_transport=source,
                               model_transport=httpx.MockTransport(respond))) as client:
        if model:
            assert client.put("/api/v1/settings", json={
                "deepseekApiKey": "mock-only", "aiProviderMode": "deepseek_only",
            }).status_code == 200
        response = client.post("/api/v1/projects/manual", json={"url": url})
        assert response.status_code == 200, response.text
        assert bool(requests) == model
        project = response.json()
        assert bool(project["metrics"]) == verified
        key = project["id"]
        detail = client.get(f"/api/v1/projects/{key}").json()
        [day] = client.get("/api/v1/archives/daily").json()["items"]
        [card] = client.get("/api/v1/archives/daily/" + day["date"]).json()["articles"]
        outputs = {kind: client.post("/api/v1/export", json={
            "format": kind, "projectIds": [key],
        }).json()["content"] for kind in ("csv", "json", "markdown")}
        [row] = csv.DictReader(io.StringIO(outputs["csv"].lstrip("\ufeff")))
        assert bool(json.loads(row["指标及判定"])) == verified
        assert ("重点数据：准确率 95%" in outputs["markdown"]) == verified
        assert text in outputs["markdown"]
        assert bool(card["metricHighlightRefs"]) == verified
        for item in (project, detail, card, json.loads(outputs["json"])[0]):
            assert item["metrics"] == project["metrics"]
            assert text in item["sources"][0]["quote"]
        if verified:
            [metric] = detail["metrics"]
            proof = metric["evidence"]
            assert metric["value"] == "95%" and proof["status"] == "matched"
            assert proof["subject"] == "青松" and "公开测试集" in proof["condition"]
            assert proof["quote"] == text and proof["anchor"]
        else:
            assert detail["summary"] != model_result["summary"]
            assert "原文公布的指标" not in detail["editorialBody"]


def test_v9_cache_is_rebuilt_but_previous_record_snapshot_and_export_are_kept(data_dir):
    url = "https://www.python.org/measurements/old"
    text = "青松的准确率为 95%。团队随后撤回了这一数据。"
    source = httpx.MockTransport(lambda _: httpx.Response(200, html=f"<h1>青松</h1><p>{text}</p>"))
    app = create_app(enable_scheduler=False, outbound_transport=source)
    with TestClient(app) as client:
        project = client.post("/api/v1/projects/manual", json={"url": url}).json()
        repo = app.state.repository
        [day] = repo.archives.dates()
        old_md = "重点数据：准确率 95%"
        cache = data_dir / repo.archives.relative_path(day)
        cache.write_text(old_md)
        export = data_dir / "user-export.md"
        export.write_text(old_md)
        original = repo.snapshots.read_captures(url)
        project["metrics"] = [{"label": "准确率", "value": "95%", "refIdx": 0}]
        project["editorialBody"] = old_md
        previous = json.dumps(project)
        with repo.db.transaction(write=True) as db:
            db.execute("UPDATE projects SET record_json = ?", (previous,))
            db.execute("UPDATE archive_run_projects SET record_json = ?", (previous,))
            db.execute("DELETE FROM archive_dirty")
            db.execute("DELETE FROM archive_format")
            db.execute("INSERT INTO archive_format VALUES (9)")

    for _ in range(2):
        with TestClient(app) as client:
            detail = client.get("/api/v1/projects/" + project["id"]).json()
            assert not detail["metrics"] and detail["unverifiedMetrics"][0]["value"] == "95%"
            assert old_md not in cache.read_text() and "旧版待复核" in cache.read_text()
            assert export.read_text() == old_md
            assert repo.snapshots.read_captures(url) == original
            with repo.db.transaction() as db:
                assert db.execute("SELECT record_json FROM archive_run_projects").fetchone()[0] == previous
                assert db.execute("SELECT record_json FROM projects").fetchone()[0] == previous

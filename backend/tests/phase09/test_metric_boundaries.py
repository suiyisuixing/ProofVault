import json
from datetime import datetime

import httpx
import pytest
from fastapi.testclient import TestClient

from app.audit.models import AiAudit
from app.audit.store import Redactor, RunProject
from app.config import Settings
from app.connectors.common import raw_metrics
from app.extractor.refinement import refine_record
from app.main import create_app
from app.provenance_gate import SnapshotStore
from app.schemas import IntelligenceRecord, MetricItem, SourceEvidence

URL = "https://github.com/proofvault/evidence-fixture"
QUOTE = "The verified introduction says this release has 0 additional installation steps."
ASSET = "https://cdn.jsdelivr.net/66e3d80db9971f10a9757c99_Symbol.svg"
TEXT = f"{QUOTE}\nLogo: {ASSET}"
NOW = datetime.fromisoformat("2026-12-10T10:08:38+08:00")
DAY = NOW.date().isoformat()


def source_record():
    return IntelligenceRecord(
        id="fixture-metric", name="Evidence fixture", region="global", section="github", topic="test",
        summary=QUOTE, sources=[SourceEvidence(
            title="GitHub README", url=URL, domain="github.com", http_code=200, status="200 OK",
            fetched_at=NOW.isoformat(), quote=QUOTE, snapshot_path=SnapshotStore.path_for(URL),
        )],
    )


def test_rule_metrics_require_english_label_and_number_boundaries():
    assert not raw_metrics(f"{TEXT}\nmodule_accuracy=0 accuracy10 throughput 8alpha 8 F13 3")
    valid = raw_metrics("F1-score: 0.8. accuracy is 92%. throughput 8 x. 准确率94.2%，延迟8ms。")
    assert valid == (("F1-score", "0.8"), ("accuracy", "92%"), ("throughput", "8 x"),
                     ("准确率", "94.2%"), ("延迟", "8ms"))


def test_model_cannot_ground_f1_on_an_embedded_asset_fragment(data_dir):
    record = source_record()
    settings = Settings(deepseek_api_key="nonbillable-test-key", ai_provider_mode="deepseek_only")
    audit = AiAudit(project_id=record.id, project_name=record.name)
    model = {"metrics": [{"label": "F1", "value": "0", "refIdx": 0}]}
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={
        "choices": [{"message": {"content": json.dumps(model)}}],
    }))
    output = refine_record(record, {URL: TEXT}, settings, SnapshotStore(data_dir), transport, audit=audit)
    assert not output.metrics
    assert any("metrics[0]" in message for message in audit.rejected_hallucinations)


@pytest.mark.parametrize(("version", "text", "label", "value"), [
    (4, TEXT, "f1", "0"),
    (5, QUOTE + "\nUnverified example: accuracy was 99.91%.", "accuracy", "99.91%"),
])
def test_historical_metric_is_hidden_and_old_markdown_rebuilt_without_database_rewrite(data_dir, version, text, label, value):
    record = source_record()
    record.metrics = [MetricItem(label=label, value=value, ref_idx=0)]
    claim = f"The official {label} {value} was recorded."
    record.editorial_title, record.editorial_body = "Evidence fixture", claim
    legacy = record.model_dump_json(by_alias=True)
    app = create_app(enable_scheduler=False, schedule_clock=lambda: NOW)
    with TestClient(app):
        repository = app.state.repository
        with repository.db.transaction(write=True) as db:
            repository.audit.start(db, "legacy-job", "radar", "global", "evidence")
        run = RunProject("legacy-job", NOW, AiAudit(project_id=record.id, project_name=record.name),
                         Redactor(repository.settings.read()))
        repository.upsert_project(record, captures={URL: text}, run=run)
        with repository.db.transaction(write=True) as db:
            repository.audit.finish(db, "legacy-job", "done")
            db.execute("UPDATE projects SET record_json = ? WHERE id = ?", (legacy, record.id))
            db.execute("UPDATE archive_run_projects SET record_json = ? WHERE project_id = ?", (legacy, record.id))
            db.execute("DELETE FROM archive_dirty")
            db.execute("DELETE FROM archive_format")
            db.execute("INSERT INTO archive_format VALUES (?)", (version,))
        archive_file = data_dir / repository.archives.relative_path(DAY)
        archive_file.parent.mkdir(parents=True, exist_ok=True)
        archive_file.write_text(claim, encoding="utf-8")

    with TestClient(app) as client:
        project = client.get(f"/api/v1/projects/{record.id}").json()
        assert not project["metrics"] and claim not in project["editorialBody"]
        md = archive_file.read_text(encoding="utf-8")
        assert QUOTE in md and claim not in md
        repository = app.state.repository
        assert repository.snapshots.read_captures(URL) == [text]
        with repository.db.transaction() as db:
            assert db.execute("SELECT record_json FROM projects WHERE id = ?", (record.id,)).fetchone()[0] == legacy
            assert db.execute("SELECT record_json FROM archive_run_projects WHERE project_id = ?",
                              (record.id,)).fetchone()[0] == legacy

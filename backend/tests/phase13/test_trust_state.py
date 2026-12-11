from datetime import UTC, datetime
import csv
import io

import pytest

from app.analytics.award_state import assess_vitality, vitality_label
from app.analytics.diligence_models import DiligenceFacts, DiligenceReport, RelatedEvidence
from app.analytics.software_track import classify_software
from app.archives.rendering import render_csv, render_markdown
from app.connectors.cn_sources.official_awards import parse_award_document
from app.fetching import FetchedDocument
from app.research.models import Association, Observation, ResearchEvidence, ResearchItem
from app.research.signals import calculate_signals
from app.schemas import AwardInfo, GithubTelemetry, IntelligenceRecord
from app.workspace.models import Entry
from app.workspace.store import write
from conftest import evidence


NOW = datetime(2026, 12, 11, 10, tzinfo=UTC)
REPOSITORY = "https://github.com/school/vision-lab"
RESULTS = "https://www.tiaozhanbei.net/results-page"
COMMITS = "https://api.github.com/repos/school/vision-lab/commits"


@pytest.mark.parametrize(("date", "activity", "found", "verified", "expected"), [
    ("2026-12-10", "2026-12-04T20:00:00Z", True, True, "pre_award_only_stalled"),
    ("", "2026-12-04T20:00:00Z", True, True, "recent_activity_award_date_unknown"),
    ("2026", "2026-12-04T20:00:00Z", True, True, "recent_activity_award_date_unknown"),
    ("2026-12-10", "2026-12-10T20:00:00Z", True, True, "pre_award_only_stalled"),
    ("2026-12-10T11:00:00Z", "2026-12-10T11:00:01Z", True, True, "confirmed_post_award_active"),
    ("2025-01-01", "2025-01-03T09:00:00Z", True, True, "confirmed_post_award_active"),
    ("2026-12-10", "2026-12-01T09:00:00Z", False, False, "no_public_repo_found"),
    ("2026-12-10", "2026-12-11T09:00:00Z", True, False, "insufficient_evidence"),
    ("2026-12-10", "2026-12-12T09:00:00Z", True, True, "insufficient_evidence"),
])
def test_award_state_is_one_evidence_based_enum(date, activity, found, verified, expected):
    assert assess_vitality(repository_found=found, repository_verified=verified, award_date=date,
                           last_activity_at=activity, observed_at=NOW) == expected


@pytest.mark.parametrize(("name", "expected"), [
    ("逸居先锋——全球领先的第三代新民居连片解决方案", "other"),
    ("粼动仿生——国内首创低驱动仿生开启智慧渔场新时代", "other"),
    ("烁石沃壤——供应中微量元素的高活性矿物型土壤调理材料", "other"),
    ("真粘新材——有机硅深加工产品优质供应商", "other"),
    ("农业种植物联网监测与深度学习识别平台", "software"),
    ("灯下小组", "unknown"),
])
def test_multidisciplinary_classifier_preserves_honest_unknowns(name, expected):
    assert classify_software(name) == expected


def test_notice_publication_does_not_masquerade_as_award_date_and_release_counts():
    repo = Association(url=REPOSITORY, title="视觉实验平台", kind="repository", status="verified", reason="学校")
    item = ResearchItem(id="id", title="视觉实验平台", region="cn", status="confirmed",
                        captured_at="2026-12-11T09:30:00Z", published_at="2026-12-10T00:00:00Z",
                        associations=[repo])
    observation = Observation(observed_at="2026-12-11T09:30:00Z", evidence_sha256="test",
                              latest_commit_at="2026-12-04T10:00:00Z", latest_release_at="2026-12-11T09:00:00Z")
    assert calculate_signals(item, [observation], now=NOW).vitality == "recent_activity_award_date_unknown"
    item.award_date = "2026-12-10"
    assert calculate_signals(item, [observation], now=NOW).vitality == "confirmed_post_award_active"


def test_domestic_official_extraction_preserves_full_event_and_explicit_award_day():
    body = """
        <title>第十八届“挑战杯”全国大学生课外学术科技作品竞赛正式获奖名单</title>
        <p>发布日期：2026年12月11日</p>
        <table><tr><th>作品名称</th><th>获奖等级</th><th>获奖日期</th></tr>
        <tr><td>校园视觉检测软件</td><td>一等奖</td><td>2026年12月10日</td></tr></table>
    """.encode()
    notice = FetchedDocument(RESULTS, body, "text/html", "utf-8", 200, "OK", "2026-12-11T09:00:00Z")
    item, = parse_award_document(notice)
    assert item.event == "挑战杯" and item.full_event_name == "“挑战杯”全国大学生课外学术科技作品竞赛"
    assert item.award_date == "2026-12-10" and item.published_at == "2026-12-11"


def test_project_reads_and_exports_recompute_legacy_boolean_from_frozen_evidence(repository):
    repository.clock = lambda: NOW
    row = "星河视觉系统\t一等奖\t明文大学\t2026-12-10"
    title = "挑战杯全国大赛正式获奖名单"
    result_url = RESULTS + "#table=1&row=2"
    result = "\n".join((title, "-", "作品名称\t获奖等级\t学校\t获奖日期", row))
    repo = "星河视觉系统由明文大学团队维护并向公众发布源代码。"
    commits = '{"sha":"123","commit":{"committer":{"date":"2026-12-04T10:00:00Z"}}}'
    sources = [
        evidence(result_url, "www.tiaozhanbei.net", title, row),
        evidence(REPOSITORY, "github.com", "公开仓库", repo),
        evidence(COMMITS, "api.github.com", "公开提交", commits),
    ]
    record = IntelligenceRecord(
        id="trusted-row", name="星河视觉系统", region="cn", topic="软件",
        award=AwardInfo(event="全国大赛", tier="一等奖", date="2026-12-10", org="明文大学"),
        github=GithubTelemetry(url=REPOSITORY, last_commit_iso="2026-12-04T10:00:00Z", post_award_active=True),
        sources=sources,
    )
    repository.upsert_project(record, captures={result_url: result, REPOSITORY: repo, COMMITS: commits})
    with repository.db.transaction(write=True) as db:
        db.execute("""UPDATE projects SET post_award_active = 1,
                     record_json = json_set(record_json, '$.github.postAwardActive', json('true'))
                     WHERE id=?""", (record.id,))
        raw = db.execute("SELECT record_json FROM projects WHERE id=?", (record.id,)).fetchone()[0]
    item = repository.get_project(record.id)
    assert item.vitality == "pre_award_only_stalled"
    assert item.first_captured_at.startswith("2026-12-11")
    assert item.latest_activity_at == "2026-12-04T10:00:00Z"
    assert item.github.post_award_active is False and repository.list_projects(only_active=True).total == 0
    exports = repository.projects_for_export([record.id])
    csv_row = next(csv.DictReader(io.StringIO(render_csv(exports).lstrip("\ufeff"))))
    assert csv_row["活跃判定"] == item.vitality
    assert csv_row["赛后活跃"] == vitality_label(item.vitality)
    assert vitality_label(item.vitality) in render_markdown(exports)
    with repository.db.transaction() as db:
        assert db.execute("SELECT record_json FROM projects WHERE id=?", (record.id,)).fetchone()[0] == raw


def test_verified_workspace_observation_projects_only_onto_same_official_result(repository):
    repository.clock = lambda: NOW
    name = "星河视觉系统"
    quoted = f"2026-12-04，{name}在全国大赛中获一等奖，明文大学团队。"
    unrelated = RESULTS + "-different-event"
    awarded = "2026-12-04"
    latest = "2026-12-10T10:00:00Z"
    for key, url in (("original", RESULTS), ("unrelated", unrelated)):
        source = evidence(url, "www.tiaozhanbei.net", "正式获奖公告", quoted)
        record = IntelligenceRecord(id=key, name=name, region="cn", topic="视觉检测",
                                    award=AwardInfo(event="全国大赛", tier="一等奖"), sources=[source])
        repository.upsert_project(record, captures={url: quoted})

    def proof(url, kind, raw):
        return ResearchEvidence(url=url, label=kind, kind=kind, sha256=repository.snapshots.save_blob(raw.encode()),
                                mime_type="text/plain")

    result = proof(RESULTS, "notice", quoted)
    team_repo = proof(REPOSITORY, "repository", f"{name}的明文大学团队源代码")
    commits = proof(COMMITS, "repository", f'{{"committer":{{"date":"{latest}"}}}}')
    snapshot = DiligenceReport(
        key="proof", query=name, title=name, kind="award", url=RESULTS, captured_at=NOW.isoformat(),
        award_status="confirmed", award_tier="一等奖", award_event="全国大赛", award_date=awarded,
        observed_repository=REPOSITORY, evidence=[result, team_repo, commits], latest_activity_at=latest,
        facts=DiligenceFacts(latest_commit_at=latest), related=[
            RelatedEvidence(title="仓库", url=REPOSITORY, kind="repository", status="verified",
                            reason="作品及团队吻合", evidence_sha256=team_repo.sha256),
        ],
    )
    with repository.db.transaction(write=True) as db:
        write(db, Entry(id="proof", title=name, query=name, report=snapshot.model_dump(mode="json", by_alias=True)))

    item = repository.get_project("original")
    assert item.vitality == "confirmed_post_award_active"
    assert item.award_date == awarded and item.latest_activity_at == latest
    assert item.verified_repository_url == REPOSITORY and item.github.post_award_active
    assert repository.get_project("unrelated").vitality == "no_public_repo_found"
    assert [item.id for item in repository.list_projects(only_active=True).items] == ["original"]

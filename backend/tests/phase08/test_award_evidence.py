import json
from datetime import datetime
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx
import pytest
from authorized_client import AuthorizedClient as TestClient

from app.audit.models import AiAudit, UrlLog
from app.audit.store import Redactor, RunProject, url_key
from app.award_evidence import verified_award
from app.connectors.cn_sources.content_extractor import html_award_rows
from app.connectors.common import Candidate, capture
from app.connectors.global_sources.devpost_community_connector import devpost_article
from app.db.database import ARCHIVE_FORMAT_VERSION
from app.fetching import open_fetcher
from app.main import create_app
from app.obsidian.service import INDEX, MARKER
from app.orchestrator import collection
from app.provenance_gate import SnapshotStore, normalize_text
from app.schemas import AwardInfo, IntelligenceRecord, SourceEvidence

API = "/api/v1"
DAY = "2026-12-10"
PUBLIC_URL = "https://www.pku.edu.cn/awards/announcement"
PROOF = "2026年公开科创挑战赛授予证据引擎全国一等奖，结果以本次公布的获奖名单为准。"
PORTAL_TEXT = "面向开发者的综合服务门户，提供热门赛事、获奖名单导航和一等奖报名活动介绍。"


def at(day=DAY):
    return datetime.fromisoformat(f"{day}T10:15:30").replace(tzinfo=ZoneInfo("Asia/Shanghai"))


def record(key, name, text, *, url=PUBLIC_URL, title="公示原文", quote=None):
    return IntelligenceRecord(
        id=key, name=name, section="awards", topic="公开资料", region="cn",
        summary=normalize_text(text),
        award=AwardInfo(event="旧赛事标签", tier="一等奖"),
        editorial_title=f"{name} · 赛事项目", editorial_body="旧版赛事卡片。",
        sources=[SourceEvidence(
            title=title, domain=urlsplit(url).hostname, url=url, http_code=200, status="200 OK",
            fetched_at=at().isoformat(), quote=normalize_text(quote or text),
            snapshot_path=SnapshotStore.path_for(url),
        )],
    )


@pytest.mark.parametrize(("name", "text", "expected"), [
    ("证据引擎", PROOF, "全国一等奖"),
    ("Evidence Lens", "Evidence Lens won first prize at the Open Software Challenge.", "first prize"),
    ("Evidence Lens", "Winner: Evidence Lens\nOfficial competition results were published on Friday.", "Winner"),
    ("证据引擎", "作品名称：证据引擎   获奖等级：一等奖。评审名单已经公布。", "一等奖"),
    ("某某赛事门户", PORTAL_TEXT, ""),
    ("证据引擎", "证据引擎入围决赛，另一个项目荣获全国一等奖。", ""),
    ("AI工具集", "AI工具集在网站中展示真实项目获一等奖，提供项目主页导航。", ""),
    ("证据引擎", "主办方拟授予证据引擎全国一等奖，仍待最终结果公布。", ""),
    ("Evidence Lens", "Evidence Lens could win first prize in the upcoming hackathon.", ""),
    ("Evidence Lens", "Evidence Lens finished first in a model benchmark.", ""),
    ("Evidence Lens", "Winner: Evidence Lens Suite\nEvidence Lens is a catalog of projects.", ""),
])
def test_awards_require_a_confirmed_result_for_the_same_project(data_dir, name, text, expected):
    snapshots = SnapshotStore(data_dir)
    snapshots.save_snapshot(PUBLIC_URL, text)
    assert verified_award(record("entry", name, text), snapshots).tier == expected


def test_pdf_award_must_be_for_the_project_on_the_same_result_row(data_dir):
    url = "https://www.tiaozhanbei.net/public-results.pdf#page=8"
    text = "获奖名单\n项目名称   获奖等级\n证据引擎   全国一等奖\n另一个项目   全国三等奖"
    snapshots = SnapshotStore(data_dir)
    snapshots.save_snapshot(url, text)
    data = record("entry", "证据引擎", text, url=url, quote="项目名称 获奖等级 证据引擎 全国一等奖")
    assert verified_award(data, snapshots).tier == "全国一等奖"
    assert not verified_award(data.model_copy(update={"name": "页眉导航"}), snapshots).tier
    data.sources[0].title = "拟获奖名单"
    assert not verified_award(data, snapshots).tier


@pytest.mark.parametrize("failure", ["missing", "quote", "path", "status"])
def test_award_evidence_must_match_a_successful_anchored_snapshot(data_dir, failure):
    snapshots = SnapshotStore(data_dir)
    entry = record("entry", "证据引擎", PROOF)
    if failure != "missing":
        snapshots.save_snapshot(PUBLIC_URL, PROOF)
    if failure == "quote":
        entry.sources[0].quote = "获奖结果并未包含这段引用文本"
    elif failure == "path":
        entry.sources[0].snapshot_path = SnapshotStore.path_for("https://www.pku.edu.cn/other")
    elif failure == "status":
        entry.sources[0].http_code = 404
    assert not verified_award(entry, snapshots).tier


@pytest.mark.parametrize("winner", [True, False])
def test_devpost_winner_flag_must_come_from_the_actual_project_result(data_dir, winner):
    url = "https://devpost.com/software/search?query=Lens"
    text = json.dumps({"name": "Evidence Lens", "url": "/software/lens", "winner": winner})
    snapshots = SnapshotStore(data_dir)
    snapshots.save_snapshot(url, text)
    entry = record("devpost", "Evidence Lens", text, url=url)
    assert verified_award(entry, snapshots).tier == ("Winner" if winner else "")
    assert not verified_award(entry.model_copy(update={"name": "Another Project"}), snapshots).tier


@pytest.mark.parametrize("has_prize", [True, False])
def test_devpost_distinguishes_a_project_prize_badge_from_an_event_title(client, repository, has_prize):
    url = "https://devpost.com/software/evidence-lens"
    fragment = ('<aside id="app-prizes">Grand Prize Winner</aside>' if has_prize else
                '<div class="hackathon"><a href="https://event.devpost.com">First Prize</a></div>')
    body = ("<title>Evidence Lens</title><main><h1 id='app-title'>Evidence Lens</h1>"
            f"<p>An engineering tool preserves public source evidence.</p>{fragment}</main>")
    transport = httpx.MockTransport(lambda _: httpx.Response(200, html=body))
    with open_fetcher(repository.settings.read(), transport) as fetcher:
        article = devpost_article(fetcher.get(url))
    proof, = article.evidence
    entry = record("devpost", article.name, proof.text, url=url, quote=proof.source.quote)
    entry.award = article.award
    saved = repository.upsert_project(entry, captures={url: proof.text})
    assert saved.award.tier == ("Grand Prize Winner" if has_prize else "")
    assert saved.section == ("awards" if has_prize else None)


def test_model_cannot_assign_another_project_award_to_a_manual_entry():
    text = "镜像目录收录公开项目和结果。科创挑战赛授予证据引擎全国一等奖。"
    model_calls = []

    def network(_):
        return httpx.Response(200, html=f"<title>镜像目录</title><main>{text}</main>")

    def model(request):
        model_calls.append(request.url.host)
        result = {"award": {"tier": "全国一等奖", "event": "科创挑战赛", "refIdx": 0, "quote": text}}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(result)}}]})

    app = create_app(enable_scheduler=False, outbound_transport=httpx.MockTransport(network),
                     model_transport=httpx.MockTransport(model), schedule_clock=at)
    with TestClient(app) as client:
        assert client.put(f"{API}/settings", json={
            "llmApiKey": "fixture-award-model", "aiProviderMode": "deepseek_only",
        }).status_code == 200
        response = client.post(f"{API}/projects/manual", json={"url": PUBLIC_URL})
        assert response.status_code == 200
        assert model_calls == ["api.deepseek.com"]
        entry = response.json()
        assert entry["section"] is None and not any(entry["award"].values())
        assert client.get(f"{API}/projects", params={"section": "awards"}).json()["total"] == 0


def seed_legacy_day(repository, day, records, job_id=None):
    job_id = job_id or f"legacy-{day}"
    with repository.db.transaction(write=True) as db:
        repository.audit.start(db, job_id, "radar", "cn", "科创获奖结果")
    redactor = Redactor(repository.settings.read())
    for item in records:
        source = item.sources[0]
        repository.snapshots.save_snapshot(source.url, item.summary, raw=True)
        run = RunProject(job_id, at(day), AiAudit(project_id=item.id, project_name=item.name), redactor)
        repository.upsert_project(item, captures={source.url: item.summary}, run=run)
        repository.audit.log_url(job_id, url_key(source.url), UrlLog(
            phase="extract", url=source.url, http_code=200, outcome="accepted",
            bytes=len(item.summary.encode()), duration_ms=1, reason="抓取成功", fetched_at=source.fetched_at,
        ))
        # Recreate the serialized record and frozen run payload produced by v1.1.0.
        legacy = item.model_dump_json(by_alias=True)
        with repository.db.transaction(write=True) as db:
            db.execute("UPDATE projects SET record_json = ? WHERE id = ?", (legacy, item.id))
            db.execute("UPDATE archive_run_projects SET record_json = ? WHERE project_id = ?", (legacy, item.id))
    with repository.db.transaction(write=True) as db:
        repository.audit.finish(db, job_id, "done")


def test_daily_archive_displays_a_legacy_collector_alias_once_but_retains_both_runs(data_dir):
    base_id = "collect-" + "1" * 24
    earlier = record(base_id, "证据引擎", PROOF)
    later = record(f"{base_id}-awards", "证据引擎", PROOF)
    # The same project may also have a genuinely different editorial section.
    repository_item = record(f"{base_id}-github", "证据引擎", PROOF)
    repository_item.section = "github"
    with TestClient(create_app(enable_scheduler=False, schedule_clock=at)) as client:
        repo = client.app.state.repository
        seed_legacy_day(repo, DAY, [earlier], job_id="legacy")
        seed_legacy_day(repo, DAY, [later, repository_item], job_id="sectional")
        for scope, ids in [({}, [later.id, repository_item.id]), ({"section": "awards"}, [later.id])]:
            index, = client.get(f"{API}/archives/daily", params=scope).json()["items"]
            detail = client.get(f"{API}/archives/daily/{DAY}", params=scope).json()
            assert index["projectIds"] == detail["projectIds"] == ids
            assert index["runCount"] == detail["runCount"] == 2
            assert detail["markdown"].count("## ") == len(ids)
            chapter, = json.loads(client.post(f"{API}/export", json={
                "dates": [DAY], "format": "json", "includeAuditTrail": True, **scope
            }).json()["content"])
            assert sorted(r["id"] for r in chapter["projects"]) == ids
            assert {r["summary"]["jobId"] for r in chapter["audit"]} == {"legacy", "sectional"}
        with repo.db.transaction() as db:
            assert db.execute("SELECT COUNT(*) FROM archive_run_projects").fetchone()[0] == 3
            assert db.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 3


@pytest.mark.parametrize("auto_sync", [True, False])
def test_legacy_classification_rebuilds_award_chapters_and_vault_without_deleting_evidence(
    tmp_path, data_dir, auto_sync,
):
    empty_day, personal_day = "2026-12-09", "2026-12-08"
    vault = tmp_path / "Vault"
    award_dir = vault / "ProofVault" / "比赛获奖"
    award_dir.mkdir(parents=True)
    portal = record("mixed-portal", "百度AI开放平台", PORTAL_TEXT, url="https://ai.baidu.com/portal")
    only_portal = record("only-portal", "AI工具集", PORTAL_TEXT, url="https://ai-bot.cn/portal")
    only_portal.section, only_portal.award = None, AwardInfo()
    only_portal.editorial_title = only_portal.editorial_body = ""
    other_portal = record("user-note-day", "赛事导航站", PORTAL_TEXT, url="https://www.pku.edu.cn/portal")
    winner = record("confirmed", "证据引擎", PROOF)
    now = [at()]
    app = create_app(enable_scheduler=False, schedule_clock=lambda: now[0])
    with TestClient(app) as client:
        repository = app.state.repository
        assert client.put(f"{API}/settings", json={
            "obsidianEnabled": auto_sync, "obsidianVaultPath": str(vault), "outputLanguage": "original",
        }).status_code == 200
        for day, entries in [(DAY, [portal, winner]), (empty_day, [only_portal]), (personal_day, [other_portal])]:
            now[0] = at(day)
            seed_legacy_day(repository, day, entries)
            path = data_dir / repository.archives.relative_path(day, "awards")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# 旧版赛事分章\n\n" + entries[0].name, encoding="utf-8")
        with repository.db.transaction(write=True) as db:
            db.execute("DELETE FROM archive_format")
            db.execute("INSERT INTO archive_format VALUES (2)")
            db.execute("DELETE FROM archive_dirty")
            original_projects = db.execute("SELECT id, record_json FROM projects ORDER BY id").fetchall()
            original_history = db.execute("SELECT * FROM archive_run_projects ORDER BY project_id").fetchall()

    mixed_note = award_dir / f"{DAY}_比赛获奖.md"
    obsolete_note = award_dir / f"{empty_day}_比赛获奖.md"
    user_note = award_dir / f"{personal_day}_比赛获奖.md"
    for path in (mixed_note, obsolete_note):
        # Exercise notes written by Windows editors even on macOS and Linux.
        path.write_text(MARKER + "---\n\n旧版误归类 百度AI开放平台\n", encoding="utf-8", newline="\r\n")
    user_note.write_text("# 用户自己创建的笔记\n", encoding="utf-8")
    original_snapshots = {path: path.read_bytes() for folder in ("snapshots", "audit_snapshots")
                          for path in (data_dir / folder).glob("*.json")}

    with TestClient(app) as client:
        repository = app.state.repository
        archive = f"{API}/archives/daily"
        if not auto_sync:
            assert obsolete_note.exists()
            # Syncing a different day must also reconcile legacy generated award notes.
            assert client.post(f"{API}/obsidian/sync", json={"dates": [personal_day]}).status_code == 200
        projects = client.get(f"{API}/projects").json()["items"]
        assert {row["id"] for row in projects} == {"mixed-portal", "confirmed", "only-portal", "user-note-day"}
        for row in projects:
            if row["id"] == winner.id:
                assert row["section"] == "awards" and row["award"]["tier"] == "全国一等奖"
            else:
                assert row["section"] is None and not any(row["award"].values())
                assert "赛事项目" not in row["editorialTitle"]
        awards = client.get(f"{API}/projects", params={"section": "awards"}).json()
        assert [row["id"] for row in awards["items"]] == [winner.id]
        daily = client.get(f"{archive}/{DAY}", params={"section": "awards"}).json()
        assert daily["projectIds"] == [winner.id] and len(daily["articles"]) == 1
        markdown = (data_dir / daily["mdPath"]).read_text(encoding="utf-8")
        assert markdown == daily["markdown"] and PROOF in markdown
        assert portal.name not in markdown and portal.sources[0].url not in markdown
        assert "证据引擎" in mixed_note.read_text(encoding="utf-8")
        assert portal.name not in mixed_note.read_text(encoding="utf-8")
        assert client.get(f"{archive}/{empty_day}", params={"section": "awards"}).status_code == 404
        assert not (data_dir / repository.archives.relative_path(empty_day, "awards")).exists()
        assert not obsolete_note.exists()
        assert user_note.read_text(encoding="utf-8") == "# 用户自己创建的笔记\n"
        index = (vault / "ProofVault" / INDEX).read_text(encoding="utf-8")
        assert f"比赛获奖/{DAY}_比赛获奖" in index and f"比赛获奖/{empty_day}_比赛获奖" not in index
        assert portal.id in client.get(f"{archive}/{DAY}").json()["projectIds"]
        combined = client.post(f"{API}/export", json={"dates": [DAY, empty_day], "format": "markdown"}).json()["content"]
        assert all(text in combined for text in (portal.name, only_portal.name, winner.name, "全国一等奖"))
        assert "旧赛事标签" not in combined and f"{portal.name} · 赛事项目" not in combined
        scoped = client.post(f"{API}/export", json={
            "dates": [DAY], "format": "markdown", "section": "awards", "region": "cn", "includeAuditTrail": True,
        }).json()["content"]
        assert winner.name in scoped and "比赛获奖" in scoped
        assert all(item not in scoped for item in (portal.name, portal.sources[0].url, empty_day))
        with repository.db.transaction() as db:
            assert db.execute("SELECT id, record_json FROM projects ORDER BY id").fetchall() == original_projects
            assert db.execute("SELECT * FROM archive_run_projects ORDER BY project_id").fetchall() == original_history
            assert db.execute("SELECT 1 FROM archive_format WHERE version = ?", (ARCHIVE_FORMAT_VERSION,)).fetchone()
            assert not db.execute("SELECT 1 FROM archive_dirty").fetchone()
        assert {path: path.read_bytes() for path in original_snapshots} == original_snapshots


def test_awards_only_collection_does_not_promote_a_winner_candidate_without_proof(monkeypatch, data_dir):
    portal_url = "https://www.pku.edu.cn/competition-directory"
    search_url = "https://www.pku.edu.cn/competition-search"

    def discover(fetcher, *_args, **_kwargs):
        support = capture(fetcher.get(search_url), "赛事导航站", PORTAL_TEXT)
        return [Candidate(portal_url, "赛事导航站", support, winner=True), Candidate(PUBLIC_URL, "证据引擎")]

    def network(request):
        if str(request.url) == PUBLIC_URL:
            return httpx.Response(200, html=f"<title>证据引擎</title><main>{PROOF}</main>")
        return httpx.Response(200, html=f"<title>赛事导航站</title><main>{PORTAL_TEXT}</main>")

    monkeypatch.setattr(collection, "discover_domestic", discover)
    app = create_app(enable_scheduler=False, outbound_transport=httpx.MockTransport(network), schedule_clock=at)
    with TestClient(app) as client:
        job = client.post(f"{API}/collect/jobs", json={"mode": "radar", "region": "cn", "section": "awards"}).json()
        stream = client.get(f"{API}/collect/jobs/{job['jobId']}/stream")
        event = [json.loads(line[6:]) for line in stream.text.splitlines() if line.startswith("data: ")][-1]
        assert event["status"] == "done" and event["addedCount"] == 1
        projects = client.get(f"{API}/projects", params={"section": "awards"}).json()
        assert [item["name"] for item in projects["items"]] == ["证据引擎"]
        assert (data_dir / SnapshotStore.path_for(portal_url, raw=True)).is_file()
        detail = client.get(f"{API}/archives/daily/{DAY}", params={"section": "awards"}).json()
        assert detail["projectIds"] == event["addedIds"] and portal_url not in detail["markdown"]

        manual = client.post(f"{API}/projects/manual", json={"url": portal_url})
        assert manual.status_code == 200 and manual.json()["section"] is None
        assert not any(manual.json()["award"].values())
        assert client.get(f"{API}/projects", params={"section": "awards"}).json()["total"] == 1


def test_daily_cards_and_export_share_region_and_enabled_sections(data_dir):
    winner = record("confirmed", "证据引擎", PROOF)
    generic = record("generic", "Open Catalog", PORTAL_TEXT, url="https://www.python.org/portal")
    generic.region = "global"
    with TestClient(create_app(enable_scheduler=False, schedule_clock=at)) as client:
        repository = client.app.state.repository
        seed_legacy_day(repository, DAY, [winner, generic])
        route = f"{API}/archives/daily/{DAY}"
        full = client.get(route).json()
        assert set(full["projectIds"]) == {winner.id, generic.id}
        on_disk = data_dir / full["mdPath"]
        for params, expected in (
            ({"sections": ""}, generic),
            ({"sections": "github,papers"}, generic),
            ({"section": "awards", "sections": "papers"}, winner),
            ({"region": "cn", "sections": "awards"}, winner),
        ):
            detail = client.get(route, params=params).json()
            assert detail["projectIds"] == [expected.id]
            assert [card["id"] for card in detail["articles"]] == [expected.id]
            assert len(detail["runs"]) == 1
            unwanted = winner if expected is generic else generic
            assert unwanted.sources[0].url not in detail["markdown"]
            scope = params | {"sections": list(filter(None, params["sections"].split(",")))}
            chapter, = json.loads(client.post(f"{API}/export", json={
                "format": "json", "dates": [DAY], "includeAuditTrail": True, **scope,
            }).json()["content"])
            assert [row["id"] for row in chapter["projects"]] == [expected.id]
            assert [row["projectId"] for row in chapter["audit"][0]["aiAudits"]] == [expected.id]
            assert [row["url"] for row in chapter["audit"][0]["urlLogs"]] == [expected.sources[0].url]
        assert client.get(route, params={"sections": "unknown"}).status_code == 422
        assert client.get(route, params={"sections": "papers", "region": "cn"}).status_code == 404
        assert full["markdown"] == on_disk.read_text()
        project = client.get(f"{API}/projects/{generic.id}/audit").json()
        assert [row["url"] for row in project["urlLogs"]] == [generic.sources[0].url]


def test_html_awards_table_uses_the_prize_in_the_matching_row(repository):
    markup = """<title>中国大学生计算机设计大赛获奖情况</title><p>已公布最终成绩。</p><table>
        <tr><th>作品名称</th><th>获奖情况</th><th>学校</th></tr>
        <tr><td>甲方证据引擎</td><td>一等奖</td><td>大学甲</td></tr>
        <tr><td>乙方索引系统</td><td>二等奖</td><td>大学乙</td></tr></table>"""
    transport = httpx.MockTransport(lambda _: httpx.Response(200, html=markup))
    with open_fetcher(repository.settings.read(), transport) as fetcher:
        page = fetcher.get(PUBLIC_URL)
        rows = html_award_rows(page, "")
        selected = html_award_rows(page, "索引")
    assert [row.name for row in selected] == ["乙方索引系统"]
    assert [row.award.tier for row in rows] == ["一等奖", "二等奖"]
    proof, = selected[0].evidence
    entry = record("table", selected[0].name, proof.text, url=PUBLIC_URL, quote=proof.source.quote)
    assert verified_award(entry, repository.snapshots, {PUBLIC_URL: proof.text}).tier == "二等奖"
    assert not verified_award(entry.model_copy(update={"name": rows[0].name}), repository.snapshots,
                              {PUBLIC_URL: proof.text}).tier
    provisional = httpx.MockTransport(lambda _: httpx.Response(200, html=markup.replace("已公布最终", "拟获奖")))
    with open_fetcher(repository.settings.read(), provisional) as fetcher:
        assert html_award_rows(fetcher.get(PUBLIC_URL), "") == []

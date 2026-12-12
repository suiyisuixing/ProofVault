"""A recheck owns its project link and its request identity."""

from threading import Event
from urllib.parse import urlsplit

import pytest

from batch_fixtures import API, BlackboxReplay, replay_client, settled, submit


def recheck(client, parent, **payload):
    response = client.post(f"{API}/{parent['id']}/retry", json=payload)
    assert response.status_code == 202, response.text
    return response.json()


@pytest.mark.parametrize("edit", [
    {"softwareTrack": "other"},
    {"softwareTrack": "unknown"},
    {"sourceUrl": "https://devpost.com/software/unrelated-test-submission"},
])
def test_reclassified_or_failed_row_cannot_operate_on_prior_project(edit):
    replay = BlackboxReplay()
    with replay_client(replay) as client:
        original = settled(client, submit(client, replay.award_rows[1:])["id"])
        project = original["rows"][0]["projectId"]
        assert project
        path = f"/api/v1/workspace/projects/{project}"
        assert client.patch(path + "/tracking", json={"state": "watching", "notes": "test-only"}).is_success
        replay.offline = True
        created = recheck(client, original, mode="row", rowIndex=0, **edit)
        child = settled(client, created["id"])
        for batch in (created, child):
            row = batch["rows"][0]
            assert not row["projectId"] and row["trackingState"] is None and row["report"] is None
        assert child["rows"][0]["checkStatus"] == ("failed" if "sourceUrl" in edit else "unchecked")
        # An already saved R2 child may carry the stale ID even though its report is gone.
        with client.app.state.repository.db.transaction(write=True) as db:
            db.execute("UPDATE workspace_batch_rows SET row_json=json_set(row_json, '$.projectId', ?) "
                       "WHERE batch_id=?", (project, child["id"]))
    with replay_client(replay) as restarted:
        stale = restarted.get(f"{API}/{child['id']}").json()["rows"][0]
        assert not stale["projectId"] and stale["trackingState"] is None
        historic = restarted.get(f"{API}/{original['id']}").json()["rows"][0]
        assert historic["projectId"] == project and historic["trackingState"] == "watching"
        assert restarted.get(path).json()["notes"] == "test-only"


@pytest.mark.parametrize("mode", ["failed", "all", "row"])
def test_distinct_user_attempt_from_history_with_safe_network_replay(mode):
    replay = BlackboxReplay()
    replay.offline = True
    url = urlsplit(replay.report.url)
    key = (url.hostname, url.path)
    args = {"mode": mode, **({"rowIndex": 0} if mode == "row" else {})}
    with replay_client(replay) as client:
        original = settled(client, submit(client, replay.award_rows[1:])["id"])
        assert original["totals"]["failed"] == 1
        first = recheck(client, original, **args, operationId="try-001")
        failed = settled(client, first["id"])
        assert failed["totals"]["failed"] == 1
        hits = replay.hits[key]
    replay.offline = False
    with replay_client(replay) as client:
        same = recheck(client, original, **args, operationId="try-001")
        assert same["id"] == failed["id"] and same["reused"] and replay.hits[key] == hits
        new = recheck(client, original, **args, operationId="try-002")
        assert not new["reused"] and new["id"] != failed["id"]
        success = settled(client, new["id"])
        assert success["parentId"] == original["id"] and success["totals"]["awardMatches"] == 1
        assert replay.hits[key] == hits + 1
        assert client.get(f"{API}/{failed['id']}").json() == failed
        assert client.get(f"{API}/{original['id']}").json() == original


def test_same_action_while_running_does_not_duplicate_source_requests():
    replay = BlackboxReplay()
    replay.offline = True
    started, resume = Event(), Event()

    def fetch(request):
        if not replay.offline and request.url.path.startswith("/software/"):
            started.set()
            assert resume.wait(5)
        return replay(request)

    with replay_client(replay, fetch) as client:
        original = settled(client, submit(client, replay.award_rows[1:])["id"])
        replay.offline = False
        params = {"mode": "failed", "operationId": "one-click"}
        first = recheck(client, original, **params)
        try:
            assert started.wait(5)
            duplicate = recheck(client, original, **params)
            assert duplicate["reused"] and duplicate["id"] == first["id"]
        finally:
            resume.set()
        assert settled(client, first["id"])["totals"]["awardMatches"] == 1
        assert sum(n for (_, path), n in replay.hits.items() if path.startswith("/software/")) == 2

from collections import Counter
from contextlib import contextmanager
from datetime import UTC, datetime
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import re
from time import monotonic, sleep
from unittest.mock import patch
from urllib.parse import parse_qsl, urlsplit

import httpx
from authorized_client import AuthorizedClient as TestClient

from app.main import create_app
from app.analytics.diligence_models import DiligenceReport, TeamEvidence

# The 30-day capture is intentionally separate from the shipped 90-day example.
# It exercises missing longer windows without fabricating an empty response.
ARCHIVE = Path(__file__).parent / "fixtures" / "blackbox_30d"


def archived_blob(digest):
    assert re.fullmatch(r"[a-f0-9]{64}", digest)
    body = (ARCHIVE / f"{digest}.bin").read_bytes()
    assert sha256(body).hexdigest() == digest, "Recorded snapshot missing or damaged"
    return body


def replay_key(url):
    parsed = urlsplit(str(url))
    return parsed.scheme, parsed.netloc, parsed.path, tuple(sorted(parse_qsl(parsed.query, keep_blank_values=True)))


@contextmanager
def observation_clock(clock):
    """Keep the fetch timestamp and age calculation on the same UTC clock."""
    class FrozenTime(datetime):
        @classmethod
        def now(cls, tz=None):
            stamp = clock()
            return stamp.astimezone(tz) if tz else stamp.astimezone().replace(tzinfo=None)

    with patch("app.fetching.datetime", FrozenTime), patch("app.research.signals.datetime", FrozenTime):
        yield


class BlackboxReplay:
    """Replay GitHub excerpts byte-for-byte and wrap Devpost text in test-only HTML."""

    def __init__(self):
        raw, = json.loads((ARCHIVE / "reports.json").read_bytes())
        self.report = DiligenceReport.model_validate(raw)
        # The public archive omits personal names. Only the synthetic DOM and
        # the two test input rows receive this placeholder for person matching.
        self.report.team = [TeamEvidence(name="Fixture Member", role="synthetic", evidence_sha256="")]
        self.offline = False
        self.hits = Counter()
        self.proofs = {replay_key(proof.url): proof for proof in self.report.evidence}
        recap = next(proof for proof in self.report.evidence if "/updates/" in proof.url)
        self.recap = urlsplit(recap.url)
        # The collector computes "since" from repository metadata time, not the report creation time.
        commits = next(proof for proof in self.report.evidence if urlsplit(proof.url).path.endswith("/commits"))
        metadata = self.proofs[replay_key(commits.url.rsplit("/commits", 1)[0])]
        self.observed_at = datetime.fromisoformat(metadata.fetched_at)

    def frozen_clock(self):
        return observation_clock(lambda: self.observed_at)

    def devpost_fixture(self, proof, body):
        # The distributable excerpts deliberately omit the original HTML. Rebuild
        # only the DOM needed by the parser. These bytes get their own hashes.
        text = body.decode("utf-8")
        assert proof.quote and proof.quote in text and proof.url in text
        row = self.report
        path = urlsplit(proof.url).path
        if proof.url == row.url:
            assert f"{row.title} {row.award_event} Winner {row.award_tier}" in proof.quote
            assert row.observed_repository and row.observed_repository in text
            event = self.recap._replace(path="/", query="", fragment="").geturl()
            markup = (
                f'<h1 id="app-title">{escape(row.title)}</h1><main><p>{escape(row.description)}</p></main>'
                f'<div class="software-list-content"><p><a href="{escape(event)}">{escape(row.award_event)}</a></p>'
                f'<ul><li><span class="winner">Winner</span>{escape(row.award_tier)}</li></ul></div>'
                f'<div id="app-team"><a class="user-profile-link">{escape(row.team[0].name)}</a></div>'
                f'<div id="app-links"><a href="{escape(row.observed_repository)}">Repository</a></div>'
            )
        elif path == "/project-gallery":
            assert row.url in text and row.title in proof.quote and "Winner" in proof.quote
            markup = f'<a href="{escape(row.url)}"><span class="winner">{escape(proof.quote)}</span></a>'
        elif path == "/details/dates":
            label, stamp = proof.quote.rsplit(" · ", 1)
            assert label.startswith("Winners Announced ") and stamp.startswith(row.award_date + "T")
            markup = (f'<table><tr><td>Winners Announced</td><td data-iso-date="{escape(stamp)}">'
                      f'{escape(label.removeprefix("Winners Announced "))}</td></tr></table>')
        else:
            assert path == self.recap.path
            markup = f'<div id="main"><h2>{escape(proof.quote)}</h2></div>'
        return httpx.Response(proof.http_status, html="<!-- synthetic test DOM -->" + markup)

    def __call__(self, request):
        key = (request.url.host, request.url.path)
        self.hits[key] += 1
        if request.method != "GET":
            return httpx.Response(404)
        if self.offline and request.url.path.startswith("/software/"):
            raise httpx.ReadTimeout("simulated offline source", request=request)
        if str(request.url) == self.recap._replace(path="/updates", query="", fragment="").geturl():
            index = f'<h2><a href="{escape(self.recap.path)}">Meet the winners</a></h2>'
            return httpx.Response(200, html=index)
        if proof := self.proofs.get(replay_key(request.url)):
            body = archived_blob(proof.sha256)
            if proof.mime_type == "text/plain":
                return self.devpost_fixture(proof, body)
            return httpx.Response(proof.http_status, content=body, headers={"Content-Type": proof.mime_type})
        return httpx.Response(404)

    @property
    def award_rows(self):
        row = self.report
        return [f"{row.title} | {row.team[0].name} | {award} | {row.url}" for award in (
            "测试赛事甲 · 三等奖", f"{row.award_event} · {row.award_tier}",
        )]


API = "/api/v1/workspace/batches"
NOW = datetime(2026, 12, 12, 6, tzinfo=UTC)


def application(transport, now=NOW):
    return create_app(outbound_transport=httpx.MockTransport(transport), offline=True, enable_scheduler=False,
                      schedule_clock=lambda: now)


@contextmanager
def replay_client(source, transport=None):
    with source.frozen_clock(), TestClient(application(transport or source, source.observed_at)) as client:
        yield client


def submit(client, rows):
    result = client.post(API, json={"text": "\n".join(rows)})
    assert result.status_code == 202, result.text
    return result.json()


def settled(client, key):
    deadline = monotonic() + 8
    while monotonic() < deadline:
        batch = client.get(f"{API}/{key}").json()
        if batch["status"] == "done":
            return batch
        sleep(.01)
    raise AssertionError(f"Batch {key} did not complete: {batch}")

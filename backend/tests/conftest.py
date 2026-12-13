from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from authorized_client import AuthorizedClient as TestClient

from app.connectors.cn_sources import free_search
from app.connectors.common import RequestPacer
from app.connectors.global_sources import devpost_community_connector
from app.db.repository import Repository
from app.main import create_app
from app.provenance_gate import SnapshotStore, iso_utc
from app.schemas import AwardInfo, GithubTelemetry, IntelligenceRecord, MetricItem, SourceEvidence

CN_URL = "https://www.tiaozhanbei.net/test-notice.pdf#page=14"
REPO_URL = "https://github.com/encode/httpx"
GLOBAL_URL = "https://www.python.org/test-project"
CN_QUOTE = "2025年第十九届挑战杯科技竞赛授予 DocShield 全国特等奖。挑战杯竞赛技术附录原文，复杂专利表格抽取 F1 为 94.2%，并列出实验条件。"
REPO_QUOTE = "The reference implementation uses FastAPI and publishes reproducible evaluation results."
GLOBAL_QUOTE = ("In the 2026 Open Software Challenge, Crawler won first prize. "
                "A crawler framework indexes OCR text，包含医院化验单结构化流程说明。")


@pytest.fixture(autouse=True)
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "proofvault-data"
    monkeypatch.setenv("PROOFVAULT_DATA_DIR", str(path))
    monkeypatch.setattr("app.research.service.DEFAULT_RESEARCH_FEED_URLS", ())
    monkeypatch.delenv("PROOFVAULT_WECHAT_EXPORTER_URL", raising=False)
    # Starlette's in-process TestClient uses the reserved testserver hostname.
    monkeypatch.setattr("app.main.LOCAL_HTTP_HOSTS", ("localhost", "127.0.0.1", "[::1]", "testserver"))
    return path


@pytest.fixture(autouse=True)
def offline_pacing(monkeypatch):
    monkeypatch.setattr(free_search, "SEARCH_PACER", RequestPacer(0))
    monkeypatch.setattr(devpost_community_connector, "ARXIV_PACER", RequestPacer(0))


@pytest.fixture
def client():
    offline = httpx.MockTransport(lambda request: httpx.Response(503))
    with TestClient(create_app(outbound_transport=offline)) as client:
        yield client


@pytest.fixture
def mock_client() -> Callable:
    def build(handler) -> TestClient:
        return TestClient(create_app(outbound_transport=httpx.MockTransport(handler)))

    return build


@pytest.fixture
def repository(client: TestClient) -> Repository:
    return client.app.state.repository


def evidence(url: str, domain: str, title: str, quote: str) -> SourceEvidence:
    return SourceEvidence(
        title=title,
        domain=domain,
        url=url,
        http_code=200,
        status="200 OK · 本地快照已存",
        fetched_at="2026-12-09 08:30",
        quote=quote,
        snapshot_path=SnapshotStore.path_for(url),
    )


@pytest.fixture
def domestic_record() -> IntelligenceRecord:
    return IntelligenceRecord(
        id="docshield",
        region="cn",
        topic="RAG / 证据核验",
        name="DocShield",
        summary="通过句级对账提供政企专利审核工具",
        award=AwardInfo(
            short_event="挑战杯", event="第十九届挑战杯科技竞赛",
            track="AI 专项", tier="全国特等奖", year="2025", org="研究团队",
        ),
        github=GithubTelemetry(
            has_repo=True, repo="encode/httpx", url=REPO_URL, stars=3000,
            forks=230, license="BSD-3-Clause", stack=["FastAPI", "Python"],
            last_commit_iso=iso_utc(datetime.now(UTC) - timedelta(days=1)),
        ),
        sources=[
            evidence(CN_URL, "www.tiaozhanbei.net", "公示原文（第 14 页）", CN_QUOTE),
            evidence(REPO_URL, "github.com", "仓库文档", REPO_QUOTE),
        ],
        metrics=[MetricItem(label="复杂专利表格抽取 F1", value="94.2%", refIdx=0)],
    )


@pytest.fixture
def seeded(repository: Repository, domestic_record: IntelligenceRecord):
    global_record = IntelligenceRecord(
        id="crawl-global",
        region="global",
        topic="AI Agent / 爬虫",
        name="Crawler",
        summary="A reusable documentation indexing tool",
        award=AwardInfo(event="Open Software Challenge", year="2026"),
        sources=[evidence(GLOBAL_URL, "www.python.org", "评测原文", GLOBAL_QUOTE)],
    )
    return [
        repository.upsert_project(record, captures={source.url: source.quote for source in record.sources})
        for record in (domestic_record, global_record)
    ]

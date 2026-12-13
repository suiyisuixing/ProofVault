from threading import Event
from time import monotonic

import httpx
from authorized_client import AuthorizedClient as TestClient

from app.main import create_app
from app.search.queries import expand_queries


ENDPOINT = "/api/v1/search/live"
SEARCH_QUERY = {"query": "多模态 RAG", "limit": 30}


def work(title: str, url: str, country: str):
    return {
        "title": title, "doi": "https://doi.org/10.48550/arXiv.2401.01234", "publication_date": "2026-11-20",
        "abstract_inverted_index": {"retrieval": [1], "Multimodal": [0], "research": [2]},
        "primary_location": {"landing_page_url": url}, "best_oa_location": {"pdf_url": "http://127.0.0.1/a.pdf"},
        "authorships": [{"countries": [country], "author": {"display_name": "Researcher"}}], "cited_by_count": 12,
    }


def repo(name: str):
    return {
        "html_url": f"https://github.com/public-lab/{name}", "full_name": f"public-lab/{name}",
        "description": "Multimodal retrieval system with paired citations.",
        "stargazers_count": 50, "language": "Python", "created_at": "2026-07-17T12:00:00Z",
    }


def test_live_search_bilingual_merges_channels_and_de_duplicates(mock_client):
    requests = []

    def transport(request):
        requests.append(request.url)
        if request.url.host == "api.github.com":
            assert request.url.path == "/search/repositories"
            rows = [repo("rag-demo"), dict(repo("hidden"), private=True)]
            if request.url.params["sort"] == "updated":
                rows.append(repo("active-agent"))
            return httpx.Response(200, json={"items": rows})
        if request.url.host == "api.openalex.org":
            domestic = "institutions.country_code:CN" == request.url.params.get("filter")
            item = work("Multimodal retrieval from Chinese institutions" if domestic else "Multimodal retrieval system",
                        "https://arxiv.org/abs/2401.01234", "CN" if domestic else "US")
            return httpx.Response(200, json={"results": [item] if not domestic else []})
        if request.url.path == "/api/papers/search":
            return httpx.Response(200, json=[{"paper": {
                "id": "2401.01234v2", "title": "Multimodal retrieval system", "summary": "A paper summary."
            }}])
        return httpx.Response(503)

    with mock_client(transport) as client:
        response = client.post(ENDPOINT, json=SEARCH_QUERY)
        assert response.status_code == 200
        output = response.json()
        assert set(output) == {"query", "expandedQueries", "durationMs", "localMatchesCount", "webMatchesCount",
                               "sourcesQueried", "items"}
        assert output["expandedQueries"] == ["多模态 RAG", "multimodal RAG"]
        assert "github_recent" in output["sourcesQueried"]
        assert output["webMatchesCount"] == 3
        assert output["localMatchesCount"] == 0
        assert not any("localhost" in url or "127.0.0.1" in url for item in output["items"] for url in item["extraUrls"])
        assert {item["section"] for item in output["items"]} == {"papers", "github"}
        assert {item["origin"] for item in output["items"]} == {"live_web"}
        paper, *_ = [item for item in output["items"] if item["section"] == "papers"]
        assert paper["snippet"] == "Multimodal retrieval research"
        assert "Citations 12" in paper["highlights"]
        assert "https://arxiv.org/pdf/2401.01234v2" in paper["extraUrls"]
        requested_queries = {url.params.get("q", "").split(" pushed:")[0]
                             for url in requests if url.host == "api.github.com"}
        assert {"多模态 RAG", "multimodal RAG"} <= requested_queries


def test_cn_paper_request_does_not_depend_on_global_sources(mock_client):
    searches = []

    def transport(request):
        if request.url.host == "api.openalex.org":
            searches.append(request.url.params)
            return httpx.Response(200, json={"results": [
                work("清华大学多模态 RAG 验证", "https://www.tsinghua.edu.cn/papers/retrieval", "CN"),
            ]})
        return httpx.Response(503)

    with mock_client(transport) as client:
        output = client.post(ENDPOINT, json=SEARCH_QUERY | {"region": "cn", "section": "papers"}).json()
    assert searches[0]["filter"] == "institutions.country_code:CN"
    assert "openalex_cn" in output["sourcesQueried"] and "openalex" not in output["sourcesQueried"]
    assert output["items"][0]["sourceName"] == "OpenAlex 学术库"
    assert output["items"][0]["region"] == "cn"


def test_lru_refresh_bypasses_web_cache_and_local_matches_stay_fresh(mock_client, domestic_record):
    event_count = 0

    def transport(request):
        nonlocal event_count
        if request.url.host == "api.github.com":
            event_count += 1
            return httpx.Response(200, json={"items": [repo("rag-demo")]})
        return httpx.Response(503)

    with mock_client(transport) as client:
        params = {"query": "DocShield"}
        original = client.post(ENDPOINT, json=params).json()
        initial_calls = event_count
        repository = client.app.state.repository
        repository.upsert_project(domestic_record,
                                  captures={source.url: source.quote for source in domestic_record.sources})
        cached = client.post(ENDPOINT, json=params | {"limit": 5}).json()
        assert event_count == initial_calls > 0
        assert cached["items"][0]["inVaultProjectId"] == domestic_record.id
        assert cached["localMatchesCount"] == 1
        assert cached["items"][0]["origin"] == "local_vault"
        refreshed = client.post(ENDPOINT, json=params | {"forceRefresh": True}).json()
        assert event_count > initial_calls
        assert original["webMatchesCount"] == refreshed["webMatchesCount"] == 1


def test_request_finishes_while_slow_providers_still_block():
    slow_started = Event()
    release = Event()
    github_seen = Event()

    def transport(request):
        if request.url.host == "api.openalex.org":
            slow_started.set()
            release.wait(timeout=5)
            return httpx.Response(503)
        if request.url.host == "api.github.com":
            github_seen.set()
            return httpx.Response(200, json={"items": [repo("rag-demo")]})
        return httpx.Response(503)

    app = create_app(outbound_transport=httpx.MockTransport(transport), enable_scheduler=False)
    try:
        with TestClient(app) as client:
            app.state.live_search.budget = 0.3
            start = monotonic()
            output = client.post(ENDPOINT, json=SEARCH_QUERY).json()
            assert monotonic() - start < 1
            assert slow_started.is_set() and github_seen.is_set()
            assert not release.is_set()
            assert output["webMatchesCount"] == 1 and output["items"][0]["title"] == "public-lab/rag-demo"
    finally:
        release.set()


def test_invalid_search_payload_rejected(client):
    for payload in ({"query": "   "}, {"query": "foo", "limit": 61}, {"query": "foo", "region": "world"}):
        assert client.post(ENDPOINT, json=payload).status_code == 422
    assert client.post(ENDPOINT, json={"query": "foo"}, headers={"Origin": "https://outside.example.net"}).status_code == 403


def test_translation_preserves_requested_latin_terms():
    assert expand_queries("多模态RAG和图像分割", "all") == ["多模态RAG和图像分割", "multimodal RAG image segmentation"]
    assert expand_queries("大模型 Agent C++", "global") == ["大模型 Agent C++", "LLM Agent C++"]
    assert expand_queries("多模态", "cn") == ["多模态"]
    assert expand_queries("MCP Agent", "global") == ["MCP Agent"]


def test_malformed_provider_response_does_not_mask_healthy_provider(mock_client):
    def transport(request):
        if request.url.host == "api.github.com":
            return httpx.Response(200, json={"items": [dict(repo("malformed"), visibility=[])]})
        if request.url.host == "api.openalex.org":
            return httpx.Response(200, json={"results": [
                work("A factual academic study", "https://arxiv.org/abs/2401.01234", "US"),
            ]})
        return httpx.Response(503)

    with mock_client(transport) as client:
        response = client.post(ENDPOINT, json={"query": "multimodal retrieval"})
    assert response.status_code == 200
    assert response.json()["items"][0]["sourceName"] == "OpenAlex 学术库"

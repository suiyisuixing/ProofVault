"""Verify explicit claims; an optional model may only suggest search terms."""

import sqlite3
from collections.abc import Callable
from typing import TypedDict

import httpx
from langgraph.graph import END, START, StateGraph

from .mcp_server import audit_post_award_activity, search_verified_items, verify_snapshot_evidence


class Claim(TypedDict):
    item_id: str
    text: str


class State(TypedDict, total=False):
    keyword: str
    claims: list[Claim]
    items: list[dict]
    checks: list[dict]
    grounded: bool
    status: str
    briefing: list[dict]


def openai_search_model(base_url: str, api_key: str, model: str) -> Callable[[str], str]:
    """Send only the search keyword to an explicitly configured compatible endpoint."""
    def suggest(keyword: str) -> str:
        response = httpx.post(
            f"{base_url.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json={"model": model, "messages": [
                {"role": "system", "content": "Return only a short search keyword for the query."},
                {"role": "user", "content": keyword},
            ]},
            timeout=20,
        )
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"].strip() or keyword
    return suggest


def build_graph(model: Callable[[str], str] | None = None):
    def parse_intent(state: State) -> dict:
        keyword = state.get("keyword", "").strip()
        try:
            return {"keyword": model(keyword) if model and keyword else keyword}
        except (httpx.HTTPError, ValueError, KeyError, IndexError, AttributeError, TypeError):
            return {"keyword": keyword}

    def invoke_mcp_tools(state: State) -> dict:
        try:
            items = search_verified_items(state["keyword"])
            checks = [
                dict(verify_snapshot_evidence(claim["item_id"], claim["text"]),
                     claim=claim, activity=audit_post_award_activity(claim["item_id"]))
                for claim in state.get("claims", [])
            ]
        except (sqlite3.Error, OSError, ValueError, KeyError, TypeError):
            return {"items": [], "checks": []}
        return {"items": items, "checks": checks}

    def check_citation_grounding(state: State) -> dict:
        checks = state["checks"]
        return {"grounded": bool(checks) and all(
            check["sha256_valid"] and check["claim_grounded"] for check in checks
        )}

    def route_after_check(state: State) -> str:
        return "finalize_briefing" if state["grounded"] else "human_review_fallback"

    def finalize_briefing(state: State) -> dict:
        return {"status": "VERIFIED", "briefing": [
            {"claim": check["claim"], "snapshot_id": check["snapshot_id"],
             "sha256": check["sha256"], "matched_excerpt": check["matched_excerpt"]}
            for check in state["checks"]
        ]}

    def human_review_fallback(state: State) -> dict:
        return {"status": "NEEDS_HUMAN_REVIEW", "briefing": []}

    graph = StateGraph(State)
    graph.add_node(parse_intent)
    graph.add_node(invoke_mcp_tools)
    graph.add_node(check_citation_grounding)
    graph.add_node(finalize_briefing)
    graph.add_node(human_review_fallback)
    graph.add_edge(START, "parse_intent")
    graph.add_edge("parse_intent", "invoke_mcp_tools")
    graph.add_edge("invoke_mcp_tools", "check_citation_grounding")
    graph.add_conditional_edges("check_citation_grounding", route_after_check,
                                ["finalize_briefing", "human_review_fallback"])
    graph.add_edge("finalize_briefing", END)
    graph.add_edge("human_review_fallback", END)
    return graph.compile()

from __future__ import annotations

import json
from threading import Lock
from urllib.parse import urlsplit

from app.fetching import FetchError, FetchedDocument, PublicFetcher
from app.provenance_gate import SnapshotStore
from app.research.enrichment import make_proof
from app.research.models import EvidenceKind, ResearchEvidence

PUBLIC_APIS = {"api.github.com", "github.com", "gitee.com", "export.arxiv.org", "arxiv.org",
               "api.openalex.org", "devpost.com", "www.devpost.com"}


class EvidenceReader:
    def __init__(self, fetcher: PublicFetcher, snapshots: SnapshotStore):
        self.fetcher = fetcher
        self.snapshots = snapshots
        self.proofs: dict[tuple[str, str], ResearchEvidence] = {}
        self.lock = Lock()

    def record(self, document: FetchedDocument, label: str, kind: EvidenceKind,
               *, anchor: str = "", quote: str = "") -> ResearchEvidence:
        proof = make_proof(self.snapshots, document, label, kind, anchor=anchor, quote=quote)
        with self.lock:
            self.proofs.setdefault((proof.url, proof.sha256), proof)
        return proof

    def get(self, url: str, *, accept: str | None = None, api: bool = False) -> FetchedDocument:
        start = urlsplit(url)
        if start.scheme != "https" or start.hostname not in PUBLIC_APIS or start.port not in {None, 443}:
            raise FetchError("不在尽调工具的公开 API 范围内")
        response = self.fetcher.get(url, accept=accept, api=api)
        end = urlsplit(response.url)
        if end.scheme != "https" or end.hostname != start.hostname or end.port not in {None, 443}:
            raise FetchError("公开 API 跳转到其他来源")
        return response

    def json(self, url: str, label: str, kind: EvidenceKind = "repository"):
        doc = self.get(url, api=True)
        try:
            data = json.loads(doc.body)
        except (ValueError, RecursionError):
            self.record(doc, label, kind)
            raise FetchError("来源未返回可解析 JSON") from None
        if isinstance(data, dict) and (data.get("private") is True or data.get("temp_clone_token")):
            raise FetchError("来源返回了非公开仓库数据")
        proof = self.record(doc, label, kind)
        return data, proof, doc

    def optional_json(self, url: str, label: str, kind: EvidenceKind = "repository"):
        try:
            return self.json(url, label, kind)
        except FetchError:
            return None, None, None

    def all(self) -> list[ResearchEvidence]:
        with self.lock:
            return list(self.proofs.values())

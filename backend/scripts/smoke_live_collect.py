"""Run one real public collection job against an isolated temporary database."""

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.main import create_app
from app.provenance_gate import SnapshotStore, normalize_text


def main() -> int:
    parser = argparse.ArgumentParser(description="ProofVault 真实公网采集冒烟")
    parser.add_argument("--query", default="https://github.com/psf/requests")
    parser.add_argument("--region", choices=("cn", "global", "all"), default="global")
    parser.add_argument("--timeout", type=int, default=10, choices=range(1, 121), metavar="SECONDS")
    parser.add_argument("--outbound-proxy", default="")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="proofvault-live-") as temporary:
        data_dir = Path(temporary)
        os.environ["PROOFVAULT_DATA_DIR"] = temporary
        with TestClient(create_app()) as client:
            config = client.put("/api/v1/settings", json={
                "requestTimeoutSec": args.timeout, "outboundProxy": args.outbound_proxy,
            })
            config.raise_for_status()
            accepted = client.post("/api/v1/collect/jobs", json={
                "mode": "target", "region": args.region, "query": args.query, "maxItems": 1,
            })
            accepted.raise_for_status()
            job_id = accepted.json()["jobId"]
            response = client.get(f"/api/v1/collect/jobs/{job_id}/stream")
            response.raise_for_status()
            frames = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
            for frame in frames:
                print(f"{frame['step']}/4 {frame['stage']} {frame['status']} {frame['message']}", flush=True)
            if [frame["step"] for frame in frames] != [1, 2, 3, 4, 4]:
                return 1
            final = frames[-1]
            if final["status"] != "done" or final["addedCount"] != 1 or len(final["addedIds"]) != 1:
                return 1
            record = client.get("/api/v1/projects/" + final["addedIds"][0])
            record.raise_for_status()
            data = record.json()
            snapshots = SnapshotStore(data_dir)
            for source in data["sources"]:
                quote = normalize_text(source["quote"])
                assert any(quote in normalize_text(text) for text in snapshots.read_captures(source["url"]))
                print(f"{source['httpCode']} {source['url']}")
            print(f"已验收 {data['name']}、{len(data['sources'])} 条来源与本地快照。")
            if data["github"]["lastCommitIso"]:
                print(f"最近提交 {data['github']['lastCommitIso']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

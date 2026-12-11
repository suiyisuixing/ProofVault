from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import re

from pydantic import TypeAdapter

from app.analytics.diligence_models import DiligenceReport

DATA = Path(__file__).with_name("example_evidence")


@lru_cache(maxsize=1)
def example_reports() -> list[DiligenceReport]:
    manifest = DATA / "reports.json"
    return TypeAdapter(list[DiligenceReport]).validate_json(manifest.read_bytes()) if manifest.is_file() else []


def example_blob(digest: str) -> bytes | None:
    if not re.fullmatch(r"[a-f0-9]{64}", digest):
        return None
    path = DATA / f"{digest}.bin"
    if not path.is_file():
        return None
    raw = path.read_bytes()
    return raw if sha256(raw).hexdigest() == digest else None

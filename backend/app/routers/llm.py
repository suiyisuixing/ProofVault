import json
from time import monotonic
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.extractor.catalog import CATALOG, ModelCatalog
from app.local_endpoints import DEFAULT_LOCAL_URL, LocalTransport, local_endpoint
from app.routers.dependencies import SettingsDep
from app.routers.updater import require_local_update_origin
from app.schemas import WireModel

router = APIRouter(prefix="/llm")


class LocalModels(WireModel):
    online: bool
    base_url: str
    models: list[str]
    detail: str = ""


@router.get("/catalog")
def model_catalog() -> ModelCatalog:
    return CATALOG


def model_list(client: httpx.Client, url: str, deadline: float, headers: dict[str, str]) -> tuple[int, dict]:
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError
    with client.stream("GET", url, timeout=remaining, headers=headers) as response:
        if response.status_code != 200:
            return response.status_code, {}
        if response.headers.get("content-encoding", "").lower() not in {"", "identity"}:
            raise ValueError
        body = bytearray()
        for chunk in response.iter_raw() if not response.is_stream_consumed else response.iter_bytes():
            if len(body) + len(chunk) > 256 * 1024 or monotonic() > deadline:
                raise ValueError
            body.extend(chunk)
    document = json.loads(body)
    if not isinstance(document, dict):
        raise ValueError
    return 200, document


@router.get("/local-models", dependencies=[Depends(require_local_update_origin)])
def probe_models(request: Request, settings: SettingsDep, base_url: str = Query(DEFAULT_LOCAL_URL, alias="baseUrl")) -> LocalModels:
    try:
        base = local_endpoint(base_url, probe=True)
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from None
    endpoint = base if urlsplit(base).path else f"{base}/v1"
    config = settings.read()
    headers = {"Accept": "application/json", "Accept-Encoding": "identity"}
    if endpoint == config.local_llm_base_url and config.local_llm_api_key:
        headers["Authorization"] = f"Bearer {config.local_llm_api_key.get_secret_value()}"
    transport = request.app.state.model_transport
    deadline = monotonic() + 2
    try:
        with httpx.Client(transport=transport or LocalTransport(trust_env=False), trust_env=False,
                          proxy=None, follow_redirects=False, timeout=2) as client:
            status, document = model_list(client, f"{endpoint}/models", deadline, headers)
            key, model_key = "data", "id"
            if status == 404:
                parts = urlsplit(base)
                status, document = model_list(client, f"{parts.scheme}://{parts.netloc}/api/tags", deadline, headers)
                key, model_key = "models", "name"
        if status == 200 and isinstance(document.get(key), list):
            models = list(dict.fromkeys(
                row[model_key] for row in document[key]
                if isinstance(row, dict) and isinstance(row.get(model_key), str)
                and 0 < len(row[model_key]) <= 200 and not any(ord(c) < 32 for c in row[model_key])
            ))
            return LocalModels(online=True, base_url=base, models=models)
        if status in {401, 403}:
            return LocalModels(online=False, base_url=base, models=[], detail="本地模型服务需要有效凭据")
    except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError, RecursionError):
        pass
    return LocalModels(online=False, base_url=base, models=[], detail="未检测到本地模型服务")

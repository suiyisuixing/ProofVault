"""Published, standard text-generation rates verified on 2026-12-10."""

from app.schemas import WireModel

DEEPSEEK_PRICING = "https://api-docs.deepseek.com/quick_start/pricing/"
GOOGLE_PRICING = "https://aistudio.google.com/docs/pricing"


class PriceTier(WireModel):
    label: str
    input_usd_per_million: float
    output_usd_per_million: float
    cached_input_usd_per_million: float | None = None


class CatalogModel(WireModel):
    id: str
    name: str
    api_model: str
    source_url: str
    prices: list[PriceTier]
    note: str = ""


class LocalPreset(WireModel):
    id: str
    name: str
    base_url: str
    suggested_models: list[str]
    price_summary: str = "¥0 云端 API 费用"


class ModelCatalog(WireModel):
    verified_at: str = "2026-12-10"
    deepseek: list[CatalogModel]
    google: list[CatalogModel]
    local: list[LocalPreset]


def rate(label: str, incoming: float, outgoing: float, cached: float | None = None) -> PriceTier:
    return PriceTier(label=label, input_usd_per_million=incoming, output_usd_per_million=outgoing,
                     cached_input_usd_per_million=cached)


def deepseek(model: str, title: str, standard: PriceTier) -> CatalogModel:
    peak_cache = standard.cached_input_usd_per_million
    return CatalogModel(
        id=model, name=title, api_model=model, source_url=DEEPSEEK_PRICING, prices=[
            standard, rate("高峰", standard.input_usd_per_million * 2,
                           standard.output_usd_per_million * 2, peak_cache * 2 if peak_cache else None),
        ], note="输入价按缓存未命中计。时段与假日按官方定义。",
    )


def google(model: str, title: str, *rates: PriceTier, api_model: str = "") -> CatalogModel:
    official = api_model or model
    return CatalogModel(id=model, name=title, api_model=official, prices=list(rates),
                        source_url=f"{GOOGLE_PRICING}#{official}")


CATALOG = ModelCatalog(
    deepseek=[
        deepseek("deepseek-flash", "DeepSeek V4.1 Flash", rate("非高峰", 0.15, 0.6, 0.003)),
        deepseek("deepseek-v4-pro", "DeepSeek V4 Pro", rate("非高峰", 0.66, 1.98, 0.022)),
        CatalogModel(id="deepseek-reasoner", name="DeepSeek Reasoner", api_model="deepseek-flash",
                     prices=[], source_url=DEEPSEEK_PRICING, note="旧模型名。官方接口请求 deepseek-flash 的思考模式。"),
    ],
    google=[
        google("gemini-3.5-flash-lite", "Gemini 3.5 Flash-Lite", rate("标准", 0.30, 2.50, 0.03)),
        google("gemini-3.8-flash", "Gemini 3.8 Flash", rate("标准 · 至 2026-12-31", 0.75, 3.75, 0.075),
               rate("标准 · 自 2027-01-01", 1.50, 7.50, 0.15)),
        google("gemini-4-hydrogen", "Gemini 4 Hydrogen", rate("标准", 1.50, 7.50, 0.075)),
        google("gemini-3.1-pro", "Gemini 3.1 Pro Preview", rate("标准 · 输入 ≤ 200k", 2.0, 12.0, 0.20),
               rate("标准 · 输入 > 200k", 4.0, 18.0, 0.40), api_model="gemini-3.1-pro-preview"),
        google("gemini-4-neon", "Gemini 4 Neon", rate("标准", 3.0, 15.0, 0.15)),
        google("gemini-4-carbon", "Gemini 4 Carbon", rate("标准", 4.0, 20.0, 0.20)),
    ],
    local=[
        LocalPreset(id="ollama", name="Ollama", base_url="http://127.0.0.1:11434/v1",
                    suggested_models=["qwen3:8b", "deepseek-r1:14b"]),
        LocalPreset(id="lmstudio", name="LM Studio", base_url="http://127.0.0.1:1234/v1",
                    suggested_models=["qwen/qwen3-8b"]),
        LocalPreset(id="vllm", name="vLLM", base_url="http://127.0.0.1:8000/v1",
                    suggested_models=["Qwen/Qwen3-8B"]),
    ],
)

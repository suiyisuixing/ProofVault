export interface ModelVersionSpec {
  id: string;
  name: string;
  tierBadge: string;
  inputPricePer1M: string;
  outputPricePer1M: string;
  priceSummary: string;
  contextWindow: string;
  description: string;
}

export interface LocalProviderPreset {
  id: string;
  name: string;
  baseUrl: string;
  suggestedModels: string[];
  priceSummary: string;
}

export const DEEPSEEK_MODEL_VERSIONS: ModelVersionSpec[] = [
  {
    id: "deepseek-flash",
    name: "DeepSeek V4.1 Flash",
    tierBadge: "官方主力推荐 · 极高性价比",
    inputPricePer1M: "$0.15 (闲时) / $0.30 (忙时)",
    outputPricePer1M: "$0.60 (闲时) / $1.20 (忙时)",
    priceSummary: "闲时 输入 $0.15 · 输出 $0.60 / 百万 Tokens（缓存命中仅 $0.003）",
    contextWindow: "1M Tokens",
    description: "速度快、成本极低，适合日常多源网页、赛事与论文摘要编译。"
  },
  {
    id: "deepseek-v4-pro",
    name: "DeepSeek V4 Pro",
    tierBadge: "旗舰深度推理",
    inputPricePer1M: "$0.66 (闲时) / $1.32 (忙时)",
    outputPricePer1M: "$1.98 (闲时) / $3.96 (忙时)",
    priceSummary: "闲时 输入 $0.66 · 输出 $1.98 / 百万 Tokens（缓存命中 $0.022）",
    contextWindow: "1M Tokens",
    description: "1.6T MoE 旗舰模型，适合长篇学术论文版本对比与复杂工程指标提炼。"
  },
  {
    id: "deepseek-reasoner",
    name: "DeepSeek Reasoner",
    tierBadge: "思维链推理兼容版",
    inputPricePer1M: "$0.66 (闲时) / $1.32 (忙时)",
    outputPricePer1M: "$1.98 (闲时) / $3.96 (忙时)",
    priceSummary: "同 V4-Pro 深度思考档计费（闲时 $0.66 / $1.98 每百万 Tokens）",
    contextWindow: "1M Tokens",
    description: "兼容习惯使用 reasoner 模型名的深度思考与严谨交叉核验流程。"
  }
];

export const GOOGLE_GEMINI_MODEL_VERSIONS: ModelVersionSpec[] = [
  {
    id: "gemini-3.5-flash-lite",
    name: "Gemini 3.5 Flash-Lite",
    tierBadge: "最省钱 · AI Studio 含免费额度",
    inputPricePer1M: "$0.30",
    outputPricePer1M: "$2.50",
    priceSummary: "输入 $0.30 · 输出 $2.50 / 百万 Tokens（AI Studio 免费层可用）",
    contextWindow: "1M Tokens",
    description: "轻量高速，适合日常高频定时追踪与低成本中英文文章整理。"
  },
  {
    id: "gemini-3.8-flash",
    name: "Gemini 3.8 Flash",
    tierBadge: "高速均衡",
    inputPricePer1M: "$0.75",
    outputPricePer1M: "$3.75",
    priceSummary: "输入 $0.75 · 输出 $3.75 / 百万 Tokens",
    contextWindow: "1M Tokens",
    description: "兼顾响应速度与多语言文本概括质量。"
  },
  {
    id: "gemini-4-hydrogen",
    name: "Gemini 4 Hydrogen",
    tierBadge: "Gemini 4 高效主力",
    inputPricePer1M: "$1.50",
    outputPricePer1M: "$7.50",
    priceSummary: "输入 $1.50 · 输出 $7.50 / 百万 Tokens",
    contextWindow: "1M Tokens",
    description: "新一代 Gemini 4 架构高吞吐模型，跨语种编译与代码仓分析表现均衡。"
  },
  {
    id: "gemini-3.1-pro",
    name: "Gemini 3.1 Pro",
    tierBadge: "Pro 深度长文本",
    inputPricePer1M: "$2.00 (≤200K)",
    outputPricePer1M: "$12.00",
    priceSummary: "输入 $2.00 · 输出 $12.00 / 百万 Tokens（≤200K 上下文）",
    contextWindow: "1M Tokens",
    description: "经典 Pro 级严谨推理，擅长从长篇 PDF 与多源公告中准确比对细节。"
  },
  {
    id: "gemini-4-neon",
    name: "Gemini 4 Neon",
    tierBadge: "Gemini 4 准旗舰",
    inputPricePer1M: "$3.00",
    outputPricePer1M: "$15.00",
    priceSummary: "输入 $3.00 · 输出 $15.00 / 百万 Tokens",
    contextWindow: "1M Tokens",
    description: "面向高质量科研分析与多步推理的前沿模型。"
  },
  {
    id: "gemini-4-carbon",
    name: "Gemini 4 Carbon",
    tierBadge: "Gemini 4 最强旗舰",
    inputPricePer1M: "$4.00",
    outputPricePer1M: "$20.00",
    priceSummary: "输入 $4.00 · 输出 $20.00 / 百万 Tokens",
    contextWindow: "1M Tokens",
    description: "Google 当前最强旗舰推理版本，适合高难度前沿论文精读与技术深挖。"
  }
];

export const LOCAL_LLM_PRESETS: LocalProviderPreset[] = [
  {
    id: "ollama",
    name: "Ollama 本地服务",
    baseUrl: "http://127.0.0.1:11434/v1",
    suggestedModels: ["qwen3:8b", "qwen2.5:14b", "deepseek-r1:14b", "gemma3:12b", "llama3.3:8b"],
    priceSummary: "¥0 / $0（纯本机 Apple Silicon GPU 离线运行，零 API 费用）"
  },
  {
    id: "lmstudio",
    name: "LM Studio 本地服务",
    baseUrl: "http://127.0.0.1:1234/v1",
    suggestedModels: ["qwen2.5-14b-instruct", "deepseek-r1-distill-qwen-14b", "gemma-3-12b-it"],
    priceSummary: "¥0 / $0（纯本机离线运行，零 API 费用）"
  },
  {
    id: "vllm",
    name: "vLLM / llama.cpp 服务",
    baseUrl: "http://127.0.0.1:8000/v1",
    suggestedModels: ["Qwen/Qwen3-8B", "local-model"],
    priceSummary: "¥0 / $0（本机或局域网自建推理服务，零云端按量费用）"
  }
];

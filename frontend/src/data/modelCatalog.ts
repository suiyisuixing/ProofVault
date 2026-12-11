export interface ModelVersionSpec {
  id: string;
  name: string;
  description: string;
}

export interface LocalProviderPreset {
  id: string;
  name: string;
  baseUrl: string;
  suggestedModels: string[];
  priceSummary: string;
}

export function deepseekModelLabel(baseUrl: string, selection: string): string {
  if (selection !== "deepseek-chat" && selection !== "deepseek-reasoner") return selection;
  let endpoint: URL;
  try { endpoint = new URL(baseUrl); } catch { return selection; }
  if (endpoint.origin === "https://api.deepseek.com" && !endpoint.username && !endpoint.password &&
      !endpoint.search && !endpoint.hash && ["", "/v1"].includes(endpoint.pathname.replace(/\/+$/, ""))) {
    return selection === "deepseek-chat" ? "deepseek-flash（非思考）" : "deepseek-flash（思考）";
  }
  return selection;
}

export const DEEPSEEK_MODEL_VERSIONS: ModelVersionSpec[] = [
  {
    id: "deepseek-flash",
    name: "DeepSeek V4.1 Flash",
    description: "速度快、成本极低，适合日常多源网页、赛事与论文摘要编译。"
  },
  {
    id: "deepseek-v4-pro",
    name: "DeepSeek V4 Pro",
    description: "1.6T MoE 旗舰模型，适合长篇学术论文版本对比与复杂工程指标提炼。"
  },
  {
    id: "deepseek-reasoner",
    name: "DeepSeek Reasoner",
    description: "在 DeepSeek 官方接口使用 deepseek-flash 的思考模式。"
  }
];

export const GOOGLE_GEMINI_MODEL_VERSIONS: ModelVersionSpec[] = [
  {
    id: "gemini-3.5-flash-lite",
    name: "Gemini 3.5 Flash-Lite",
    description: "轻量高速，适合日常高频定时追踪与低成本中英文文章整理。"
  },
  {
    id: "gemini-3.8-flash",
    name: "Gemini 3.8 Flash",
    description: "兼顾响应速度与多语言文本概括质量。"
  },
  {
    id: "gemini-4-hydrogen",
    name: "Gemini 4 Hydrogen",
    description: "新一代 Gemini 4 架构高吞吐模型，跨语种编译与代码仓分析表现均衡。"
  },
  {
    id: "gemini-3.1-pro",
    name: "Gemini 3.1 Pro",
    description: "经典 Pro 级严谨推理，擅长从长篇 PDF 与多源公告中准确比对细节。"
  },
  {
    id: "gemini-4-neon",
    name: "Gemini 4 Neon",
    description: "面向高质量科研分析与多步推理的前沿模型。"
  },
  {
    id: "gemini-4-carbon",
    name: "Gemini 4 Carbon",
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

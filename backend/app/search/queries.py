import re

from app.schemas import RegionScope


# Replace the longest complete technical terms first. Unknown Chinese characters
# are retained only in the original query, while already present Latin terms survive.
TECHNICAL_TERMS = {
    "检索增强生成": "retrieval augmented generation",
    "检索增强": "retrieval augmented",
    "图像分割": "image segmentation",
    "图像识别": "image recognition",
    "目标检测": "object detection",
    "语音识别": "speech recognition",
    "语音合成": "text to speech",
    "语音转写": "speech transcription",
    "语音": "speech",
    "知识图谱": "knowledge graph",
    "知识库": "knowledge base",
    "信息抽取": "information extraction",
    "向量检索": "vector search",
    "向量数据库": "vector database",
    "文档理解": "document understanding",
    "文档解析": "document parsing",
    "文档": "document",
    "表格": "table",
    "机器学习": "machine learning",
    "强化学习": "reinforcement learning",
    "计算机视觉": "computer vision",
    "自然语言处理": "natural language processing",
    "大语言模型": "large language model",
    "大模型": "LLM",
    "多模态": "multimodal",
    "智能体": "agent",
    "工作流": "workflow",
    "自动化": "automation",
    "制造业": "manufacturing",
    "异常检测": "anomaly detection",
    "可解释性": "interpretability",
    "评测": "evaluation",
    "问答": "question answering",
    "核验": "verification",
    "对账": "reconciliation",
    "开源": "open source",
    "论文": "paper",
    "获奖": "winner",
    "赛事": "competition",
    "比赛": "competition",
    "爬虫": "web crawler",
    "中文": "Chinese",
    "工具调用": "tool calling",
    "模型上下文协议": "model context protocol",
}
HAN = re.compile(r"[\u3400-\u9fff\U00020000-\U000323af]")
PHRASES = re.compile("|".join(map(re.escape, sorted(TECHNICAL_TERMS, key=len, reverse=True))))
LATIN_TERMS = re.compile(r"[A-Za-z](?:\+\+|#)|[A-Za-z0-9]+(?:[.+_#-][A-Za-z0-9+#]+)*")


def expand_queries(query: str, region: RegionScope) -> list[str]:
    if region == "cn" or not HAN.search(query):
        return [query]
    translated = PHRASES.sub(lambda match: f" {TECHNICAL_TERMS[match[0]]} ", query)
    tokens = LATIN_TERMS.findall(translated)
    unique = dict.fromkeys(token.casefold() for token in tokens)
    # Preserve people's casing for acronyms while removing repeated translated words.
    casing = {token.casefold(): token for token in reversed(tokens)}
    english = " ".join(casing[key] for key in unique)
    return [query, english] if english and english.casefold() != query.casefold() else [query]

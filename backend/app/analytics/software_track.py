import re
from typing import Literal, TypeAlias
from unicodedata import normalize


SoftwareTrack: TypeAlias = Literal["software", "other", "unknown"]

SOFTWARE = re.compile(
    r"软件|算法|人工智能|机器学习|深度学习|大模型|神经网络|计算机视觉|图像识别|目标检测|"
    r"自然语言处理|语音识别|机器人|视觉导航|自动驾驶|数据(?:分析|可视化|工程|处理)|"
    r"数字孪生|数字信号|云计算|区块链|物联网|嵌入式|自动控制|遥感|虚拟现实|增强现实|"
    r"(?<![a-z0-9])(?:software|app|api|ai|llm|nlp|slam|robotics|machine learning|computer vision|"
    r"deep learning|digital twin|cloud computing|data engineering|web application|embedded system|"
    r"blockchain|javascript|typescript|python|hackathon)(?![a-z0-9])",
    re.I,
)
OTHER = re.compile(
    r"农业种植|种植技术|水产养殖|渔场|苗木|育种|种质|土壤|肥料|调理材料|化工|"
    r"有机硅|矿物型|电池(?:正极|负极|材料)|活性物质|新民居|古建筑|建筑材料|文创|非遗|"
    r"服装设计|手工艺|传统工艺|食品加工|临床治疗|药物制剂|"
    r"\b(?:soil conditioner|crop breeding|fertili[sz]er|chemical synthesis|construction material)\b",
    re.I,
)
DIGITAL = re.compile(r"智能(?:监测|识别|调度|巡检|控制|预警|辅助|终端)|自动化控制|三维重建|信息系统|管理系统|信息平台|计算芯片")


def classify_software(title: str, *context: str) -> SoftwareTrack:
    work = normalize("NFKC", title)
    if SOFTWARE.search(work) or DIGITAL.search(work):
        return "software"
    if OTHER.search(work):
        return "other"
    details = normalize("NFKC", " ".join(context))
    if SOFTWARE.search(details) or DIGITAL.search(details):
        return "software"
    return "other" if OTHER.search(details) else "unknown"

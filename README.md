# ProofVault · 证源库（0.1 试用版）

**当前版本为 0.1 试用版。** 正式版本及对外发版计划以项目作者明确确认后的公告为准。

ProofVault 是一个原生 macOS 科技情报工作台。它定时采集 GitHub、Devpost、arXiv 等公开科技、赛事和开源来源，原子保存原文快照并将指标关联到出处。每日生成可逐项对账的结构化日报，支持导出 Markdown 或 ZIP。

## 实机界面

以下截图使用公开版 v1.1.2 的源码和本机保存的公开来源快照，禁用自动调度。没有兼容 Mac 的评审可直接浏览。

### 每日内容

日报展示历史日期、结构化指标和多条原始来源。联网时可刷新，已有日报可从本地打开并导出。

![ProofVault 每日内容、开源项目指标和多条来源链接](docs/screenshots/daily-digest.png)

### 深度对账台

在「更多分类与工具 → 历史全库检索与对账台」搜索项目。对账单显示抓取时的 HTTP 状态，点「查看本地原始快照全文」可离线回查。

![ProofVault 深度对账台显示 200 OK、本地快照已存及原文回查入口](docs/screenshots/source-ledger.png)

## 试用与归档

Apple Silicon Mac（macOS 13+）可按下方步骤自行构建 `0.1` 试用版。试用版暂停跟随 GitHub 公共更新通道。

[GitHub 预发布记录](https://github.com/suiyisuixing/ProofVault/releases)保留历次构建标签、安装包和 SHA-256 校验清单，便于查阅与复核。归档中的安装包保留各自原构建编号。应用此前采用 ad-hoc 签名，安装包未经 Apple 公证。

## 从源码核验

在 macOS 或 Linux 的终端运行。Windows 请在 WSL2 的 Linux 发行版内克隆并运行，因为后端依赖 POSIX 文件锁。使用 Python 3.13，确保 `python3` 指向该版本；构建前端使用 Node.js 26 和 pnpm 11。测试使用本地夹具，无需配置模型凭据。

```bash
git clone https://github.com/suiyisuixing/ProofVault.git
cd ProofVault
python3 -m venv backend/.venv
backend/.venv/bin/pip install -r backend/requirements.txt
(cd backend && .venv/bin/python -m pytest -q)
(cd frontend && pnpm install --frozen-lockfile && pnpm run build)
```

如需构建原生 macOS 试用版，请在 Apple Silicon Mac 上安装 Xcode 命令行工具，并在上面的步骤之后执行。

```bash
backend/.venv/bin/pip install -r backend/requirements-build.txt
PROOFVAULT_VERSION=0.1 ./desktop/build_release.sh
PROOFVAULT_VERSION=0.1 backend/.venv/bin/python desktop/verify_release.py
```

构建结果为 `release/local-preview/ProofVault.app`。

## MCP Server & LangGraph Snapshot-Grounded Agent (`mcp_agent/`)

从仓库根目录运行。沿用 Python 3.13，并将 `PROOFVAULT_DATA_DIR` 设为待核验的 ProofVault 数据目录，其中已有 `proofvault.db` 和 `snapshots/`。

```bash
backend/.venv/bin/pip install -r mcp_agent/requirements.txt
export PROOFVAULT_DATA_DIR=/path/to/vault
backend/.venv/bin/python -m mcp_agent.mcp_server --freeze-snapshots
backend/.venv/bin/python -m mcp_agent.mcp_server
backend/.venv/bin/python -m pytest mcp_agent/test_mcp_langgraph.py -q
```

首次封存前先核对快照来源。封存命令记录文件原始字节的 SHA-256，并拒绝覆盖已有基线。stdio 服务的三个工具只读。后续变化的快照需要人工复核，基线本身需保存在可信位置。

```python
from mcp_agent.langgraph_workflow import build_graph

result = build_graph().invoke({
    "keyword": "Project name",
    "claims": [{"item_id": "stored-project-id", "text": "42 stars"}],
})
print(result["status"], result["briefing"])
```

每次运行经过意图解析、工具调用、来源检查以及一个终点。所有显式声明都有同条目原文及匹配哈希时才输出引用。原句无法匹配、出现孤儿数字或基线不符时转 `NEEDS_HUMAN_REVIEW`。匹配采用字面文本和数值边界，语义仍需人工判断。需要模型辅助搜索时可传入 `build_graph(openai_search_model(base_url, api_key, model))`。该模型只改写搜索词，声明和引用由本地流程核验。

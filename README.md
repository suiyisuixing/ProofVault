# ProofVault · 证源库

**v1.2.0** · 从获奖名单定位公开代码、核实归属和赛后迭代，输出可回查原文的技术尽调报告。

[原生 Windows 快速启动（免 WSL2）](docs/WINDOWS_QUICKSTART.md) · [Windows AI 一键代装提示词](docs/WINDOWS_QUICKSTART.md#给-windows-用户的-ai-一键代装提示词) · [macOS 下载与校验](https://github.com/suiyisuixing/ProofVault/releases/tag/v1.2.0)

## 快速启动

### Windows 10/11

安装 Python 3.11–3.13 和 Node.js，然后在仓库根目录用 PowerShell 启动。脚本创建虚拟环境、构建前端并打开本机界面。

```powershell
.\scripts\windows\setup_and_run.ps1
```

核心功能直接运行于 Windows，无需 WSL2 或 Docker。可选的模型功能使用你在本机设置的 API Key。 [完整 Windows 指南](docs/WINDOWS_QUICKSTART.md)

### macOS Apple Silicon

macOS 13 或更新版本的 Apple Silicon Mac 可在 Release 页面下载安装包，并使用同页校验文件核对 SHA-256。 [v1.2.0 Release](https://github.com/suiyisuixing/ProofVault/releases/tag/v1.2.0)

## 从名单到尽调

1. 粘贴作品名单，或导入 Excel、CSV 和带文本的 PDF。结果保留作品对应的行号、页码和原始名单哈希。
2. 逐项查看正式奖项、代码仓库归属、公开开发活动和缺失证据。结论区分已确认、仅赛前活动、缺少获奖日期以及待核验。
3. 展开本地冻结证据，从出处核对原因。单项目和批量结果均可导出为独立 HTML，导出不携带私人笔记或 API Key。

## 界面实拍

![ProofVault 首页，展示项目与名单穿透尽调，以及 Project Blackbox 的真实获奖与代码证据](docs/screenshots/v1.2.0-workbench.png)

**项目与名单穿透尽调。** 在隔离库展开 Project Blackbox 的公开证据，查看官方奖项、团队公开仓库、赛后提交和投研信号。

![ProofVault 名单穿透核验总表，显示软件目标、仓库归属和赛后活动统计](docs/screenshots/v1.2.0-batch.png)

**名单穿透核验总表。** 2026 年 12 月 11 日实测核验了第 14 届中国大学生计算机设计大赛的 18 个软件或 AI 获奖作品。本轮确认归属的公开仓库为 0 个，其中 13 个未找到公开仓库，5 个候选待核验。

![中文信源面板显示公开订阅采集状态及真实的中文科技文章和官方赛事公告](docs/screenshots/v1.2.0-chinese-sources.png)

**中文信源。** 隔离库从 6 个公开订阅源采集了 25 条中文文章，并保存了 1 条官方赛事公告。采集结果允许按类别浏览和离线回查。

## 信源与数据

- 官方名单、中文科技及创投订阅源、公开微信公众号文章由本机采集。公开订阅地址可在内容偏好中编辑；符合条件的动态页面可使用 Crawl4AI。
- [中文信源指南](docs/CHINESE_SOURCES.md)说明公开文章尽调、哈希快照和可选的本地兼容接口。
- 数据保存在本机，服务默认只监听 `127.0.0.1`。离线报告可阅读冻结摘要和 SHA-256。打开原始网页链接需要联网。

## 开发与检查

后端在 `backend/` 运行 `python -m pytest -q`。前端在 `frontend/` 运行 `pnpm test` 和 `pnpm run build`。 GitHub Actions 分别在原生 Windows 和 macOS 运行跨版本检查。 [CI 运行记录](https://github.com/suiyisuixing/ProofVault/actions/workflows/ci.yml)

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

## 发布版证据样本

公开包附带 Project Blackbox 的可分享证据摘录。摘录保留官方来源、采集时间、关联链接与提交标识，原始响应和可分发摘录的 SHA-256 分别记账。 [公开证据清单](backend/app/workspace/example_evidence/PUBLIC_SOURCE_MANIFEST.json)

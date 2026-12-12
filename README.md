# ProofVault · 证源库

**v1.2.1** · 从获奖名单定位公开代码、核实归属和赛后迭代，输出可回查原文的技术尽调报告。

[原生 Windows 快速启动（免 WSL2）](docs/WINDOWS_QUICKSTART.md) · [Windows AI 一键代装提示词](docs/WINDOWS_QUICKSTART.md#给-windows-用户的-ai-一键代装提示词) · [macOS 下载与校验](https://github.com/suiyisuixing/ProofVault/releases/tag/v1.2.1)

## 从获奖名单到公开代码

启动后进入「项目与名单穿透尽调」。粘贴作品名或链接，也可以导入 Excel、CSV 和带文本的 PDF。每行分别核对奖项、仓库归属和赛后开发记录。同一个仓库只计一次，失败的行可以单独重试。

![三项获奖作品的批量核验结果](docs/screenshots/v1.2.1-batch.png)

2026 年 12 月 12 日，从 DataHub 黑客松的获奖名单选取三个作品。三项奖级都与公开来源匹配，两个仓库有双向链接支持归属。样本用于说明证据差异，不能据此推算整场比赛的比例。

| 作品 | 可复核的结论 |
| --- | --- |
| Project Blackbox | 9 月 10 日公布结果，11 月 27 日有提交。近 90 天只有一周有提交，尚不足以判为持续维护。 |
| ContextSeal | 默认分支最近一次可见提交和发版均在 8 月 9 日。后续是否继续开发仍需跟踪。 |
| Paracelsus | 奖项可确认，候选仓库的归属仍需人工核实。 |

[下载示例 CSV](docs/examples/DataHub-获奖作品抽样.csv) · [查看赛事、作品与仓库来源](docs/examples/SOURCES.md)

## 单项目核验

![Project Blackbox 的奖项和赛后活动](docs/screenshots/v1.2.1-workbench.png)

点击「证据」查看声明、原始出处和本地快照。单项与批量均可导出 HTML 简报。私人笔记只有在明确勾选后才会写入 Markdown 底稿。

## 中文信源

![投研视图中的资讯卡片](docs/screenshots/v1.2.1-chinese-sources.png)

在「盯盘与异动」中打开「投研研究」。本次从 Gitee 官方博客和 InfoQ 采入 25 条公开资讯。资讯卡展示来源、发布时间、收录时间和原文。发现仓库链接后，仍需核实它与项目的关系。

以上截图来自使用隔离数据目录的本机浏览器界面，展示采集当天保存的结果。网页、仓库和复核结论会随时间变化。

## 快速启动

### Windows 10/11

安装 Python 3.11–3.13 和 Node.js，然后在仓库根目录用 PowerShell 启动。脚本创建虚拟环境、构建前端并打开本机界面。

```powershell
.\scripts\windows\setup_and_run.ps1
```

核心功能直接运行于 Windows，无需 WSL2 或 Docker。可选的模型功能使用你在本机设置的 API Key。 [完整 Windows 指南](docs/WINDOWS_QUICKSTART.md)

### macOS Apple Silicon

macOS 13 或更新版本的 Apple Silicon Mac 可在 Release 页面下载安装包，并使用同页校验文件核对 SHA-256。 [v1.2.1 Release](https://github.com/suiyisuixing/ProofVault/releases/tag/v1.2.1)

应用采用本地 ad hoc 签名，未使用 Apple Developer ID 签名，未做 Apple 公证。请从本仓库下载并核对校验值。系统可能限制直接启动。

## 信源与数据

- 官方名单、中文科技及创投订阅源、公开微信公众号文章由本机采集。公开订阅地址可在内容偏好中编辑；符合条件的动态页面可使用 Crawl4AI。
- [中文信源指南](docs/CHINESE_SOURCES.md)说明公开文章尽调、哈希快照和可选的本地兼容接口。
- 数据保存在本机，服务默认只监听 `127.0.0.1`。离线报告可阅读冻结摘要和 SHA-256。打开原始网页链接需要联网。

## 开发与检查

后端在 `backend/` 运行 `python -m pytest -q`。前端在 `frontend/` 运行 `pnpm test` 和 `pnpm run build`。 GitHub Actions 分别在原生 Windows 和 macOS 运行跨版本检查。 [CI 运行记录](https://github.com/suiyisuixing/ProofVault/actions/workflows/ci.yml)

macOS 打包需要 arm64 Python 3.13、Xcode 命令行工具和前端依赖。请在仓库根目录执行。

```bash
python3.13 -m venv backend/.venv
backend/.venv/bin/python -m pip install -r backend/requirements.txt -r backend/requirements-build.txt
(cd frontend && pnpm install --frozen-lockfile)
./desktop/build_release.sh
backend/.venv/bin/python desktop/verify_release.py
backend/.venv/bin/python desktop/verify_native_session.py "$PWD/release/ProofVault.app"
```

验收使用临时数据目录。磁盘映像校验需要只读挂载，原生启动验收需要已登录的图形桌面。构建清单记录源代码指纹、Git 提交、构建 ID 和关键文件的 SHA-256，可与健康接口及本机设置页交叉核对。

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

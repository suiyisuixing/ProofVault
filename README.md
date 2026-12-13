# ProofVault · 证源库

v0.1 正式版 · 每天从线索发现流浏览论文、获奖作品和开源项目。遇到值得跟进的线索，可以回查原文、核验项目或加入盯盘池。

[原生 Windows 快速启动（免 WSL2）](docs/WINDOWS_QUICKSTART.md) · [Windows AI 一键代装提示词](docs/WINDOWS_QUICKSTART.md#给-windows-用户的-ai-一键代装提示词) · [macOS 下载与校验](https://github.com/suiyisuixing/ProofVault/releases/tag/v0.1)

## 线索发现流

启动后默认打开「线索发现流 → 每日内容」。[首次启动界面](docs/screenshots/start.png)可选「采集今日线索」、查看 Project Blackbox 范例或导入名单。已有归档时，点击「更新今日内容」采集公开线索。刷新当前标签页会保留所选视图。按论文、赛事或开源项目筛选，也可以切换国内和海外来源。想查具体主题时，可直接打开「全网与库内搜索」或「GitHub 实时排行榜」。

主分支的 0.1（构建 2003）支持跟随系统切换深浅色。已有外观选择会保留，可在「设置 → 本机连接 → 外观」修改。公开标签 v0.1 的原安装包为构建 2001。

顶部输入框可选择全网搜索、库内搜索或快速尽调。库内搜索只查本机。点击日期旁的侧栏按钮可查看历史归档和多日导出。在日期列表用 ↑ ↓ 移动焦点，按回车打开归档。「更多筛选」包含早期投研和全学科。

| macOS 快捷键 | 操作 |
| --- | --- |
| ⌥⌘F | 聚焦当前页面的搜索框 |
| ⌃⌘S | 显示或隐藏每日内容的归档侧栏 |
| ⌘R | 重新读取本地归档，保留当前筛选和输入。联网采集请点「更新今日内容」 |
| ⌘, | 打开设置 |
| ⌃⌘F | 进入或退出全屏 |

![每日内容，按类型和地区筛选公开线索](docs/screenshots/discovery.png)

图中归档了 14 条公开线索，国内和海外各 7 条。归档日期表示收录时间。比如首条[论文](https://arxiv.org/abs/2612.17347v1)发布于 12 月 10 日，12 月 12 日才收录。

点击标题打开原文，点击「证据」查看本地快照。要核对项目，点击卡片上的「项目尽调」。要长期跟踪，点击「加入盯盘池」。切回线索发现流后可从原来的位置继续阅读。「保存 .md」会导出筛选结果的完整正文，折叠长文不影响导出。

## 项目与名单尽调

粘贴作品名或链接，也可以导入 Excel、CSV 和带文本的 PDF。在单项目和批量之间切换时，当前工作区保留输入草稿和选中的文件。离开尽调页前请保存笔记。每行分别核对奖项、仓库归属和赛后开发记录。同一个仓库只计一次，失败的行可以单独重试。

![三项获奖作品的批量核验结果](docs/screenshots/batch.png)

2026 年 12 月 12 日，从 DataHub 黑客松的获奖名单选取三个作品。三项奖级都与公开来源匹配，两个仓库有双向链接支持归属。样本用于说明证据差异，不能据此推算整场比赛的比例。

| 作品 | 可复核的结论 |
| --- | --- |
| Project Blackbox | 9 月 10 日公布结果，11 月 27 日有提交。近 90 天只有一周有提交，尚不足以判为持续维护。 |
| ContextSeal | 默认分支最近一次可见提交和发版均在 8 月 9 日。后续是否继续开发仍需跟踪。 |
| Paracelsus | 奖项可确认，候选仓库的归属仍需人工核实。 |

[下载示例 CSV](docs/examples/DataHub-获奖作品抽样.csv) · [查看赛事、作品与仓库来源](docs/examples/SOURCES.md)

### 单项目核验

![Project Blackbox 的奖项和赛后活动](docs/screenshots/workbench.png)

点击「证据」查看声明、原始出处和本地快照。单项与批量均可导出 HTML 简报。私人笔记只有在明确勾选后才会写入 Markdown 底稿。

## 盯盘与异动

![投研视图中的资讯卡片](docs/screenshots/chinese-sources.png)

在「盯盘与异动台」查看已关注的项目。切换到「投研研究」可按来源、时间和证据完整度筛选。本次从 Gitee 官方博客和 InfoQ 采入 25 条公开资讯。资讯卡展示来源、发布时间、收录时间和原文。发现仓库链接后，仍需核实它与项目的关系。

发现流、批量核验和投研截图保留了 2026 年 12 月 12 日隔离采集的历史样本。首次启动、单项目和[证据核对](docs/screenshots/evidence.png)截图来自构建 2003 的隔离环境，单项目使用内置历史快照。网页、仓库和复核结论会随时间变化。

## 快速启动

### Windows 10/11

安装 Python 3.11–3.13 和 Node.js，然后在仓库根目录用 PowerShell 启动。脚本创建虚拟环境、构建前端并打开本机界面。

```powershell
.\scripts\windows\setup_and_run.ps1
```

核心功能直接运行于 Windows，无需 WSL2 或 Docker。可选的模型功能使用你在本机设置的 API Key。 [完整 Windows 指南](docs/WINDOWS_QUICKSTART.md)

### macOS Apple Silicon

macOS 13 或更新版本的 Apple Silicon Mac 可在 Release 页面下载安装包，并使用同页校验文件核对 SHA-256。 [v0.1 Release](https://github.com/suiyisuixing/ProofVault/releases/tag/v0.1)

应用采用本地 ad hoc 签名，未使用 Apple Developer ID 签名，未做 Apple 公证。请从本仓库下载并核对校验值。系统可能限制直接启动。

从早期 1.x 版本或本地试用版切换时，请先退出旧应用，再用本页的 DMG 替换「应用程序」中的 ProofVault。旧版无法识别两段式标签。保留原数据目录，安装后打开「设置 → GitHub 自动更新」，核对当前版本为 v0.1。新安装直接使用正式版。

## 本机访问和更新

应用启动时使用一次性凭据建立写入会话。请从 macOS 应用或 Windows 启动脚本打开，手动输入端口地址仅可浏览。原始 API 的写操作需要会话请求头。请勿分享启动链接。此限制无法防止已能读取当前用户文件或进程内存的软件访问本地数据。

更换模型接口的协议、主机或端口会清除对应的旧密钥。若需使用新地址，请重新填写密钥。仅官方仓库支持自动更新。其他仓库只能手动检查和下载，请独立核实来源。

## 信源与数据

- 官方名单、中文科技及创投订阅源、公开微信公众号文章由本机采集。公开订阅地址可在内容偏好中编辑。符合条件的动态页面可使用 Crawl4AI。
- [中文信源指南](docs/CHINESE_SOURCES.md)说明公开文章尽调、哈希快照和可选的本地兼容接口。
- 数据保存在本机，服务默认只监听 `127.0.0.1`。离线报告可阅读冻结摘要和 SHA-256。打开原始网页链接需要联网。

## 开发与检查

后端在 `backend/` 运行 `python -m pytest -q`。前端在 `frontend/` 运行 `pnpm test` 和 `pnpm run build`。 GitHub Actions 分别在原生 Windows 和 macOS 运行跨版本检查。 [CI 运行记录](https://github.com/suiyisuixing/ProofVault/actions/workflows/ci.yml)

正式版使用 `v0.1` 标签，npm 包版本为 `0.1.0`。macOS 的内部构建号和安装收据单独递增。默认构建通道为 `stable`，只有显式设置 `PROOFVAULT_RELEASE_CHANNEL=trial` 才构建本地试用包。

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

每次运行经过意图解析、工具调用、来源检查以及一个终点。所有显式声明都有同条目原文及匹配哈希时才输出引用。原句无法匹配、出现孤儿数字或基线不符时转 `NEEDS_HUMAN_REVIEW`。指标声明复用项目核验规则检查主体和上下文，数字支持标准千分位写法。其他文本仍按原文匹配，需要人工判断语义。需要模型辅助搜索时可传入 `build_graph(openai_search_model(base_url, api_key, model))`。该模型只改写搜索词，声明和引用由本地流程核验。

## 发布版证据样本

公开包附带 Project Blackbox 的可分享证据摘录。摘录保留官方来源、采集时间、关联链接与提交标识，原始响应和可分发摘录的 SHA-256 分别记账。 [公开证据清单](backend/app/workspace/example_evidence/PUBLIC_SOURCE_MANIFEST.json)

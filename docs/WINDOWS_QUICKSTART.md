# ProofVault 原生 Windows 快速开始

ProofVault 在 Windows 10/11 上以本机浏览器界面运行。后端监听 `127.0.0.1`，源码版不需要 WSL2、Docker、管理员权限或远程账号。AI 功能由使用者在本机填写自己的 API Key。公开信源、手工浏览和本地归档可独立使用。

## 安装并启动

1. 安装 [Python 3.11–3.13](https://www.python.org/downloads/windows/) 和 [Node.js](https://nodejs.org/en/download/)。Node.js 20–26 可兼容，当前新装建议使用仍获安全维护的 LTS 版本。Python 安装程序可保留 `py.exe` 启动器。Node.js 安装应包含 npm。
2. 克隆仓库或解压源码，进入能访问 `backend/`、`frontend/` 和 `scripts/` 的仓库根目录，打开 Windows PowerShell。
3. 运行下面的命令。脚本复用有效的原生 Python 环境，首次运行会创建 `backend/.venv`，安装依赖、编译前端并启动本机服务。浏览器会打开「设置」的模型与 API 页面。

```powershell
.\scripts\windows\setup_and_run.ps1
```

若当前 PowerShell 默认限制本地脚本，在确认仓库来源后，可以在新进程内使用 `RemoteSigned`。命令不改变全局策略，签名或下载标记仍按系统策略校验。

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\windows\setup_and_run.ps1
```

程序的默认入口是 [本机 ProofVault](http://127.0.0.1:18765/?settings=api)。在自己的浏览器窗口填写模型地址、模型名和 API Key，然后保存。界面会对已保存的 Key 脱敏显示。停止服务时在启动窗口按 `Ctrl+C`。

## 可选设置

| 需求 | 原生 Windows 命令 |
| --- | --- |
| 默认端口已被占用 | `.\scripts\windows\setup_and_run.ps1 -Port 18766` |
| 选择某个已安装的 Python | `.\scripts\windows\setup_and_run.ps1 -Python "C:\Path With Spaces\python.exe"` |
| 安装 Crawl4AI 和 Chromium | `.\scripts\windows\setup_and_run.ps1 -InstallRenderer` |
| 只在终端显示地址 | `.\scripts\windows\setup_and_run.ps1 -NoBrowser` |

首次运行默认将数据放入 `%LOCALAPPDATA%\ProofVault`。已有旧版 `%USERPROFILE%\.proofvault` 时兼容读取该目录。`PROOFVAULT_DATA_DIR` 可指定当前 PowerShell 进程使用的其他本机数据目录。迁移前请关闭服务并备份原有资料。Windows 文件访问依赖用户配置目录的访问控制列表，资料和 API Key 不应放入公开共享目录，也不应提交到 Git。

## 中文竞赛尽调与可选信源

在「一键项目尽调台」输入中文作品全名。匹配到包含作品名和奖级的官方证据后，卡片会显示「正式获奖」或「拟授奖公示」。在「原文与本地快照」可以查看 PDF 页码、表格工作表或 Word 表号和行号，并保存带 SHA-256 的原始文件供离线核对。「候选待核实关联」中的代码仓和演示需要进一步核对团队、学校或官方互链。

普通赛事页面、公开接口和 PDF、Excel、Word 名单默认走轻量抓取，名单解析依赖随核心后端安装。遇到符合条件的公开动态页面才会使用 Crawl4AI。缺少 Crawl4AI 或 Chromium 时，可在「投研研究」查看该来源的离线状态并继续使用其他来源。

WeWe-RSS 是可选的独立服务，通过本机环回地址提供公众号线索。默认连接 `http://127.0.0.1:4000`，改端口时可在当前 PowerShell 设置 `WEWE_RSS_BASE_URL` 后重启 ProofVault。服务离线或等待扫码时，赛事直采、尽调和盯盘照常可用。直接可读的公开 RSS 订阅可通过 `WEWE_RSS_FEED_URLS` 接入，多个链接用逗号分隔。 [WeWe-RSS 启停及订阅说明](../deploy/wewe-rss/README.md)

关闭浏览器窗口后，只要 PowerShell 中的 ProofVault 服务仍在运行，定时采集和盯盘就会继续。退出服务或关机后，下次启动会补跑已启用规则错过的最近一期，并复测到期的盯盘项目。运行中的任务与启动补跑共用任务记录，补跑失败会保留已有观测。

## 给 Windows 用户的 AI 一键代装提示词

将下面这段提示词复制到 Windows 上的 Codex、Cursor、Claude Code 或 GitHub Copilot，由能操作本地终端的代理执行。

```text
请在我当前打开的 ProofVault 源码目录，用原生 Windows PowerShell 安装并启动项目。先确认当前路径含 backend、frontend、scripts/windows/setup_and_run.ps1，核对 py.exe 或 python.exe 提供 Python 3.11–3.13，并检查 Node.js 20 或更新版本及 npm。若缺少解释器，请用官网来源在当前账户安装合适版本；如系统提出必须由我确认的安装或许可对话框，请指出它所在的窗口。

在仓库根目录运行 scripts/windows/setup_and_run.ps1，等待本机健康检查和浏览器启动成功。如果 18765 端口已被使用，选择另一个空闲端口并通过 -Port 传入，不终止正在占用端口的程序。保留已有的 settings.json、数据库、归档和快照，不操作和上传任何本机密钥或资料。

用本机 /api/v1/health 与首页各验证一次运行状态。最后把浏览器停在设置的模型与 API 页面，让我本人填入自己的 API Key。整个服务只监听 127.0.0.1；不安装 WSL2，不部署公网，不提交或推送 Git。
```

## 常见运行问题

- `py` 或 `node` 安装后仍找不到时，重新打开 PowerShell。如有多个 Python，用上表的 `-Python` 指定实际可执行文件。
- 从另一个操作系统复制的 `backend/.venv` 无法复用。把这个虚拟环境移到旁边再启动，数据目录可以继续使用。
- 使用当前开发树排查兼容性时，可在 `backend/` 执行 `python -m pytest -q`，在 `frontend/` 运行 `pnpm test` 和 `pnpm run build`。PowerShell 脚本的 `-SmokeTest -NoBrowser` 会检查前端、竞赛及可选信源状态和盯盘接口，随后停止该次进程。请指定独立的 `PROOFVAULT_DATA_DIR` 保存实测记录。

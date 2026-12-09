# ProofVault · 证源库

ProofVault 是面向科技项目和竞赛情报的原生 macOS 工作台。它收集国内外公开来源，保存可复核的原文证据，并以 Markdown 或 ZIP 导出每日归档。

## 安装与更新

在 Apple Silicon Mac（macOS 13 或更新版本）上，从 [GitHub Releases](https://github.com/suiyisuixing/ProofVault/releases/latest) 下载 `.dmg` 或 `.pkg`。设置中的「GitHub 自动更新」默认使用本仓库。检查和下载公开更新无需 GitHub Token，自动检查与后台预下载可单独开启。

本版 App 使用 ad-hoc 签名。安装包未经 Apple 公证，macOS 可能要求用户在系统界面确认。

## 从源码构建

使用 Node.js 22、pnpm 9 和 arm64 Python 3.13。在仓库根目录执行以下命令。

```bash
(cd frontend && pnpm install --frozen-lockfile && pnpm run build)
python3.13 -m venv backend/.venv
backend/.venv/bin/python -m pip install -r backend/requirements.txt -r backend/requirements-build.txt
(cd backend && .venv/bin/python -m pytest -q)
./desktop/build_release.sh
./backend/.venv/bin/python desktop/verify_release.py
```

具备本仓库发布权限的维护者可从干净的已提交源码运行 `./desktop/publish_github_release.sh 1.0.1`。脚本会审计源码，执行全量测试及安装包验收，并发布对应版本的安装包和 SHA-256 清单。

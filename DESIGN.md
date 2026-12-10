# ProofVault（证源库）· Design System (DESIGN.md)

## 1. Visual Identity & Core Thesis

**`ProofVault · 证源库`** centers its primary experience on **serene, symbol-free editorial reading (`每日内容` Daily Content)** while keeping deep technical tools neatly tucked into a secondary navigation row:
- **Daily Content Editorial Stream (`每日内容` · Primary Default Screen)**: Displays each day's generated `.md` document as clean, well-spaced mini-article cards—free of raw Markdown markup symbols—with clickable titles, fluent prose paragraphs, concise key verified figures (`tabular-nums`), clickable source/PDF/repository link pills, and a single inline collapsible run/crawl audit footer (collapsed by default).
- **Per-Section Dedicated Streams (`论文迭代` · `比赛获奖` · `GitHub 开源`)**: Secondary tabs on the classification row, each with its own fixed section Update button (with optional confirmation prompt configurable in Settings).
- **Advanced Precision Views (`更多功能`: `GitHub 实时榜` · `对账台` · `档案册`)**: Accessible from the secondary row without cluttering the daily reading experience.

## 2. Multi-Theme Semantic Color Architecture

All components bind strictly to `--pv-*` CSS custom properties rather than hardcoded hex classes, guaranteeing `>= 4.5:1` text contrast across four user-switchable themes:

| Theme ID | Display Name | Ground (`--pv-bg`) | Surface (`--pv-surface`) | Primary Accent (`--pv-primary`) | Character |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `daylight-archival` | 日光宣纸 · 真源绿 | `#F5F2EB` | `#FFFFFF` | `#14532D` | Warm mineral paper & deep forest ink for daytime reading |
| `obsidian-cobalt` | 曜石电光 · 证猎蓝 | `#09090B` | `#131318` | `#2563EB` | Crisp titanium obsidian & electric cobalt for rapid verification |
| `abyssal-emerald` | 深海声呐 · 极光青 | `#0B1018` | `#131C2B` | `#10B981` | Deep slate & emerald telemetry for low-light dual-monitor stations |
| `nordic-cobalt` | 晨雾岩白 · 皇家蓝 | `#F3F5F9` | `#FFFFFF` | `#1D4ED8` | Cool daylight slate & royal blue aligned with macOS Aqua light |

Semantic status roles across all palettes:
- **Award Seal (`--pv-award-*`)**: Warm gold/amber tint highlighting verified competition tiers.
- **Verified & Post-Award Active (`--pv-verified-*`)**: Forest/signal green confirming `HTTP 200 OK` links and active post-competition commits.
- **Post-Award Stale Warning (`--pv-stale-*`)**: Muted crimson flagging repositories abandoned after winning an award.

## 3. Typography & Numeric Discipline

- **UI & Editorial Prose**: macOS native system stack (`-apple-system`, `SF Pro Text`, `PingFang SC`), scaled cleanly across `12px` (`text-xs` metadata/controls), `14px` (`text-sm` summaries & list titles), `18px` (`text-lg` folio titles), `20px` (`text-xl` metric readouts), and `24px` (`text-2xl` primary audit subject).
- **Telemetry & Provenance Data**: `SF Mono` / `ui-monospace` with mandatory `font-variant-numeric: tabular-nums` on all star counts, deltas, HTTP status codes, timestamps, Cron expressions, and citation indices.

## 4. Elevation, Iconography & Surface Discipline

- **Single Elevation Rule**: Surfaces separate via `1px solid var(--pv-border)` structural hairlines; cards never combine borders with wide decorative drop shadows.
- **Authored Vector Iconography**: Uniform `1.75px` stroke inline SVGs (`src/components/Icons.tsx`) plus the custom `ProofVault` macOS squircle mark (`assets/ProofVault.icns`), with zero emoji substitutes.
- **macOS Native Window Integration**: Top header supports `.macos-drag` window dragging and automatic `pl-20` traffic-light inset inside the native `ProofVault.app` shell.

# ProofVault（证源库）· Design System (DESIGN.md)

## 1. Visual Identity & Core Thesis

ProofVault opens on 线索发现流 → 每日内容. The other destinations are 项目与名单尽调 and 盯盘与异动. Keep content types and regions visible. Show the date rail by default only when there are multiple archives on a wide screen. Keep a calendar button for reopening it. Distinguish the latest available archive from today’s collection. Single-project and batch inputs share the same source-linked reports. Batch results start with aggregate counts and a compact table, then disclose the selected row's evidence. The workbench retains the established dense editorial typography and semantic color tokens.

Discovery groups daily reading, search, and the GitHub leaderboard. Use one search box with an explicit scope. Long entries open in place. Preserve the active date, filters, expanded text and reading position during a visit to the workbench. Archive and watchlist views remain readily accessible. Article cards show source and reading information. Only project cards display repository, license and development metrics. Reports distinguish award or publication, first capture, and latest development activity.

## 2. Multi-Theme Semantic Color Architecture

All components bind strictly to `--pv-*` CSS custom properties rather than hardcoded hex classes, targeting `>= 4.5:1` text contrast across four user-switchable themes:

| Theme ID | Display Name | Ground (`--pv-bg`) | Surface (`--pv-surface`) | Primary Accent (`--pv-primary`) | Character |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `daylight-archival` | 日光宣纸 · 真源绿 | `#F3F5F6` | `#FFFFFF` | `#164C43` | Light gray and deep green ink for daytime reading |
| `obsidian-cobalt` | 曜石电光 · 证猎蓝 | `#09090B` | `#131318` | `#2563EB` | Crisp titanium obsidian & electric cobalt for rapid verification |
| `abyssal-emerald` | 深海声呐 · 极光青 | `#0B1018` | `#131C2B` | `#10B981` | Deep slate & emerald telemetry for low-light dual-monitor stations |
| `nordic-cobalt` | 晨雾岩白 · 皇家蓝 | `#F3F5F9` | `#FFFFFF` | `#1D4ED8` | Cool daylight slate & royal blue aligned with macOS Aqua light |

Semantic status roles across all palettes:
- **Award Seal (`--pv-award-*`)**: Warm gold/amber tint highlighting verified competition tiers.
- **Verified & Post-Award Active (`--pv-verified-*`)**: Forest/signal green confirming `HTTP 200 OK` links and active post-competition commits.
- **Post-Award Stale Warning (`--pv-stale-*`)**: Muted crimson indicating that only pre-award commits were observed.

## 3. Typography & Numeric Discipline

- **UI & Editorial Prose**: macOS native system stack (`-apple-system`, `SF Pro Text`, `PingFang SC`), scaled cleanly across `12px` (`text-xs` metadata/controls), `14px` (`text-sm` summaries & list titles), `18px` (`text-lg` folio titles), `20px` (`text-xl` metric readouts), and `24px` (`text-2xl` primary audit subject).
- **Telemetry & Provenance Data**: `SF Mono` / `ui-monospace` with mandatory `font-variant-numeric: tabular-nums` on all star counts, deltas, HTTP status codes, timestamps, Cron expressions, and citation indices.

## 4. Elevation, Iconography & Surface Discipline

- **Single Elevation Rule**: Surfaces separate via `1px solid var(--pv-border)` structural hairlines; cards never combine borders with wide decorative drop shadows.
- **Authored Vector Iconography**: Uniform `1.75px` stroke inline SVGs (`src/components/Icons.tsx`) plus the custom `ProofVault` macOS squircle mark (`assets/ProofVault.icns`), with zero emoji substitutes.
- **macOS Native Window Integration**: Top header supports `.macos-drag` window dragging and automatic `pl-20` traffic-light inset inside the native `ProofVault.app` shell.

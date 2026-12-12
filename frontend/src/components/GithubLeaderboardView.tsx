import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AutoRefreshMinutes,
  GithubLeaderboardItem,
  IntelligenceRecord,
  LeaderboardBoard,
  LeaderboardSource,
  LeaderboardWindow
} from "../types/intelligence";
import { fetchGithubLeaderboard, refreshGithubLeaderboard } from "../services/apiClient";
import { IconExternal, IconGithub, IconRadar, IconShield, IconStar, IconTarget, IconTrendUp } from "./Icons";

interface Props {
  records: IntelligenceRecord[];
  backendOnline: boolean;
  localOnly?: boolean;
  autoRefreshMinutes: AutoRefreshMinutes;
  onChangeAutoRefresh: (minutes: AutoRefreshMinutes) => void;
  onDeepDiveRepo: (repoUrl: string) => Promise<void>;
}

const LANGUAGES = ["", "Python", "TypeScript", "Rust", "Go", "C++"];

export const GithubLeaderboardView: React.FC<Props> = ({
  records,
  backendOnline,
  localOnly = false,
  autoRefreshMinutes,
  onChangeAutoRefresh,
  onDeepDiveRepo
}) => {
  const [board, setBoard] = useState<LeaderboardBoard>("total_stars");
  const [source, setSource] = useState<LeaderboardSource>("live");
  const [windowSpan, setWindowSpan] = useState<LeaderboardWindow>("weekly");
  const [language, setLanguage] = useState<string>("");
  const [error, setError] = useState("");
  const [importingUrl, setImportingUrl] = useState("");
  const requestNumber = useRef(0);
  const [items, setItems] = useState<GithubLeaderboardItem[]>([]);
  const [refreshedAt, setRefreshedAt] = useState<string>("尚未刷新");
  const [loading, setLoading] = useState<boolean>(false);

  // Local fallback leaderboard derived from verified records in DB
  const localDerivedItems = useMemo<GithubLeaderboardItem[]>(() => {
    if (board === "star_growth") return [];
    const withRepos = records.filter(r => Boolean(r.github.url));
    const parsed = withRepos.map(r => {
      const primaryLang = r.github.stack[0]?.split(" ")[0] || "";
      return {
        rank: 0,
        repo: r.github.repo,
        name: r.name,
        url: r.github.url,
        description: r.subtitle || r.summary,
        language: primaryLang,
        license: r.github.license,
        stars: r.github.stars,
        growthStars: 0,
        growthLabel: "缺少所选时段的增长观测",
        forks: r.github.forks,
        lastActivity: r.github.lastCommit,
        inVaultProjectId: r.id,
        sourceUrl: r.github.url
      };
    });
    const langFiltered = language
      ? parsed.filter(p => p.language.toLowerCase().includes(language.toLowerCase()))
      : parsed;
    langFiltered.sort((a, b) => b.stars - a.stars);
    return langFiltered.map((item, idx) => ({ ...item, rank: idx + 1 }));
  }, [records, board, language]);

  const loadBoard = useCallback(async (refresh = false) => {
    const request = ++requestNumber.current;
    setError("");
    setLoading(true);
    try {
      if (!backendOnline) {
        setItems(source === "tracked" ? localDerivedItems : []);
        setRefreshedAt("本地记录");
        return;
      }
      const params = { board, source, window: windowSpan, language };
      const res = refresh
        ? await refreshGithubLeaderboard(params)
        : await fetchGithubLeaderboard(params);
      if (request !== requestNumber.current) return;
      setItems(res.items);
      setRefreshedAt(res.refreshedAt || "尚未刷新");
    } catch (e) {
      if (request !== requestNumber.current) return;
      setError(`榜单读取失败：${e instanceof Error ? e.message : "请重试"}`);
    } finally {
      if (request === requestNumber.current) setLoading(false);
    }
  }, [backendOnline, board, source, windowSpan, language, localDerivedItems]);

  useEffect(() => {
    setItems([]);
    setRefreshedAt("尚未刷新");
    void loadBoard();
    return () => { ++requestNumber.current; };
  }, [loadBoard]);

  useEffect(() => {
    if (!backendOnline || !autoRefreshMinutes) return;
    // The engine refreshes live snapshots. Only reread its cache here.
    const timer = setInterval(() => { void loadBoard(); }, autoRefreshMinutes * 60 * 1000);
    return () => clearInterval(timer);
  }, [autoRefreshMinutes, backendOnline, loadBoard]);

  const importRepo = async (url: string) => {
    setError("");
    setImportingUrl(url);
    try {
      await onDeepDiveRepo(url);
    } catch (e) {
      setError(`入库失败：${e instanceof Error ? e.message : "请重试"}`);
    } finally {
      setImportingUrl("");
    }
  };

  return (
    <div className="flex-1 flex flex-col min-h-0 overflow-hidden bg-[var(--pv-bg)]">
      {/* Top Leaderboard & Cost-Control Console */}
      <div className="px-5 py-3 bg-[var(--pv-bg-elevated)] border-b border-[var(--pv-border)] flex flex-wrap items-center justify-between gap-3 text-xs shrink-0">
        <div className="flex items-center gap-2.5 flex-wrap">
          {/* Board Type Toggle */}
          <div className="flex items-center bg-[var(--pv-surface)] border border-[var(--pv-border)] rounded-lg p-0.5">
            <button
              type="button"
              onClick={() => setBoard("total_stars")}
              className={`px-3 py-1.5 rounded-md font-bold inline-flex items-center gap-1.5 transition-colors ${
                board === "total_stars"
                  ? "bg-[var(--pv-primary)] text-[var(--pv-primary-fg)]"
                  : "text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)]"
              }`}
            >
              <IconStar />
              总星数排行榜
            </button>
            <button
              type="button"
              onClick={() => setBoard("star_growth")}
              className={`px-3 py-1.5 rounded-md font-bold inline-flex items-center gap-1.5 transition-colors ${
                board === "star_growth"
                  ? "bg-[var(--pv-primary)] text-[var(--pv-primary-fg)]"
                  : "text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)]"
              }`}
            >
              <IconTrendUp />
              增长最多飙升榜
            </button>
          </div>

          {/* Scope Toggle */}
          <div className="flex items-center bg-[var(--pv-surface)] border border-[var(--pv-border)] rounded-lg p-0.5">
            <button
              type="button"
              onClick={() => setSource("live")}
              className={`px-2.5 py-1 rounded-md font-semibold ${
                source === "live"
                  ? "bg-[var(--pv-primary-soft)] text-[var(--pv-primary-soft-fg)]"
                  : "text-[var(--pv-text-secondary)]"
              }`}
            >
              GitHub 全网实时榜
            </button>
            <button
              type="button"
              onClick={() => setSource("tracked")}
              className={`px-2.5 py-1 rounded-md font-semibold ${
                source === "tracked"
                  ? "bg-[var(--pv-primary-soft)] text-[var(--pv-primary-soft-fg)]"
                  : "text-[var(--pv-text-secondary)]"
              }`}
            >
              本地已入库追踪榜
            </button>
          </div>

          {/* Window Selector */}
          {board === "star_growth" ? (
            <select
              aria-label="增长时间窗口"
              value={windowSpan}
              onChange={e => setWindowSpan(e.target.value as LeaderboardWindow)}
              className="px-2.5 py-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] font-semibold text-[var(--pv-text)]"
            >
              <option value="daily">今日新增最多</option>
              <option value="weekly">本周增长最多</option>
              <option value="monthly">本月增长最多</option>
            </select>
          ) : null}

          {/* Language Selector */}
          <select
            aria-label="编程语言过滤"
            value={language}
            onChange={e => setLanguage(e.target.value)}
            className="px-2.5 py-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text)]"
          >
            {LANGUAGES.map(l => (
              <option key={l || "all"} value={l}>
                {l ? `语言: ${l}` : "全部语言"}
              </option>
            ))}
          </select>
        </div>

        {/* User-Controlled Refresh Frequency & Zero-AI-Token Money-Saving Shield */}
        <div className="flex items-center gap-2 flex-wrap">
          <span className="px-2.5 py-1 rounded-md bg-[var(--pv-verified-bg)] text-[var(--pv-verified-fg)] mono font-semibold inline-flex items-center gap-1">
            <IconShield />
            不调用 AI 模型
          </span>

          <select
            aria-label="实时更新频率控制"
            value={autoRefreshMinutes}
            onChange={e => onChangeAutoRefresh(Number(e.target.value) as AutoRefreshMinutes)}
            className="px-2.5 py-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border-strong)] font-semibold text-[var(--pv-text)]"
          >
            <option value={0}>手动刷新（关闭自动更新 · 最省配额）</option>
            <option value={15}>每 15 分钟自动更新</option>
            <option value={60}>每 1 小时自动更新</option>
            <option value={360}>每 6 小时自动更新</option>
            <option value={1440}>每日自动更新一次</option>
          </select>

          <button
            type="button"
            disabled={loading || !backendOnline || localOnly}
            onClick={() => loadBoard(true)}
            className="px-3 py-1.5 rounded-lg bg-[var(--pv-primary)] hover:bg-[var(--pv-primary-hover)] text-[var(--pv-primary-fg)] font-semibold inline-flex items-center gap-1.5 disabled:opacity-50"
          >
            <IconRadar />
            {loading ? "正在拉取…" : localOnly ? "离线时仅读取缓存" : "立即刷新榜单"}
          </button>
        </div>
      </div>

      {error && <p role="alert" className="px-5 py-2 text-xs text-[var(--pv-danger-fg)]">{error}</p>}
      {/* Leaderboard Table */}
      <div className="flex-1 overflow-y-auto p-5">
        <div className="max-w-6xl mx-auto space-y-2.5">
          <div className="flex items-center justify-between text-xs text-[var(--pv-text-muted)] px-1">
            <span>
              说明：排行榜仅拉取 GitHub 公开仓库真实星标与增长观测，不自动触发大模型计费；看到感兴趣的项目可点右侧「深挖入库」。
            </span>
            <span className="mono">最近观测：{refreshedAt}</span>
          </div>

          <div className="rounded-xl bg-[var(--pv-surface)] border border-[var(--pv-border)] overflow-hidden divide-y divide-[var(--pv-border)]">
            {items.length === 0 ? (
              <div className="p-10 text-center text-xs text-[var(--pv-text-muted)]">
                {!backendOnline ? "连接本地引擎后可读取榜单。" : localOnly ? "没有符合筛选条件的本地榜单缓存。" : "当前榜单与筛选下暂无数据，可刷新以重新获取。"}
              </div>
            ) : (
              items.map(item => (
                <div
                  key={item.repo}
                  className="p-4 flex flex-wrap items-center justify-between gap-4 hover:bg-[var(--pv-surface-subtle)] transition-colors"
                >
                  <div className="flex items-start gap-3.5 min-w-0 flex-1">
                    <span
                      className={`w-7 h-7 rounded-lg mono text-xs font-bold flex items-center justify-center shrink-0 ${
                        item.rank <= 3
                          ? "bg-[var(--pv-award-bg)] border border-[var(--pv-award-border)] text-[var(--pv-award-fg)]"
                          : "bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] text-[var(--pv-text-secondary)]"
                      }`}
                    >
                      #{item.rank}
                    </span>

                    <div className="min-w-0 space-y-1">
                      <div className="flex items-center gap-2 flex-wrap">
                        <a
                          href={item.url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="text-base font-bold text-[var(--pv-text)] hover:text-[var(--pv-link)] inline-flex items-center gap-1.5 mono"
                        >
                          <IconGithub />
                          {item.repo}
                          <IconExternal />
                        </a>
                        {item.language ? (
                          <span className="px-2 py-0.5 rounded bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] text-xs mono text-[var(--pv-text-secondary)]">
                            {item.language}
                          </span>
                        ) : null}
                        {item.license ? (
                          <span className="px-2 py-0.5 rounded bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] text-xs mono text-[var(--pv-text-muted)]">
                            {item.license}
                          </span>
                        ) : null}
                      </div>
                      <p className="text-xs text-[var(--pv-text-secondary)] line-clamp-2">{item.description}</p>
                    </div>
                  </div>

                  <div className="flex items-center gap-4 shrink-0 text-xs">
                    <div className="text-right">
                      <div className="mono text-base font-bold text-[var(--pv-text)] inline-flex items-center gap-1">
                        <IconStar />
                        {item.stars.toLocaleString()}
                      </div>
                      <div className="mono text-[var(--pv-verified-fg)] font-semibold">{item.growthLabel}</div>
                    </div>

                    <div className="text-right hidden sm:block mono text-[var(--pv-text-muted)]">
                      <div>Forks {item.forks.toLocaleString()}</div>
                      <div>{item.lastActivity || "活跃"}</div>
                    </div>

                    <button
                      type="button"
                      disabled={!backendOnline || localOnly || Boolean(importingUrl)}
                      onClick={() => importRepo(item.url)}
                      className="px-3 py-1.5 rounded-lg bg-[var(--pv-bg-elevated)] hover:bg-[var(--pv-primary)] hover:text-[var(--pv-primary-fg)] border border-[var(--pv-border)] font-semibold text-[var(--pv-text)] inline-flex items-center gap-1 transition-colors"
                    >
                      <IconTarget className="w-3.5 h-3.5" />
                      {importingUrl === item.url ? "正在入库…" : item.inVaultProjectId ? "更新核验" : "深挖入库"}
                    </button>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
      </div>
    </div>
  );
};

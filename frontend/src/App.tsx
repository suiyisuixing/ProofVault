import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AutoRefreshMinutes,
  CollectJobProgress,
  ContentSection,
  IntelligenceRecord,
  RegionScope,
  ScheduleRule,
  SettingsModalTab,
  SystemSettingsView,
  ThemeId,
  UpdaterStatus,
  ViewLayout
} from "./types/intelligence";
import { THEME_OPTIONS } from "./theme/themes";
import {
  DEFAULT_APP_VERSION,
  saveViewPreference,
  checkBackendHealth,
  CollectProgressUnavailableError,
  createDefaultSettings,
  createDefaultUpdaterStatus,
  createManualProject,
  createScheduleRule,
  exportRecordsFile,
  fetchProjects,
  fetchSchedules,
  fetchSettings,
  fetchUpdaterStatus,
  isNativeMacShell,
  patchProjectCuration,
  startCollectJob,
  runScheduleNow,
  toggleScheduleRule,
  updateSettings
} from "./services/apiClient";
import {
  IconCalendar,
  IconFolder,
  IconGithub,
  IconSearch,
  IconSettings,
  ProofVaultLogo
} from "./components/Icons";
import { QuickSearch } from "./components/QuickSearch";
import { DailyContentView } from "./components/DailyContentView";
import { AuditLedgerView } from "./components/AuditLedgerView";
import { ArchivalFolioView } from "./components/ArchivalFolioView";
import { GithubLeaderboardView } from "./components/GithubLeaderboardView";
import { ComparisonTray } from "./components/ComparisonTray";
import { SettingsAndManualModal } from "./components/SettingsAndManualModal";
import { RunAuditView } from "./components/RunAuditView";
import { LiveSearchView } from "./components/LiveSearchView";
import { UpdateConfirmModal } from "./components/UpdateConfirmModal";
import { ResearchView } from "./components/ResearchView";
import { WorkspaceView } from "./components/WorkspaceView";
import { DisciplineToggle } from "./components/ProjectEvidenceDates";
import { initialSettingsTab } from "./workspaceReading";

const START_LAYOUT = "daily";

const PRIMARY_NAV = [
  { id: START_LAYOUT, label: "线索发现流", icon: IconCalendar },
  { id: "diligence", label: "项目与名单尽调", icon: IconSearch },
  { id: "folio", label: "盯盘与异动", icon: IconFolder }
] as const;

const DISCOVERY_NAV = [
  { id: "daily", label: "每日内容" },
  { id: "ledger", label: "全网与库内搜索" },
  { id: "leaderboard", label: "GitHub 实时排行榜", icon: IconGithub }
] as const;

const FOLIO_NAV = {
  archive: "档案卡片", research: "投研研究", watchlist: "盯盘与异动台"
} as const;

type FolioView = keyof typeof FOLIO_NAV;
type InputMode = "single" | "batch";
const SESSION_TAB = "pv_current_tab";

// Only a reload of this tab may restore navigation. Never store the query, file or notes.
function initialNavigation(): { layout: ViewLayout; folio: FolioView; input: InputMode; settings: SettingsModalTab | null } {
  const home = { layout: START_LAYOUT, folio: "watchlist", input: "single", settings: null } as const;
  if (typeof window === "undefined") return home;
  const timing = window.performance?.getEntriesByType?.("navigation")[0] as PerformanceNavigationTiming | undefined;
  const reload = timing ? timing.type === "reload" : window.performance?.navigation?.type === 1;
  if (!reload) return { ...home, settings: initialSettingsTab(window.location.search) };
  try {
    const tab = window.sessionStorage.getItem(SESSION_TAB);
    if (tab === "batch") return { ...home, layout: "diligence", input: "batch" };
    if (tab === "archive" || tab === "watchlist" || tab === "research") return { ...home, layout: "folio", folio: tab };
    if (tab === "audit") return { ...home, layout: tab };
    const match = [...PRIMARY_NAV, ...DISCOVERY_NAV].find(item => item.id === tab);
    return { ...home, layout: match?.id ?? START_LAYOUT };
  } catch {
    return home;
  }
}

export const App: React.FC = () => {
  const [theme, setTheme] = useState<ThemeId>(() => {
    const saved = localStorage.getItem("pv_theme") as ThemeId | null;
    return saved && THEME_OPTIONS.some(t => t.id === saved) ? saved : "system";
  });

  const [initial] = useState(initialNavigation);
  const [layout, setLayout] = useState<ViewLayout>(initial.layout);
  const [inputMode, setInputMode] = useState<InputMode>(initial.input);
  const [dailySection, setDailySection] = useState<ContentSection>("all");
  const [readingDate, setReadingDate] = useState("");
  const readingPosition = useRef({ date: "", top: 0 });
  const [expandedArticles, setExpandedArticles] = useState<string[]>([]);
  const [showArchive, setShowArchive] = useState<boolean | null>(null);
  const [engineOffline, setEngineOffline] = useState(false);
  const [settingsReady, setSettingsReady] = useState<boolean | null>(null);
  const initialRefresh = useRef(true);
  const refreshSequence = useRef(0);
  const [dailyViewRegion, setDailyViewRegion] = useState<RegionScope>("all");
  const [watchTarget, setWatchTarget] = useState<string>();
  const [folioView, setFolioView] = useState<FolioView>(initial.folio);
  const [diligenceTarget, setDiligenceTarget] = useState<{ id?: string; query?: string } | null>(null);
  const [earlyResearch, setEarlyResearch] = useState(false);
  const [showAllDisciplines, setShowAllDisciplines] = useState(false);
  const [researchProject, setResearchProject] = useState<{ id: string; name: string } | null>(null);
  const [searchSeed, setSearchSeed] = useState("");
  const [ledgerDetailOpen, setLedgerDetailOpen] = useState(false);
  const [searchLocal, setSearchLocal] = useState(false);
  const [networkAvailable, setNetworkAvailable] = useState(() => typeof navigator === "undefined" || navigator.onLine !== false);
  const [notice, setNotice] = useState("");

  // Secondary filtering states (only shown when user enters advanced ledger/folio views)
  const [region, setRegion] = useState<RegionScope>("all");
  const [selectedTopic, setSelectedTopic] = useState("全部课题");
  const [filterQuery, setFilterQuery] = useState("");
  const [onlyActive, setOnlyActive] = useState(false);
  const [sortBy, setSortBy] = useState<"updated" | "stars" | "year">("stars");

  // Data & backend states
  const [backendOnline, setBackendOnline] = useState(false);
  const [bootingEngine, setBootingEngine] = useState(true);
  const [liveRecords, setLiveRecords] = useState<IntelligenceRecord[] | null>(null);
  const [topics, setTopics] = useState<string[]>(["全部课题"]);
  const [counts, setCounts] = useState({ all: 0, cn: 0, global: 0 });
  const [refreshTrigger, setRefreshTrigger] = useState(0);

  const [selectedId, setSelectedId] = useState("");
  const [compareIds, setCompareIds] = useState<string[]>([]);

  // Live update progress & section confirmation modal
  const [jobProgress, setJobProgress] = useState<CollectJobProgress | null>(null);
  const [collecting, setCollecting] = useState(false);
  const [pendingConfirmSection, setPendingConfirmSection] = useState<ContentSection | null>(null);

  // Settings & GitHub Auto-Updater
  const [modalTab, setModalTab] = useState<SettingsModalTab | null>(initial.settings);
  const [healthIsTrial, setHealthIsTrial] = useState(false);
  const [appVersion, setAppVersion] = useState(DEFAULT_APP_VERSION);
  const [buildId, setBuildId] = useState<string>();
  const [schedules, setSchedules] = useState<ScheduleRule[]>([]);
  const [settings, setSettings] = useState<SystemSettingsView>(() => createDefaultSettings());
  const [updaterStatus, setUpdaterStatus] = useState<UpdaterStatus>(() => createDefaultUpdaterStatus());

  useEffect(() => {
    saveViewPreference("pv_theme", theme);
    const preference = window.matchMedia("(prefers-color-scheme: dark)");
    const apply = () => {
      document.documentElement.dataset.theme = theme === "system"
        ? preference.matches ? "abyssal-emerald" : "daylight-archival"
        : theme;
    };
    apply();
    if (theme !== "system") return;
    preference.addEventListener("change", apply);
    return () => preference.removeEventListener("change", apply);
  }, [theme]);

  useEffect(() => {
    saveViewPreference("pv_layout_v3", START_LAYOUT);
  }, []);

  useEffect(() => {
    const tab = layout === "folio" ? folioView : layout === "diligence" && inputMode === "batch" ? "batch" : layout;
    try {
      window.sessionStorage.setItem(SESSION_TAB, tab);
    } catch {
      // Navigation still works if per-tab storage is unavailable.
    }
  }, [layout, folioView, inputMode]);

  const refreshFromBackend = useCallback(async (): Promise<boolean> => {
    const sequence = ++refreshSequence.current;
    const health = await checkBackendHealth();
    if (sequence !== refreshSequence.current) return true;
    setNotice("");
    setBackendOnline(health.online);
    setEngineOffline(Boolean(health.offline));
    setBuildId(health.buildId);
    if (!health.online) {
      setSettingsReady(false);
      setLiveRecords(null);
      setSchedules([]);
      return false;
    }
    if (typeof window !== "undefined") {
      window.__PROOFVAULT_APP_READY__ = true;
    }
    setAppVersion(health.version);
    setHealthIsTrial(health.releaseChannel === "trial");
    setBootingEngine(false);
    if (!initialRefresh.current) setRefreshTrigger(n => n + 1);
    initialRefresh.current = false;
    const [projects, rules, prefs, updater] = await Promise.allSettled([
      fetchProjects({ region: "all", topic: "全部课题", q: "", onlyActive: false, sort: "updated" }),
      fetchSchedules(), fetchSettings().then(prefs => {
        if (sequence === refreshSequence.current) {
          setSettings(prefs);
          setSettingsReady(true);
        }
      }), fetchUpdaterStatus(health.version)
    ]);
    if (sequence !== refreshSequence.current) return true;
    if (projects.status === "fulfilled") {
      const { items, counts, topics } = projects.value;
      setLiveRecords(items);
      setCounts(counts);
      setTopics(["全部课题", ...topics.filter(topic => topic !== "全部课题")]);
    }
    if (rules.status === "fulfilled") setSchedules(rules.value);
    if (prefs.status === "rejected") setSettingsReady(false);
    if (updater.status === "fulfilled" && updater.value) setUpdaterStatus(updater.value);
    if ([projects, rules, prefs].some(result => result.status === "rejected")) {
      setNotice("部分数据读取失败。可在「设置与信源状态」重试。");
    }
    return true;
  }, []);

  useEffect(() => {
    let cancelled = false;
    let attempts = 0;
    const pollUntilOnline = async () => {
      if (cancelled) return;
      const ok = await refreshFromBackend();
      if (cancelled || ok) return;
      attempts += 1;
      if (attempts < 20) {
        setTimeout(pollUntilOnline, 350);
      } else {
        setBootingEngine(false);
        if (typeof window !== "undefined") {
          window.__PROOFVAULT_APP_READY__ = true;
        }
      }
    };
    pollUntilOnline();
    return () => {
      cancelled = true;
    };
  }, [refreshFromBackend]);

  useEffect(() => {
    const update = () => setNetworkAvailable(navigator.onLine);
    window.addEventListener("online", update);
    window.addEventListener("offline", update);
    return () => {
      window.removeEventListener("online", update);
      window.removeEventListener("offline", update);
    };
  }, []);

  const allPool = useMemo(() => liveRecords ?? [], [liveRecords]);

  const displayedRecords = useMemo(() => {
    const list = allPool.filter(r => {
      if (region !== "all" && r.region !== region) return false;
      if (selectedTopic !== "全部课题" && r.topic !== selectedTopic) return false;
      if (!showAllDisciplines && r.softwareTrack === "other") return false;
      if (onlyActive && r.vitality !== "recent_post_award_maintenance") return false;
      if (filterQuery.trim()) {
        const q = filterQuery.trim().toLowerCase();
        const hay = [
          r.name,
          r.subtitle,
          r.topic,
          r.github.url,
          ...r.sources.map(source => source.url),
          r.summary,
          r.award.event,
          r.award.tier,
          r.github.repo,
          r.paper?.arxivId ?? "",
          ...r.github.stack
        ]
          .join(" ")
          .toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    return [...list].sort((a, b) => {
      if (sortBy === "stars") return b.github.stars - a.github.stars;
      if (sortBy === "year") return b.award.year.localeCompare(a.award.year);
      return (b.updatedAt || b.createdAt || "").localeCompare(a.updatedAt || a.createdAt || "");
    });
  }, [allPool, region, selectedTopic, onlyActive, filterQuery, sortBy, showAllDisciplines]);

  useEffect(() => {
    if (layout === "ledger" && ledgerDetailOpen && selectedId && !allPool.some(item => item.id === selectedId)) return;
    if (displayedRecords.length > 0 && !displayedRecords.some(r => r.id === selectedId)) {
      setSelectedId(displayedRecords[0].id);
    }
  }, [displayedRecords, selectedId, layout, ledgerDetailOpen, allPool]);

  const comparedRecords = useMemo(
    () => allPool.filter(r => compareIds.includes(r.id)),
    [allPool, compareIds]
  );

  const handleToggleCompare = (id: string) => {
    setCompareIds(prev => {
      if (prev.includes(id)) return prev.filter(x => x !== id);
      if (prev.length >= 3) return [...prev.slice(1), id];
      return [...prev, id];
    });
  };

  const handleSaveNotes = async (id: string, notes: string) => {
    const updated = await patchProjectCuration(id, { notes });
    setLiveRecords(prev => prev?.map(r => (r.id === id ? updated : r)) ?? null);
  };

  const executeSectionUpdate = async (
    targetSection: ContentSection,
    customTopic = "",
    generationRegion: RegionScope = settings.defaultRegionScope
  ) => {
    const sectionName =
      targetSection === "papers"
        ? "前沿论文与版本迭代"
        : targetSection === "awards"
        ? "比赛获奖精选"
        : targetSection === "github"
        ? "GitHub 开源项目"
        : "每日全部启用板块";

    const queryText =
      customTopic.trim() ||
      (targetSection === "papers"
        ? "arXiv 最新论文与版本修订迭代"
        : targetSection === "awards"
        ? "国内外赛事获奖作品"
        : targetSection === "github"
        ? "GitHub 高潜开源仓库"
        : "每日精选内容更新");

    if (backendOnline && !engineOffline && networkAvailable && settingsReady) {
      if (collecting) return;
      setCollecting(true);
      try {
        setJobProgress({
          jobId: "starting",
          step: 1,
          totalSteps: 4,
          stage: "discover",
          status: "running",
          progress: 15,
          message: `正在采集「${sectionName}」…`,
          addedCount: 0,
          addedIds: []
        });
        await startCollectJob(
          {
            mode: customTopic.trim() ? "topic" : "radar",
            region: generationRegion,
            query: queryText,
            maxItems: settings.defaultUpdateMaxItems,
            section: targetSection,
            sections: targetSection === "all" ? settings.enabledSections : [targetSection],
            language: settings.outputLanguage
          },
          ev => setJobProgress(ev)
        );
        setReadingDate("");
        setExpandedArticles([]);
        readingPosition.current = { date: "", top: 0 };
        await refreshFromBackend();
        return;
      } catch (err) {
        if (err instanceof CollectProgressUnavailableError) {
          setJobProgress(null);
          setNotice(err.message);
          return;
        }
        setJobProgress({
          jobId: "err",
          step: 4,
          totalSteps: 4,
          stage: "verify_persist",
          status: "failed",
          progress: 100,
          message: `更新未完成：${err instanceof Error ? err.message : "请检查网络或代理设置"}`,
          addedCount: 0,
          addedIds: []
        });
        return;
      } finally {
        setCollecting(false);
      }
    }

    setNotice("暂时无法采集。请检查本地引擎、网络连接和信源设置。");
  };

  // Fixed section update button handler: respects settings.confirmBeforeUpdate!
  const handleRequestSectionUpdate = (targetSection: ContentSection) => {
    if (settings.confirmBeforeUpdate) {
      setPendingConfirmSection(targetSection);
    } else {
      executeSectionUpdate(targetSection);
    }
  };

  const handleSaveSettings = async (payload: Parameters<typeof updateSettings>[0]) => {
    if (backendOnline) {
      const updated = await updateSettings(payload);
      setSettings(updated);
      setSettingsReady(true);
      const refreshedUpdater = await fetchUpdaterStatus(appVersion);
      if (refreshedUpdater) {
        setUpdaterStatus(refreshedUpdater);
      }
    } else {
      throw new Error("本地引擎未连接，设置尚未保存。");
    }
  };

  const handleChangeLeaderboardInterval = async (minutes: AutoRefreshMinutes) => {
    try {
      await handleSaveSettings({ githubLeaderboardAutoMinutes: minutes });
    } catch {
      setNotice("刷新频率未保存，请检查本地引擎后重试。");
    }
  };

  const nativeShell = isNativeMacShell();
  useEffect(() => {
    if (!nativeShell) return;
    // Mac menu commands act on visible controls only. Never navigate or submit a search.
    const command = (event: Event) => {
      if (document.querySelector("dialog[open], [role='dialog'][aria-modal='true']")) return;
      const action = (event as CustomEvent<unknown>).detail;
      if (action === "search") {
        const fields = document.querySelectorAll<HTMLInputElement>('input[type="search"]');
        const field = Array.from(fields).find(input => !input.disabled && input.getClientRects().length);
        field?.focus();
        field?.select();
      } else if (action === "settings" || action === "refresh" || action === "sidebar") {
        const button = document.querySelector<HTMLButtonElement>(`button[data-pv-command="${action}"]`);
        if (button?.getClientRects().length && !button.disabled) button.click();
      }
    };
    window.addEventListener("proofvault:command", command);
    return () => window.removeEventListener("proofvault:command", command);
  }, [nativeShell]);
  const isTrial = healthIsTrial || updaterStatus.releaseChannel === "trial";
  const localOnly = engineOffline || !networkAvailable;
  const connectionLabel = bootingEngine ? "正在连接" : !backendOnline ? "引擎未连接"
    : localOnly ? "仅本地" : "引擎已连接";

  const openLedgerProject = (id: string) => {
    if (layout !== "ledger") { setSearchSeed(""); setSearchLocal(false); }
    // The explicitly requested project must not be replaced by the first visible row.
    if (allPool.some(record => record.id === id && record.softwareTrack === "other")) {
      setShowAllDisciplines(true);
    }
    setFilterQuery("");
    setSelectedTopic("全部课题");
    setRegion("all");
    setOnlyActive(false);
    setSelectedId(id);
    setLedgerDetailOpen(true);
    setLayout("ledger");
  };

  const openResearchProject = ({ id, name }: IntelligenceRecord) => {
    setResearchProject({ id, name });
    setFolioView("research");
    setLayout("folio");
  };

  const openDiligence = (target: { id?: string; query?: string } | null, input: InputMode = "single") => {
    setInputMode(input);
    setDiligenceTarget(target);
    setLayout("diligence");
  };

  const openDiligenceRecord = ({ id, name }: IntelligenceRecord) => openDiligence({ id, query: name });

  const ledgerVisible = layout === "ledger" && ledgerDetailOpen;
  const folioVisible = layout === "folio" && folioView === "archive";
  const discoveryVisible = DISCOVERY_NAV.some(item => item.id === layout);

  return (
    <div className="h-screen flex flex-col bg-[var(--pv-bg)] text-[var(--pv-text)] overflow-hidden select-none sm:select-auto">
      <header className={`executive-header macos-drag ${nativeShell ? "is-native" : ""}`}>
        <div className="executive-brand macos-no-drag">
          <ProofVaultLogo className="h-7 w-7 shrink-0" />
          <h1>ProofVault</h1>
        </div>
        <nav aria-label="主导航" className="executive-nav macos-no-drag">
          {PRIMARY_NAV.map(({ id, label, icon: Icon }) => {
            const selected = id === START_LAYOUT ? discoveryVisible : layout === id;
            return (
              <button key={id} type="button" aria-current={selected ? "page" : undefined}
                onClick={() => {
                  if (id === "diligence" && layout !== "diligence") return openDiligence(null);
                  if (id === "folio") { setWatchTarget(undefined); setFolioView("watchlist"); }
                  setLayout(id);
                }}>
                <Icon className="h-4 w-4" />
                {label}
              </button>
            );
          })}
        </nav>
        {layout !== "diligence" && layout !== "ledger" && !folioVisible && (
          <QuickSearch localOnly={localOnly} backendOnline={backendOnline} onDiligence={openDiligence}
            onSearch={(query, local) => {
              setSearchSeed(query);
              setSearchLocal(local);
              setLedgerDetailOpen(false);
              setLayout("ledger");
            }} />
        )}
        <div className="executive-header-tools macos-no-drag">
          <span className="executive-connection" data-online={backendOnline && !localOnly} role="status">
            <i aria-hidden="true" />{connectionLabel}
          </span>
          <button type="button" className="executive-button executive-settings" aria-label="设置与信源状态"
            data-pv-command="settings" title={nativeShell ? "设置与信源状态 (⌘,)" : "设置与信源状态"} onClick={() => setModalTab("sources")}>
            <IconSettings className="h-4 w-4" />
            <span>设置</span>
          </button>
        </div>
      </header>

      {discoveryVisible && (
        <nav aria-label="线索发现视图" className="subnav">
          {DISCOVERY_NAV.map(({ id, label }) => <button key={id} type="button" aria-pressed={layout === id}
            onClick={() => { if (id === "ledger") { setSearchSeed(""); setSearchLocal(false); setLedgerDetailOpen(false); } setLayout(id); }}>{label}</button>)}
        </nav>
      )}

      {layout === "folio" && (
        <nav aria-label="档案册视图" className="subnav">
          {(Object.keys(FOLIO_NAV) as FolioView[]).map(view => (
            <button
              key={view}
              type="button"
              aria-pressed={folioView === view}
              onClick={() => {
                setResearchProject(null);
                setWatchTarget(undefined);
                setFolioView(view);
              }}
            >
              {FOLIO_NAV[view]}
            </button>
          ))}
        </nav>
      )}

      {ledgerVisible || folioVisible ? (
        <div className="px-5 py-2 bg-[var(--pv-bg-elevated)] border-b border-[var(--pv-border)] flex flex-wrap items-center justify-between gap-2 text-xs shrink-0">
          <div className="flex items-center gap-1.5 flex-wrap">
            {(["all", "cn", "global"] as const).map(r => (
              <button
                key={r}
                type="button"
                onClick={() => setRegion(r)}
                className={`px-2.5 py-1 rounded-md font-semibold ${
                  region === r
                    ? "bg-[var(--pv-primary)] text-[var(--pv-primary-fg)]"
                    : "bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text-secondary)]"
                }`}
              >
                {r === "all" ? "全部范围" : r === "cn" ? "仅国内" : "仅海外"}
              </button>
            ))}
            {topics.map(t => (
              <button
                key={t}
                type="button"
                onClick={() => setSelectedTopic(t)}
                className={`px-2.5 py-1 rounded-full border ${
                  selectedTopic === t
                    ? "bg-[var(--pv-primary-soft)] border-[var(--pv-primary)] text-[var(--pv-primary-soft-fg)] font-semibold"
                    : "bg-[var(--pv-surface)] border-[var(--pv-border)] text-[var(--pv-text-secondary)]"
                }`}
              >
                {t}
              </button>
            ))}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <DisciplineToggle enabled={showAllDisciplines} onChange={setShowAllDisciplines} />
            <div className="relative">
              <input
                type="search" aria-label="检索全库历史"
                value={filterQuery}
                onChange={e => setFilterQuery(e.target.value)}
                placeholder="检索全库历史项目、论文、技术栈…"
                className="w-52 pl-8 pr-2.5 py-1 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-xs text-[var(--pv-text)]"
              />
              <span className="absolute left-2.5 top-1.5 text-[var(--pv-text-muted)]">
                <IconSearch className="w-3.5 h-3.5" />
              </span>
            </div>
            <select
              value={sortBy}
              onChange={e => setSortBy(e.target.value as "updated" | "stars" | "year")}
              className="px-2 py-1 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text-secondary)]"
            >
              <option value="stars">按 Stars</option>
              <option value="updated">按更新时间</option>
              <option value="year">按年份</option>
            </select>
            <button
              type="button"
              onClick={() => setOnlyActive(v => !v)}
              className={`px-2.5 py-1 rounded-lg border ${
                onlyActive
                  ? "bg-[var(--pv-verified-bg)] border-[var(--pv-verified-fg)] text-[var(--pv-verified-fg)]"
                  : "bg-[var(--pv-surface)] border-[var(--pv-border)] text-[var(--pv-text-secondary)]"
              }`}
            >
              仅看赛后近期有多周提交
            </button>
          </div>
        </div>
      ) : null}

      {notice && (
        <div role="alert" className="px-5 py-2 text-xs bg-[var(--pv-surface)] flex justify-between">
          {notice}<button onClick={() => setNotice("")}>关闭提示</button>
        </div>
      )}

      {/* Quiet Progress Strip During Active Update */}
      {jobProgress ? (
        <div className="px-5 py-2 bg-[var(--pv-primary-soft)] border-b border-[var(--pv-border)] flex items-center justify-between gap-3 text-xs shrink-0">
          <div className="flex items-center gap-3 min-w-0">
            <span className="mono tabular font-bold text-[var(--pv-primary-soft-fg)] shrink-0">
              {jobProgress.progress}%
            </span>
            <span className="text-[var(--pv-primary-soft-fg)] truncate">{jobProgress.message}</span>
          </div>
          <button
            type="button"
            onClick={() => setJobProgress(null)}
            className="text-[var(--pv-primary-soft-fg)] font-semibold hover:underline shrink-0"
          >
            收起
          </button>
        </div>
      ) : null}

      {layout === "diligence" ? (
        <WorkspaceView mode="diligence" backendOnline={backendOnline} booting={bootingEngine} seed={diligenceTarget}
          inputMode={inputMode} onInputModeChange={setInputMode}
          onOpenDiligence={(id, query) => openDiligence({ id, query })} />
      ) : layout === "daily" ? (
        <DailyContentView
          sectionFilter={dailySection}
          onSectionChange={setDailySection}
          viewRegion={dailyViewRegion}
          onViewRegionChange={setDailyViewRegion}
          readingDate={readingDate}
          onReadingDate={date => { setReadingDate(date); setExpandedArticles([]); }}
          position={readingPosition}
          expandedArticles={expandedArticles}
          onToggleArticle={id => setExpandedArticles(open => open.includes(id) ? open.filter(key => key !== id) : [...open, id])}
          showArchive={showArchive}
          onShowArchive={setShowArchive}
          backendOnline={backendOnline}
          booting={bootingEngine}
          settingsReady={settingsReady}
          localOnly={localOnly}
          onReconnect={refreshFromBackend}
          onWatchlist={id => { setWatchTarget(id); setFolioView("watchlist"); setLayout("folio"); }}
          settings={settings}
          collecting={collecting}
          onRequestSectionUpdate={handleRequestSectionUpdate}
          onOpenGenerationSettings={() => setModalTab("content")}
          showAllDisciplines={showAllDisciplines}
          onShowAllDisciplines={setShowAllDisciplines}
          refreshTrigger={refreshTrigger}
          earlyResearch={earlyResearch}
          onEarlyResearchChange={setEarlyResearch}
          onDiligence={openDiligence}
          onOpenExample={() => openDiligence(null)}
          onImportList={() => openDiligence(null, "batch")}
        />
      ) : layout === "ledger" ? (
        <>
          <div className={ledgerVisible ? "hidden" : "contents"}>
            <LiveSearchView
              initialQuery={searchSeed}
              initialLocal={searchLocal}
              localOnly={localOnly}
              backendOnline={backendOnline}
              onOpenProject={openLedgerProject}
              earlyResearch={earlyResearch}
              onEarlyResearchChange={setEarlyResearch}
              onDiligence={openDiligence}
              onImported={async () => {
                await refreshFromBackend();
              }}
            />
          </div>
          {ledgerVisible && (
            <>
              <div className="px-5 py-2 border-b border-[var(--pv-border)] bg-[var(--pv-bg-elevated)] text-xs">
                <button
                  type="button"
                  onClick={() => setLedgerDetailOpen(false)}
                  className="text-[var(--pv-link)] hover:underline font-semibold"
                >
                  ← 返回搜索结果
                </button>
              </div>
              {selectedId && !allPool.some(item => item.id === selectedId) && <p role="alert" className="px-5 py-2 text-sm">
                未找到所选项目。<button className="underline" type="button" onClick={() => void refreshFromBackend()}>重新加载</button>
              </p>}
              <AuditLedgerView
                records={selectedId && !allPool.some(item => item.id === selectedId) ? [] : displayedRecords}
                selectedId={selectedId}
                onSelect={setSelectedId}
                compareIds={compareIds}
                onToggleCompare={handleToggleCompare}
                onSaveNotes={handleSaveNotes}
                backendOnline={backendOnline}
                onOpenGlobalAudit={() => setLayout("audit")}
                onOpenResearch={openResearchProject}
                onOpenDiligence={openDiligenceRecord}
              />
            </>
          )}
        </>
      ) : layout === "folio" ? (
        folioVisible ? (
          <ArchivalFolioView
            records={displayedRecords}
            onSelectToLedger={openLedgerProject}
            compareIds={compareIds}
            onToggleCompare={handleToggleCompare}
            onOpenResearch={backendOnline ? openResearchProject : undefined}
            onOpenDiligence={backendOnline ? openDiligenceRecord : undefined}
          />
        ) : folioView === "research" ? (
          <ResearchView
            backendOnline={backendOnline}
            refreshTrigger={refreshTrigger}
            project={researchProject}
            onClearProject={() => setResearchProject(null)}
            onOpenProject={openLedgerProject}
            onOpenRepository={url => openDiligence({ query: url })}
            onRefreshed={refreshFromBackend}
            onOpenSourceSettings={() => setModalTab("sources")}
            showAllDisciplines={showAllDisciplines}
            onShowAllDisciplines={setShowAllDisciplines}
          />
        ) : (
          <WorkspaceView
            mode="watchlist"
            backendOnline={backendOnline}
            seed={watchTarget ? { id: watchTarget } : null}
            onOpenDiligence={(id, query) => openDiligence({ id, query })}
          />
        )
      ) : layout === "audit" ? (
        <RunAuditView backendOnline={backendOnline} />
      ) : (
        <GithubLeaderboardView
          records={allPool}
          backendOnline={backendOnline}
          localOnly={localOnly}
          autoRefreshMinutes={settings.githubLeaderboardAutoMinutes}
          onChangeAutoRefresh={handleChangeLeaderboardInterval}
          onDeepDiveRepo={async repoUrl => {
            if (!backendOnline) throw new Error("连接本地引擎后可抓取并保存仓库。");
            const project = await createManualProject({ url: repoUrl, region: "global", topic: "GitHub 开源" });
            await refreshFromBackend();
            openLedgerProject(project.id);
          }}
        />
      )}

      {ledgerVisible || folioVisible ? (
        <ComparisonTray
          comparedRecords={comparedRecords}
          onRemove={handleToggleCompare}
          onClear={() => setCompareIds([])}
          onExport={fmt =>
            exportRecordsFile(comparedRecords, fmt, backendOnline, {
              language: settings.outputLanguage,
              auditDefaultExpanded: settings.auditDefaultExpanded
            }).catch(err => setNotice(`对比导出失败：${err.message}`))
          }
        />
      ) : null}

      {pendingConfirmSection && <UpdateConfirmModal
        openSection={pendingConfirmSection}
        settings={settings}
        onCancel={() => setPendingConfirmSection(null)}
        onConfirm={async ({ section, customTopicQuery, regionScope, disableFutureConfirm }) => {
          setPendingConfirmSection(null);
          if (disableFutureConfirm) {
            await handleSaveSettings({ confirmBeforeUpdate: false }).catch(() => null);
          }
          await executeSectionUpdate(section, customTopicQuery, regionScope);
        }}
      />}

      {/* Unified Settings Modal */}
      <SettingsAndManualModal
        openTab={modalTab}
        onClose={() => setModalTab(null)}
        onOpenRunAudit={() => {
          setModalTab(null);
          setLayout("audit");
        }}
        onRefreshConnection={refreshFromBackend}
        connectionLabel={connectionLabel}
        libraryCount={counts.all}
        theme={theme}
        onChangeTheme={setTheme}
        backendOnline={backendOnline}
        appVersion={appVersion}
        buildId={buildId}
        isTrial={isTrial}
        schedules={schedules}
        onToggleSchedule={async (id, enabled) => {
          if (!backendOnline) throw new Error("连接本地引擎后可修改规则。");
          const updated = await toggleScheduleRule(id, enabled);
          setSchedules(prev => prev.map(s => s.id === id ? updated : s));
        }}
        onAddSchedule={async rule => {
          if (!backendOnline) throw new Error("连接本地引擎后可保存规则。");
          const created = await createScheduleRule(rule);
          setSchedules(prev => [...prev, created]);
        }}
        onRunScheduleNow={async rule => {
          if (!backendOnline) throw new Error("连接本地引擎后可执行规则。");
          try {
            await runScheduleNow(rule.id, setJobProgress);
            setReadingDate("");
          } catch (error) {
            if (error instanceof CollectProgressUnavailableError) setJobProgress(null);
            throw error;
          }
          await refreshFromBackend();
        }}
        onManualSubmit={async payload => {
          if (!backendOnline) {
            throw new Error("当前内置引擎未连接，无法执行实时网页抓取。");
          }
          await createManualProject(payload);
          await refreshFromBackend();
        }}
        settings={settings}
        updaterStatus={updaterStatus}
        onUpdaterStatusChange={setUpdaterStatus}
        onSaveSettings={handleSaveSettings}
      />
    </div>
  );
};

import assert from "node:assert/strict";
import { after, test } from "node:test";
import { createServer } from "vite";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

const vite = await createServer({
  configFile: false,
  appType: "custom",
  optimizeDeps: { noDiscovery: true },
  server: { middlewareMode: true, hmr: false, ws: false, watch: null }
});
after(() => vite.close());
const { CollectProgressUnavailableError, createManualProject, exportRecordsFile, fetchRawSnapshot, runScheduleNow, startCollectJob, updateSettings } =
  await vite.ssrLoadModule("/src/services/apiClient.ts");

const base = "http://127.0.0.1:18765/api/v1";
const job = { mode: "radar", region: "cn", query: "", maxItems: 2, sections: ["awards"], language: "zh" };

function stubGlobal(t, key, value) {
  const previous = Object.getOwnPropertyDescriptor(globalThis, key);
  Object.defineProperty(globalThis, key, { value, configurable: true });
  t.after(() => {
    if (previous) Object.defineProperty(globalThis, key, previous);
    else delete globalThis[key];
  });
}

function streamEvents(t, events) {
  const streams = [];
  stubGlobal(t, "EventSource", class extends EventTarget {
    closed = false;
    constructor(url) {
      super();
      this.url = url;
      streams.push(this);
      queueMicrotask(() => {
        for (const event of events) {
          if (!this.closed) this.onmessage({ data: JSON.stringify(event) });
        }
      });
    }
    close() { this.closed = true; }
  });
  return streams;
}

function watchSavedFiles(t) {
  const saved = [];
  stubGlobal(t, "window", {
    __PROOFVAULT_API_BASE__: base,
    webkit: { messageHandlers: { saveFile: { postMessage: file => saved.push(file) } } }
  });
  return saved;
}

const settings = { aiProviderMode: "local_only", localLlmModel: "fixture", outputLanguage: "en" };
for (const [name, method, path, payload, send] of [
  ["collection", "POST", "/collect/jobs", job, () => startCollectJob(job, () => {})],
  ["manual entry", "POST", "/projects/manual", { url: "invalid", region: "auto" },
    () => createManualProject({ url: "invalid", region: "auto" })],
  ["settings", "PUT", "/settings", settings, () => updateSettings(settings)]
]) {
  test(`${name} sends the selected fields once and reports a 422 validation error`, async t => {
    const request = t.mock.method(globalThis, "fetch", async () =>
      Response.json({ detail: [{ msg: "选项验证失败" }] }, { status: 422 }));
    await assert.rejects(send(), /选项验证失败/);
    assert.equal(request.mock.callCount(), 1);
    const [url, options] = request.mock.calls[0].arguments;
    assert.equal(url, base + path);
    assert.equal(options.method, method);
    assert.deepEqual(JSON.parse(options.body), payload);
  });
}

test("a failed collection event closes the stream and rejects with the run's message", async t => {
  t.mock.method(globalThis, "fetch", async () => Response.json({ jobId: "job-1" }));
  const events = [
    { status: "running", message: "正在采集" },
    { status: "failed", message: "来源核验失败" }
  ];
  const streams = streamEvents(t, events);
  const received = [];
  await assert.rejects(startCollectJob(job, event => received.push(event)), /来源核验失败/);
  assert.deepEqual(received, events);
  assert.equal(streams.length, 1);
  assert.equal(streams[0].closed, true);
});

for (const status of ["done", "failed"]) {
  test(`a dropped progress stream resumes the same job and reports its ${status} result`, async t => {
    const post = t.mock.method(globalThis, "fetch", async () => Response.json({ jobId: "reconnect" }));
    const urls = [];
    stubGlobal(t, "EventSource", class extends EventTarget {
      constructor(url) {
        super();
        urls.push(url);
        queueMicrotask(() => {
          this.onopen();
          if (urls.length === 1) {
            this.onmessage({ lastEventId: "41", data: '{"status":"running","message":"working"}' });
            this.onerror();
          } else {
            this.onmessage({ lastEventId: "43", data: JSON.stringify({ status, message: "terminal marker" }) });
          }
        });
      }
      close() {}
    });
    const progress = [];
    const result = startCollectJob(job, event => progress.push(event.status));
    if (status === "done") assert.equal(await result, "reconnect");
    else await assert.rejects(result, /terminal marker/);
    assert.deepEqual(progress, ["running", status]);
    assert.equal(post.mock.callCount(), 1);
    assert.deepEqual(urls, ["0", "41"].map(id => base + "/collect/jobs/reconnect/stream?after=" + id));
  });
}

test("an unreachable progress endpoint returns an unknown outcome after bounded attempts", async t => {
  const post = t.mock.method(globalThis, "fetch", async () => Response.json({ jobId: "lost-job" }));
  const later = globalThis.setTimeout;
  t.mock.method(globalThis, "setTimeout", (callback, delay) => later(callback, Math.min(delay, 10)));
  const urls = [];
  stubGlobal(t, "EventSource", class extends EventTarget {
    constructor(url) { super(); urls.push(url); } // The handshake never returns.
    close() {}
  });
  await assert.rejects(startCollectJob(job, () => assert.fail("no server progress")), error =>
    error instanceof CollectProgressUnavailableError && error.jobId === "lost-job");
  assert.equal(post.mock.callCount(), 1);
  assert.equal(urls.length, 4);
  assert.equal(new Set(urls).size, 1);
});

test("running a schedule uses its rule ID and follows the returned job to completion", async t => {
  const request = t.mock.method(globalThis, "fetch", async () => Response.json({ jobId: "run 7" }));
  const events = [{ status: "done", message: "采集完成" }];
  const streams = streamEvents(t, events);
  const received = [];
  await runScheduleNow("radar/早班", event => received.push(event));
  assert.equal(request.mock.callCount(), 1);
  const [url, options] = request.mock.calls[0].arguments;
  assert.equal(url, base + "/schedules/" + encodeURIComponent("radar/早班") + "/run-now");
  assert.equal(options.method, "POST");
  assert.deepEqual(received, events);
  assert.equal(streams.length, 1);
  assert.equal(streams[0].url, base + "/collect/jobs/run%207/stream?after=0");
  assert.equal(streams[0].closed, true);
});

test("an online export error reports the server message and does not save a file", async t => {
  const saved = watchSavedFiles(t);
  const request = t.mock.method(globalThis, "fetch", async () =>
    Response.json({ detail: "所选日期暂无归档" }, { status: 404 }));
  await assert.rejects(exportRecordsFile([], "markdown", true), /所选日期暂无归档/);
  assert.equal(request.mock.callCount(), 1);
  assert.deepEqual(saved, []);
});

test("an offline ZIP request reports that it needs the engine without fetching or saving", async t => {
  const saved = watchSavedFiles(t);
  const request = t.mock.method(globalThis, "fetch", async () => assert.fail("unexpected network request"));
  await assert.rejects(exportRecordsFile([], "zip", false), /ZIP.*本地引擎/);
  assert.equal(request.mock.callCount(), 0);
  assert.deepEqual(saved, []);
});

test("a successful ZIP export passes the server's binary encoding and filename to the native saver", async t => {
  const saved = watchSavedFiles(t);
  const file = { filename: "archive.zip", content: "UEs=", encoding: "base64" };
  t.mock.method(globalThis, "fetch", async () => Response.json({ ...file, mimeType: "application/zip" }));
  await exportRecordsFile([], "zip", true);
  assert.deepEqual(saved, [file]);
});

test("a historical snapshot requires the archived digest even if a legacy server returns newer text", async t => {
  const digest = "a".repeat(64);
  const url = "https://example.org/paper?q=revision";
  const fetch = t.mock.method(globalThis, "fetch", async () =>
    Response.json({ snapshotMatch: "latest", latestText: "later revision" }));
  await assert.rejects(fetchRawSnapshot(url, digest), /快照版本/);
  const query = new URL(fetch.mock.calls[0].arguments[0]).searchParams;
  assert.equal(query.get("url"), url);
  assert.equal(query.get("sha256"), digest);
  fetch.mock.mockImplementation(async () =>
    Response.json({ snapshotMatch: "exact", snapshotSha256: digest, latestText: "original revision" }));
  assert.equal((await fetchRawSnapshot(url, digest)).latestText, "original revision");
});

test("0.1 defaults to the stable channel, including offline and missing-version fallbacks", async t => {
  const { checkBackendHealth, createDefaultUpdaterStatus, fetchUpdaterStatus, checkGithubUpdate, downloadGithubUpdate } =
    await vite.ssrLoadModule("/src/services/apiClient.ts");
  const request = t.mock.method(globalThis, "fetch", async () => Response.json({ status: "ok" }));
  const health = await checkBackendHealth();
  assert.equal(health.version, "0.1");
  assert.equal(health.releaseChannel, "stable");
  for (const status of [createDefaultUpdaterStatus(), await fetchUpdaterStatus(), await checkGithubUpdate(), await downloadGithubUpdate()]) {
    assert.equal(status.currentVersion, "0.1");
    assert.equal(status.latestVersion, "0.1");
    assert.equal(status.releaseChannel, "stable");
  }
  request.mock.mockImplementation(async () => new Response(null, { status: 503 }));
  const offline = await checkBackendHealth();
  assert.equal(offline.online, false);
  assert.equal(offline.version, "0.1");
  assert.equal(offline.releaseChannel, "stable");
});

test("trial status is explicit and older engines use the stable channel", async t => {
  const { checkBackendHealth, fetchUpdaterStatus } = await vite.ssrLoadModule("/src/services/apiClient.ts");
  const buildId = `bundle-${"a".repeat(64)}`;
  const request = t.mock.method(globalThis, "fetch", async () =>
    Response.json({ status: "ok", version: "0.1", currentVersion: "0.1", releaseChannel: "trial", buildId }));
  const health = await checkBackendHealth();
  assert.equal(health.version, "0.1");
  assert.equal(health.releaseChannel, "trial");
  assert.equal(health.buildId, buildId);
  assert.equal((await fetchUpdaterStatus()).releaseChannel, "trial");

  request.mock.mockImplementation(async () => Response.json({ status: "ok", version: "1.1.3" }));
  const older = await checkBackendHealth();
  assert.equal(older.releaseChannel, "stable");
  assert.equal(older.buildId, undefined);
  assert.equal((await fetchUpdaterStatus()).releaseChannel, "stable");
});

test("trial settings preserve saved update preferences and do not offer a public release", async () => {
  const { SettingsAndManualModal } = await vite.ssrLoadModule("/src/components/SettingsAndManualModal.tsx");
  const { createDefaultSettings, createDefaultUpdaterStatus } = await vite.ssrLoadModule("/src/services/apiClient.ts");
  const settings = Object.freeze({ ...createDefaultSettings(), autoUpdateCheck: true, autoUpdateDownload: true });
  const props = {
    openTab: "updater", appVersion: "0.1", backendOnline: true, schedules: [], settings,
    updaterStatus: { ...createDefaultUpdaterStatus(settings, "0.1"), updateAvailable: true, latestVersion: "1.1.3" }
  };
  const trial = renderToStaticMarkup(createElement(SettingsAndManualModal, { ...props, isTrial: true }));
  assert.match(trial, /ProofVault 0\.1 试用版/);
  assert.doesNotMatch(trial, /1\.1\.3|检查最新发版|一键拉取并更新/);
  assert.match(trial, /旧版未提供/);
  const buildId = `bundle-${"b".repeat(64)}`;
  const stable = renderToStaticMarkup(createElement(SettingsAndManualModal, { ...props, isTrial: false, buildId }));
  assert.match(stable, /当前版本：v0\.1/);
  assert.doesNotMatch(stable, /试用版/);
  assert.match(stable, /检查最新发版/);
  assert.match(stable, new RegExp(buildId));
  assert.match(stable, /一键拉取并更新/);
});


test("source settings only show a library count for a populated collection", async () => {
  const { SettingsAndManualModal } = await vite.ssrLoadModule("/src/components/SettingsAndManualModal.tsx");
  const { createDefaultSettings, createDefaultUpdaterStatus } = await vite.ssrLoadModule("/src/services/apiClient.ts");
  const render = libraryCount => renderToStaticMarkup(createElement(SettingsAndManualModal, {
    libraryCount, openTab: "sources", backendOnline: true, settings: createDefaultSettings(),
    schedules: [], updaterStatus: createDefaultUpdaterStatus()
  }));
  assert.doesNotMatch(render(0), /实时库/);
  assert.doesNotMatch(render(undefined), /实时库/);
  assert.match(render(4), /实时库 4 项/);
});

test("model picker shows the actual official Flash mode while keeping the saved model option", async () => {
  const { QuickModelSelect } = await vite.ssrLoadModule("/src/components/QuickModelSelect.tsx");
  const settings = { aiProviderMode: "deepseek_only", deepseekModel: "deepseek-chat", hasDeepseekApiKey: true,
    deepseekBaseUrl: "https://api.deepseek.com/v1", deepseekCandidateModels: [], googleCandidateModels: [] };
  const render = deepseekBaseUrl => renderToStaticMarkup(createElement(QuickModelSelect, {
    settings: { ...settings, deepseekBaseUrl }, backendOnline: true, onSave: async () => {}, onOpenSettings() {}
  }));
  assert.match(render(settings.deepseekBaseUrl), /value="deepseek:deepseek-chat" selected="">deepseek-flash（非思考）/);
  assert.match(render("https://custom.example/v1"), /value="deepseek:deepseek-chat" selected="">deepseek-chat</);
});

test("live search posts query, scope and section with cancellation", async t => {
  const { searchLive } = await vite.ssrLoadModule("/src/services/apiClient.ts");
  const options = { query: "多模态 RAG", region: "global", section: "papers", limit: 40, forceRefresh: true };
  const expected = { query: options.query, expandedQueries: [options.query, "multimodal RAG"], items: [] };
  const request = t.mock.method(globalThis, "fetch", async () => Response.json(expected));
  const { signal } = new AbortController();
  assert.deepEqual(await searchLive(options, signal), expected);
  const [url, init] = request.mock.calls[0].arguments;
  assert.equal(url, base + "/search/live");
  assert.equal(init.method, "POST");
  assert.equal(init.signal, signal);
  assert.deepEqual(JSON.parse(init.body), options);
});

test("saved generation size remains compatible with older settings", async t => {
  const { fetchSettings } = await vite.ssrLoadModule("/src/services/apiClient.ts");
  const request = t.mock.method(globalThis, "fetch", async () => Response.json({ defaultRegionScope: "cn" }));
  assert.equal((await fetchSettings()).defaultUpdateMaxItems, 18);
  request.mock.mockImplementation(async () => Response.json({ defaultRegionScope: "cn", defaultUpdateMaxItems: 28 }));
  const loaded = await fetchSettings();
  assert.equal(loaded.defaultUpdateMaxItems, 28);
  assert.equal(loaded.defaultRegionScope, "cn");
});

test("daily reading filters keep both historical regions independent of the next update", async () => {
  const { filterDailyItems } = await vite.ssrLoadModule("/src/dailyReading.ts");
  const { DailyContentView } = await vite.ssrLoadModule("/src/components/DailyContentView.tsx");
  const { createDefaultSettings } = await vite.ssrLoadModule("/src/services/apiClient.ts");
  const settings = Object.freeze({ ...createDefaultSettings(), defaultRegionScope: "cn", enabledSections: ["github"] });
  const cn = { section: "papers", region: "cn" };
  const overseas = { section: "papers", region: "global" };
  const awards = { section: "awards", region: "cn" };
  const entries = [cn, overseas, awards];
  assert.deepEqual(filterDailyItems(entries, "all", "all"), entries);
  assert.deepEqual(filterDailyItems(entries, "papers", "all"), [cn, overseas]);
  assert.deepEqual(filterDailyItems(entries, "papers", "global"), [overseas]);

  const html = renderToStaticMarkup(createElement(DailyContentView, {
    sectionFilter: "papers", viewRegion: "global", records: [], backendOnline: true, settings
  }));
  assert.match(html, /每日内容分类/);
  assert.match(html, /aria-pressed="true"[^>]*>论文迭代 /);
  assert.match(html, /aria-pressed="true"[^>]*>海外 /);
  assert.match(html, /下次生成：仅国内/);
  assert.match(html, /更新论文迭代/);
  assert.equal(settings.defaultRegionScope, "cn");
});

test("primary navigation starts on discovery with diligence and monitoring one click away", async t => {
  const { App } = await vite.ssrLoadModule("/src/App.tsx");
  stubGlobal(t, "localStorage", { getItem: () => null });
  const html = renderToStaticMarkup(createElement(App));
  const nav = html.match(/<nav aria-label="主导航"[^>]*>(.*?)<\/nav>/s)?.[1] ?? "";
  assert.equal((nav.match(/<button /g) ?? []).length, 3);
  assert.match(nav, /aria-current="page".*线索发现流.*项目与名单尽调.*盯盘与异动/s);
  assert.equal((nav.match(/aria-current="page"/g) ?? []).length, 1);
  assert.doesNotMatch(nav, /论文迭代|比赛获奖|GitHub 开源|手工补录|Obsidian|更多/);
  const header = html.match(/<header [^>]*executive-header[^>]*>(.*?)<\/header>/s)?.[1] ?? "";
  assert.match(header, /搜索线索或快速尽调.*全网搜索.*库内搜索.*快速尽调.*role="status".*设置与信源状态/s);
  assert.doesNotMatch(header, /deepseek-chat|本地引擎就绪|实时库|https?:\/\//);
  assert.match(html, /线索发现视图.*每日内容.*全网与库内搜索.*GitHub 实时排行榜.*每日内容分类/s);
  assert.doesNotMatch(html, /项目与名单穿透尽调|本地记录暂时不可读取/);
  assert.doesNotMatch(html, /预览 7 条样本/);
});

test("legacy pages and section filters cannot displace the daily feed", async t => {
  const { App } = await vite.ssrLoadModule("/src/App.tsx");
  let previous = "";
  stubGlobal(t, "localStorage", { getItem: key => key === "pv_layout_v3" ? previous : key === "pv_layout_v2" ? "papers" : null });
  for (previous of ["daily", "diligence", "ledger", "leaderboard", "folio", "audit", "unknown"]) {
    const html = renderToStaticMarkup(createElement(App));
    assert.match(html, /aria-current="page"[^>]*>.*?线索发现流<\/button>/s);
    assert.match(html, /aria-pressed="true"[^>]*>每日内容<\/button>/);
    assert.match(html, /aria-pressed="true"[^>]*>全部内容 /);
    assert.doesNotMatch(html, /项目与名单穿透尽调|盯盘池暂无项目/);
  }
});

test("daily previews keep short items intact and never rewrite the export source", async () => {
  const { readingPreview } = await vite.ssrLoadModule("/src/dailyReading.ts");
  const short = Object.freeze(["优先核验项目归属。", "来源已存档。"]);
  assert.equal(readingPreview(short), short);
  assert.deepEqual(readingPreview([]), []);
  const facts = "版本日期为 2026-12-10。";
  const excerpt = "正文中的原文片段。".repeat(30);
  const summary = readingPreview(Object.freeze([facts, excerpt]));
  assert.equal(summary[0], facts);
  assert.ok(summary[1].startsWith("正文中的原文片段。"));
  assert.ok(summary.join(" ").length <= 146);
  assert.deepEqual(readingPreview(["短句", "原文", excerpt]), ["短句", "原文"]);
  const lead = "已核实时间和项目来源。".repeat(6);
  const paragraphs = Object.freeze([lead, "长原文".repeat(150)]);
  assert.deepEqual(readingPreview(paragraphs), [lead]);
  assert.equal(paragraphs.length, 2);
  assert.deepEqual(readingPreview([lead + "w".repeat(200)]), [lead]);
  assert.deepEqual(readingPreview(["𠀀".repeat(180)]), ["𠀀".repeat(145) + "…"]);
});

test("archive action links keep evidence intact and collapse duplicate Devpost listings", async () => {
  const { readingLinks } = await vite.ssrLoadModule("/src/components/DailyContentView.tsx");
  const label = "同一条项目介绍".repeat(20);
  const primary = "https://devpost.com/software/demo";
  const source = Object.freeze([
    { label, url: primary },
    { label, url: "https://devpost.com/software?query=one" },
    { label, url: "https://devpost.com/software?query=two" },
    { label: "开源仓库", url: "https://github.com/example/demo" }
  ]);
  const actions = readingLinks(source, primary);
  assert.deepEqual(actions.map(item => item.label), ["Devpost 搜索结果", "开源仓库"]);
  assert.equal(actions[0].title, label);
  assert.equal(actions[0].url, source[1].url);
  assert.equal(source.length, 4);
  assert.equal(readingLinks([{ label, url: "https://example.org/test" }])[0].label, "example.org");
});

test("reading exports match the articles, not the timestamp of a different collection run", async () => {
  const { matchesReading } = await vite.ssrLoadModule("/src/dailyReading.ts");
  const visible = [{id: "a", title: "new"}, {id: "b"}];
  const archived = {projectIds: ["a", "b"], articles: [...visible].reverse(), updatedAt: "another-run"};
  assert.ok(matchesReading(archived, visible));
  for (const articles of [[visible[0], visible[0]], [{id: "a", title: "old"}, visible[1]], [visible[0]]]) {
    assert.equal(matchesReading({...archived, articles}, visible), false);
  }
  assert.equal(matchesReading({...archived, projectIds: ["a", "extra"]}, visible), false);
  assert.equal(matchesReading({...archived, projectIds: [], articles: []}, []), false);
});

test("single and multi-date archive requests retain region, discipline and research filters", async t => {
  const { fetchDailyArchiveDetail } = await vite.ssrLoadModule("/src/services/apiClient.ts");
  const saved = watchSavedFiles(t);
  const fetch = t.mock.method(globalThis, "fetch", async () => Response.json({filename:"daily.md", content:"test"}));
  await fetchDailyArchiveDetail("2026-12-10", "papers", "cn", undefined, true, true);
  const params = new URL(fetch.mock.calls[0].arguments[0]).searchParams;
  assert.deepEqual(Object.fromEntries(params), {section:"papers",region:"cn",earlyResearch:"true",softwareOnly:"true"});
  await exportRecordsFile([], "markdown", true, {dates:["2026-12-10"],section:"papers",region:"cn",earlyResearch:true,softwareOnly:true});
  const payload = JSON.parse(fetch.mock.calls[1].arguments[1].body);
  assert.ok(payload.softwareOnly && payload.earlyResearch);
  assert.equal(payload.section, "papers");
  assert.equal(payload.region, "cn");
  assert.equal(saved.length, 1);
});

test("forced offline mode is separate from the local engine connection", async t => {
  const { checkBackendHealth } = await vite.ssrLoadModule("/src/services/apiClient.ts");
  t.mock.method(globalThis, "fetch", async () => Response.json({status: "ok", offline: true}));
  const health = await checkBackendHealth();
  assert.ok(health.online && health.offline);
});

test("research listing is read-only and a conflicting incremental collection is reported", async t => {
  const { fetchResearch, refreshResearch } = await vite.ssrLoadModule("/src/services/apiClient.ts");
  const expected = { items: [], total: 0, sources: {} };
  const fetch = t.mock.method(globalThis, "fetch", async () => Response.json(expected));
  const { signal } = new AbortController();
  assert.deepEqual(await fetchResearch(signal), expected);
  assert.equal(fetch.mock.calls[0].arguments[0], base + "/research");
  assert.deepEqual(fetch.mock.calls[0].arguments[1], { signal });
  fetch.mock.mockImplementation(async () => Response.json({ detail: "busy" }, { status: 409 }));
  await assert.rejects(refreshResearch(signal), /另一轮投研采集正在进行/);
  assert.deepEqual(fetch.mock.calls[1].arguments, [base + "/research/refresh", { method: "POST", signal }]);
});

test("an attachment saves exact bytes under its snapshot hash through the native bridge", async t => {
  const { saveResearchSnapshot } = await vite.ssrLoadModule("/src/services/apiClient.ts");
  const saved = watchSavedFiles(t);
  const bytes = new Uint8Array([37, 80, 68, 70, 255, 0]);
  const fetch = t.mock.method(globalThis, "fetch", async () => new Response(bytes));
  const sha256 = "f".repeat(64);
  const source = { sha256, kind: "attachment", mimeType: "application/pdf; charset=binary" };
  await saveResearchSnapshot(source);
  assert.equal(fetch.mock.calls[0].arguments[0], base + "/research/snapshots/" + sha256);
  assert.deepEqual(saved, [{
    filename: "ProofVault_" + sha256 + ".pdf", content: Buffer.from(bytes).toString("base64"), encoding: "base64"
  }]);
  await assert.rejects(saveResearchSnapshot({ ...source, sha256: "x" }), /缺少可核验的快照指纹/);
  assert.equal(fetch.mock.callCount(), 1);
});

test("investor research exports the server's base64 ZIP and plaintext Markdown", async t => {
  const { exportResearchFile } = await vite.ssrLoadModule("/src/services/apiClient.ts");
  const saved = watchSavedFiles(t);
  const fetch = t.mock.method(globalThis, "fetch", async url => Response.json(
    url.endsWith("=zip") ? { filename: "research.zip", content: "UEsDBA==", mimeType: "application/zip", encoding: "base64" } :
      { filename: "research.md", content: "# 投研", mimeType: "text/markdown" }
  ));
  await exportResearchFile("markdown");
  await exportResearchFile("zip");
  assert.deepEqual(fetch.mock.calls.map(call => call.arguments[0]), [
    base + "/research/export?format=markdown", base + "/research/export?format=zip"
  ]);
  assert.deepEqual(saved, [
    { filename: "research.md", content: "# 投研", encoding: "utf-8" },
    { filename: "research.zip", content: "UEsDBA==", encoding: "base64" }
  ]);
});

const researchFixture = {
  id: "research-fixture", projectId: "", title: "演练作品", description: "", region: "cn",
  status: "provisional", capturedAt: "2026-12-11T06:03:00Z", publishedAt: "", event: "演练赛事", edition: "",
  track: "应用赛道", tier: "一等奖", institution: "",
  signals: {
    stars: 0, delta24h: null, delta7d: null, observation: "baseline", observedAt: "2026-12-11T06:04:00Z",
    latestCommitAt: "", vitality: "insufficient_evidence", license: "", licenseReview: "unknown", evidenceCount: 1, commitCount30d: null
  },
  evidence: [{ url: "https://www.example.org/result.pdf", label: "示例公示", kind: "attachment", sha256: "a".repeat(64),
    anchor: "page=2&row=5", quote: "演练作品 · 一等奖", mimeType: "application/pdf",
    fetchedAt: "2026-12-11T06:03:00Z", httpStatus: 200 }],
  associations: [{ url: "https://github.com/example/demo", title: "相似名称仓库", kind: "repository",
    status: "candidate", reason: "仍需核对团队" }]
};

test("research filters capture time, award state, evidence, licence and vitality together", async () => {
  const { filterResearch, researchDefaultFilters } = await vite.ssrLoadModule("/src/researchReading.ts");
  const target = {
    ...researchFixture, id: "matching", status: "confirmed",
    signals: { ...researchFixture.signals, licenseReview: "permissive", vitality: "confirmed_post_award_active", evidenceCount: 3 }
  };
  const stale = { ...target, capturedAt: "2026-12-01T06:03:00Z" };
  const foreign = { ...target, region: "global" };
  const lead = { ...target, status: "lead" };
  const places = [stale, researchFixture, target, foreign, lead];
  const filters = { ...researchDefaultFilters, region: "cn", status: "confirmed", capturedWithinDays: 7,
    vitality: "confirmed_post_award_active", licenseReview: "permissive", minEvidence: 2 };
  assert.deepEqual(filterResearch(places, filters, Date.parse("2026-12-11T08:00:00Z")), [target]);
  assert.equal(filterResearch(places, researchDefaultFilters).at(-1), stale);
});

test("article leads preserve dates, source and evidence without claiming repository metrics", async () => {
  const { ResearchRecord } = await vite.ssrLoadModule("/src/components/ResearchView.tsx");
  const { filterResearch, researchDefaultFilters } = await vite.ssrLoadModule("/src/researchReading.ts");
  const article = {
    ...researchFixture, status: "lead", title: "比赛公告", event: "", track: "", tier: "", publisher: "组委会",
    publishedAt: "2026-12-08", evidence: [{ ...researchFixture.evidence[0], kind: "notice" }],
    signals: { ...researchFixture.signals, vitality: "no_public_repo_found", stars: null, observedAt: "", observation: "none" },
    associations: []
  };
  const blog = {
    ...article, title: "软件选型指南", publisher: "技术博客",
    evidence: [...article.evidence, { ...article.evidence[0], kind: "feed" }, { ...article.evidence[0], kind: "repository" }],
    associations: researchFixture.associations, signals: researchFixture.signals
  };
  for (const item of [article, blog]) {
    const html = renderToStaticMarkup(createElement(ResearchRecord, { item, onOpenProject() {} }));
    assert.match(html, /资讯线索.*证据 · 1 份本地快照.*发布日期.*首次收录.*文章原文/s);
    assert.doesNotMatch(html, /未找到公开仓库|协议未声明|星标|许可证|提交|开发活动|待核验|待观测|获奖\/发布日/);
    assert.equal(filterResearch([item], researchDefaultFilters).length, 1);
    for (const filter of [{ vitality: item.signals.vitality }, { licenseReview: "unknown" }]) {
      assert.deepEqual(filterResearch([item], { ...researchDefaultFilters, ...filter }), []);
    }
  }
});

test("a repository submission is still a project before its award is verified", async () => {
  const { ResearchRecord } = await vite.ssrLoadModule("/src/components/ResearchView.tsx");
  const item = { ...researchFixture, status: "lead", tier: "",
    evidence: [{ ...researchFixture.evidence[0], kind: "repository" }] };
  const html = renderToStaticMarkup(createElement(ResearchRecord, { item, onOpenProject() {} }));
  assert.match(html, /早期线索.*最近提交观测.*星标 0/s);
  assert.doesNotMatch(html, /资讯线索/);
});

test("research record identifies provisional notice, missing baselines and candidate links", async () => {
  const { ResearchRecord } = await vite.ssrLoadModule("/src/components/ResearchView.tsx");
  const item = { ...researchFixture, description: "2026-12-10T00:31:57.190509Z，HTTP 200 OK。" +
    " https://api.github.com/repos/example/demo/commits " + "a".repeat(64) };
  const html = renderToStaticMarkup(createElement(ResearchRecord, { item, onOpenProject() {} }));
  assert.match(html, /拟授奖公示 · 一等奖/);
  assert.match(html, /首次观测基线（待后续复测增量）/);
  assert.match(html, /候选待核实关联/);
  assert.match(html, /aria-haspopup="dialog"/);
  assert.match(html, /证据 · 1 份本地快照/);
  assert.doesNotMatch(html, /第 2 页 · 第 5 行|HTTP 200|api\.github\.com|\.190509Z|[a-f0-9]{64}/);
  assert.doesNotMatch(html, /正式获奖|交叉核验通过|24 小时 [+]?0/);
});

test("research links the disclosed repository to diligence and retains unverified award status", async () => {
  const { ResearchRecord } = await vite.ssrLoadModule("/src/components/ResearchView.tsx");
  const item = {
    ...researchFixture,
    status: "lead",
    awardDate: "",
    reportedCompetitionResult: "AdventureX · 一等奖",
    repositoryLatestCommitAt: "2026-08-24T00:00:00Z",
    signals: { ...researchFixture.signals, latestActivityAt: "" }
  };
  const html = renderToStaticMarkup(createElement(ResearchRecord, {
    item, onOpenProject() {}, onOpenRepository() {}
  }));
  assert.match(html, /<button[^>]*>代码仓尽调<\/button>/);
  assert.match(html, /原文披露待核验 · AdventureX · 一等奖/);
  assert.match(html, /最近提交观测/);
  assert.match(html, /最近发版观测/);
  assert.match(html, /近 30 日提交 待观测/);
  assert.match(html, /近 90 日有提交的周数 待观测/);
  assert.doesNotMatch(html, /正式获奖|交叉核验通过/);
});

test("archive cards expose research evidence for awards without applying it to ordinary records", async () => {
  const { ArchivalFolioView } = await vite.ssrLoadModule("/src/components/ArchivalFolioView.tsx");
  const source = { id: "test-card", name: "Test card", award: {}, github: {}, metrics: [], sources: [] };
  const markup = section => renderToStaticMarkup(createElement(ArchivalFolioView, {
    records: [{ ...source, section }], compareIds: [], onSelectToLedger() {}, onToggleCompare() {}, onOpenResearch() {}
  }));
  assert.match(markup("awards"), /投研证据/);
  assert.doesNotMatch(markup("papers"), /投研证据/);
});

test("workspace opens old projects, attaches a scan and patches only requested local tracking fields", async t => {
  const { fetchWorkspaceProject, runDiligence, patchWorkspaceTracking } = await vite.ssrLoadModule("/src/services/apiClient.ts");
  const id = "获奖项目/12";
  const entry = { id, title: "旧项目", watching: false, state: "unread" };
  const req = t.mock.method(globalThis, "fetch", async () => Response.json(entry));
  const controller = new AbortController();
  assert.deepEqual(await fetchWorkspaceProject(id, controller.signal), entry);
  await runDiligence(" https://github.com/independent/tool ", id);
  await patchWorkspaceTracking(id, { watching: true, state: "pass", notes: "私人核查", passReasons: ["原始证据不足"] });
  const calls = req.mock.calls.map(call => call.arguments);
  const site = base + "/workspace/projects/" + encodeURIComponent(id);
  assert.equal(calls[0][0], site);
  assert.equal(calls[0][1].signal, controller.signal);
  assert.equal(calls[1][0], base + "/workspace/diligence");
  assert.equal(calls[1][1].method, "POST");
  assert.deepEqual(JSON.parse(calls[1][1].body), { query: "https://github.com/independent/tool", projectId: id });
  assert.equal(calls[2][0], site + "/tracking");
  assert.equal(calls[2][1].method, "PATCH");
  assert.deepEqual(JSON.parse(calls[2][1].body), { watching: true, state: "pass", notes: "私人核查", passReasons: ["原始证据不足"] });
});

test("the memo excludes private notes by default and passes explicit inclusion to native save", async t => {
  const { exportDiligenceMemo } = await vite.ssrLoadModule("/src/services/apiClient.ts");
  const saved = watchSavedFiles(t);
  const req = t.mock.method(globalThis, "fetch", async () =>
    Response.json({ filename: "ProofVault_尽调.md", content: "# 尽调", mimeType: "text/markdown" }));
  await exportDiligenceMemo("memo");
  await exportDiligenceMemo("memo", true);
  assert.deepEqual(req.mock.calls.map(call => call.arguments[0]), [false, true].map(flag =>
    base + "/workspace/projects/memo/memo?includeNotes=" + flag));
  assert.deepEqual(saved, Array.from({ length: 2 }, () => ({ filename: "ProofVault_尽调.md", content: "# 尽调", encoding: "utf-8" })));
});

test("project exports pin the displayed report and the saved note revision, and discard a cancelled export", async t => {
  const { exportDiligenceBrief, exportDiligenceMemo } = await vite.ssrLoadModule("/src/services/apiClient.ts");
  const saved = watchSavedFiles(t);
  const expectedCapturedAt = "2026-12-12T06:00:00.000000Z";
  const controller = new AbortController();
  let releaseBrief;
  const pending = new Promise(resolve => { releaseBrief = resolve; });
  const request = t.mock.method(globalThis, "fetch", async url => {
    if (url.includes("/brief?")) return pending;
    return Response.json({ filename: "fixture.md", content: "保存版本", mimeType: "text/markdown" });
  });
  await exportDiligenceMemo("project", true, { expectedCapturedAt, notesRevision: 4 });
  const cancelled = exportDiligenceBrief("project", "project", { expectedCapturedAt, signal: controller.signal });
  controller.abort();
  releaseBrief(Response.json({ filename: "fixture.html", content: "过期报告", mimeType: "text/html" }));
  await cancelled;
  assert.deepEqual(saved, [{ filename: "fixture.md", content: "保存版本", encoding: "utf-8" }]);
  const [[memoURL], [briefURL, init]] = request.mock.calls.map(call => call.arguments);
  const memoParams = new URLSearchParams(memoURL.split("?")[1]);
  assert.equal(memoParams.get("expectedCapturedAt"), expectedCapturedAt);
  assert.equal(memoParams.get("notesRevision"), "4");
  assert.ok(briefURL.endsWith("/brief?expectedCapturedAt=" + encodeURIComponent(expectedCapturedAt)));
  assert.equal(init.signal, controller.signal);
});

test("batch rescan returns individual failures and surfaces a concurrent rescan", async t => {
  const { refreshWatchlist, fetchWatchlist } = await vite.ssrLoadModule("/src/services/apiClient.ts");
  let requests = 0;
  const calls = t.mock.method(globalThis, "fetch", async () => {
    requests++;
    if (requests === 3) return Response.json({ detail: "盯盘复测正在运行" }, { status: 409 });
    return Response.json({ items: [{ id: "tracked" }], errors: [{ id: "unreachable", detail: "来源超时" }] });
  });
  await fetchWatchlist();
  assert.deepEqual((await refreshWatchlist()).errors, [{ id: "unreachable", detail: "来源超时" }]);
  await assert.rejects(refreshWatchlist(), /盯盘复测正在运行/);
  assert.deepEqual(calls.mock.calls.map(call => [call.arguments[0], call.arguments[1]?.method ?? "GET"]), [
    [base + "/workspace/watchlist", "GET"],
    [base + "/workspace/watchlist/refresh", "POST"],
    [base + "/workspace/watchlist/refresh", "POST"]
  ]);
});

test("one early-research switch is preserved by local search, web search and daily export", async t => {
  const { fetchProjects, fetchDailyArchiveDetail, searchLive } = await vite.ssrLoadModule("/src/services/apiClient.ts");
  watchSavedFiles(t);
  const fetches = t.mock.method(globalThis, "fetch", async () =>
    Response.json({ items: [], filename: "ProofVault.md", content: "", mimeType: "text/markdown" }));
  await fetchProjects({ region: "all", topic: "", q: "agent", onlyActive: false, sort: "updated", earlyResearch: true });
  await searchLive({ query: "agent", region: "all", section: "all", earlyResearch: true });
  await fetchDailyArchiveDetail("2026-12-11", "all", "all", undefined, true);
  await exportRecordsFile([], "markdown", true, { dates: ["2026-12-11"], earlyResearch: true });
  await fetchDailyArchiveDetail("2026-12-11");
  const args = fetches.mock.calls.map(call => call.arguments);
  assert.equal(new URL(args[0][0]).searchParams.get("earlyResearch"), "true");
  assert.equal(JSON.parse(args[1][1].body).earlyResearch, true);
  assert.equal(new URL(args[2][0]).searchParams.get("earlyResearch"), "true");
  assert.equal(JSON.parse(args[3][1].body).earlyResearch, true);
  assert.equal(new URL(args[4][0]).searchParams.has("earlyResearch"), false);
});

test("daily early-research filter keeps only evaluated early candidates and Windows opens the BYOK tab", async t => {
  const { applyEarlyResearch, initialSettingsTab } = await vite.ssrLoadModule("/src/workspaceReading.ts");
  const items = [{ id: "indie", researchCategory: "early" }, { id: "org", researchCategory: "major_org" },
    { id: "tutorial", researchCategory: "resource_list" }, { id: "unknown" }];
  assert.deepEqual(applyEarlyResearch(items, true).map(item => item.id), ["indie"]);
  assert.deepEqual(applyEarlyResearch(items, false), items);
  assert.equal(initialSettingsTab("?desktop=1&settings=api"), "models");
  assert.equal(initialSettingsTab("?settings=other"), null);
  const { App } = await vite.ssrLoadModule("/src/App.tsx");
  stubGlobal(t, "localStorage", { getItem: key => key === "pv_layout_v3" ? "daily" : null });
  stubGlobal(t, "window", { location: { search: "?settings=api" } });
  const html = renderToStaticMarkup(createElement(App));
  assert.match(html, /API Key/);
  assert.match(html, /线索发现视图.*每日内容分类/s);
  assert.doesNotMatch(html, /项目与名单穿透尽调/);
});

test("public subscription settings distinguish restoring defaults from disabling all feeds", async t => {
  const defaults = ["https://www.solidot.org/index.rss"];
  const request = t.mock.method(globalThis, "fetch", async (_url, options) => new Response(JSON.stringify({
    researchFeedDefaults: defaults,
    researchFeedUrls: JSON.parse(options.body).researchFeedUrls
  }), { status: 200 }));
  assert.deepEqual((await updateSettings({ researchFeedUrls: [] })).researchFeedUrls, []);
  const restored = await updateSettings({ researchFeedUrls: null });
  assert.equal(restored.researchFeedUrls, null);
  assert.deepEqual(restored.researchFeedDefaults, defaults);
  assert.equal(request.mock.callCount(), 2);
});

test("public WeChat diligence displays the publisher and keeps forensic evidence behind the audit button", async () => {
  const { DiligenceReportView } = await vite.ssrLoadModule("/src/components/DiligenceReportView.tsx");
  const url = "https://mp.weixin.qq.com/s/article";
  const report = {
    title: "公开文章", kind: "article", publisher: "公开科创公众号", url, facts: {},
    evidence: [{ url, sha256: "f".repeat(64), label: "公众号 HTML 原文", httpStatus: 200, mimeType: "text/html" }],
    signals: [], team: [], related: [], questions: []
  };
  const html = renderToStaticMarkup(createElement(DiligenceReportView, { report }));
  assert.match(html, /公开情报.*aria-haspopup="dialog".*证据 · 1 份本地快照.*公开科创公众号.*文章原文/s);
  assert.doesNotMatch(html, /最近开发活动|协议未声明|公开星标|获奖状态|公众号 HTML 原文|SHA-256|HTTP 200|[a-f0-9]{64}/);
});

test("the engineering report renders sourced facts and separates verified from candidate associations", async () => {
  const { DiligenceReportView } = await vite.ssrLoadModule("/src/components/DiligenceReportView.tsx");
  const digest = "a".repeat(64);
  const report = {
    title: "真实字段展示测试", kind: "repository", url: "https://github.com/independent/tool",
    description: "测量来自响应快照 2026-12-10T00:31:57.190509Z，HTTP 200 OK。", capturedAt: "2026-12-11T08:00:00Z", shape: "含测试与部署",
    facts: { stars: 0, commits30d: null, licenseReview: "unknown" },
    evidence: [{ url: "https://api.github.com/repos/independent/tool", sha256: digest, label: "目录树", anchor: "row=2", httpStatus: 200, mimeType: "application/json" }],
    signals: [{ label: "测试目录", value: "找到", detail: "收录目录树", evidence: [digest] }],
    team: [{ name: "Maintainer", role: "作者", affiliation: "", profileUrl: "", evidenceSha256: digest,
      publicLinks: [{ url: "https://www.python.org/about/", label: "公开主页", evidenceSha256: digest }], representativeRepositories: [] }],
    related: [{ status: "candidate", kind: "paper", title: "同名论文", url: "https://arxiv.org/abs/2601.12345", reason: "出处未互链", evidenceSha256: "" }],
    questions: ["评测是否可重现？"]
  };
  const html = renderToStaticMarkup(createElement(DiligenceReportView, { report }));
  assert.match(html, /证据 · 1 份本地快照.*含测试与部署.*团队归属.*Maintainer.*开源代码仓.*aria-haspopup="dialog"><span>公开星标<\/span><strong>0<\/strong>/s);
  assert.match(html, /待核实 1 项/);
  assert.doesNotMatch(html, /获奖状态|同名论文|公开主页|第 2 行|SHA-256|HTTP 200|api\.github\.com|[a-f0-9]{64}|\.190509Z/);
});

test("Chinese contest diligence shows official award status, classification and snapshot coordinates", async () => {
  const { DiligenceReportView } = await vite.ssrLoadModule("/src/components/DiligenceReportView.tsx");
  const pdf = "c".repeat(64);
  const sheet = "d".repeat(64);
  const report = {
    title: "竞赛作品展示测试", kind: "award", url: "https://example.edu.cn/competition", facts: {},
    awardStatus: "provisional", awardTier: "一等奖", awardEvent: "示例竞赛", awardInstitution: "示例大学",
    researchCategory: "early", team: [], questions: [],
    signals: [{ label: "奖项凭证", value: "官方名单", detail: "作品和奖级在同一条记录。", evidence: [pdf, sheet] }],
    evidence: [
      { url: "https://example.edu.cn/results.pdf", sha256: pdf, label: "公示名单 PDF", anchor: "page=2", httpStatus: 200 },
      { url: "https://example.edu.cn/results.xlsx", sha256: sheet, label: "公示名单表格", anchor: "sheet=公示名单&row=17", httpStatus: 200 }
    ],
    related: [
      { status: "verified", kind: "repository", title: "项目代码仓", url: "https://gitee.com/example/verified", reason: "学校交叉核对", evidenceSha256: pdf },
      { status: "candidate", kind: "demo", title: "同名演示", url: "https://www.bilibili.com/video/BV1234", reason: "待核对团队", evidenceSha256: "" }
    ]
  };
  const render = awardStatus => renderToStaticMarkup(createElement(DiligenceReportView, {
    report: { ...report, awardStatus, claims: [
      { kind: "repository-0", verdict: "match", value: report.related[0].url, evidence: [report.evidence[0]] },
      { kind: "award", verdict: awardStatus === "confirmed" ? "match" : "insufficient", evidence: [report.evidence[0]] },
    ] }
  }));
  const provisional = render("provisional");
  assert.match(provisional, /示例竞赛 · 一等奖.*证据 · 2 份本地快照.*拟授奖公示.*示例大学/s);
  assert.match(provisional, /href="https:\/\/gitee\.com\/example\/verified"[^>]*>开源代码仓/);
  assert.match(provisional, /仓库归属 · 匹配/);
  assert.doesNotMatch(provisional, /正式获奖|第 2 页|工作表 公示名单 · 第 17 行|BV1234|SHA-256|[a-f0-9]{64}/);
  assert.match(render("confirmed"), /正式获奖/);
  const unverified = render("unverified");
  assert.match(unverified, /获奖 · 证据不足/);
  assert.doesNotMatch(unverified, /一等奖|拟授奖公示|正式获奖/);
});

test("contest diligence shows only measured repository signals and historical deltas", async () => {
  const { DiligenceReportView } = await vite.ssrLoadModule("/src/components/DiligenceReportView.tsx");
  const report = {
    title: "投研观测测试", kind: "award", shape: "正式获奖作品", awardStatus: "confirmed", facts: { stars: 0, licenseReview: "unknown" },
    signals: [], evidence: [], team: [], related: [], questions: []
  };
  const investorSignals = {
    stars: 0, observation: "baseline", delta24h: null, delta7d: null, observedAt: "2026-12-11T08:00:00Z",
    latestCommitAt: "", commitCount30d: null, vitality: "insufficient_evidence",
    licenseReview: "unknown", license: "", evidenceCount: 1
  };
  const render = (signals, observedRepository) => renderToStaticMarkup(createElement(DiligenceReportView, {
    report: { ...report, investorSignals: signals, observedRepository, vitality: signals.vitality,
      related: [{ kind: "repository", url: observedRepository, status: "verified" }],
      claims: [{ kind: "repository-0", value: observedRepository, verdict: "match", evidence: [] }],
    }
  }));
  const baseline = render(investorSignals, "javascript:void(0)");
  assert.match(baseline, /证据不足.*公开星标.*<strong>0<\/strong>.*首次观测基线（待后续复测增量）/s);
  assert.match(baseline, /近 30 天提交<\/span><strong>—<\/strong>/);
  assert.doesNotMatch(baseline, /24 小时|近 7 日|javascript:/);
  const history = render({
    ...investorSignals, observation: "history", delta24h: 0, commitCount30d: 2, vitality: "confirmed_post_award_active",
    licenseReview: "copyleft", license: "AGPL-3.0", evidenceCount: 3
  }, "https://github.com/example/team-project");
  assert.match(history, /赛后曾有开发记录.*AGPL-3\.0 · 核对开源义务.*href="https:\/\/github\.com\/example\/team-project".*近 24 小时 0.*近 30 天提交<\/span><strong>2<\/strong>/s);
  assert.doesNotMatch(history, /近 7 日|首次观测基线/);
});

test("watchlist prioritizes recent real changes and uses an audit dialog for the comparison", async () => {
  const { ChangeComparison } = await vite.ssrLoadModule("/src/components/WorkspaceView.tsx");
  const { AuditEvidenceDrawer } = await vite.ssrLoadModule("/src/components/AuditEvidenceDrawer.tsx");
  const { latestChanges, orderWatchlist, compareValue } = await vite.ssrLoadModule("/src/workspaceReading.ts");
  const change = { kind: "license", title: "许可证变化", priority: 100, observedAt: "2026-12-11T00:00:00Z", window: "previous",
    previousValue: "MIT", currentValue: "AGPL-3.0", beforeSha256: "a".repeat(64), afterSha256: "b".repeat(64), textDiff: "+ pricing" };
  const second = { ...change, priority: 80 };
  const watched = [{ id: "only-baseline", changes: [], lastCheckedAt: "2026-12-12T00:00:00Z" }, { id: "material", changes: [second, change] }];
  assert.deepEqual(orderWatchlist(watched).map(row => row.id), ["material", "only-baseline"]);
  assert.deepEqual(latestChanges(watched[1]).map(row => row.priority), [100, 80]);
  assert.equal(compareValue(0), "0");
  const html = renderToStaticMarkup(createElement(ChangeComparison, { change }));
  assert.match(html, /许可证变化.*aria-haspopup="dialog">核对新旧快照/s);
  assert.doesNotMatch(html, /MIT|pricing|[a-f0-9]{64}/);
  const open = renderToStaticMarkup(createElement(AuditEvidenceDrawer, {
    request: { title: "许可证变化", change, initialTab: "diff" }, onClose() {}
  }));
  assert.match(open, /文本差异.*pricing.*MIT.*AGPL-3\.0/s);
});

test("list diligence submits pasted rows and encoded files and reads persistent progress", async t => {
  const { runBatchDiligence, fetchBatchDiligence } = await vite.ssrLoadModule("/src/services/apiClient.ts");
  const queued = { id: "隔离批次 / 示例", status: "queued", processed: 0, totalToCheck: 1 };
  const fetches = t.mock.method(globalThis, "fetch", async () => Response.json(queued));
  const signal = new AbortController().signal;
  const pasted = { text: "项目 | 高校 | 一等奖" };
  const file = { filename: "获奖名单.xlsx", content: "UEsDBA==" };
  assert.deepEqual(await runBatchDiligence(pasted, signal), queued);
  await runBatchDiligence(file, signal);
  await fetchBatchDiligence(queued.id, signal);
  const calls = fetches.mock.calls.map(call => call.arguments);
  assert.equal(calls[0][0], base + "/workspace/batches");
  assert.equal(calls[0][1].method, "POST");
  assert.deepEqual(JSON.parse(calls[0][1].body), pasted);
  assert.deepEqual(JSON.parse(calls[1][1].body), file);
  assert.equal(calls[2][0], base + "/workspace/batches/" + encodeURIComponent(queued.id));
  assert.equal(calls[2][1].signal, signal);
});

test("project and list HTML briefs use scoped GET and pass UTF-8 directly to native save", async t => {
  const { exportDiligenceBrief, fetchDiligenceExamples } = await vite.ssrLoadModule("/src/services/apiClient.ts");
  const saved = watchSavedFiles(t);
  const artifact = { filename: "调查简报.html", content: "<!doctype html><title>核验证据</title>", mimeType: "text/html" };
  const calls = t.mock.method(globalThis, "fetch", async url =>
    Response.json(url.endsWith("/examples") ? { items: [] } : artifact));
  assert.deepEqual(await fetchDiligenceExamples(), { items: [] });
  await exportDiligenceBrief("project", "单项");
  await exportDiligenceBrief("batch", "批次");
  assert.deepEqual(calls.mock.calls.map(c => c.arguments[0]), [
    base + "/workspace/examples", base + "/workspace/projects/" + encodeURIComponent("单项") + "/brief",
    base + "/workspace/batches/" + encodeURIComponent("批次") + "/brief"
  ]);
  assert.deepEqual(saved, [0, 1].map(() => ({ filename: artifact.filename, content: artifact.content, encoding: "utf-8" })));
});

test("list result folds other disciplines and places input anchors in the audit drawer", async () => {
  const { BatchResults } = await vite.ssrLoadModule("/src/components/BatchDiligenceView.tsx");
  const rows = [
    { title: "回归样本软件", institution: "测试大学", award: "测试赛事 · 一等奖", softwareTrack: "software",
      status: "pre_award_only_stalled", anchor: "sheet=名单&row=12", repositoryUrl: "https://github.com/example/target",
      projectId: "workspace-target", trackingState: "review" },
    { title: "回归样本土壤材料", softwareTrack: "other", status: "insufficient_evidence", anchor: "row=13" }
  ];
  const html = renderToStaticMarkup(createElement(BatchResults, {
    batch: { id: "test", rows, inputSha256: "a".repeat(64), capturedAt: "2026-12-11T04:00:00Z",
      totals: { total: 2, software: 1, verifiedRepositories: 1, postAwardActive: 0, stalled: 1, unresolved: 0 } }
  }));
  assert.match(html, /名单 2 行.*独立项目.*显示全学科原始记录/s);
  assert.match(html, /回归样本软件.*奖项 · 旧版待复核.*证据 · 1 份本地快照/s);
  assert.match(html, /核验名单原件/);
  assert.match(html, /<select aria-label="回归样本软件 跟进状态">.*value="review" selected="">待深看/s);
  assert.match(html, /名单 工作表 · 第 12 行/);
  assert.doesNotMatch(html, /回归样本土壤材料|sheet=名单|[a-f0-9]{64}/);
});

test("executive list KPIs use deterministic vitality and confirmed observed change windows", async () => {
  const { batchFilterMatches } = await vite.ssrLoadModule("/src/components/BatchDiligenceView.tsx");
  const { isRecentMajorChange } = await vite.ssrLoadModule("/src/executiveReading.ts");
  const target = {
    softwareTrack: "software", status: "recent_post_award_maintenance",
    awardClaim: { verdict: "match" }, repositoryClaims: [{ verdict: "match" }], activityClaim: { verdict: "match" },
    report: { key: "target-project", vitality: "recent_post_award_maintenance" }
  };
  const keys = new Set(["target-project"]);
  assert.equal(batchFilterMatches(target, "active", keys), true);
  assert.equal(batchFilterMatches(target, "review", keys), false);
  assert.equal(batchFilterMatches({ ...target, report: null, awardClaim: { verdict: "unchecked" } }, "review", keys), true);
  assert.equal(batchFilterMatches({ ...target, status: "insufficient_evidence" }, "active", keys), false);
  assert.equal(batchFilterMatches({ ...target, status: "confirmed_post_award_active" }, "active", keys), false);
  assert.equal(batchFilterMatches({ ...target, report: { vitality: "confirmed_post_award_active" } }, "active", keys), true);
  assert.equal(batchFilterMatches(target, "major", keys), true);
  assert.equal(batchFilterMatches({ ...target, softwareTrack: "other" }, "major", keys), false);
  const now = Date.parse("2026-12-12T12:00:00Z");
  assert.equal(isRecentMajorChange({ observedAt: "2026-12-06T12:00:00Z", priority: 60 }, now), true);
  assert.equal(isRecentMajorChange({ observedAt: "2026-12-04T12:00:00Z", priority: 100 }, now), false);
  assert.equal(isRecentMajorChange({ observedAt: "2026-12-13T12:00:00Z", priority: 100 }, now), false);
  assert.equal(isRecentMajorChange({ observedAt: "2026-12-12T11:00:00Z", priority: 45 }, now), false);
});

test("research default excludes other disciplines and exact date labels preserve historical precision", async () => {
  const { filterResearch, researchDefaultFilters } = await vite.ssrLoadModule("/src/researchReading.ts");
  const { ProjectEvidenceDates } = await vite.ssrLoadModule("/src/components/ProjectEvidenceDates.tsx");
  const items = [{ ...researchFixture, id: "software", softwareTrack: "software" }, { ...researchFixture, id: "other", softwareTrack: "other" }];
  assert.deepEqual(filterResearch(items, researchDefaultFilters).map(row => row.id), ["software"]);
  assert.deepEqual(filterResearch(items, { ...researchDefaultFilters, showAllDisciplines: true }).map(row => row.id), ["software", "other"]);
  const html = renderToStaticMarkup(createElement(ProjectEvidenceDates, {
    eventDate: "2025", firstCapturedAt: "2026-12-10", latestActivityAt: "2026-12-04"
  }));
  assert.match(html, /获奖\/发布日.*2025 年.*最近开发活动.*dateTime="2026-12-04".*首次捕获日.*2026-12-10/s);
});

test("rechecking a historical batch starts a new operation, transport retries retain their ID", async t => {
  const { retryBatchDiligence } = await vite.ssrLoadModule("/src/services/apiClient.ts");
  const calls = [];
  stubGlobal(t, "fetch", async (url, init) => {
    assert.ok(url.endsWith("/workspace/batches/failed-parent/retry"));
    calls.push(JSON.parse(init.body));
    return Response.json({});
  });
  const input = { mode: "failed" };
  await retryBatchDiligence("failed-parent", input);
  await retryBatchDiligence("failed-parent", input);
  assert.match(calls[0].operationId, /^[A-Za-z0-9_-]{1,64}$/);
  assert.notEqual(calls[0].operationId, calls[1].operationId);
  await retryBatchDiligence("failed-parent", input, calls[0].operationId);
  assert.deepEqual(calls[2], calls[0]);
  assert.deepEqual(input, { mode: "failed" });
});

test("forked update sources only offer manual downloads even with old auto-update preferences", async () => {
  const { SettingsAndManualModal } = await vite.ssrLoadModule("/src/components/SettingsAndManualModal.tsx");
  const { createDefaultSettings, createDefaultUpdaterStatus } = await vite.ssrLoadModule("/src/services/apiClient.ts");
  const settings = { ...createDefaultSettings(), githubUpdateRepo: "octo/ProofVault", autoUpdateCheck: true, autoUpdateDownload: true };
  const updaterStatus = {
    ...createDefaultUpdaterStatus(settings), state: "downloaded", sha256Verified: true,
    canSelfReplace: true, downloadedPath: "manual-update.pkg"
  };
  const html = renderToStaticMarkup(createElement(SettingsAndManualModal, {
    openTab: "updater", backendOnline: true, schedules: [], settings, updaterStatus
  }));
  assert.match(html, /非官方仓库仅支持手动检查和下载/);
  assert.match(html, /仅手动下载/);
  assert.match(html, /manual-update\.pkg/);
  assert.doesNotMatch(html, /立即安装并重启|一键拉取并更新/);
  assert.equal(html.match(/role="switch"[^>]*disabled=""[^>]*aria-checked="false"/g)?.length, 2);
});

test("updater status limits legacy desktop capabilities to the exact official repo", async t => {
  const { createDefaultSettings, createDefaultUpdaterStatus, fetchUpdaterStatus, DEFAULT_GITHUB_UPDATE_REPO } =
    await vite.ssrLoadModule("/src/services/apiClient.ts");
  stubGlobal(t, "window", { __PROOFVAULT_API_BASE__: base, location: { search: "?desktop=1" } });
  const prefs = { ...createDefaultSettings(), autoUpdateCheck: true, autoUpdateDownload: true };
  const legacy = createDefaultUpdaterStatus(prefs);
  assert.equal(legacy.canSelfReplace, true);
  const repo = DEFAULT_GITHUB_UPDATE_REPO + "-fork";
  const fallback = createDefaultUpdaterStatus({ ...prefs, githubUpdateRepo: repo });
  const request = t.mock.method(globalThis, "fetch", async () => Response.json({ ...legacy, repo }));
  for (const status of [fallback, await fetchUpdaterStatus()]) {
    assert.equal(status.canSelfReplace, false);
    assert.equal(status.autoUpdateCheck, false);
    assert.equal(status.autoUpdateDownload, false);
    assert.notEqual(status.installMode, "self_replace");
  }
  request.mock.mockImplementation(async () => Response.json({ ...legacy, repo: DEFAULT_GITHUB_UPDATE_REPO.toUpperCase() }));
  assert.equal((await fetchUpdaterStatus()).canSelfReplace, true);
});

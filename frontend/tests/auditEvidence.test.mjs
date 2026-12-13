import assert from "node:assert/strict";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer } from "vite";

const vite = await createServer({
  root: fileURLToPath(new URL("../", import.meta.url)),
  configFile: false, appType: "custom", optimizeDeps: { noDiscovery: true },
  server: { middlewareMode: true, hmr: false, ws: false, watch: null },
});
after(() => vite.close());
const { AuditEvidenceDrawer, readAuditSnapshot } = await vite.ssrLoadModule("/src/components/AuditEvidenceDrawer.tsx");

const sha256 = "a".repeat(64);
const source = {
  url: "https://api.github.com/repos/sample/tool",
  label: "公开开发记录",
  quote: "记录包含项目提交",
  sha256,
  httpStatus: 200,
  anchor: "page=3&row=9",
  fetchedAt: "2026-12-10T00:31:57.190509Z",
  mimeType: "application/json",
};

function markup(request) {
  return renderToStaticMarkup(createElement(AuditEvidenceDrawer, { request, onClose() {} }));
}

test("the audit drawer is mounted on demand and highlights the linked claim excerpt", () => {
  assert.equal(markup(null), "");
  const body = markup({
    title: "技术项目", evidence: [source], focusClaim: "commits",
    claims: [
      { id: "commits", label: "代码提交", value: 12, evidence: [sha256], verdict: "match" },
      { id: "unknown", label: "待核验许可", value: null, evidence: [sha256], verdict: "insufficient" },
      { id: "legacy", label: "旧统计", value: 4321, evidence: [sha256] },
    ],
  });
  assert.match(body, /<dialog[^>]*aria-modal="true"/);
  assert.match(body, /证据核对/);
  assert.match(body, /data-audit-focus="true"/);
  assert.match(body, /<mark>记录包含项目提交<\/mark>/);
  assert.match(body, /pv-audit-verified">匹配/);
  assert.match(body, /证据不足/);
  assert.match(body, /旧统计.*4,321.*pv-audit-review">旧版待复核/s);
  assert.equal([...body.matchAll(/class="pv-audit-tag pv-audit-verified"/g)].length, 1);
});

test("audit credentials carry precise date, anchor and only the short default fingerprint", () => {
  const body = markup({ title: "技术项目", evidence: [source], focusEvidence: sha256 });
  assert.match(body, /API 端点/);
  assert.match(body, /第 3 页 · 第 9 行/);
  assert.match(body, /2026-12-10 00:31:57Z/);
  assert.doesNotMatch(body, /190509/);
  assert.match(body, /HTTP 200/);
  assert.match(body, /复制 SHA-256/);
  assert.match(body, /查看本地快照/);
  assert.doesNotMatch(body, new RegExp(sha256));
});

test("award source positions use one-based record numbers and preserve unknown anchors", () => {
  const body = markup({ title: "获奖作品", evidence: [
    { ...source, anchor: "award=1" }, { ...source, anchor: "award=0" },
  ] });
  assert.match(body, /第 1 条获奖记录/);
  assert.match(body, /award=0/);
});

test("the drawer reads snapshot bytes through local exact-digest preview while the source is offline", async t => {
  const fetch = t.mock.method(globalThis, "fetch", async url => {
    assert.match(url, /^http:\/\/127\.0\.0\.1:18765\/api\/v1\/research\/snapshots\//);
    assert.match(url, /mimeType=application%2Fjson&offset=0$/);
    return Response.json({ sha256, text: "本机冻结原文", kind: "json", nextOffset: null });
  });
  assert.deepEqual(await readAuditSnapshot(source), {
    sha256, text: "本机冻结原文", kind: "json", nextOffset: null, match: "exact",
  });
  assert.equal(fetch.mock.callCount(), 1);
  fetch.mock.mockImplementation(async () => Response.json({ sha256: "b".repeat(64), text: "其他版本" }));
  await assert.rejects(readAuditSnapshot(source), /快照版本与所选指纹不一致/);
});

test("historical URL evidence falls back to matching local captures only", async t => {
  const fetch = t.mock.method(globalThis, "fetch", async url => {
    if (url.includes("/preview?")) return Response.json({ detail: "not a blob" }, { status: 404 });
    assert.match(url, new RegExp("sha256=" + sha256 + "$"));
    return Response.json({ snapshotMatch: "exact", snapshotSha256: sha256, latestText: "旧版快照" });
  });
  const result = await readAuditSnapshot({ ...source, allowLatest: true });
  assert.equal(result.match, "exact");
  assert.equal(result.text, "旧版快照");
  assert.equal(fetch.mock.callCount(), 2);
});

test("watchlist diff presents both fingerprinted observations and added/removed text", () => {
  const body = markup({ title: "技术项目", change: {
    title: "README 更新", kind: "readme", detail: "发布记录变化",
    previousValue: "旧版", currentValue: "新版", beforeSha256: sha256,
    afterSha256: "b".repeat(64), observedAt: "2026-12-11T04:01:03.123456Z", window: "previous",
    textDiff: "-移除\n+新增",
  } });
  assert.match(body, /跨期对比/);
  assert.match(body, /上次留存/);
  assert.match(body, /本次留存/);
  assert.match(body, /data-diff="removed">-移除/);
  assert.match(body, /data-diff="added">\+新增/);
  assert.match(body, /2026-12-11 04:01:03Z/);
});

test("archived metrics show their own conditions and exact excerpt, and legacy decisions stay pending", async () => {
  const { archiveAudit } = await vite.ssrLoadModule("/src/components/ExecutiveEvidence.tsx");
  const quote = "The public corpus recall was 91.2%.";
  const packet = archiveAudit({
    name: "Evidence fixture",
    sources: [{ ...source, title: source.label, httpCode: 200, rawSha256: sha256, quote: "General capture." }],
    metrics: [{ label: "召回率", value: "91.2%", refIdx: 0, evidence: {
      status: "matched", condition: "公开语料库", quote, anchor: "row=9", origin: "public_source",
    } }],
    unverifiedMetrics: [{ label: "旧准确率", value: "91.2%", refIdx: 0, evidence: {
      status: "insufficient_evidence", reason: "旧版待复核", origin: "legacy",
    } }],
  });
  const body = markup({ ...packet, focusClaim: "0" });
  assert.match(body, /召回率 · 公开语料库/);
  assert.match(body, /<mark>The public corpus recall was 91\.2%\.<\/mark>/);
  assert.match(body, /旧准确率.*旧版待复核.*pv-audit-review">证据不足/s);
  assert.equal([...body.matchAll(/class="pv-audit-tag pv-audit-verified"/g)].length, 1);
});

test("a decision identifies the exact URL and row even if two snapshots have the same bytes", async () => {
  const { auditDecision } = await vite.ssrLoadModule("/src/components/AuditEvidenceDrawer.tsx");
  const evidence = [
    { ...source, label: "其他仓库", url: "https://api.github.com/repos/another/owner" },
    { ...source, label: "另一奖项", anchor: "page=3&row=8" },
    { ...source, label: "正确记录" },
  ];
  const claims = [auditDecision("activity", { verdict: "match", evidence: [source] }, "赛后开发活动")];
  const body = markup({ title: "测试", claims, evidence });
  assert.match(body, /查看凭证 · 正确记录/);
  assert.doesNotMatch(body, /查看凭证 · (?:另一奖项|其他仓库)/);
  const missing = markup({ title: "测试", claims, evidence: evidence.slice(0, 2) });
  assert.match(missing, /暂无指向该声明的冻结快照/);
});

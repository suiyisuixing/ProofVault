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
const { BatchResults, batchFilterMatches } = await vite.ssrLoadModule("/src/components/BatchDiligenceView.tsx");

const project = {
  title: "同一作品", projectId: "project-shared", trackingState: "review",
  report: { key: "shared", vitality: "confirmed_post_award_active", awardEvent: "赛事乙", awardTier: "一等奖" },
  softwareTrack: "software", disposition: "valid", checkStatus: "complete", checkReason: "公开核验任务已完成",
  award: "赛事乙 · 一等奖", awardClaim: { verdict: "match", reason: "正式结果支持该奖级" },
  status: "confirmed_post_award_active", activityClaim: { verdict: "match", reason: "活动发生在获奖日之后" },
  repositoryClaims: [{ verdict: "match", value: "https://github.com/fixture/row" }],
};
const wrong = {
  ...project, award: "赛事甲 · 三等奖", status: "insufficient_evidence",
  awardClaim: { verdict: "insufficient", reason: "未找到同一届赛事的正式记录" },
  activityClaim: { verdict: "unchecked", reason: "获奖基准尚未核验" },
};

function renderedRows(rows) {
  const html = renderToStaticMarkup(createElement(BatchResults, {
    batch: { id: "fixture", inputSha256: "a".repeat(64), capturedAt: "2026-12-11T04:00:00Z",
      rows: rows.map((row, index) => ({ anchor: "row=" + (index + 1), ...row })),
      totals: { total: rows.length, software: rows.length, verifiedRepositories: 1, unresolved: 0 } },
  }));
  const body = html.match(/<tbody[^>]*>(.*?)<\/tbody>/s)[1];
  return [...body.matchAll(/<tr[^>]*>(.*?)<\/tr>/gs)].map(match => match[1]);
}

test("batch rows never borrow another award's development record, for either order or a single row", () => {
  for (const input of [[wrong, project], [project, wrong], [wrong], [project]]) {
    const rows = renderedRows(input);
    assert.equal(rows.length, input.length);
    input.forEach((row, pos) => {
      assert.ok(rows[pos].includes(row.award));
      if (row === wrong) {
        assert.doesNotMatch(rows[pos], /赛后曾有开发记录|赛后近期有多周提交|仅观测到赛前|公开核验任务已完成/);
        assert.match(rows[pos], /奖项 · 证据不足.*未找到同一届赛事的正式记录.*赛后活动 · 未检查/s);
      } else {
        assert.match(rows[pos], /奖项 · 匹配.*赛后曾有开发记录/s);
      }
    });
  }
});

test("recent filter and badge require both verdicts and the row's own time window", () => {
  const recent = { ...project, status: "recent_post_award_maintenance" };
  const keys = new Set();
  const nestedRecent = { ...project.report, vitality: recent.status };
  assert.equal(batchFilterMatches(recent, "active", keys), true);
  assert.match(renderedRows([recent])[0], /赛后近期有多周提交/);
  for (const row of [
    { ...project, report: nestedRecent },
    { ...recent, report: nestedRecent, activityClaim: { verdict: "insufficient" } },
    { ...recent, report: nestedRecent, awardClaim: { verdict: "conflict" } },
    { ...recent, report: nestedRecent, disposition: "excluded" },
    { ...recent, report: nestedRecent, checkStatus: "failed" },
  ]) {
    assert.equal(batchFilterMatches(row, "active", keys), false);
    assert.doesNotMatch(renderedRows([row])[0], /赛后近期有多周提交/);
  }
});

test("same-day timing remains uncertain and another award cannot imply prior activity", () => {
  const sameDay = { ...project, status: "same_day_timing_unknown", activityClaim: { verdict: "insufficient" } };
  const prior = { ...wrong, status: "pre_award_only_stalled", report: { vitality: "pre_award_only_stalled" } };
  const [dayRow, wrongRow] = renderedRows([sameDay, prior]);
  assert.match(dayRow, /活动与获奖同日 · 先后未知/);
  assert.doesNotMatch(dayRow + wrongRow, /赛后曾有开发记录|仅观测到赛前/);
});

test("a stale project ID cannot enable follow-up, bulk enrollment or watch changes after reclassification or failure", () => {
  const keys = new Set([project.projectId, project.report.key]);
  assert.match(renderedRows([project])[0], /加入盯盘池.*跟进状态/s);
  for (const row of [
    { ...project, checkStatus: "failed", report: null, error: "新的来源读取失败" },
    { ...project, checkStatus: "complete", report: null },
    { ...project, checkStatus: "unchecked", softwareTrack: "unknown" },
    { ...project, disposition: "duplicate" },
    { ...project, disposition: "excluded" },
    { ...project, checkStatus: "pending" },
  ]) {
    assert.doesNotMatch(renderedRows([row])[0], /加入盯盘池|跟进状态/);
    assert.equal(batchFilterMatches(row, "major", keys), false);
  }
  assert.equal(batchFilterMatches({ ...project, softwareTrack: "other" }, "major", keys), false);
});

test("batch table decodes worksheet names and shows readable source positions", () => {
  for (const [anchor, expected] of [
    ["sheet=%E8%8E%B7%E5%A5%96&row=2", "获奖 工作表 · 第 2 行"],
    ["sheet=A%2BB+%26+C&row=10", "A+B &amp; C 工作表 · 第 10 行"],
    ["row=2", "第 2 行"],
    ["page=4&row=8", "第 4 页 · 第 8 行"],
    ["table=1&row=5", "表 1 · 第 5 行"],
  ]) {
    const [html] = renderedRows([{ ...project, anchor }]);
    assert.ok(html.includes(expected));
    assert.doesNotMatch(html, /sheet=|page=|table=|row=|%E8%/);
  }
});

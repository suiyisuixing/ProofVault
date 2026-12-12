import type { ProjectEvidenceFields, ResearchVitality } from "../types/research";
import { vitalityLabel } from "../researchReading";

function calendarDate(date: Date): string {
  return [date.getFullYear(), date.getMonth() + 1, date.getDate()]
    .map((part, index) => String(part).padStart(index === 0 ? 4 : 2, "0")).join("-");
}

export function businessDate(value?: string): string {
  if (!value) return "待核验";
  if (/^\d{4}$/.test(value)) return value + " 年";
  if (/^\d{4}-\d{2}(?:-\d{2})?$/.test(value)) return value;
  const instant = new Date(value);
  return Number.isNaN(instant.getTime()) ? "待核验" : calendarDate(instant);
}

export function exactBusinessTime(value?: string): string | undefined {
  if (!value || !/[T ]\d{2}:\d{2}/.test(value)) return undefined;
  const instant = new Date(value);
  if (Number.isNaN(instant.getTime())) return undefined;
  const local = [instant.getHours(), instant.getMinutes(), instant.getSeconds()]
    .map(part => String(part).padStart(2, "0")).join(":");
  return calendarDate(instant) + " " + local + " 本地 / " + instant.toISOString().slice(0, 19).replace("T", " ") + " UTC";
}

export function ageInDays(value?: string, now = new Date()): number | undefined {
  const day = businessDate(value);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) return undefined;
  const delta = (Date.parse(calendarDate(now)) - Date.parse(day)) / 86_400_000;
  return Number.isFinite(delta) && delta >= 0 ? delta : undefined;
}

export function BusinessDate({ value, intent, now }: { value?: string; intent?: "activity" | "capture"; now?: Date }) {
  const day = businessDate(value);
  const age = intent && ageInDays(value, now);
  const relative = age === 0 ? (intent === "capture" ? "今日新收录" : "今日有开发活动")
    : typeof age === "number" && age > 0 && age <= 30 && intent === "activity" ? age + " 天前" : "";
  return <time className="tabular-nums" dateTime={day === "待核验" ? undefined : day.replace(" 年", "")}
    title={exactBusinessTime(value)}>{relative || day}</time>;
}

export function ArticleEvidenceDates({ publishedAt, capturedAt }: { publishedAt?: string; capturedAt?: string }) {
  if (!publishedAt && !capturedAt) return null;
  return <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-[var(--pv-text-secondary)]">
    {publishedAt && <span>发布日期 <BusinessDate value={publishedAt} /></span>}
    {capturedAt && <span>首次收录 <BusinessDate value={capturedAt} /></span>}
  </div>;
}

export function ProjectEvidenceDates({
  awardDate, eventDate, firstCapturedAt, latestActivityAt, latestCommitAt, latestReleaseAt,
  activityObservedAt, commits30d, activeWeeks90d, activityLimits, compact = false
}: ProjectEvidenceFields & { compact?: boolean }) {
  const hasObservations = Boolean(latestCommitAt || latestReleaseAt || activityObservedAt || activityLimits?.length);
  const records = hasObservations
    ? [["最近提交观测", latestCommitAt, "activity"], ["最近发版观测", latestReleaseAt, "activity"]] as const
    : [["最近开发活动", latestActivityAt, "activity"]] as const;
  return (
    <div className="space-y-1">
      <dl className="flex flex-wrap gap-x-4 gap-y-1 text-xs leading-5 text-[var(--pv-text-secondary)]">
        {([
          ["获奖/发布日", awardDate || eventDate, undefined], ...records,
          ["首次捕获日", firstCapturedAt, "capture"]
        ] as const).filter(([, value]) => !compact || Boolean(value)).map(([label, value, intent]) => <div key={label} className="inline-flex flex-wrap gap-x-1.5">
          <dt>{label}</dt><dd className="font-medium text-[var(--pv-text)]"><BusinessDate value={value} intent={intent} /></dd>
        </div>)}
        {activityObservedAt && <div className="inline-flex flex-wrap gap-x-1.5">
          <dt>观测时刻</dt><dd title={exactBusinessTime(activityObservedAt)}>{exactBusinessTime(activityObservedAt) || activityObservedAt}</dd>
        </div>}
        {(commits30d != null || activeWeeks90d != null) && hasObservations &&
          ([[ "近 30 日提交", commits30d ], [ "近 90 日有提交的周数", activeWeeks90d ]] as const)
            .map(([label, value]) => <div key={label} className="inline-flex flex-wrap gap-x-1.5">
              <dt>{label}</dt><dd className="font-medium text-[var(--pv-text)]">{value ?? "待观测"}</dd>
            </div>)}
      </dl>
      {!!activityLimits?.length && <p className="text-xs text-[var(--pv-text-secondary)]">{activityLimits.join(" · ")}</p>}
    </div>
  );
}

export function ProjectVitality({ value }: { value?: ResearchVitality }) {
  const tone = value === "recent_post_award_maintenance" ? "positive"
    : value === "recent_activity_award_date_unknown" ? "info"
    : value === "no_public_repo_found" || value === "confirmed_post_award_active" ? "neutral" : "review";
  return <span className="executive-chip" data-tone={tone}>{vitalityLabel(value)}</span>;
}

export function DisciplineToggle({ enabled, onChange }: { enabled: boolean; onChange: (enabled: boolean) => void }) {
  return <label className="inline-flex items-center gap-1.5 text-xs text-[var(--pv-text-secondary)]">
    <input type="checkbox" checked={enabled} onChange={event => onChange(event.target.checked)} />
    显示全学科原始记录
  </label>;
}

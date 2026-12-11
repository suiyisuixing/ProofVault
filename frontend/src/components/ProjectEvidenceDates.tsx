import type { ProjectEvidenceFields, ResearchVitality } from "../types/research";
import { vitalityLabel } from "../researchReading";

const localDate = new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium" });

function evidenceDate(value?: string): string {
  if (!value) return "待核验";
  if (/^\d{4}$/.test(value)) return value + " 年";
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) return value;
  const instant = new Date(value);
  return Number.isNaN(instant.getTime()) ? "待核验" : localDate.format(instant);
}

export function ProjectEvidenceDates({ awardDate, eventDate, firstCapturedAt, latestActivityAt }: ProjectEvidenceFields) {
  return (
    <dl className="flex flex-wrap gap-x-4 gap-y-1 text-xs leading-5 text-[var(--pv-text-secondary)]">
      {([
        ["获奖/发布日", awardDate || eventDate], ["首次捕获日", firstCapturedAt], ["最新开发异动日", latestActivityAt]
      ] as const).map(([label, value]) => <div key={label} className="inline-flex flex-wrap gap-x-1.5">
        <dt>{label}</dt><dd className="font-medium tabular-nums text-[var(--pv-text)]">{evidenceDate(value)}</dd>
      </div>)}
    </dl>
  );
}

export function ProjectVitality({ value }: { value?: ResearchVitality }) {
  const tone = value === "confirmed_post_award_active" ? "text-[var(--pv-verified-fg)]"
    : value === "pre_award_only_stalled" ? "text-[var(--pv-stale-fg)]" : "text-[var(--pv-text-secondary)]";
  return <span className={"text-xs font-semibold " + tone}>{vitalityLabel(value)}</span>;
}

export function DisciplineToggle({ enabled, onChange }: { enabled: boolean; onChange: (enabled: boolean) => void }) {
  return <label className="inline-flex items-center gap-1.5 text-xs text-[var(--pv-text-secondary)]">
    <input type="checkbox" checked={enabled} onChange={event => onChange(event.target.checked)} />
    显示全学科原始记录
  </label>;
}

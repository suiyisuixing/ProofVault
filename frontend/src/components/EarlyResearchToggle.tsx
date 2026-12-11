export function EarlyResearchToggle({ enabled, onChange }: { enabled: boolean; onChange: (enabled: boolean) => void }) {
  return (
    <button type="button" aria-pressed={enabled} onClick={() => onChange(!enabled)}
      title="只显示有独立团队或高校项目线索的条目，筛掉成熟机构官方仓、资料合集与身份未核验项"
      className={"min-h-8 rounded-lg border px-2.5 py-1.5 text-xs font-semibold focus-visible:outline-2 focus-visible:outline-[var(--pv-primary)] " +
        (enabled ? "border-[var(--pv-primary)] bg-[var(--pv-primary-soft)] text-[var(--pv-primary-soft-fg)]" :
          "border-[var(--pv-border)] bg-[var(--pv-surface)] text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)]")}
    >早期投研模式</button>
  );
}

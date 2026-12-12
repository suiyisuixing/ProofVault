import type { WorkspaceChange } from "./types/workspace";

const week = 7 * 24 * 60 * 60 * 1000;

export function isRecentMajorChange(change: WorkspaceChange, now = Date.now()): boolean {
  const observed = Date.parse(change.observedAt);
  // Existing backend priorities put meaningful risk and opportunity events at 60–100.
  return (change.priority ?? 0) >= 60 && observed >= now - week && observed <= now;
}

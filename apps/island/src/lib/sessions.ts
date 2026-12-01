/** What an agent session's stored status means right now, shared by the notch, the Office and the phone. */
import { useEffect, useState } from "react";
import type { AgentSession } from "./core";

export const AGENT_NAME: Record<string, string> = {
  claude: "Claude Code", codex: "Codex", antigravity: "Antigravity", gemini: "Gemini CLI", cursor: "Cursor",
};
export const agentName = (id: string) => AGENT_NAME[id] ?? id;

export const STATUS_LABEL = { idle: "Idle", working: "Working", waiting: "Needs you", done: "Done" } as const;

/**
 * Agents don't always send Stop or SessionEnd (Claude desktop can sit on "working" for hours
 * with no events), so the stored status alone can't be trusted: a session that has gone
 * silent is "quiet", not busy.
 */
export type Freshness = "waiting" | "working" | "quiet" | "done-recent" | "done" | "idle";
/** A working session with no event for this long has probably stopped without saying so. */
const WORKING_FRESH_S = 3 * 60;
/** An unanswered question goes stale after this; the agent has likely moved on or timed out. */
const WAITING_FRESH_S = 15 * 60;
/** How long a finished session still counts as news. */
const DONE_RECENT_S = 60;
/** Sessions this old are left out of the lists. */
export const LIST_MAX_AGE_S = 24 * 3600;

export function sessionFreshness(a: Pick<AgentSession, "status" | "last_event_at">, nowSec: number): Freshness {
  const age = nowSec - a.last_event_at;
  switch (a.status) {
    case "waiting": return age <= WAITING_FRESH_S ? "waiting" : "quiet";
    case "working": return age <= WORKING_FRESH_S ? "working" : "quiet";
    case "done": return age <= DONE_RECENT_S ? "done-recent" : "done";
    default: return "idle";
  }
}

/** Fresh states expire on a clock, not on an event, so something must re-render when they do. */
export const isTransient = (f: Freshness) => f === "waiting" || f === "working" || f === "done-recent";

/** The current time in seconds, refreshed every `everyMs` while `live` is true. */
export function useNowSec(live: boolean, everyMs = 15_000): number {
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    setNow(Date.now() / 1000);
    if (!live) return;
    const t = setInterval(() => setNow(Date.now() / 1000), everyMs);
    return () => clearInterval(t);
  }, [live, everyMs]);
  return now;
}

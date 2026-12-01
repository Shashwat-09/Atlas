/** Turns the session stream into what the Office draws: who sits where, and what each one is doing. */
import type { AgentSession, Helper, Permission } from "../lib/core";
import { agentName, LIST_MAX_AGE_S, sessionFreshness } from "../lib/sessions";
import type { Mood } from "../island/Eyes";

/**
 * waiting: needs you. helping: the session has stopped, but its helpers are still at work.
 * quiet: it stopped sending events without saying it was done.
 */
export type DeskState = "waiting" | "working" | "helping" | "done" | "quiet" | "idle";

export interface Desk {
  a: AgentSession;
  state: DeskState;
  /** Open requests from this session and its helpers, oldest first. */
  asks: Permission[];
  helpers: Helper[];
}

export interface Floor {
  desks: Desk[];
  /** Sessions with nothing going on lately. */
  resting: Desk[];
  /** Requests whose session isn't on the floor; they still have to be answerable. */
  orphans: Permission[];
}

/** A session with nothing going on leaves its desk after this long. */
const DESK_KEEP_S = 10 * 60;
/** A finished helper stays this long, so you see it finish. The core drops it at its next event. */
const HELPER_DONE_S = 45;
/** Silent helpers were probably interrupted: no event says so. */
const HELPER_SILENT_S = 15 * 60;

export const STATE_LABEL: Record<DeskState, string> = {
  waiting: "Needs you", working: "Working", helping: "Waiting on helpers", done: "Done", quiet: "Quiet", idle: "Idle",
};

/** The status dot's class: shape and colour, shared with the notch and the phone. */
export const STATE_DOT: Record<DeskState, string> = {
  waiting: "waiting", working: "working", helping: "working", done: "done", quiet: "idle", idle: "idle",
};

export const MOOD: Record<DeskState, Mood> = {
  waiting: "alert", working: "working", helping: "idle", done: "happy", quiet: "asleep", idle: "idle",
};

export function visibleHelpers(a: AgentSession, now: number): Helper[] {
  return (a.subagents ?? []).filter((h) =>
    now - h.last_event_at <= (h.status === "done" ? HELPER_DONE_S : HELPER_SILENT_S));
}

export function deskFor(a: AgentSession, permissions: Permission[], now: number): Desk {
  const asks = permissions.filter((p) => p.session_id === a.id);
  const asking = new Set(asks.map((p) => p.agent_id).filter(Boolean));
  const helpers = visibleHelpers(a, now).map((h) =>
    asking.has(h.id) && h.status !== "waiting" ? { ...h, status: "waiting" as const } : h);
  const fresh = sessionFreshness(a, now);
  let state: DeskState;
  if (asks.length || fresh === "waiting") state = "waiting";
  else if (fresh === "working") state = a.turn_over && helpers.some((h) => h.status !== "done") ? "helping" : "working";
  else if (fresh === "done" || fresh === "done-recent") state = "done";
  else state = fresh;
  return { a, state, asks, helpers };
}

/**
 * Seats stay put: a desk keeps its place however often its session sends events (the stream
 * moves the newest first), so you can find an agent by where it sits.
 */
export class Seating {
  private seats = new Map<string, number>();
  private next = 0;

  arrange(agents: AgentSession[], permissions: Permission[], now: number): Floor {
    const here = agents.filter((a) => now - a.last_event_at <= LIST_MAX_AGE_S || permissions.some((p) => p.session_id === a.id));
    const ids = new Set(here.map((a) => a.id));
    for (const id of this.seats.keys()) if (!ids.has(id)) this.seats.delete(id);

    const desks: Desk[] = [];
    const resting: Desk[] = [];
    for (const a of here) {
      const d = deskFor(a, permissions, now);
      const busy = d.state === "waiting" || d.state === "working" || d.state === "helping";
      if (busy || now - a.last_event_at <= DESK_KEEP_S) {
        if (!this.seats.has(a.id)) this.seats.set(a.id, this.next++);
        desks.push(d);
      } else {
        this.seats.delete(a.id);  // it takes a new desk when it comes back
        resting.push(d);
      }
    }
    desks.sort((x, y) => this.seats.get(x.a.id)! - this.seats.get(y.a.id)!);
    resting.sort((x, y) => y.a.last_event_at - x.a.last_event_at);
    return { desks, resting, orphans: permissions.filter((p) => !p.session_id || !ids.has(p.session_id)) };
  }
}

/** The one-line answer to "what's going on?", e.g. "2 working, 1 needs you". */
export function summary(floor: Floor): string {
  const n = (s: DeskState) => floor.desks.filter((d) => d.state === s).length;
  const waiting = n("waiting") + floor.orphans.length;
  const working = n("working") + n("helping");
  const done = n("done");
  const parts = [
    waiting && `${waiting} ${waiting === 1 ? "needs" : "need"} you`,
    working && `${working} working`,
    done && `${done} done`,
  ].filter(Boolean) as string[];
  if (parts.length) return parts.join(", ");
  return floor.desks.length ? "All quiet" : "Nobody at work";
}

/** The same counts, for the whiteboard. */
export function counts(floor: Floor) {
  const n = (...s: DeskState[]) => floor.desks.filter((d) => s.includes(d.state)).length;
  return { working: n("working", "helping"), asking: n("waiting") + floor.orphans.length, done: n("done"), quiet: n("quiet", "idle") };
}

/** What kind of step a tool is: picks the icon, and what the monitor shows. */
export type Step = "term" | "code" | "read" | "find" | "web" | "team" | "list" | "plug" | "think";
const STEPS: [RegExp, Step][] = [
  [/^(Bash|PowerShell|run_command|shell|BashOutput|Monitor)$/, "term"],
  [/^(Edit|MultiEdit|Write|NotebookEdit|write_to_file|replace_file_content|multi_replace_file_content|apply_patch)$/, "code"],
  [/^(Read|view_file)$/, "read"],
  [/^(Grep|Glob|ToolSearch|grep_search|find_by_name)$/, "find"],
  [/^Web/, "web"],
  [/^(Agent|Task)$/, "team"],
  [/^(Todo|Task)/, "list"],
  [/^mcp__/, "plug"],
];
export const stepOf = (tool: string | null | undefined): Step => (tool && STEPS.find(([re]) => re.test(tool))?.[1]) || "think";

/** What a desk's monitor shows. A session that has sent nothing for a while has a dark screen. */
export function onScreen(d: Desk): Exclude<Step, "find"> | "wait" | "done" | "idle" | "off" {
  switch (d.state) {
    case "waiting": return "wait";
    case "helping": return "team";
    case "working": {
      const step = stepOf(d.a.last_tool);
      return step === "find" ? "read" : step;
    }
    case "done": return "done";
    case "idle": return "idle";
    default: return "off";
  }
}

/** One line for what the session itself is doing, or asks for. */
export function nowLine(d: Desk): string {
  const own = d.asks.find((p) => !p.agent_id);
  if (own) return own.summary;
  if (d.state === "idle" && !d.a.last_action) return "Ready";
  return d.a.last_action ?? (d.state === "done" ? "Finished" : "Thinking");
}

export const deskName = (d: Desk) => d.a.project || agentName(d.a.agent);

export const helperName = (h: Helper) => h.title || (h.type && h.type !== "general-purpose" ? h.type : "Helper");

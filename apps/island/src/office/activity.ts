/**
 * The live activity feed beside the office. Every line comes from a real event from the core
 * (a session's state or step, a request, your answer, a message read); nothing is made up.
 * Where it says someone went to a room, that is where the scene sends them for that state.
 */
import { useEffect, useState, useSyncExternalStore } from "react";
import type { AgentSession, CoreClient, Helper, Permission } from "../lib/core";
import { agentName, LIST_MAX_AGE_S } from "../lib/sessions";
import { freePlace, PLACE_WORDS } from "./cast";
import { helperName } from "./desks";

export type Tone = "work" | "ask" | "done" | "free" | "you" | "info";
export interface Line { key: number; at: number; sid?: string; who: string; text: string; tone: Tone }

const MAX = 60;
const nameOf = (a: Pick<AgentSession, "project" | "agent">) => a.project || agentName(a.agent);

export class ActivityLog {
  lines: Line[] = [];
  private seq = 0;
  private subs = new Set<() => void>();
  private seen = new Map<string, AgentSession>();
  private asks = new Map<string, { sid?: string; who: string; summary: string }>();
  private off: (() => void) | null = null;

  constructor(private core: CoreClient) {}

  subscribe = (fn: () => void) => {
    this.subs.add(fn);
    return () => { this.subs.delete(fn); };
  };
  get = () => this.lines;

  start() {
    if (this.off) return;
    const { agents, permissions } = this.core.get();
    this.know(agents, permissions);
    this.off = this.core.onEvent((e) => {
      // The snapshot after (re)connecting: who is here, so they aren't announced as new.
      if (e.type === "hello") this.know(e.payload?.agents ?? [], e.payload?.permissions ?? []);
      else this.on(e.type, e.payload ?? {});
    });
  }

  private know(agents: AgentSession[], permissions: Permission[]) {
    const now = Date.now() / 1000;
    if (!this.seq && agents.length) {
      // What each session was last doing, as the core knows it, so the feed isn't empty on open.
      const seed = agents.filter((a) => now - a.last_event_at <= LIST_MAX_AGE_S)
        .sort((x, y) => y.last_event_at - x.last_event_at).slice(0, 10);
      for (const a of [...seed].reverse()) {
        const text = a.status === "waiting" ? `needs you: ${a.last_action ?? "a question"}`
          : a.status === "done" ? "finished" : a.status === "idle" ? `is free, at ${PLACE_WORDS[freePlace(a.id, a.last_event_at)]}`
          : a.last_action ?? "is working";
        this.push({ at: a.last_event_at, sid: a.id, who: nameOf(a), text, tone: toneOf(a.status) }, false);
      }
    }
    for (const a of agents) this.seen.set(a.id, a);
    for (const p of permissions) {
      const a = this.seen.get(p.session_id ?? "");
      this.asks.set(p.id, { sid: p.session_id, who: a ? nameOf(a) : p.project || agentName(p.agent), summary: p.summary });
    }
    this.emit();
  }

  stop() {
    this.off?.();
    this.off = null;
  }

  private emit() { this.subs.forEach((f) => f()); }

  private push(l: Omit<Line, "key">, notify = true) {
    // A session's steps come fast: its newest step replaces its previous one at the top.
    const top = this.lines[0];
    if (l.tone === "work" && top && top.tone === "work" && top.sid === l.sid && l.at - top.at < 90) {
      this.lines = [{ ...l, key: top.key }, ...this.lines.slice(1)];
    } else {
      this.lines = [{ ...l, key: ++this.seq }, ...this.lines].slice(0, MAX);
    }
    if (notify) this.emit();
  }

  private on(type: string, p: any) {
    const now = Date.now() / 1000;
    switch (type) {
      case "agent.session": {
        const a = p as AgentSession;
        const was = this.seen.get(a.id);
        this.seen.set(a.id, a);
        const who = nameOf(a);
        if (!was) {
          this.push({ at: now, sid: a.id, who, text: a.status === "working" ? `came in and started: ${a.last_action ?? "work"}` : "came in", tone: "info" });
        } else if (was.status !== a.status) {
          if (a.status === "working") this.push({ at: now, sid: a.id, who, text: a.last_action ? `sat down: ${a.last_action}` : "is back at their desk", tone: "work" });
          else if (a.status === "done") this.push({ at: now, sid: a.id, who, text: "finished and headed home", tone: "done" });
          else if (a.status === "idle") this.push({ at: now, sid: a.id, who, text: `is free, went to ${PLACE_WORDS[freePlace(a.id, a.last_event_at)]}`, tone: "free" });
          else if (a.status === "waiting") {
            // A request card says more; give it a moment to arrive before saying "needs you" plainly.
            setTimeout(() => {
              const asked = [...this.asks.values()].some((q) => q.sid === a.id);
              if (!asked && this.seen.get(a.id)?.status === "waiting") {
                this.push({ at: Date.now() / 1000, sid: a.id, who, text: `went to the boardroom: ${a.last_action ?? "needs you"}`, tone: "ask" });
              }
            }, 400);
          }
        } else if (a.status === "working" && a.last_action && a.last_action !== was.last_action) {
          this.push({ at: now, sid: a.id, who, text: a.last_action, tone: "work" });
        }
        this.helpers(a, was, who, now);
        break;
      }
      case "agent.permission": {
        const a = this.seen.get(p.session_id ?? "");
        const who = a ? nameOf(a) : p.project || agentName(p.agent);
        if (this.asks.has(p.id)) break;
        this.asks.set(p.id, { sid: p.session_id, who, summary: p.summary });
        const helper = p.agent_id ? a?.subagents?.find((h) => h.id === p.agent_id) : undefined;
        const ask = p.kind === "question" ? "has a question" : p.kind === "plan" ? "has a plan for you" : "asks";
        this.push({ at: now, sid: p.session_id, who: helper ? `${helperName(helper)} (${who})` : who, text: `${ask}: ${p.summary}`, tone: "ask" });
        break;
      }
      case "agent.permission.closed": {
        const q = this.asks.get(p.id);
        this.asks.delete(p.id);
        if (!q) break;
        const d = p.decision as string | null;
        const text = d === "deny" ? `You said no: ${q.summary}` : d === "answer" ? "You answered the question"
          : d === "allow" || d === "always" ? `You allowed: ${q.summary}` : d === "terminal" ? "You'll answer in its own window" : null;
        if (text) this.push({ at: now, sid: q.sid, who: q.who, text, tone: "you" });
        break;
      }
      case "agent.message.delivered": {
        const a = this.seen.get(p.session_id);
        if (a) this.push({ at: now, sid: a.id, who: nameOf(a), text: "read your message", tone: "you" });
        break;
      }
      case "agent.session.removed": {
        const a = this.seen.get(p.session_id);
        this.seen.delete(p.session_id);
        if (a) this.push({ at: now, who: nameOf(a), text: "left the office", tone: "info" });
        break;
      }
    }
  }

  private helpers(a: AgentSession, was: AgentSession | undefined, who: string, now: number) {
    const before = new Map<string, Helper>((was?.subagents ?? []).map((h) => [h.id, h]));
    for (const h of a.subagents ?? []) {
      const b = before.get(h.id);
      if (!b && h.status !== "done") this.push({ at: now, sid: a.id, who, text: `brought in a helper: ${helperName(h)}`, tone: "info" });
      else if (b && b.status !== "done" && h.status === "done") this.push({ at: now, sid: a.id, who: helperName(h), text: `finished, for ${who}`, tone: "done" });
    }
  }
}

function toneOf(s: AgentSession["status"]): Tone {
  return s === "waiting" ? "ask" : s === "done" ? "done" : s === "idle" ? "free" : "work";
}

/** The feed while the office is open. */
export function useActivity(core: CoreClient): Line[] {
  const [log] = useState(() => new ActivityLog(core));
  useEffect(() => {
    log.start();
    return () => log.stop();
  }, [log]);
  return useSyncExternalStore(log.subscribe, log.get);
}

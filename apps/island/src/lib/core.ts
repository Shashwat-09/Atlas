/**
 * Connection to the Atlas core. Holds the app state, applies events from the
 * core to it, and exposes a tiny store for React (useSyncExternalStore).
 */
import { useRef, useSyncExternalStore } from "react";

export type VoiceState = "off" | "muted" | "idle" | "listening" | "thinking" | "speaking" | "followup";

export interface ClipItem {
  id: number;
  kind: "text" | "link" | "image" | "files" | "color";
  text: string | null;
  file_path: string | null;
  source_app: string | null;
  pinned: number;
  created_at: number;
}
export interface Note { id: number; body_md: string; updated_at: number }
export interface Todo { id: number; text: string; done: number; due_at: number | null }
export interface Timer { id: number; label: string; fires_at: number }
/** A calendar event. Times are Unix seconds; sent records the heads-ups already given. */
export interface CalEvent {
  id: number; title: string; start_at: number; end_at: number; notes: string | null; sent: number; created_at: number;
}
export interface AgentSession {
  id: string; agent: string; cwd: string | null; project: string; status: "idle" | "working" | "waiting" | "done";
  last_action: string | null; last_event_at: number;
  /** For Agents Office; missing from an older core. */
  subagents?: Helper[];
  /** The main agent has stopped; only its helpers are still at work. */
  turn_over?: boolean;
  last_tool?: string | null;
}
/** A subagent working for a session. */
export interface Helper {
  id: string; type: string; title: string; status: "working" | "waiting" | "done";
  last_action: string | null; tool: string | null; started_at: number; last_event_at: number;
}
export interface Permission {
  id: string; agent: string; project: string; tool: string | null; summary: string; detail: string;
  session_id?: string;
  /** The helper that is asking, or null when the session itself asks. */
  agent_id?: string | null;
  can_always: boolean; expires_at: number;
  /** question: Claude's AskUserQuestion; plan: ExitPlanMode; permission: everything else. */
  kind?: "permission" | "question" | "plan";
  questions?: AgentQuestion[];
}
/** One of Claude's questions. Answers are keyed by the exact question text. */
export interface AgentQuestion {
  question: string; header: string; multiSelect: boolean;
  options: { label: string; description: string }[];
}
export interface Confirm { id: string; kind: string; title: string; detail: string; options: string[]; timeout: number }
export interface Notice {
  id: string; kind: string; title: string; body: string; at: number; session_id?: string;
  /** Buttons the core offers with it (a finished research: open_chat, open_file). */
  actions?: { id: string; label: string }[];
  /** A research notice: the job, and the chat it belongs to. */
  research?: string; conv?: string;
}
/** A message typed in the notch for an agent session. Claude reads it at its next step. */
export interface AgentMessage { id: string; text: string; at: number; delivered: boolean }
export interface Media { title: string; artist: string; app: string; playing: boolean }
export interface ShelfItem { id: number; name: string; path: string; size: number; added_at: number }
export interface UsageWindow { used: number; resets_at: number | null }
export interface Usage { five_hour?: UsageWindow; seven_day?: UsageWindow; model?: string; at?: number }
export interface LlmProvider {
  id: string; label: string; key_url: string; note: string; secret: string; account_secret: string;
  model: string; vision: boolean; rank: number;
}
/** Chrome Remote Desktop on this laptop (see core/buddy/remote.py). */
export interface RemoteState {
  chrome_remote_desktop?: "missing" | "stopped" | "running"; ready?: boolean; access_url?: string;
  sleep_plugged_in_minutes?: number | null; sleep_battery_minutes?: number | null; anydesk?: boolean;
  tailscale?: boolean; tip?: string; message?: string;
}
/** The offline brain: Ollama on this laptop (core/buddy/router/llm.py). */
export interface LocalBrain {
  installed: boolean; running: boolean; models: string[]; model: string | null; enabled: boolean; ready: boolean;
  offline: boolean; pull: { model: string; status: string; done: number; total: number } | null; error: string;
  size_gb: number;
}
/** A shutdown, restart, sleep or sign-out Atlas will do later (core/buddy/tools/power.py). */
export interface PowerPlan { action: string; at: number }
/** "Remember this?": a fact Atlas offers to remember (core/buddy/memory_suggest.py). */
export interface MemorySuggestion { id: number; fact: string }
/** Phones viewing the laptop screen now (core/buddy/screenshare.py). The notch shows it while viewers > 0. */
export interface ScreenViewing { viewers: number; who: string[]; since: number | null; allow_input: boolean }
export interface ActionRow { id: number; tool: string; result: string; ok: number; created_at: number }
/** A page a web answer came from (core/buddy/tools/research.py). quote: words checked to be on that page. */
export interface Source { n: number; title: string; url: string; site: string; quote?: string }

export interface State {
  connected: boolean;
  settings: Record<string, any>;
  secrets: Record<string, boolean>;
  voice: { state: VoiceState; error: string | null; muted: boolean };
  models: { vad: boolean; wake_word: boolean; tts?: boolean; tts_downloading?: boolean };
  /** The natural voice download, while it runs (Settings > Voice). */
  ttsJob?: { running: boolean; done_mb: number; total_mb: number; error: string | null };
  clipboard: ClipItem[];
  notes: Note[];
  todos: Todo[];
  timers: Timer[];
  /** The next few calendar events (not over yet), earliest first. */
  events: CalEvent[];
  agents: AgentSession[];
  permissions: Permission[];
  confirms: Confirm[];
  /** Messages for agent sessions, by session id, oldest first. */
  agentMessages: Record<string, AgentMessage[]>;
  hooks: { claude: boolean; codex: boolean; codex_available: boolean; antigravity?: boolean;
    antigravity_available?: boolean; mcp?: boolean; statusline?: boolean };
  extension: boolean;
  actions: ActionRow[];
  remote: RemoteState;
  media: Media | null;
  shelf: ShelfItem[];
  usage: Usage;
  llm_providers: LlmProvider[];
  llm_local: LocalBrain | null;
  power: PowerPlan | null;
  /** At most one a day; shown when the notch is idle. */
  memory_suggestion: MemorySuggestion | null;
  /** Only on the phone gateway: this phone's name and whether it gets notifications. */
  phone?: { device: string | null; push: boolean };
  screen: ScreenViewing;
  // Conversation (transient)
  phase: "idle" | "thinking" | "reply";
  request: string;
  tier: string;
  partial: string;
  step: string;
  reply: { text: string; tier: string; at: number; sources?: Source[]; conv?: string } | null;
  /** Requests answered in another window (the chat window: source "chat"), by request id. A client made with
   *  quiet sources shows only that Atlas is busy with them, not the request or its answer. */
  elsewhere: number[];
  transcript: string;
  /** Live words: what the laptop's mic has heard so far while recording a command (voice.partial). */
  heard: string;
  capturing: string | null;
  notices: Notice[];
}

const initial: State = {
  connected: false, settings: {}, secrets: {}, voice: { state: "off", error: null, muted: false },
  models: { vad: false, wake_word: false }, clipboard: [], notes: [], todos: [], timers: [], events: [], agents: [],
  permissions: [], confirms: [], agentMessages: {}, hooks: { claude: false, codex: false, codex_available: false }, extension: false,
  actions: [], remote: {}, media: null, shelf: [], usage: {}, llm_providers: [], llm_local: null, power: null, memory_suggestion: null,
  screen: { viewers: 0, who: [], since: null, allow_input: false }, phase: "idle", request: "", tier: "", partial: "",
  step: "", reply: null, transcript: "", heard: "", capturing: null, notices: [], elsewhere: [],
};

type Ev = { type: string; id?: string; ts?: number; payload: any };

export class CoreClient {
  state: State = initial;
  private ws: WebSocket | null = null;
  private subs = new Set<() => void>();
  private waiting = new Map<string, { resolve: (p: any) => void; reject: (e: Error) => void; timer: number }>();
  private retry = 0;
  private listeners = new Set<(e: Ev) => void>();

  /** quiet: request sources this client doesn't show in full (the notch passes ["chat"]: the chat window shows those). */
  constructor(private url: () => Promise<string | null>, private welcome = false, private quiet: string[] = []) {}

  subscribe = (fn: () => void) => {
    this.subs.add(fn);
    return () => this.subs.delete(fn);
  };
  get = () => this.state;

  onEvent(fn: (e: Ev) => void): () => void {
    this.listeners.add(fn);
    return () => {
      this.listeners.delete(fn);
    };
  }

  private set(patch: Partial<State> | ((s: State) => Partial<State>)) {
    const p = typeof patch === "function" ? patch(this.state) : patch;
    this.state = { ...this.state, ...p };
    this.subs.forEach((f) => f());
  }

  private gen = 0;

  /** Closes the connection and stops reconnecting (the phone was signed out). connect() starts again. */
  stop() {
    this.gen++;
    const ws = this.ws;
    this.ws = null;
    ws?.close();
    if (this.state.connected) this.set({ connected: false });
  }

  connect() {
    return this.open(this.gen);
  }

  private opening = false;
  private timer = 0;

  /**
   * Try again now instead of waiting out the backoff (up to 25.6 s): the phone came back on screen or got its
   * signal back. Does nothing while connected or already connecting.
   */
  kick() {
    if (this.opening || this.ws) return;
    window.clearTimeout(this.timer);
    this.retry = 0;
    this.open(this.gen);
  }

  private async open(gen: number) {
    if (gen !== this.gen) return;
    this.opening = true;
    let url: string | null;
    try {
      url = await this.url();
    } catch {
      url = null;
    } finally {
      this.opening = false;
    }
    if (gen !== this.gen) return;
    if (!url) {
      this.scheduleReconnect(gen);
      return;
    }
    const ws = new WebSocket(url);
    this.ws = ws;
    ws.onmessage = (m) => this.handle(JSON.parse(m.data));
    ws.onclose = () => {
      if (this.ws === ws) {
        this.ws = null;
        // No reply can arrive on a closed socket, so fail waiting requests now
        // instead of leaving buttons busy for two minutes.
        const pending = [...this.waiting.values()];
        this.waiting.clear();
        for (const w of pending) {
          clearTimeout(w.timer);
          w.reject(new Error("Atlas isn't connected"));
        }
        this.set({ connected: false, elsewhere: [] });
        this.scheduleReconnect(gen);
      }
    };
    ws.onerror = () => ws.close();
  }

  private scheduleReconnect(gen: number) {
    if (gen !== this.gen) return;
    this.retry = Math.min(this.retry + 1, 6);
    window.clearTimeout(this.timer);
    this.timer = window.setTimeout(() => this.open(gen), 400 * 2 ** this.retry);
  }

  send(type: string, payload: Record<string, any> = {}) {
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify({ type, payload }));
  }

  request<T = any>(type: string, payload: Record<string, any> = {}): Promise<T> {
    const id = Math.random().toString(36).slice(2);
    return new Promise((resolve, reject) => {
      if (this.ws?.readyState !== WebSocket.OPEN) return reject(new Error("Atlas isn't connected"));
      const timer = window.setTimeout(() => {
        if (this.waiting.delete(id)) reject(new Error("Atlas didn't answer"));
      }, 120_000);
      this.waiting.set(id, { resolve, reject, timer });
      this.ws.send(JSON.stringify({ id, type, payload }));
    });
  }

  dismissNotice(id: string) {
    this.set((s) => ({ notices: s.notices.filter((n) => n.id !== id) }));
  }

  /** Back to rest after Stop. The reply on screen, if any, stays to be read. */
  stopped() {
    if (this.get().phase === "thinking") this.set({ phase: "idle", partial: "", step: "", tier: "" });
  }

  clearReply() {
    this.set({ phase: "idle", reply: null, partial: "", request: "" });
  }

  private handle(e: Ev) {
    const p = e.payload ?? {};
    this.listeners.forEach((f) => f(e));
    if (e.type.startsWith("assistant.") && this.quiet.includes(p.source)) {
      // Asked in another window: only "Atlas is busy" shows here, and it ends with the answer.
      const rid = Number(p.rid) || 0;
      if (e.type === "assistant.thinking" && rid) {
        this.set((s) => ({ elsewhere: [...s.elsewhere.filter((r) => r !== rid), rid].slice(-8) }));
      } else if (e.type === "assistant.reply" || e.type === "assistant.stopped") {
        this.set((s) => ({ elsewhere: rid ? s.elsewhere.filter((r) => r !== rid) : [] }));
      }
      return;
    }
    switch (e.type) {
      case "hello": {
        this.retry = 0;
        // The snapshot lists queued messages flat; the UI looks them up per session.
        const { agent_messages, ...snapshot } = p;
        const agentMessages: Record<string, AgentMessage[]> = {};
        for (const m of (agent_messages ?? []) as (AgentMessage & { session_id: string })[]) {
          (agentMessages[m.session_id] ??= []).push({ id: m.id, text: m.text, at: m.at, delivered: !!m.delivered });
        }
        this.set({ ...snapshot, agentMessages, connected: true });
        // First run only: say hello once, then remember that we did.
        if (!p.settings?.["app.welcomed"] && this.welcome) {
          this.set((s) => ({ notices: [...s.notices, { id: "welcome", kind: "welcome", title: "Hi, I'm Atlas",
            body: "Say “Hey Atlas”, or hover here", at: Date.now() }] }));
          this.send("settings.set", { key: "app.welcomed", value: true });
        }
        break;
      }
      case "reply": {
        const w = this.waiting.get(e.id!);
        if (w) {
          this.waiting.delete(e.id!);
          clearTimeout(w.timer);
          w.resolve(p);
        }
        break;
      }
      case "voice.state":
        this.set((s) => ({ voice: { ...s.voice, state: p.state, error: p.error ?? null, muted: p.state === "muted" },
          // A new recording starts with no words; the last one's stay only until then.
          heard: p.state === "listening" && s.voice.state !== "listening" ? "" : s.heard }));
        break;
      case "voice.partial":
        this.set({ heard: p.text ?? "" });
        break;
      case "voice.transcript":
        // The final words replace the live ones.
        this.set({ transcript: p.text, heard: "" });
        break;
      case "assistant.thinking":
        this.set({ phase: "thinking", request: p.text, partial: "", step: "", tier: "", reply: null });
        break;
      case "assistant.tier":
        this.set({ tier: p.tier });
        break;
      case "assistant.partial":
        this.set((s) => ({ partial: s.partial ? `${s.partial}\n${p.text}` : p.text }));
        break;
      case "assistant.step":
        this.set({ step: p.tool });
        break;
      case "assistant.stopped":
        // A newer request may already be running: only the stopped one's screen is cleared.
        if (!p.request || p.request === this.get().request) this.stopped();
        break;
      case "assistant.reply":
        this.set({ phase: "reply", reply: { text: p.text, tier: p.tier, at: Date.now(), sources: p.sources ?? [], conv: p.conv },
          request: p.request, step: "" });
        break;
      case "action.done":
        this.set((s) => ({
          actions: [{ id: Date.now(), tool: p.tool, result: p.result, ok: p.ok ? 1 : 0, created_at: Date.now() / 1000 },
            ...s.actions].slice(0, 30),
        }));
        break;
      case "confirm.request":
        this.set((s) => ({ confirms: [...s.confirms.filter((c) => c.id !== p.id), p] }));
        break;
      case "confirm.closed":
        this.set((s) => ({ confirms: s.confirms.filter((c) => c.id !== p.id) }));
        break;
      case "agent.permission":
        this.set((s) => ({ permissions: [...s.permissions.filter((c) => c.id !== p.id), p] }));
        break;
      case "agent.permission.closed":
        this.set((s) => ({ permissions: s.permissions.filter((c) => c.id !== p.id) }));
        break;
      case "agent.session":
        this.set((s) => ({ agents: [p, ...s.agents.filter((a) => a.id !== p.id)] }));
        break;
      case "agent.session.removed":
        this.set((s) => {
          const { [p.session_id]: _gone, ...agentMessages } = s.agentMessages;
          return { agents: s.agents.filter((a) => a.id !== p.session_id), agentMessages };
        });
        break;
      case "agent.message.queued":
        this.set((s) => {
          const list = (s.agentMessages[p.session_id] ?? []).filter((m) => m.id !== p.id);
          // Keep the last few; older delivered ones are no longer useful to see.
          const next = [...list, { id: p.id, text: p.text, at: p.at, delivered: false }].slice(-6);
          return { agentMessages: { ...s.agentMessages, [p.session_id]: next } };
        });
        break;
      case "agent.message.delivered":
        this.set((s) => {
          const list = s.agentMessages[p.session_id];
          if (!list) return {};
          return { agentMessages: { ...s.agentMessages,
            [p.session_id]: list.map((m) => (m.id === p.id ? { ...m, delivered: true } : m)) } };
        });
        break;
      case "agent.message.expired":
        // The core dropped a message nobody picked up in time; stop showing it as waiting.
        this.set((s) => {
          const list = s.agentMessages[p.session_id];
          if (!list) return {};
          return { agentMessages: { ...s.agentMessages, [p.session_id]: list.filter((m) => m.id !== p.id) } };
        });
        break;
      case "clipboard.added":
        this.set((s) => ({ clipboard: [p.item, ...s.clipboard.filter((c) => c.id !== p.item.id)].slice(0, 100) }));
        break;
      case "clipboard.changed":
        this.set({ clipboard: p.items });
        break;
      case "notes.state":
        this.set({ notes: p.notes, todos: p.todos, timers: p.timers, events: p.events ?? [] });
        break;
      case "models.changed":
        this.set({ models: p.models, ttsJob: p.job });
        break;
      case "settings.changed":
        this.set({ settings: p.settings });
        break;
      case "secrets.changed":
        this.set({ secrets: p.secrets });
        break;
      case "remote.state":
        this.set((s) => ({ remote: { ...s.remote, ...p.remote } }));
        break;
      case "llm.providers":
        this.set({ llm_providers: p.providers });
        break;
      case "llm.local":
        this.set({ llm_local: p.local });
        break;
      case "power.pending":
        this.set({ power: p.pending });
        break;
      case "hooks.changed":
        this.set({ hooks: p.hooks });
        break;
      case "extension.state":
        this.set({ extension: p.connected });
        break;
      case "usage.state":
        this.set({ usage: p.usage });
        break;
      case "shelf.changed":
        this.set({ shelf: p.items });
        break;
      case "media.state":
        this.set({ media: p.media });
        break;
      case "memory.suggestion":
        this.set({ memory_suggestion: { id: p.id, fact: p.fact } });
        break;
      case "screen.viewing":
        this.set({ screen: p });
        break;
      case "memory.suggestion.closed":
        this.set((s) => (s.memory_suggestion?.id === p.id ? { memory_suggestion: null } : {}));
        break;
      case "senses.capture":
        this.set({ capturing: p.source });
        break;
      case "senses.captured":
        this.set({ capturing: null });
        break;
      case "notify":
        this.set((s) => ({
          notices: [...s.notices, { id: e.id ?? String(Date.now()), kind: p.kind, title: p.title, body: p.body ?? "", at: Date.now(),
            session_id: p.session_id, ...(Array.isArray(p.actions) ? { actions: p.actions } : {}),
            ...(p.research ? { research: String(p.research), conv: p.conv ? String(p.conv) : undefined } : {}) }].slice(-4),
        }));
        break;
    }
  }
}

function shallowEqual(a: unknown, b: unknown): boolean {
  if (Object.is(a, b)) return true;
  if (typeof a !== "object" || typeof b !== "object" || !a || !b) return false;
  if (Array.isArray(a) !== Array.isArray(b)) return false;
  const ka = Object.keys(a as object);
  const kb = Object.keys(b as object);
  if (ka.length !== kb.length) return false;
  return ka.every((k) => Object.is((a as any)[k], (b as any)[k]));
}

/**
 * Subscribe to a slice of state. Selectors may build new objects or filtered arrays;
 * a shallow comparison keeps React from treating every read as a change.
 */
export function useCore<T>(core: CoreClient, select: (s: State) => T): T {
  const cache = useRef<{ value: T } | null>(null);
  const getSnapshot = () => {
    const next = select(core.get());
    if (cache.current && shallowEqual(cache.current.value, next)) return cache.current.value;
    cache.current = { value: next };
    return next;
  };
  return useSyncExternalStore(core.subscribe, getSnapshot);
}

export function timeAgo(epochSeconds: number): string {
  const s = Math.max(0, Date.now() / 1000 - epochSeconds);
  if (s < 45) return "now";
  if (s < 3600) return `${Math.round(s / 60)}m`;
  if (s < 86400) return `${Math.round(s / 3600)}h`;
  return `${Math.round(s / 86400)}d`;
}

export function countdown(epochSeconds: number): string {
  const s = Math.max(0, Math.round(epochSeconds - Date.now() / 1000));
  const m = Math.floor(s / 60);
  const h = Math.floor(m / 60);
  if (h) return `${h}:${String(m % 60).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
  return `${m}:${String(s % 60).padStart(2, "0")}`;
}

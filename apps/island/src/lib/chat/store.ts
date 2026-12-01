/**
 * The chat store: the conversations list and the messages of each conversation, loaded from the core
 * (chat.conversations, chat.messages) and kept live from its events (assistant.*, research.*, chat.changed),
 * matched by the request id (rid) and conversation (conv) the core stamps on them.
 *
 * Framework-free (subscribe/get, like CoreClient), so the desktop chat window and the phone's Atlas tab share it.
 * A message typed while Atlas is away waits ("queued") and goes once the connection is back; one the core refused
 * or that never got an answer is "failed" with Retry. Each message goes with its own client id (its key), so one
 * sent again after a dropped connection is the same request to the core, never run twice. Messages typed into a
 * new chat go one at a time: the first makes the conversation, the rest follow into it.
 */
import type { CoreClient, Source } from "../core";

export interface ConvItem {
  conv: string; title: string; created_at: number; updated_at: number; last_at: number; preview: string;
  count: number; research: boolean; pinned: boolean; source: string;
}

export type ResearchPhase = "queued" | "planning" | "searching" | "reading" | "writing" | "saving";

export interface ResearchJob {
  id: string; topic: string; conv: string; rid: number; source?: string;
  state: "queued" | "running" | "done" | "failed" | "stopped";
  phase: ResearchPhase | string; detail: string; created_at: number;
  title?: string; summary?: string; file?: string; path?: string; why?: string;
  /** Set locally once Stop was pressed and the core hasn't said yet. */
  stopping?: boolean;
}

export interface ResearchInfo {
  id: string; title?: string; summary?: string; topic?: string; status?: "done" | "failed" | "stopped"; why?: string;
  file?: string; path?: string;
}

export type MsgStatus = "queued" | "sending" | "failed" | "working" | "done" | "stopped";

export interface ChatMsg {
  /** Stable React key. */
  key: string;
  /** The stored message id, once the core has it. */
  id?: number;
  role: "user" | "assistant";
  content: string;
  tier?: string | null;
  /** Seconds. */
  created_at: number;
  reply_to?: number | null;
  sources: Source[];
  kind: "message" | "research";
  research?: ResearchInfo;
  status: MsgStatus;
  /** What Atlas is doing right now for this answer (assistant.step), already in words. */
  step?: string;
  /** The request this answer belongs to (assistant), or this request's own id (user). */
  rid?: number;
  /** Why sending failed. */
  error?: string;
  /** How a user message was sent. */
  mode?: "chat" | "research";
}

export interface Thread {
  conv: string | null;
  title: string;
  items: ChatMsg[];
  /** Older messages exist (load with loadOlder). */
  more: boolean;
  loading: boolean;
  error?: string;
}

export interface ChatState {
  connected: boolean;
  convs: ConvItem[];
  convsMore: boolean;
  convsLoaded: boolean;
  convsError?: string;
  /** The search typed in the sidebar, and its results (null: not searching). */
  query: string;
  results: ConvItem[] | null;
  /** The open conversation; null is a new chat not sent yet. */
  current: string | null;
  threads: Record<string, Thread>;
  /** Research jobs this window knows of, by id. */
  jobs: Record<string, ResearchJob>;
}

/** The key of the thread for a chat not sent yet. */
export const NEW_KEY = "__new__";

const STEP_WORDS: Record<string, string> = {
  "web search": "Searching the web", web_search: "Searching the web", web_answer: "Searching the web",
  research: "Researching", open_app: "Opening an app", open_website: "Opening a website", app_search: "Searching in an app",
  spotify_play: "Playing on Spotify", spotify_search: "Searching Spotify", youtube_play: "Playing on YouTube",
  read_file: "Reading a file", read_screen: "Looking at the screen", screenshot: "Looking at the screen",
  type_into: "Typing", set_timer: "Setting a timer", add_note: "Writing a note", add_todo: "Adding a to-do",
  media_control: "Controlling the music", set_volume: "Setting the volume", open_settings: "Opening Settings",
  open_path: "Opening a folder", run_command: "Running a command", read_url: "Reading a page", fetch_url: "Reading a page",
  memory: "Checking what I remember", remember: "Remembering that", calendar: "Checking your calendar",
  antigravity: "Asking Antigravity", claude: "Asking Claude",
};

/** A tool name from assistant.step, in words ("Searching the web", "Using clipboard history"). */
export function stepWords(tool: string, detail?: string): string {
  const t = (tool || "").trim();
  if (!t) return "";
  const base = STEP_WORDS[t] ?? STEP_WORDS[t.toLowerCase()] ?? `Using ${t.replace(/[_-]+/g, " ")}`;
  return detail ? `${base} for ${detail}` : base;
}

const LIST_LIMIT = 40;
const PAGE = 50;

let seq = 0;
const localKey = (p: string) => `${p}-${Date.now().toString(36)}-${(seq++).toString(36)}`;

/** Where a message sits in its thread: by stored id; an answer still coming sits just after its request. */
function order(m: ChatMsg): number {
  if (m.id) return m.id;
  if (m.role === "assistant" && m.rid) return m.rid + 0.5;
  if (m.role === "user" && m.rid) return m.rid;
  return 1e15 + Number(m.key.split("-").pop() ? parseInt(m.key.split("-").pop()!, 36) : 0);
}

const sortItems = (items: ChatMsg[]) => [...items].sort((a, b) => order(a) - order(b));

function sortConvs(list: ConvItem[]): ConvItem[] {
  return [...list].sort((a, b) => (Number(b.pinned) - Number(a.pinned)) || (b.updated_at - a.updated_at));
}

type Ev = { type: string; id?: string; payload: any };

export class ChatStore {
  private state: ChatState = {
    connected: false, convs: [], convsMore: false, convsLoaded: false, query: "", results: null, current: null,
    threads: { [NEW_KEY]: { conv: null, title: "New chat", items: [], more: false, loading: false } }, jobs: {},
  };
  private subs = new Set<() => void>();
  private offs: (() => void)[] = [];
  private searchTimer = 0;
  private searchGen = 0;
  /** The conversation a "new chat" send went to, keyed by the user message's key, while chat.send is in flight. */
  private refreshTimers = new Map<string, number>();
  /** New chats being sent (chat.send not answered yet), and events that came for conversations not known yet. */
  private newInFlight = 0;
  private early = new Map<string, Ev[]>();
  /** Each message's latest delivery, by key: a reply to an older one (sent before a reconnect) is dropped. */
  private attempts = new Map<string, number>();
  /** The new-chat delivery on its way ("key#attempt"); other messages typed into the new chat wait for it. */
  private newSending: string | null = null;

  constructor(private core: CoreClient) {
    this.offs.push(core.onEvent((e) => this.onEvent(e as Ev)));
    this.offs.push(core.subscribe(() => {
      const c = core.get().connected;
      if (c !== this.state.connected) {
        this.set({ connected: c });
        if (c) this.onConnected();
        else this.onDisconnected();
      }
    }));
    if (core.get().connected) {
      this.state.connected = true;
      queueMicrotask(() => this.onConnected());
    }
  }

  dispose() {
    this.offs.forEach((f) => f());
    this.offs = [];
  }

  subscribe = (fn: () => void) => {
    this.subs.add(fn);
    return () => { this.subs.delete(fn); };
  };
  get = () => this.state;

  private set(patch: Partial<ChatState> | ((s: ChatState) => Partial<ChatState>)) {
    const p = typeof patch === "function" ? patch(this.state) : patch;
    this.state = { ...this.state, ...p };
    this.subs.forEach((f) => f());
  }

  private key(conv: string | null) {
    return conv ?? NEW_KEY;
  }

  thread(conv: string | null): Thread {
    return this.state.threads[this.key(conv)] ?? { conv, title: "", items: [], more: false, loading: false };
  }

  private patchThread(conv: string | null, fn: (t: Thread) => Partial<Thread>) {
    const k = this.key(conv);
    this.set((s) => {
      const t = s.threads[k] ?? { conv, title: s.convs.find((c) => c.conv === conv)?.title ?? "", items: [], more: false, loading: false };
      return { threads: { ...s.threads, [k]: { ...t, ...fn(t) } } };
    });
  }

  private patchMsg(conv: string | null, match: (m: ChatMsg) => boolean, fn: (m: ChatMsg) => Partial<ChatMsg>) {
    this.patchThread(conv, (t) => ({ items: t.items.map((m) => (match(m) ? { ...m, ...fn(m) } : m)) }));
  }

  // ---------------------------------------------------------------- connection

  private onConnected() {
    this.loadConversations();
    const cur = this.state.current;
    if (cur) this.refresh(cur);
    // Messages typed while Atlas was away go now, in order (a new chat's one at a time).
    for (const t of Object.values(this.state.threads)) {
      if (t.conv === null) continue;
      for (const m of t.items) if (m.role === "user" && m.status === "queued") this.deliver(t.conv, m);
    }
    this.pumpNew();
  }

  private onDisconnected() {
    // A new chat's message on its way goes again on reconnect (same client id: the core won't run it twice).
    this.newSending = null;
    // Answers in progress can't finish over a closed connection: they show as interrupted, with Retry.
    for (const t of Object.values(this.state.threads)) {
      if (t.items.some((m) => m.status === "working" || m.status === "sending")) {
        this.patchThread(t.conv, (th) => ({
          items: th.items.map((m) => m.status === "working" ? { ...m, status: "failed", step: "", error: "Atlas was disconnected." }
            : m.status === "sending" ? { ...m, status: "queued" } : m),
        }));
      }
    }
  }

  // ---------------------------------------------------------------- the list

  async loadConversations(more = false) {
    if (!this.state.connected) return;
    const before = more ? [...this.state.convs].reverse().find((c) => !c.pinned)?.updated_at : undefined;
    try {
      const r = await this.core.request<{ items?: ConvItem[]; more?: boolean; error?: string }>("chat.conversations",
        { limit: LIST_LIMIT, ...(before ? { before } : {}) });
      if (r.error) throw new Error(r.error);
      const items = r.items ?? [];
      this.set((s) => {
        const merged = more ? [...s.convs, ...items.filter((i) => !s.convs.some((c) => c.conv === i.conv))] : items;
        return { convs: sortConvs(merged), convsMore: !!r.more, convsLoaded: true, convsError: undefined };
      });
    } catch (e) {
      this.set({ convsError: (e as Error).message, convsLoaded: true });
    }
  }

  /** Search titles and text (empty: back to the list). */
  search(q: string) {
    this.set({ query: q });
    clearTimeout(this.searchTimer);
    const gen = ++this.searchGen;
    if (!q.trim()) {
      this.set({ results: null });
      return;
    }
    this.searchTimer = window.setTimeout(async () => {
      try {
        const r = await this.core.request<{ items?: ConvItem[] }>("chat.conversations", { q: q.trim(), limit: 60 });
        if (gen === this.searchGen) this.set({ results: r.items ?? [] });
      } catch {
        if (gen === this.searchGen) this.set({ results: [] });
      }
    }, 180);
  }

  // ---------------------------------------------------------------- one conversation

  /** Open a conversation (null: a new chat). */
  open(conv: string | null) {
    this.set({ current: conv });
    if (conv) {
      const t = this.state.threads[conv];
      if (!t || (!t.items.length && !t.loading)) this.refresh(conv);
    }
  }

  newChat() {
    // An unsent new chat stays as it was (its draft is the composer's); a sent one has moved to its own conv.
    this.set({ current: null });
  }

  /** Load (or reload) the newest page of a conversation, keeping older pages and messages still on their way. */
  async refresh(conv: string) {
    if (!this.state.connected) return;
    this.patchThread(conv, () => ({ loading: true }));
    try {
      const r = await this.core.request<any>("chat.messages", { conv, limit: PAGE });
      if (r.error) throw new Error(r.error);
      const page: ChatMsg[] = (r.items ?? []).map((x: any) => fromStored(x));
      const jobs: ResearchJob[] = r.research ?? [];
      this.set((s) => {
        const t = s.threads[conv] ?? { conv, title: r.title, items: [], more: false, loading: false };
        const minId = page.length ? page[0].id! : Infinity;
        const stored = new Set(page.map((m) => m.id));
        const answered = new Set(page.filter((m) => m.role === "assistant" && m.kind === "message").map((m) => m.reply_to));
        const keep = t.items.filter((m) => {
          if (m.id) return m.id < minId && !stored.has(m.id); // older pages already loaded
          // Not stored yet: a request still sending, or an answer still coming.
          if (m.role === "user") return m.status === "queued" || m.status === "sending" || m.status === "failed";
          return m.status === "working" && !answered.has(m.rid ?? -1);
        });
        // A request whose user message is stored now no longer needs its local copy.
        const userIds = new Set(page.filter((m) => m.role === "user").map((m) => m.id));
        const items = sortItems([...keep.filter((m) => !(m.role === "user" && m.rid && userIds.has(m.rid))), ...page]);
        const jobMap = { ...s.jobs };
        for (const j of jobs) jobMap[j.id] = { ...jobMap[j.id], ...j };
        return {
          threads: { ...s.threads, [conv]: { ...t, conv, title: r.title ?? t.title, items, more: t.items.some((m) => m.id && m.id < minId) ? t.more : !!r.more, loading: false, error: undefined } },
          jobs: jobMap,
        };
      });
    } catch (e) {
      this.patchThread(conv, () => ({ loading: false, error: (e as Error).message }));
    }
  }

  async loadOlder(conv: string) {
    const t = this.state.threads[conv];
    const first = t?.items.find((m) => m.id);
    if (!t || !first || t.loading || !this.state.connected) return;
    this.patchThread(conv, () => ({ loading: true }));
    try {
      const r = await this.core.request<any>("chat.messages", { conv, before: first.id, limit: PAGE });
      if (r.error) throw new Error(r.error);
      const older: ChatMsg[] = (r.items ?? []).map((x: any) => fromStored(x));
      this.patchThread(conv, (th) => ({
        items: sortItems([...older.filter((o) => !th.items.some((m) => m.id === o.id)), ...th.items]), more: !!r.more, loading: false,
      }));
    } catch (e) {
      this.patchThread(conv, () => ({ loading: false, error: (e as Error).message }));
    }
  }

  // ---------------------------------------------------------------- sending

  /** Send a request in the open conversation (or a new one). */
  send(text: string, mode: "chat" | "research" = "chat") {
    const t = text.trim();
    if (!t) return;
    const conv = this.state.current;
    const msg: ChatMsg = {
      key: localKey("u"), role: "user", content: t, created_at: Date.now() / 1000, sources: [], kind: "message",
      status: this.state.connected && conv !== null ? "sending" : "queued", mode,
    };
    this.patchThread(conv, (th) => ({ items: [...th.items, msg] }));
    if (conv === null) this.pumpNew();
    else if (this.state.connected) this.deliver(conv, msg);
  }

  /** Send the new chat's next waiting message, unless one is on its way (its reply names the conversation). */
  private pumpNew() {
    if (!this.state.connected || this.newSending) return;
    const next = this.thread(null).items.find((m) => m.role === "user" && m.status === "queued");
    if (next) this.deliver(null, next);
  }

  /** Send again: a failed request, or the request an answer belongs to. */
  retry(conv: string | null, m: ChatMsg) {
    if (m.role === "user" && (m.status === "failed" || m.status === "queued")) {
      if (conv === null) {
        this.patchMsg(null, (x) => x.key === m.key, () => ({ status: "queued", error: undefined }));
        this.pumpNew();
        return;
      }
      this.patchMsg(conv, (x) => x.key === m.key, () => ({ status: this.state.connected ? "sending" : "queued", error: undefined }));
      if (this.state.connected) this.deliver(conv, { ...m, status: "sending" });
      return;
    }
    // An answer: ask the same request again, as a new turn.
    const items = this.thread(conv).items;
    const req = items.find((x) => x.role === "user" && (x.id === m.reply_to || x.id === m.rid || x.rid === m.rid));
    if (req) this.send(req.content, req.mode ?? (m.kind === "research" ? "research" : "chat"));
  }

  /** Drop a message that was never sent. */
  discard(conv: string | null, m: ChatMsg) {
    this.patchThread(conv, (t) => ({ items: t.items.filter((x) => x.key !== m.key) }));
  }

  private async deliver(conv: string | null, m: ChatMsg) {
    const attempt = (this.attempts.get(m.key) ?? 0) + 1;
    this.attempts.set(m.key, attempt);
    const token = `${m.key}#${attempt}`;
    const latest = () => this.attempts.get(m.key) === attempt;
    this.patchMsg(conv, (x) => x.key === m.key, () => ({ status: "sending", error: undefined }));
    let r: { rid?: number; conv?: string; ignored?: boolean; repeat?: boolean; error?: string };
    if (conv === null) {
      this.newInFlight++;
      this.newSending = token;
    }
    // Done with a new chat's delivery: the next message typed into the new chat may go.
    const doneNew = (pump: boolean) => {
      if (conv !== null) return;
      this.newInFlight = Math.max(0, this.newInFlight - 1);
      if (this.newSending === token) this.newSending = null;
      if (pump) this.pumpNew();
    };
    try {
      r = await this.core.request("chat.send", { text: m.content, ...(conv ? { conv } : {}), mode: m.mode ?? "chat", cid: m.key });
    } catch (e) {
      const offline = !this.core.get().connected;
      doneNew(false);
      if (!latest()) return; // sent again since (after a reconnect): that one answers
      this.patchMsg(conv, (x) => x.key === m.key, () => offline ? { status: "queued" } : { status: "failed", error: (e as Error).message });
      if (!offline) this.pumpNew();
      return;
    }
    if (!latest()) {
      // An older delivery's late reply: the newer one (same client id, so the same request) answers.
      doneNew(false);
      return;
    }
    if (r.error || !r.conv) {
      doneNew(false);
      this.patchMsg(conv, (x) => x.key === m.key, () => ({ status: "failed", error: r.error ?? "Atlas couldn't take that." }));
      this.pumpNew();
      return;
    }
    const target = r.conv;
    const sent: ChatMsg = { ...m, status: "done", rid: r.rid || undefined, id: r.rid || undefined };
    if (conv === null) {
      // A new chat now has its own conversation: move what was typed there, and open it.
      const pending = this.thread(null).items.filter((x) => x.key !== m.key);
      this.set((s) => {
        const there = s.threads[target]?.items ?? [];
        const items = sortItems([...there.filter((x) => !(x.role === "user" && x.id === sent.id)), sent,
          ...pending.map((x) => ({ ...x }))]);
        return {
          threads: {
            ...s.threads,
            [NEW_KEY]: { conv: null, title: "New chat", items: [], more: false, loading: false },
            [target]: { ...(s.threads[target] ?? { more: false, loading: false }), conv: target, title: s.threads[target]?.title || titleFrom(m.content), items },
          },
          current: s.current === null ? target : s.current,
        };
      });
      if (this.newSending === token) this.newSending = null;
      // Anything else typed into the new chat before it had a conversation goes to it too, each once.
      if (this.state.connected) for (const x of pending) if (x.role === "user" && x.status === "queued") this.deliver(target, x);
    } else {
      // A reload may already have brought the stored copy of this request: keep one.
      this.patchThread(conv, (t) => ({
        items: sortItems(t.items.filter((x) => !(x.role === "user" && x.key !== m.key && sent.id && x.id === sent.id))
          .map((x) => (x.key === m.key ? sent : x))),
      }));
    }
    // Events that came for this conversation before this window knew it (a new chat's first answer can be quicker
    // than chat.send's reply) are applied now.
    const early = this.early.get(target);
    this.early.delete(target);
    if (this.newInFlight > 0 && conv === null) this.newInFlight--;
    early?.forEach((e) => this.onEvent(e));
    // Sent again after a dropped connection: the core had it already, and its answer may be stored by now.
    if (r.repeat) this.refresh(target);
    if (r.ignored) {
      this.patchMsg(target, (x) => x.key === m.key, () => ({ status: "done" }));
      return;
    }
    // Make sure an answer placeholder exists, even if no event came yet (it arrives in a moment).
    this.ensureAnswer(target, r.rid!);
  }

  private ensureAnswer(conv: string, rid: number): void {
    const t = this.thread(conv);
    if (t.items.some((m) => m.role === "assistant" && m.rid === rid && m.kind === "message")) return;
    const answer: ChatMsg = { key: localKey(`a${rid}`), role: "assistant", content: "", created_at: Date.now() / 1000,
      sources: [], kind: "message", status: "working", rid, reply_to: rid };
    this.patchThread(conv, (th) => ({ items: sortItems([...th.items, answer]) }));
  }

  /** Stop what Atlas is doing for this window (the same Stop as the notch's). */
  stop() {
    this.core.send("assistant.stop");
  }

  async stopResearch(id: string) {
    this.set((s) => (s.jobs[id] ? { jobs: { ...s.jobs, [id]: { ...s.jobs[id], stopping: true } } } : {}));
    try {
      await this.core.request("research.stop", { id });
    } catch {
      this.set((s) => (s.jobs[id] ? { jobs: { ...s.jobs, [id]: { ...s.jobs[id], stopping: false } } } : {}));
    }
  }

  // ---------------------------------------------------------------- list changes

  async rename(conv: string, title: string): Promise<string | null> {
    try {
      const r = await this.core.request<{ ok?: boolean; title?: string; error?: string }>("chat.rename", { conv, title });
      if (r.error) return r.error;
      this.set((s) => ({ convs: s.convs.map((c) => (c.conv === conv ? { ...c, title: r.title ?? title } : c)) }));
      this.patchThread(conv, () => ({ title: r.title ?? title }));
      return null;
    } catch (e) {
      return (e as Error).message;
    }
  }

  async pin(conv: string, pinned: boolean): Promise<string | null> {
    try {
      const r = await this.core.request<{ error?: string }>("chat.pin", { conv, pinned });
      if (r.error) return r.error;
      this.set((s) => ({ convs: sortConvs(s.convs.map((c) => (c.conv === conv ? { ...c, pinned } : c))) }));
      return null;
    } catch (e) {
      return (e as Error).message;
    }
  }

  async remove(conv: string): Promise<string | null> {
    try {
      const r = await this.core.request<{ error?: string }>("chat.delete", { conv });
      if (r.error) return r.error;
      this.set((s) => ({
        convs: s.convs.filter((c) => c.conv !== conv), results: s.results?.filter((c) => c.conv !== conv) ?? null,
        current: s.current === conv ? null : s.current,
      }));
      return null;
    } catch (e) {
      return (e as Error).message;
    }
  }

  async restore(conv: string): Promise<string | null> {
    try {
      const r = await this.core.request<{ error?: string }>("chat.restore", { conv });
      if (r.error) return r.error;
      this.loadConversations();
      return null;
    } catch (e) {
      return (e as Error).message;
    }
  }

  // ---------------------------------------------------------------- events

  private onEvent(e: Ev) {
    const p = e.payload ?? {};
    switch (e.type) {
      case "hello":
        if (Array.isArray(p.research)) {
          const jobs: Record<string, ResearchJob> = {};
          for (const j of p.research as ResearchJob[]) jobs[j.id] = j;
          this.set({ jobs });
        }
        return;
      case "chat.changed": {
        const conv: string = p.conv;
        if (p.change === "deleted") {
          this.set((s) => ({ convs: s.convs.filter((c) => c.conv !== conv), current: s.current === conv ? null : s.current }));
          return;
        }
        if (p.item) {
          const item = p.item as ConvItem;
          this.set((s) => ({
            convs: sortConvs([item, ...s.convs.filter((c) => c.conv !== conv)]),
            threads: s.threads[conv] ? { ...s.threads, [conv]: { ...s.threads[conv], title: item.title } } : s.threads,
          }));
        }
        // The open conversation (or one already loaded) takes the stored messages, a moment later so a burst of
        // changes is read once.
        if (this.state.threads[conv] && (p.change === "updated" || p.change === "created" || p.change === "restored")) {
          clearTimeout(this.refreshTimers.get(conv));
          this.refreshTimers.set(conv, window.setTimeout(() => this.refresh(conv), 150));
        }
        return;
      }
    }
    // Everything below belongs to one request in one conversation.
    const conv: string | undefined = p.conv;
    const rid: number | undefined = p.rid;
    if (e.type.startsWith("research.")) return this.onResearch(e.type, p);
    if (!conv || !rid || !e.type.startsWith("assistant.")) return;
    // Answers go into threads loaded here. A new chat's events can come before chat.send has said its conv:
    // they wait for it (a few, briefly).
    if (!this.state.threads[conv]) {
      if (this.newInFlight > 0) {
        const list = this.early.get(conv) ?? [];
        if (list.length < 400) list.push(e);
        this.early.set(conv, list);
        window.setTimeout(() => this.early.delete(conv), 30_000);
      }
      return;
    }
    switch (e.type) {
      case "assistant.thinking":
        // The request typed here: it now knows its id, so it sorts before its answer.
        this.patchMsg(conv, (m) => m.role === "user" && !m.rid && m.status === "sending" && m.content === String(p.text ?? "").trim(),
          () => ({ rid }));
        this.ensureAnswer(conv, rid);
        return;
      case "assistant.tier":
        this.ensureAnswer(conv, rid);
        this.patchMsg(conv, (m) => m.role === "assistant" && m.rid === rid && m.kind === "message", () => ({ tier: p.tier }));
        return;
      case "assistant.step":
        this.ensureAnswer(conv, rid);
        this.patchMsg(conv, (m) => m.role === "assistant" && m.rid === rid && m.kind === "message",
          () => ({ step: stepWords(String(p.tool ?? ""), p.detail) }));
        return;
      case "assistant.partial":
        this.ensureAnswer(conv, rid);
        this.patchMsg(conv, (m) => m.role === "assistant" && m.rid === rid && m.kind === "message", (m) => ({
          content: joinPartial(m.content, String(p.text ?? "")),
        }));
        return;
      case "assistant.reply":
        this.ensureAnswer(conv, rid);
        this.patchMsg(conv, (m) => m.role === "assistant" && m.rid === rid && m.kind === "message", () => ({
          content: String(p.text ?? ""), tier: p.tier, sources: p.sources ?? [], status: "done", step: "",
          created_at: Date.now() / 1000,
        }));
        return;
      case "assistant.stopped":
        this.patchMsg(conv, (m) => m.role === "assistant" && m.rid === rid && m.status === "working",
          (m) => ({ status: "stopped", step: "", content: m.content }));
        return;
    }
  }

  private onResearch(type: string, p: any) {
    const id: string = p.id;
    if (!id) return;
    if (type === "research.started") {
      this.set((s) => ({ jobs: { ...s.jobs, [id]: s.jobs[id] ?? { id, topic: p.topic, conv: p.conv, rid: p.rid ?? 0,
        source: p.source, state: "queued", phase: "queued", detail: "", created_at: Date.now() / 1000 } } }));
      return;
    }
    if (type === "research.progress") {
      this.set((s) => {
        const j = s.jobs[id] ?? { id, topic: "", conv: p.conv, rid: p.rid ?? 0, state: "running", phase: "queued", detail: "",
          created_at: Date.now() / 1000 } as ResearchJob;
        return { jobs: { ...s.jobs, [id]: { ...j, phase: p.phase, detail: p.detail ?? "",
          state: p.phase === "queued" ? "queued" : "running" } } };
      });
      return;
    }
    if (type === "research.done") {
      this.set((s) => ({ jobs: { ...s.jobs, [id]: { ...(s.jobs[id] ?? { id, topic: "", conv: p.conv, rid: p.rid ?? 0,
        phase: "saving", detail: "", created_at: Date.now() / 1000 }), state: "done", title: p.title, summary: p.summary,
        file: p.file, path: p.path } as ResearchJob } }));
      const conv: string | undefined = p.conv ?? this.state.jobs[id]?.conv;
      if (conv && p.message && this.state.threads[conv]) {
        const m = fromStored(p.message);
        this.patchThread(conv, (t) => ({ items: sortItems([...t.items.filter((x) => x.id !== m.id), m]) }));
      }
      return;
    }
    if (type === "research.failed") {
      this.set((s) => (s.jobs[id] ? { jobs: { ...s.jobs, [id]: { ...s.jobs[id], state: p.stopped ? "stopped" : "failed",
        why: p.why, stopping: false } } } : {}));
      const conv: string | undefined = p.conv ?? this.state.jobs[id]?.conv;
      if (conv && this.state.threads[conv]) this.refresh(conv);
    }
  }
}

/** A stored message (chat.messages item) as the thread shows it. */
export function fromStored(x: any): ChatMsg {
  return {
    key: `m${x.id}`, id: x.id, role: x.role === "user" ? "user" : "assistant", content: x.content ?? "", tier: x.tier,
    created_at: x.created_at, reply_to: x.reply_to, sources: x.sources ?? [], kind: x.kind === "research" ? "research" : "message",
    research: x.research, status: "done", rid: x.role === "user" ? x.id : (x.reply_to ?? undefined),
    ...(x.role === "user" && x.mode === "research" ? { mode: "research" as const } : {}),
  };
}

/** Streamed pieces end at sentence ends; glue them with a line break only when neither side has a space. */
export function joinPartial(prev: string, piece: string): string {
  if (!prev) return piece;
  if (!piece) return prev;
  return /\s$/.test(prev) || /^\s/.test(piece) ? prev + piece : `${prev}\n${piece}`;
}

function titleFrom(text: string): string {
  const t = text.replace(/\s+/g, " ").trim();
  return t.length > 60 ? `${t.slice(0, 60).replace(/\s\S*$/, "")}…` : t;
}

// ---------------------------------------------------------------- helpers the UIs share

/** The brain that answered, as the owner calls it (generative-ai.md: say which model answered). */
export function tierLabel(tier?: string | null): string {
  switch ((tier ?? "").toLowerCase()) {
    case "chatgpt": return "ChatGPT";
    case "antigravity": return "Antigravity";
    case "claude": return "Claude";
    case "local": case "vision": case "rules": return "On this laptop";
    case "free": return "Free AI";
    case "error": return "Error";
    case "": return "";
    default: return tier!.charAt(0).toUpperCase() + tier!.slice(1);
  }
}

export type DayGroup = "Pinned" | "Today" | "Yesterday" | "Previous 7 days" | "Older";

export function dayGroup(epochSec: number, now = new Date()): Exclude<DayGroup, "Pinned"> {
  const midnight = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime() / 1000;
  if (epochSec >= midnight) return "Today";
  if (epochSec >= midnight - 86400) return "Yesterday";
  if (epochSec >= midnight - 7 * 86400) return "Previous 7 days";
  return "Older";
}

/** The list grouped for the sidebar: pinned first, then by day. */
export function groupConvs(list: ConvItem[], now = new Date()): { group: DayGroup; items: ConvItem[] }[] {
  const order: DayGroup[] = ["Pinned", "Today", "Yesterday", "Previous 7 days", "Older"];
  const map = new Map<DayGroup, ConvItem[]>();
  for (const c of list) {
    const g: DayGroup = c.pinned ? "Pinned" : dayGroup(c.last_at || c.updated_at, now);
    if (!map.has(g)) map.set(g, []);
    map.get(g)!.push(c);
  }
  return order.filter((g) => map.has(g)).map((g) => ({ group: g, items: map.get(g)! }));
}

/** "12:41" today, "Yesterday", "Mon", or "3 Nov". */
export function shortWhen(epochSec: number, now = new Date()): string {
  const d = new Date(epochSec * 1000);
  const g = dayGroup(epochSec, now);
  if (g === "Today") return d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  if (g === "Yesterday") return "Yesterday";
  if (g === "Previous 7 days") return d.toLocaleDateString([], { weekday: "short" });
  return d.toLocaleDateString([], { day: "numeric", month: "short" });
}

export function clockTime(epochSec: number): string {
  return new Date(epochSec * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

/** Research phases in order, as the card shows them. */
export const RESEARCH_PHASES: { id: ResearchPhase; label: string }[] = [
  { id: "planning", label: "Planning" },
  { id: "searching", label: "Searching" },
  { id: "reading", label: "Reading" },
  { id: "writing", label: "Writing" },
];

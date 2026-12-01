/** The panel that opens when you hover the island. */
import {
  CalendarClock, Check, ChevronDown, ChevronRight, ChevronUp, Clipboard as ClipIcon, Cloud, CloudDrizzle, CloudFog,
  CloudLightning, CloudRain, CloudSnow, CloudSun, Copy, Image as ImageIcon, LampDesk, Link2, Mic, MicOff, Palette, Pause,
  Play, Plus, Search, Send, Settings, SkipBack, SkipForward, Star, StickyNote, Sun, Timer as TimerIcon, Trash2, X, FileText,
  FolderOpen, MessageSquare, type LucideIcon,
} from "lucide-react";
import { motion, useReducedMotion } from "motion/react";
import { useEffect, useMemo, useRef, useState } from "react";
import { countdown, timeAgo, useCore, type AgentSession, type ClipItem, type CoreClient, type State } from "../lib/core";
import { eventWhen, formatSize } from "../lib/format";
import { corePortNow, getToken, invoke } from "../lib/tauri";
import { focusProps } from "../lib/focus";
import { agentName, LIST_MAX_AGE_S, sessionFreshness, STATUS_LABEL, useNowSec, type Freshness } from "../lib/sessions";
import { PermissionCard } from "./Cards";
import { clipKeepPhrase } from "../settings/ClipboardSettings";

export type Tab = "now" | "clipboard" | "notes" | "agents";

const TABS: { id: Tab; label: string }[] = [
  { id: "now", label: "Now" },
  { id: "clipboard", label: "Clipboard" },
  { id: "notes", label: "Notes" },
  { id: "agents", label: "Agents" },
];

/** Settings live in their own window; the Tauri shell opens it (or brings it forward). */
/** Opens Settings, at a page ("connections") or a row on it ("brain/brain.backups") when given. */
export const openSettings = (page?: string) => { invoke("open_settings", page ? { page } : {}).catch(() => {}); };
/** So does Agents Office. */
export const openOffice = () => { invoke("open_office").catch(() => {}); };
/** And Atlas Chat, at a conversation when one is given. */
export const openChat = (conv?: string | null) => { invoke("open_chat", { conv: conv || null }).catch(() => {}); };

type OfferUndo = (label: string, restore: () => void) => void;

export function Panel({ core, tab, setTab, onTyping, focusCommand, pinned, onClose, openSession }: {
  core: CoreClient; tab: Tab; setTab: (t: Tab) => void; onTyping: (t: boolean) => void; focusCommand: number;
  /** Opened by a click: it stays until closed, instead of following the pointer. */
  pinned: boolean; onClose: () => void;
  /** A session to show expanded when the Agents tab opens, e.g. from a "finished" notice. */
  openSession: string | null;
}) {
  // Count only questions that are still fresh: a stored "waiting" can outlive the question
  // by hours. The clock ticks while any session claims to wait, so the badge drops on its own.
  const agents = useCore(core, (s) => s.agents);
  const reduce = useReducedMotion();
  const now = useNowSec(agents.some((a) => a.status === "waiting"));
  const waiting = agents.filter((a) => sessionFreshness(a, now) === "waiting").length;
  const [undo, setUndo] = useState<{ label: string; restore: () => void; key: number } | null>(null);
  useEffect(() => {
    if (!undo) return;
    const t = setTimeout(() => setUndo(null), 5000);
    return () => clearTimeout(t);
  }, [undo]);
  const offerUndo: OfferUndo = (label, restore) => setUndo({ label, restore, key: Date.now() });
  return (
    <div className="panel">
      <nav className="tabs" role="tablist" aria-label="Atlas sections">
        <span className="tab-track">
          {TABS.map((t) => (
            <button key={t.id} role="tab" aria-selected={tab === t.id} className={`tab ${tab === t.id ? "on" : ""}`}
              onClick={() => setTab(t.id)}>
              {/* The chosen tab's raised pill slides from tab to tab (a fade with reduced motion). */}
              {tab === t.id && (
                <motion.span className="tab-pill" layoutId="tab-pill" aria-hidden
                  transition={reduce ? { duration: 0 } : { type: "spring", stiffness: 520, damping: 38 }} />
              )}
              <span className="tab-label">{t.label}</span>
              {t.id === "agents" && waiting > 0 && <span className="badge" aria-label={`${waiting} waiting`}>{waiting}</span>}
            </button>
          ))}
        </span>
        <span className="spacer" />
        <button className="icon-btn" aria-label="Open chat" title="Chat (Ctrl+Alt+C)"
          onClick={() => { openChat(); onClose(); }}>
          <MessageSquare size={15} />
        </button>
        <button className="icon-btn" aria-label="Open Settings" title="Settings"
          onClick={() => { openSettings(); onClose(); }}>
          <Settings size={15} />
        </button>
        {pinned && (
          <button className="icon-btn" aria-label="Close" title="Close" onClick={onClose}>
            <X size={15} />
          </button>
        )}
      </nav>
      <div className="panel-body">
        {tab === "now" && <NowTab core={core} onTyping={onTyping} focusCommand={focusCommand} setTab={setTab} />}
        {tab === "clipboard" && <ClipboardTab core={core} onTyping={onTyping} offerUndo={offerUndo} />}
        {tab === "notes" && <NotesTab core={core} onTyping={onTyping} offerUndo={offerUndo} />}
        {tab === "agents" && <AgentsTab core={core} onTyping={onTyping} openSession={openSession} onOpenOffice={onClose} />}
      </div>
      {undo && (
        <div className="undo-bar" role="status">
          <span>{undo.label}</span>
          <span className="spacer" />
          <button className="btn btn-quiet undo-btn" onClick={() => { undo.restore(); setUndo(null); }}>Undo</button>
        </div>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ Now

function NowTab({ core, onTyping, focusCommand, setTab }: {
  core: CoreClient; onTyping: (t: boolean) => void; focusCommand: number; setTab: (t: Tab) => void;
}) {
  const s = useCore(core, (s) => s);
  const [text, setText] = useState("");
  const [ptt, setPtt] = useState(false);
  const [chromeHelp, setChromeHelp] = useState(false);
  const [chromeMsg, setChromeMsg] = useState("");
  const [chromeBusy, setChromeBusy] = useState(false);
  // Only sessions that are really busy count; a silent "working" one has likely stopped.
  // "Needs you" first, so the line leads with what is waiting on the user.
  const now = useNowSec(true);
  const busy = s.agents
    .filter((a) => { const f = sessionFreshness(a, now); return f === "working" || f === "waiting"; })
    .sort((a, b) => (a.status === "waiting" ? 0 : 1) - (b.status === "waiting" ? 0 : 1));
  const setupChrome = async () => {
    setChromeBusy(true);
    const r = await core.request<{ message?: string; error?: string }>("chrome.setup")
      .catch((e: Error) => ({ error: e.message, message: undefined }));
    setChromeMsg(r.message ?? r.error ?? "");
    setChromeBusy(false);
  };
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (focusCommand) input.current?.focus();
  }, [focusCommand]);

  const submit = () => {
    if (!text.trim()) return;
    core.send("command.text", { text });
    setText("");
  };
  const togglePtt = () => {
    core.send("voice.ptt", { down: !ptt });
    setPtt(!ptt);
  };
  const muted = s.voice.state === "muted";

  return (
    <div className="stack">
      <form className="ask" onSubmit={(e) => { e.preventDefault(); submit(); }}>
        <input ref={input} className="field" placeholder="Ask Atlas or tell it what to do" value={text}
          onChange={(e) => setText(e.target.value)} aria-label="Ask Atlas" {...focusProps(onTyping)}
          onKeyDown={(e) => e.key === "Escape" && (e.target as HTMLInputElement).blur()} />
        <button type="button" className={`icon-btn ${ptt ? "rec" : ""}`} aria-label={ptt ? "Stop and send" : "Talk"}
          title={ptt ? "Stop and send" : "Talk (or hold Ctrl+Alt+B)"} onClick={togglePtt} disabled={s.voice.state === "off"}>
          <Mic size={15} />
        </button>
        <button type="submit" className="icon-btn" aria-label="Send" disabled={!text.trim()}>
          <Send size={15} />
        </button>
      </form>

      {busy.length > 0 && (
        <button className="inset now-agents" onClick={() => setTab("agents")}
          aria-label={`${busy.length} agent session${busy.length > 1 ? "s" : ""} active. Open Agents`}>
          <span className={`status-dot s-${busy[0].status}`} aria-hidden />
          <span className="truncate">
            {agentName(busy[0].agent)} · <strong>{busy[0].project || "Session"}</strong> ·{" "}
            <span className={`s-text-${busy[0].status}`}>{STATUS_LABEL[busy[0].status]}</span>
          </span>
          <span className="spacer" />
          {busy.length > 1 && <span className="muted small nowrap">+{busy.length - 1} more</span>}
          <ChevronRight size={14} className="muted" />
        </button>
      )}

      <Glance core={core} s={s} />

      {s.media && (s.media.title || s.media.artist) && (
        <div className="inset media media-card" role="group" aria-label="Now playing">
          <span className={`media-art ${s.media.playing ? "on" : ""}`} aria-hidden>
            {s.media.playing ? <span className="eq"><span /><span /><span /></span> : <Pause size={14} />}
          </span>
          <div className="agent-main">
            <span className="truncate"><strong>{s.media.title || "Unknown"}</strong></span>
            <span className="small muted truncate">{[s.media.artist, s.media.app].filter(Boolean).join(" · ")}</span>
          </div>
          <span className="spacer" />
          <button className="icon-btn" aria-label="Previous" title="Previous" onClick={() => core.send("media.control", { action: "previous" })}><SkipBack size={15} /></button>
          <button className="icon-btn play-btn" aria-label={s.media.playing ? "Pause" : "Play"} title={s.media.playing ? "Pause" : "Play"}
            onClick={() => core.send("media.control", { action: "play_pause" })}>
            {s.media.playing ? <Pause size={15} fill="currentColor" /> : <Play size={15} fill="currentColor" />}
          </button>
          <button className="icon-btn" aria-label="Next" title="Next" onClick={() => core.send("media.control", { action: "next" })}><SkipForward size={15} /></button>
        </div>
      )}

      {s.shelf.length > 0 && (
        <section aria-label="Shelf">
          <h3 className="section-title">Shelf</h3>
          <ul className="list">
            {s.shelf.map((f) => (
              <li key={f.id} className="row shelf-item">
                <FileText size={14} className="muted" />
                <button className="link-btn truncate" title={`Open ${f.path}`} onClick={() => core.send("shelf.open", { id: f.id })}>
                  {f.name}
                </button>
                <span className="muted small nowrap">{formatSize(f.size)}</span>
                <span className="spacer" />
                <button className="icon-btn sm" aria-label={`Show ${f.name} in File Explorer`} title="Show in File Explorer"
                  onClick={() => core.send("shelf.reveal", { id: f.id })}><FolderOpen size={13} /></button>
                <button className="icon-btn sm" aria-label={`Take ${f.name} off the shelf`} title="Take off the shelf (the file stays)"
                  onClick={() => core.send("shelf.remove", { id: f.id })}><X size={13} /></button>
              </li>
            ))}
          </ul>
        </section>
      )}

      {s.timers.length > 0 && (
        <div className="inset timers" role="group" aria-label="Timers">
          {[...s.timers].sort((a, b) => a.fires_at - b.fires_at).map((t) => (
            <div key={t.id} className="row">
              <TimerIcon size={14} className="timer-icon" aria-hidden />
              <span className="truncate">{t.label}</span>
              <span className="spacer" />
              <Countdown at={t.fires_at} />
              <button className="icon-btn sm" aria-label={`Cancel ${t.label}`} title="Cancel" onClick={() => core.send("timer.cancel", { id: t.id })}>
                <X size={13} />
              </button>
            </div>
          ))}
        </div>
      )}

      <div className="quick" role="group" aria-label="Quick actions">
        <button className="quick-btn" onClick={() => core.request("timer.add", { seconds: 300, label: "5-minute timer" }).catch(() => {})}>
          <TimerIcon size={14} aria-hidden /> 5 min
        </button>
        <button className="quick-btn" onClick={() => core.request("timer.add", { seconds: 900, label: "15-minute timer" }).catch(() => {})}>
          <TimerIcon size={14} aria-hidden /> 15 min
        </button>
        <button className="quick-btn" onClick={() => setTab("notes")}><StickyNote size={14} aria-hidden /> Note</button>
        <button className="quick-btn" onClick={openOffice}><LampDesk size={14} aria-hidden /> Office</button>
      </div>

      <div className="row status-row small">
        <button className={`chip ${muted ? "chip-warn" : ""}`} onClick={() => core.send("voice.mute", { muted: !muted })}
          aria-pressed={muted}>
          {muted ? <MicOff size={13} /> : <Mic size={13} />}
          {muted ? "Mic off" : s.voice.error && s.voice.state !== "off" ? "Waiting for the mic" : s.voice.state === "off" ? "Voice off" : "Listening for “Hey Atlas”"}
        </button>
        <span className="spacer" />
        {s.extension ? (
          <span className="chip" title="Atlas's Chrome extension is on">Chrome connected</span>
        ) : (
          <button className="chip chip-dim" aria-expanded={chromeHelp} onClick={() => setChromeHelp(!chromeHelp)}
            title="Atlas's Chrome extension lets it read and control your tabs">
            Chrome not connected
            {chromeHelp ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
          </button>
        )}
      </div>
      {s.voice.error && <p className="note small" role="status">{s.voice.error}</p>}
      {chromeHelp && !s.extension && (
        <div className="inset" role="region" aria-label="Connect Chrome">
          <p className="small note">Atlas's Chrome extension lets it read and control your tabs. To add it:</p>
          <ol className="steps small">
            <li>In Chrome's Extensions page, turn on <strong>Developer mode</strong> (top right).</li>
            <li>Click <strong>Load unpacked</strong>.</li>
            <li>Choose the extension folder Atlas shows you, then click <strong>Allow</strong> here in the notch.</li>
          </ol>
          <div className="row">
            {chromeMsg && <span className="small muted" role="status">{chromeMsg}</span>}
            <span className="spacer" />
            <button className="btn btn-primary" disabled={chromeBusy} onClick={setupChrome}>
              {chromeBusy ? "Opening…" : "Set up"}
            </button>
          </div>
        </div>
      )}

    </div>
  );
}

function Countdown({ at }: { at: number }) {
  const [, tick] = useState(0);
  useEffect(() => {
    const t = setInterval(() => tick((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, []);
  return <span className="mono countdown">{countdown(at)}</span>;
}

/** The weather for the glance (core/buddy/weather.py: wttr.in, free, kept 30 minutes). */
interface Weather {
  temp_c: number; feels_c: number; desc: string; code: number; high_c: number | null; low_c: number | null;
  rain_pct: number; place: string; at: number;
}
/** The last answer, so the panel shows it at once when it opens again. */
let lastWeather: Weather | null = null;

/** wttr.in's weather codes, as a picture. */
function weatherIcon(code: number): LucideIcon {
  if (code === 113) return Sun;
  if (code === 116) return CloudSun;
  if ([143, 149, 248, 260].includes(code)) return CloudFog;  // mist, haze, fog
  if ([200, 386, 389, 392, 395].includes(code)) return CloudLightning;
  if ([179, 182, 185, 227, 230, 317, 320, 323, 326, 329, 332, 335, 338, 350, 362, 365, 368, 371, 374, 377].includes(code)) return CloudSnow;
  if ([176, 263, 266, 281, 284, 293, 296, 353].includes(code)) return CloudDrizzle;
  if (code >= 299) return CloudRain;
  return Cloud;
}

function useWeather(core: CoreClient): Weather | null {
  const [w, setW] = useState<Weather | null>(lastWeather);
  const connected = useCore(core, (s) => s.connected);
  useEffect(() => {
    if (!connected) return;
    let live = true;
    core.request<{ weather: Weather | null }>("weather.now")
      .then((r) => { if (live && r.weather) setW((lastWeather = r.weather)); })
      .catch(() => {});
    return () => { live = false; };
  }, [core, connected]);
  return w;
}

/** What is next: the soonest event that isn't over, or reminder (a to-do with a time), within a day. */
function nextUp(s: State, now: number): { title: string; when: string; soon: boolean } | null {
  const items = [
    ...s.events.filter((e) => e.end_at > now && e.start_at - now < 86_400)
      .map((e) => ({ title: e.title, at: e.start_at, when: eventWhen(e.start_at, e.end_at) })),
    ...s.todos.filter((t) => !t.done && t.due_at && t.due_at > now && t.due_at - now < 86_400)
      .map((t) => ({ title: t.text, at: t.due_at!, when: eventWhen(t.due_at!, t.due_at! + 1) })),
  ].sort((a, b) => a.at - b.at);
  const first = items[0];
  return first ? { title: first.title, when: first.when, soon: first.at - now < 3600 } : null;
}

/** The top of the Now tab: the weather and what's next, side by side. */
function Glance({ core, s }: { core: CoreClient; s: State }) {
  const w = useWeather(core);
  const now = useNowSec(true, 30_000);
  const next = nextUp(s, now);
  if (!w && !next) return null;
  const Icon = w ? weatherIcon(w.code) : Cloud;
  return (
    <div className="glance">
      {w && (
        <div className="glance-tile" role="group"
          aria-label={`Weather in ${w.place || "your area"}: ${w.temp_c} degrees, ${w.desc}`}
          title={`Feels like ${w.feels_c}°. From wttr.in, ${timeAgo(w.at) === "now" ? "just now" : `${timeAgo(w.at)} ago`}`}>
          <Icon size={22} className="glance-icon weather-icon" aria-hidden />
          <span className="agent-main">
            <span className="glance-big">{w.temp_c}°<span className="glance-desc"> {w.desc}</span></span>
            <span className="small muted truncate">
              {[w.place, w.high_c !== null && w.low_c !== null ? `H ${w.high_c}° L ${w.low_c}°` : "",
                w.rain_pct >= 30 ? `Rain ${w.rain_pct}%` : ""].filter(Boolean).join(" · ")}
            </span>
          </span>
        </div>
      )}
      {next && (
        <div className="glance-tile" role="group" aria-label={`Next: ${next.title}, ${next.when}`}>
          <CalendarClock size={20} className={`glance-icon ${next.soon ? "soon" : ""}`} aria-hidden />
          <span className="agent-main">
            <span className="truncate"><strong>{next.title}</strong></span>
            <span className={`small truncate ${next.soon ? "s-text-waiting" : "muted"}`}>{next.when}</span>
          </span>
        </div>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ Clipboard

function ClipboardTab({ core, onTyping, offerUndo }: { core: CoreClient; onTyping: (t: boolean) => void; offerUndo: OfferUndo }) {
  const items = useCore(core, (s) => s.clipboard);
  const keepMinutes = useCore(core, (s) => s.settings["clipboard.keep_minutes"]);
  const [q, setQ] = useState("");
  const [found, setFound] = useState<ClipItem[] | null>(null);
  const [copied, setCopied] = useState<number | null>(null);
  const token = useRef<string | null>(null);

  useEffect(() => {
    getToken().then((t) => (token.current = t));
  }, []);

  useEffect(() => {
    if (!q.trim()) return setFound(null);
    const t = setTimeout(() => core.request<{ items: ClipItem[] }>("clipboard.search", { q }).then((r) => setFound(r.items)), 150);
    return () => clearTimeout(t);
  }, [q, core]);

  // Starred first. A new copy arrives at the top of the list, so sort here too, not only in the core.
  const list = useMemo(() => {
    const all = found ?? items;
    return [...all.filter((c) => c.pinned), ...all.filter((c) => !c.pinned)];
  }, [found, items]);
  const use =(it: ClipItem, paste: boolean) => {
    core.send("clipboard.use", { id: it.id, paste });
    setCopied(it.id);
    setTimeout(() => setCopied(null), 1200);
  };

  return (
    <div className="stack">
      <label className="search">
        <Search size={14} className="muted" />
        <input className="field bare" placeholder="Search clipboard" value={q} onChange={(e) => setQ(e.target.value)}
          aria-label="Search clipboard" {...focusProps(onTyping)} />
      </label>
      <p className="small muted clip-hint">Clips disappear after {clipKeepPhrase(keepMinutes)}. Star the ones to keep.</p>
      {list.length === 0 && (
        <p className="empty">{q ? "Nothing matches." : "Things you copy will appear here. Click one to copy it again; Shift-click to paste."}</p>
      )}
      <ul className="list clip-list">
        {list.map((it) => (
          <li key={it.id}>
            <button className="clip" onClick={(e) => use(it, e.shiftKey)} title="Click to copy · Shift-click to paste">
              <ClipGlyph it={it} />
              <span className="clip-body">
                {it.kind === "image" && token.current ? (
                  <img className="clip-img" alt="Copied image" src={`http://127.0.0.1:${corePortNow()}/api/clipboard/image/${it.id}?token=${token.current}`} />
                ) : (
                  <span className="clip-text">{it.text}</span>
                )}
                <span className="clip-meta">
                  {copied === it.id ? "Copied" : `${it.source_app ?? ""}${it.source_app ? " · " : ""}${timeAgo(it.created_at)}`}
                </span>
              </span>
            </button>
            <span className="clip-tools">
              {/* Star is the old "pin" in the core (same command and column): starred clips never expire. */}
              <button className={`icon-btn sm star-btn ${it.pinned ? "on" : ""}`} aria-pressed={!!it.pinned}
                aria-label={it.pinned ? "Unstar" : "Star"} title={it.pinned ? "Unstar" : "Star to keep"}
                onClick={() => core.send("clipboard.pin", { id: it.id, pinned: !it.pinned })}>
                <Star size={13} fill={it.pinned ? "currentColor" : "none"} />
              </button>
              <button className="icon-btn sm" aria-label="Delete" title="Delete"
                onClick={() => {
                  core.send("clipboard.delete", { id: it.id });
                  offerUndo("Deleted from clipboard history", () => core.send("clipboard.restore", { item: it }));
                }}>
                <Trash2 size={13} />
              </button>
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function ClipGlyph({ it }: { it: ClipItem }) {
  if (it.kind === "color" && it.text) return <span className="swatch" style={{ background: it.text.trim() }} aria-label="Colour" />;
  const Icon = { link: Link2, image: ImageIcon, files: Copy, color: Palette, text: ClipIcon }[it.kind] ?? ClipIcon;
  return (
    <span className="glyph">
      <Icon size={13} />
      {it.pinned ? <Star className="star-badge" size={9} fill="currentColor" aria-label="Starred" /> : null}
    </span>
  );
}

// ------------------------------------------------------------------ Notes and to-dos

function NotesTab({ core, onTyping, offerUndo }: { core: CoreClient; onTyping: (t: boolean) => void; offerUndo: OfferUndo }) {
  const { notes, todos, events } = useCore(core, (s) => ({ notes: s.notes, todos: s.todos, events: s.events }));
  const [todo, setTodo] = useState("");
  const [draft, setDraft] = useState("");
  const [editing, setEditing] = useState<number | null>(null);
  const [editText, setEditText] = useState("");
  const open = useMemo(() => todos.filter((t) => !t.done), [todos]);
  const done = useMemo(() => todos.filter((t) => t.done).slice(0, 5), [todos]);

  return (
    <div className="stack">
      {events.length > 0 && (
        <section aria-label="Upcoming">
          <h3 className="section-title">Upcoming</h3>
          <ul className="list">
            {events.slice(0, 5).map((e) => (
              <li key={e.id} className="row event">
                <span className="truncate">{e.title}</span>
                <span className="spacer" />
                <span className="muted small event-when">{eventWhen(e.start_at, e.end_at)}</span>
                <button className="icon-btn sm reveal" aria-label={`Delete ${e.title}`} onClick={() => {
                  core.send("event.delete", { id: e.id });
                  offerUndo("Deleted event", () => core.send("event.restore", { event: e }));
                }}>
                  <Trash2 size={13} />
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}

      <section aria-label="To-dos">
        <h3 className="section-title">To-dos</h3>
        <form className="row" onSubmit={(e) => { e.preventDefault(); if (todo.trim()) { core.send("todo.add", { text: todo }); setTodo(""); } }}>
          <input className="field" placeholder="Add a to-do" value={todo} onChange={(e) => setTodo(e.target.value)}
            aria-label="New to-do" {...focusProps(onTyping)} />
          <button className="icon-btn" type="submit" aria-label="Add to-do" disabled={!todo.trim()}><Plus size={15} /></button>
        </form>
        <ul className="list">
          {[...open, ...done].map((t) => (
            <li key={t.id} className={`row todo ${t.done ? "done" : ""}`}>
              <button className={`check ${t.done ? "on" : ""}`} role="checkbox" aria-checked={!!t.done} aria-label={t.text}
                onClick={() => core.send("todo.set", { id: t.id, done: !t.done })}>
                {t.done ? <Check size={11} strokeWidth={3} /> : null}
              </button>
              <span className="truncate">{t.text}</span>
              <span className="spacer" />
              {t.due_at && !t.done && <span className="muted small">{new Date(t.due_at * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}</span>}
              <button className="icon-btn sm reveal" aria-label={`Delete ${t.text}`} onClick={() => {
                core.send("todo.delete", { id: t.id });
                offerUndo("Deleted to-do", () => core.send("todo.restore", { text: t.text, due_at: t.due_at, done: !!t.done }));
              }}>
                <Trash2 size={13} />
              </button>
            </li>
          ))}
        </ul>
        {open.length === 0 && done.length === 0 && <p className="empty">No to-dos. Say “Hey Atlas, add a to-do…”.</p>}
      </section>

      <section aria-label="Notes">
        <h3 className="section-title">Notes</h3>
        <form className="row" onSubmit={(e) => { e.preventDefault(); if (draft.trim()) { core.send("notes.upsert", { body: draft }); setDraft(""); } }}>
          <input className="field" placeholder="Jot something down" value={draft} onChange={(e) => setDraft(e.target.value)}
            aria-label="New note" {...focusProps(onTyping)} />
          <button className="icon-btn" type="submit" aria-label="Save note" disabled={!draft.trim()}><Plus size={15} /></button>
        </form>
        <ul className="list">
          {notes.map((n) => (
            <li key={n.id} className="note-item">
              {editing === n.id ? (
                <textarea className="field area" autoFocus value={editText} onChange={(e) => setEditText(e.target.value)}
                  aria-label="Edit note" {...focusProps((f) => {
                    onTyping(f);
                    if (!f) {
                      if (editText.trim() !== n.body_md) core.send("notes.upsert", { id: n.id, body: editText });
                      setEditing(null);
                    }
                  })} />
              ) : (
                <button className="note-body" onClick={() => { setEditing(n.id); setEditText(n.body_md); }}>
                  <StickyNote size={13} className="muted" />
                  <span>{n.body_md}</span>
                </button>
              )}
              <span className="row small muted">
                <span>{timeAgo(n.updated_at)}</span>
                <span className="spacer" />
                <button className="icon-btn sm reveal" aria-label="Delete note" onClick={() => {
                  core.send("notes.delete", { id: n.id });
                  offerUndo("Deleted note", () => core.send("notes.restore", { body: n.body_md }));
                }}>
                  <Trash2 size={13} />
                </button>
              </span>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}

// ------------------------------------------------------------------ Agents

/** Label and colour class for a session as shown in the lists. */
function shownStatus(a: AgentSession, f: Freshness): { label: string; cls: string } {
  if (f === "quiet") return { label: "Quiet", cls: "idle" };
  return { label: STATUS_LABEL[a.status] ?? a.status, cls: a.status };
}

type Reply = { ok?: boolean; message?: string; error?: string };
/** A request whose failure (Atlas offline, no answer) reads like any other error reply. */
const ask = (core: CoreClient, type: string, payload: Record<string, any> = {}) =>
  core.request<Reply>(type, payload).catch((e: Error) => ({ error: e.message } as Reply));

/** How long the core keeps an undelivered message, in seconds. */
const MESSAGE_TTL_S = 1800;
const lastPart = (path: string) => path.replace(/[\\/]+$/, "").split(/[\\/]/).pop() || path;

function AgentsTab({ core, onTyping, openSession, onOpenOffice }: {
  core: CoreClient; onTyping: (t: boolean) => void; openSession: string | null; onOpenOffice: () => void;
}) {
  const { agents, permissions, hooks, usage } = useCore(core, (s) => ({
    agents: s.agents, permissions: s.permissions, hooks: s.hooks, usage: s.usage,
  }));
  const [expanded, setExpanded] = useState<string | null>(openSession);
  useEffect(() => {
    if (openSession) setExpanded(openSession);
  }, [openSession]);
  const connected = hooks.claude || hooks.codex || !!hooks.antigravity;
  // Tick while the tab is open so "Working" turns "Quiet" on time.
  const now = useNowSec(true);
  const shown = agents.filter((a) => now - a.last_event_at <= LIST_MAX_AGE_S);
  // Pinned on this tab, new approvals land here instead of taking over the island,
  // so bring the first one into view when one arrives.
  const firstPermission = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (permissions.length) firstPermission.current?.scrollIntoView({ block: "nearest" });
  }, [permissions.length]);

  return (
    <div className="stack">
      {permissions.map((p, i) => (
        <div key={p.id} ref={i === 0 ? firstPermission : undefined}>
          <PermissionCard p={p} core={core} more={i === 0 ? permissions.length - 1 : 0} />
        </div>
      ))}

      <NewChat core={core} onTyping={onTyping} />

      <section aria-label="Sessions">
        <div className="row section-row">
          <h3 className="section-title">Sessions</h3>
          <span className="spacer" />
          <button className="btn btn-quiet office-btn" onClick={() => { openOffice(); onOpenOffice(); }}>
            <LampDesk size={14} aria-hidden /> Open Office
          </button>
        </div>
        {shown.length === 0 ? (
          <p className="empty">
            {connected ? "No sessions yet. Start one above or in your terminal." : "Connect Claude Code or Codex in Settings to see sessions here."}
            {!connected && (
              <><br /><button className="link-btn accent" onClick={() => openSettings("connections")}>Open Settings</button></>
            )}
          </p>
        ) : (
          <ul className="list">
            {shown.map((a) => (
              <SessionRow key={a.id} a={a} fresh={sessionFreshness(a, now)} core={core} onTyping={onTyping} open={expanded === a.id}
                onToggle={() => setExpanded(expanded === a.id ? null : a.id)} />
            ))}
          </ul>
        )}
      </section>

      {(usage.five_hour || usage.seven_day) && (
        <section aria-label="Claude plan usage">
          <h3 className="section-title">Claude plan</h3>
          <div className="inset">
            {usage.five_hour && <UsageBar label="5-hour window" w={usage.five_hour} />}
            {usage.seven_day && <UsageBar label="This week" w={usage.seven_day} />}
          </div>
        </section>
      )}
    </div>
  );
}

type ChatTarget = "code" | "chat";
const TARGET_KEY = "buddy.newchat.target";

function savedTarget(): ChatTarget {
  try {
    return localStorage.getItem(TARGET_KEY) === "chat" ? "chat" : "code";
  } catch {
    return "code";  // storage can be blocked; Claude Code is the usual choice
  }
}

/** Start a fresh chat in the Claude desktop app (Code tab or chat list). Without the app,
 * the core falls back to a terminal for Claude Code and the browser for chat. */
function NewChat({ core, onTyping }: { core: CoreClient; onTyping: (t: boolean) => void }) {
  const [text, setText] = useState("");
  const [target, setTargetState] = useState<ChatTarget>(savedTarget);
  const [dirs, setDirs] = useState<string[]>([]);
  const [cwd, setCwd] = useState("");
  const [note, setNote] = useState<{ text: string; bad: boolean } | null>(null);
  const [busy, setBusy] = useState(false);

  const setTarget = (t: ChatTarget) => {
    setTargetState(t);
    try { localStorage.setItem(TARGET_KEY, t); } catch { /* remembered for this session only */ }
  };

  useEffect(() => {
    core.request<{ dirs?: string[] }>("agent.recent_dirs").then((r) => {
      const list = r.dirs ?? [];
      setDirs(list);
      setCwd((c) => c || list[0] || "");
    }).catch(() => {});
  }, [core]);

  const start = async () => {
    if (busy) return;
    setBusy(true);
    const payload: Record<string, any> = { target, text: text.trim() };
    if (target === "code" && cwd) payload.cwd = cwd;
    const r = await ask(core, "agent.new", payload);
    setBusy(false);
    setNote({ text: r.error ?? r.message ?? "", bad: !!r.error });
    if (!r.error) setText("");
  };

  return (
    <section aria-label="New chat">
      <h3 className="section-title">New chat</h3>
      <div className="inset">
        <input className="field" placeholder="Ask Claude…" value={text} maxLength={4000}
          onChange={(e) => setText(e.target.value)} aria-label="First message for the new chat" {...focusProps(onTyping)}
          onKeyDown={(e) => {
            if (e.key === "Escape") (e.target as HTMLInputElement).blur();
            else if (e.key === "Enter") start();
          }} />
        <div className="row">
          <div className="segmented" role="radiogroup" aria-label="Where to open">
            {([["code", "Claude Code"], ["chat", "Claude chat"]] as const).map(([id, label]) => (
              <button key={id} role="radio" aria-checked={target === id} onClick={() => setTarget(id)}>{label}</button>
            ))}
          </div>
          <span className="spacer" />
        </div>
        <div className="row">
          {target === "code" && (
            <>
              <FolderOpen size={14} className="muted" aria-hidden />
              <select className="select folder-select" value={cwd} onChange={(e) => setCwd(e.target.value)}
                aria-label="Folder for Claude Code" title={cwd || "Your home folder"}>
                {dirs.length === 0 && <option value="">Home folder</option>}
                {dirs.map((d) => <option key={d} value={d} title={d}>{lastPart(d)}</option>)}
              </select>
            </>
          )}
          <span className="spacer" />
          <button className="btn btn-primary" disabled={busy} onClick={start}>Open in Claude</button>
        </div>
        {note?.text && <p className={`small note ${note.bad ? "s-text-bad" : ""}`} role="status">{note.text}</p>}
      </div>
    </section>
  );
}

function SessionRow({ a, fresh, core, onTyping, open, onToggle }: {
  a: AgentSession; fresh: Freshness; core: CoreClient; onTyping: (t: boolean) => void; open: boolean; onToggle: () => void;
}) {
  const all = useCore(core, (s) => s.agentMessages[a.id] ?? []);
  const finished = a.status === "done" || a.status === "idle";
  const st = shownStatus(a, fresh);
  // A quiet session may have ended without telling Atlas, so let it be cleared too.
  const removable = finished || fresh === "quiet";
  // The core drops undelivered messages after 30 minutes; if its "expired" event was
  // missed (say, while disconnected), hide them anyway. Re-check once a minute while open.
  const [, tick] = useState(0);
  useEffect(() => {
    if (!open) return;
    const t = setInterval(() => tick((n) => n + 1), 60_000);
    return () => clearInterval(t);
  }, [open]);
  const now = Date.now() / 1000;
  const messages = all.filter((m) => m.delivered || now - m.at <= MESSAGE_TTL_S);
  return (
    <li className={`agent ${open ? "open" : ""}`}>
      <span className={`status-dot s-${st.cls}`} aria-hidden />
      <div className="agent-main grow">
        <button className="agent-head" aria-expanded={open} onClick={onToggle}
          aria-label={`${a.project || agentName(a.agent)}, ${agentName(a.agent)}, ${st.label}`}>
          <span className="row">
            <strong className="truncate">{a.project || agentName(a.agent)}</strong>
            <span className="muted small nowrap">{agentName(a.agent)}</span>
            <span className="spacer" />
            <span className={`small nowrap s-text-${st.cls}`}
              title={fresh === "quiet" ? `No activity for ${timeAgo(a.last_event_at)}` : undefined}>{st.label}</span>
            <ChevronDown size={13} className={`muted chev ${open ? "up" : ""}`} aria-hidden />
          </span>
          {a.last_action && <span className="small muted truncate">{a.last_action}</span>}
        </button>
        {open && (
          <div className="agent-detail">
            {a.cwd && <span className="small muted mono truncate" title={a.cwd}>{a.cwd}</span>}
            {messages.length > 0 && (
              <ul className="list msgs" aria-label="Your messages">
                {messages.map((m) => (
                  <li key={m.id} className="msg small">
                    <span className="msg-text">{m.text}</span>
                    <span className={`nowrap ${m.delivered ? "s-text-done" : "muted"}`}>
                      {m.delivered ? "Delivered" : finished ? "Sent when you next type there" : "Waiting for its next step"}
                    </span>
                  </li>
                ))}
              </ul>
            )}
            {a.agent === "claude"
              ? <Composer a={a} core={core} onTyping={onTyping} finished={finished} />
              : <p className="small muted note">Messages work with Claude Code sessions.</p>}
          </div>
        )}
      </div>
      {removable && (
        <button className="icon-btn sm" aria-label={`Remove ${a.project || "session"} from the list`} title="Remove from the list"
          onClick={() => core.request("agent.session.remove", { session_id: a.id }).catch(() => {})}>
          <X size={13} />
        </button>
      )}
    </li>
  );
}

/**
 * A session can't take typing from outside its terminal, so a message is queued:
 * a running one reads it at its next step, a finished one when you next type in its
 * window. A finished chat can also be opened again as a copy in a new window.
 */
function Composer({ a, core, onTyping, finished }: {
  a: AgentSession; core: CoreClient; onTyping: (t: boolean) => void; finished: boolean;
}) {
  const [text, setText] = useState("");
  const [note, setNote] = useState<{ text: string; bad: boolean } | null>(null);
  const [busy, setBusy] = useState(false);
  // The session's status can change while you type. Keep the text and focus, and only
  // drop the old result line, which was about the other kind of action.
  useEffect(() => setNote(null), [finished]);

  const run = async (type: "agent.message" | "agent.continue") => {
    if (busy || (type === "agent.message" && !text.trim())) return;
    setBusy(true);
    const r = await ask(core, type, { session_id: a.id, text: text.trim() });
    setBusy(false);
    if (r.error) setNote({ text: r.error, bad: true });
    else {
      setText("");
      setNote(r.message ? { text: r.message, bad: false } : null);
    }
  };

  return (
    <>
      <form className="row" onSubmit={(e) => { e.preventDefault(); run("agent.message"); }}>
        <input className="field" value={text} maxLength={4000} onChange={(e) => setText(e.target.value)}
          placeholder={finished ? "Message Claude, it reads it when you next type there" : "Message Claude, it reads it at its next step"}
          aria-label={`Message Claude in ${a.project || "this session"}`}
          {...focusProps(onTyping)} onKeyDown={(e) => e.key === "Escape" && (e.target as HTMLInputElement).blur()} />
        {finished ? (
          <button className="btn" type="submit" disabled={!text.trim() || busy}>Send</button>
        ) : (
          <button className="icon-btn" type="submit" aria-label="Send message" disabled={!text.trim() || busy}><Send size={15} /></button>
        )}
      </form>
      {finished && (
        <div className="row">
          <span className="spacer" />
          <button className="btn btn-quiet" type="button" disabled={busy} onClick={() => run("agent.continue")}
            title="Opens a copy of this chat in a new window">
            Continue in a new window
          </button>
        </div>
      )}
      {note && <p className={`small note ${note.bad ? "s-text-bad" : ""}`} role="status">{note.text}</p>}
    </>
  );
}

function UsageBar({ label, w }: { label: string; w: { used: number; resets_at: number | null } }) {
  const pct = Math.max(0, Math.min(100, Math.round(w.used)));
  const tone = pct >= 90 ? "bad" : pct >= 70 ? "warn" : "ok";
  const resets = w.resets_at
    ? new Date(w.resets_at * 1000).toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" })
    : null;
  return (
    <div className="usage">
      <div className="row small">
        <span>{label}</span>
        <span className="spacer" />
        <span className={`usage-pct u-${tone}`}>{pct}% used</span>
      </div>
      <div className="meter" role="meter" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct} aria-label={`${label}: ${pct}% used`}>
        <span className={`meter-fill u-${tone}`} style={{ width: `${pct}%` }} />
      </div>
      {resets && <span className="small muted">Resets {resets}</span>}
    </div>
  );
}

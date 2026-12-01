/**
 * The phone's other tabs: Agents (the notch's own approval cards, then the sessions; or the Office), Notes (to-dos,
 * timers with Cancel, notes you can edit and delete), Clipboard, and Laptop (media, the screen, remote control,
 * notifications, sign out).
 */
import { Bell, Lock, Monitor, Pause, Plus, Send, SkipForward, Timer as TimerIcon, Trash2, Volume1, Volume2, VolumeX, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { countdown, timeAgo, useCore, type CoreClient, type Note } from "../lib/core";
import { formatSize } from "../lib/format";
import { ConfirmCard, PermissionCard } from "../island/Cards";
import { Office } from "../office/Office";
import { ScreenView } from "./ScreenView";
import { pushMessage, pushSupport, turnOffPush, turnOnPush } from "./pwa";

// ------------------------------------------------------------ Agents & approvals

type AgentsView = "list" | "office";
const VIEW_KEY = "buddy.agents.view";
function savedView(): AgentsView {
  try {
    return localStorage.getItem(VIEW_KEY) === "office" ? "office" : "list";
  } catch {
    return "list";
  }
}

const STATUS = { idle: "Idle", working: "Working", waiting: "Needs you", done: "Done" } as const;

export function AgentsTab({ core }: { core: CoreClient }) {
  const permissions = useCore(core, (s) => s.permissions);
  const confirms = useCore(core, (s) => s.confirms);
  const agents = useCore(core, (s) => s.agents);
  const [view, setViewState] = useState<AgentsView>(savedView);
  const setView = (v: AgentsView) => {
    setViewState(v);
    try { localStorage.setItem(VIEW_KEY, v); } catch { /* remembered until the app closes */ }
  };
  return (
    <div className="list-page">
      <div className="segments" role="radiogroup" aria-label="View">
        {([["list", "List"], ["office", "Office"]] as const).map(([id, label]) => (
          <button key={id} type="button" role="radio" aria-checked={view === id} onClick={() => setView(id)}>{label}</button>
        ))}
      </div>
      {/* The same cards as the notch: Atlas's own questions, and agents' permissions, questions and plans. */}
      {confirms.map((c) => (
        <div key={c.id} className="touch ask"><ConfirmCard c={c} core={core} /></div>
      ))}
      {view === "office" ? <Office core={core} touch /> : (
        <>
          {permissions.map((p, i) => (
            <div key={p.id} className="touch ask"><PermissionCard p={p} core={core} more={i === 0 ? permissions.length - 1 : 0} /></div>
          ))}
          <h3 className="group">Sessions</h3>
          {agents.length === 0 ? <p className="empty">No agent sessions right now.</p> : (
            <ul className="group-list">
              {agents.map((a) => (
                <li key={a.id}>
                  <span className={`status-dot s-${a.status}`} aria-hidden />
                  <span className="li-main">
                    <strong className="clamp1">{a.project || a.agent}</strong>
                    <span className="sub clamp1">{a.last_action ?? a.agent}</span>
                  </span>
                  <span className={`sub s-text-${a.status}`}>{STATUS[a.status]}</span>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </div>
  );
}

// ------------------------------------------------------------ Notes, to-dos and timers

function useNow(ms: number, on = true) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (!on) return;
    const t = window.setInterval(() => setNow(Date.now()), ms);
    return () => clearInterval(t);
  }, [ms, on]);
  return now;
}

export function NotesTab({ core }: { core: CoreClient }) {
  const todos = useCore(core, (s) => s.todos);
  const notes = useCore(core, (s) => s.notes);
  const timers = useCore(core, (s) => s.timers);
  const [todo, setTodo] = useState("");
  const [note, setNote] = useState("");
  const [editing, setEditing] = useState<Note | null>(null);
  const open = todos.filter((t) => !t.done);
  const running = timers.filter((t) => t.fires_at * 1000 > Date.now() - 1000);
  useNow(1000, running.length > 0);
  return (
    <div className="list-page">
      {running.length > 0 && (
        <>
          <h3 className="group">Timers</h3>
          <ul className="group-list">
            {running.map((t) => (
              <li key={t.id}>
                <TimerIcon size={20} aria-hidden className="li-icon" />
                <span className="li-main">
                  <strong className="timer-left">{countdown(t.fires_at)}</strong>
                  <span className="sub clamp1">{t.label || "Timer"}</span>
                </span>
                <button type="button" className="ghost" onClick={() => core.send("timer.cancel", { id: t.id })}
                  aria-label={`Cancel the ${t.label || "timer"}`}>Cancel</button>
              </li>
            ))}
          </ul>
        </>
      )}
      <h3 className="group">To-dos</h3>
      <form className="add-row" onSubmit={(e) => { e.preventDefault(); if (todo.trim()) { core.send("todo.add", { text: todo.trim() }); setTodo(""); } }}>
        <input value={todo} onChange={(e) => setTodo(e.target.value)} placeholder="New to-do" aria-label="New to-do" enterKeyHint="done" />
        <button className="round accent" type="submit" aria-label="Add to-do" disabled={!todo.trim()}><Plus size={20} /></button>
      </form>
      {open.length === 0 ? <p className="empty">No to-dos. Add one above, or say “Hey Atlas, add a to-do…”.</p> : (
        <ul className="group-list">
          {open.map((t) => (
            <li key={t.id}>
              <button type="button" className="check" aria-label={`Complete ${t.text}`} onClick={() => core.send("todo.set", { id: t.id, done: true })} />
              <span className="li-main">{t.text}</span>
              <button type="button" className="icon-btn" aria-label={`Delete ${t.text}`} onClick={() => core.send("todo.delete", { id: t.id })}>
                <X size={18} aria-hidden />
              </button>
            </li>
          ))}
        </ul>
      )}
      <h3 className="group">Notes</h3>
      <form className="add-row" onSubmit={(e) => { e.preventDefault(); if (note.trim()) { core.send("notes.upsert", { body: note.trim() }); setNote(""); } }}>
        <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="New note" aria-label="New note" enterKeyHint="done" />
        <button className="round accent" type="submit" aria-label="Save note" disabled={!note.trim()}><Plus size={20} /></button>
      </form>
      {notes.length === 0 ? <p className="empty">No notes yet. Type one above, or say “Hey Atlas, note…”.</p> : (
        <ul className="group-list">
          {notes.map((n) => (
            <li key={n.id} className="tap-li">
              <button type="button" className="li-btn" onClick={() => setEditing(n)} aria-label={`Edit note: ${n.body_md.slice(0, 60)}`}>
                <span className="li-main">
                  <span className="clamp3 pre">{n.body_md}</span>
                  <span className="sub">{timeAgo(n.updated_at)}</span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {editing && <NoteSheet core={core} note={editing} onClose={() => setEditing(null)} />}
    </div>
  );
}

/** Edit a note, or delete it (a second tap confirms). */
function NoteSheet({ core, note, onClose }: { core: CoreClient; note: Note; onClose: () => void }) {
  const [body, setBody] = useState(note.body_md);
  const [sure, setSure] = useState(false);
  const field = useRef<HTMLTextAreaElement>(null);
  const connected = useCore(core, (s) => s.connected);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  const save = () => {
    const text = body.trim();
    if (!text) return;
    if (text !== note.body_md) core.send("notes.upsert", { id: note.id, body: text });
    onClose();
  };
  const remove = () => {
    if (!sure) return setSure(true);
    core.send("notes.delete", { id: note.id });
    onClose();
  };
  return (
    <div className="sheet-layer">
      <div className="sheet-scrim" onClick={onClose} aria-hidden />
      <div className="sheet note-sheet" role="dialog" aria-modal="true" aria-labelledby="note-title">
        <div className="sheet-grabber" aria-hidden />
        <header className="sheet-head">
          <button type="button" className="sheet-done quiet" onClick={onClose}>Cancel</button>
          <h2 id="note-title">Note</h2>
          <button type="button" className="sheet-done" onClick={save} disabled={!body.trim() || !connected}>Save</button>
        </header>
        <textarea ref={field} className="note-field" value={body} onChange={(e) => setBody(e.target.value)} aria-label="Note" />
        {!connected && <p className="sub pad">Not connected. Save when the laptop is back.</p>}
        <button type="button" className={`btn wide danger ${sure ? "sure" : ""}`} onClick={remove} disabled={!connected}>
          <Trash2 size={18} aria-hidden /> {sure ? "Tap again to delete" : "Delete note"}
        </button>
      </div>
    </div>
  );
}

// ------------------------------------------------------------ Clipboard

export function ClipTab({ core }: { core: CoreClient }) {
  const items = useCore(core, (s) => s.clipboard).filter((c) => c.kind !== "image");
  const [done, setDone] = useState<number | null>(null);
  const [err, setErr] = useState("");
  const [outgoing, setOutgoing] = useState("");
  const [sent, setSent] = useState(false);
  const copyHere = async (text: string, id: number) => {
    try {
      await navigator.clipboard.writeText(text);
      setErr("");
      setDone(id);
      setTimeout(() => setDone(null), 1200);
    } catch {
      setErr("Couldn't copy to this phone. Try again.");
    }
  };
  return (
    <div className="list-page">
      <form className="add-row send-row" onSubmit={(e) => {
        e.preventDefault();
        if (!outgoing.trim()) return;
        core.send("clipboard.set_text", { text: outgoing });
        setOutgoing("");
        setSent(true);
        setTimeout(() => setSent(false), 1500);
      }}>
        <input value={outgoing} onChange={(e) => setOutgoing(e.target.value)} placeholder="Send text to the laptop"
          aria-label="Text to put on the laptop's clipboard" enterKeyHint="send" />
        <button className="round accent" type="submit" aria-label="Send to the laptop's clipboard" disabled={!outgoing.trim()}>
          <Send size={18} />
        </button>
      </form>
      {sent && <p className="sub pad" role="status">On the laptop's clipboard.</p>}
      {err && <p className="err" role="alert">{err}</p>}
      <h3 className="group">From the laptop</h3>
      {items.length === 0 ? <p className="empty">Text you copy on the laptop appears here.</p> : (
        <ul className="group-list">
          {items.map((c) => (
            <li key={c.id}>
              <button type="button" className="li-main text-btn" onClick={() => copyHere(c.text ?? "", c.id)}>
                <span className="clamp">{c.text}</span>
                <span className="sub">{done === c.id ? "Copied to this phone" : [c.source_app, timeAgo(c.created_at)].filter(Boolean).join(" · ")}</span>
              </button>
              <button type="button" className="ghost" onClick={() => core.send("clipboard.use", { id: c.id, paste: false })}>Use on laptop</button>
            </li>
          ))}
        </ul>
      )}
      <p className="sub pad">Tap an item to copy it to this phone.</p>
    </div>
  );
}

// ------------------------------------------------------------ Laptop controls

export function LaptopTab({ core, onSignOut }: { core: CoreClient; onSignOut: () => Promise<string> }) {
  // Ask for a fresh remote-control status when this tab shows, and whenever the phone comes back
  // to it: setup finishes on the laptop, out of the phone's sight.
  useEffect(() => {
    const check = () => { if (document.visibilityState === "visible") core.request("remote.status").catch(() => {}); };
    check();
    document.addEventListener("visibilitychange", check);
    return () => document.removeEventListener("visibilitychange", check);
  }, [core]);
  const remote = useCore(core, (s) => s.remote);
  const media = useCore(core, (s) => s.media);
  const shelf = useCore(core, (s) => s.shelf);
  const device = useCore(core, (s) => s.phone?.device ?? null);
  const [msg, setMsg] = useState("");
  const [viewing, setViewing] = useState(false);
  const [out, setOut] = useState<{ busy: boolean; error: string }>({ busy: false, error: "" });
  // The phone gateway's session cookie signs the stream in, like the app's own socket.
  const screenUrl = useCallback(() => {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    return `${proto}://${location.host}/api/screen/stream`;
  }, []);
  const say = (text: string) => core.send("command.text", { text });
  const signOut = async () => {
    setOut({ busy: true, error: "" });
    const error = await onSignOut();
    setOut({ busy: false, error });
  };
  return (
    <div className="list-page">
      {media && (media.title || media.artist) && (
        <div className="card now-playing">
          <span className="li-main">
            <strong className="clamp1">{media.title || "Unknown"}</strong>
            <span className="sub clamp1">{[media.artist, media.app].filter(Boolean).join(" · ")}</span>
          </span>
          <span className="sub">{media.playing ? "Playing" : "Paused"}</span>
        </div>
      )}
      <div className="grid">
        <button type="button" className="tile" onClick={() => say("volume down")}><Volume1 size={22} aria-hidden />Quieter</button>
        <button type="button" className="tile" onClick={() => say("volume up")}><Volume2 size={22} aria-hidden />Louder</button>
        <button type="button" className="tile" onClick={() => say("mute")}><VolumeX size={22} aria-hidden />Mute</button>
        <button type="button" className="tile" onClick={() => core.send("media.control", { action: "play_pause" })}><Pause size={22} aria-hidden />Play/Pause</button>
        <button type="button" className="tile" onClick={() => say("next song")}><SkipForward size={22} aria-hidden />Next</button>
        <button type="button" className="tile" onClick={() => say("lock the screen")}><Lock size={22} aria-hidden />Lock</button>
      </div>
      {shelf.length > 0 && (
        <>
          <h3 className="group">Files on the shelf</h3>
          <ul className="group-list">
            {shelf.map((f) => (
              <li key={f.id}>
                <span className="li-main">
                  <span className="clamp1">{f.name}</span>
                  <span className="sub">{formatSize(f.size)}</span>
                </span>
                <a className="ghost dl" href={`/api/shelf/${f.id}`} download={f.name}>Download</a>
              </li>
            ))}
          </ul>
        </>
      )}
      <h3 className="group">Your laptop's screen</h3>
      <div className="card screen-card">
        <p>See the laptop's screen live on this phone. Tapping works when it's turned on in Atlas Settings on the laptop.</p>
        <button type="button" className="btn primary wide" onClick={() => setViewing(true)}><Monitor size={18} aria-hidden /> View my screen</button>
      </div>
      {viewing && <ScreenView url={screenUrl} onClose={() => setViewing(false)} />}
      <h3 className="group">From anywhere</h3>
      <div className="card">
        {remote.ready ? (
          <p>Your laptop is ready. Open Chrome Remote Desktop, tap the laptop, and type its PIN. It works from anywhere.</p>
        ) : (
          <p>Set up <strong>Chrome Remote Desktop</strong> on the laptop once. Then you can see and control it from this phone, from anywhere.</p>
        )}
        <a className="btn primary wide" href={remote.access_url || "https://remotedesktop.google.com/access"} target="_blank" rel="noopener">
          Control my laptop
        </a>
        {!remote.ready && (
          <button type="button" className="btn wide" onClick={async () => {
            const r = await core.request<{ message: string }>("remote.setup").catch(() => ({ message: "Atlas isn't connected." }));
            setMsg(r.message);
          }}>Open the setup on the laptop</button>
        )}
        <p className="sub">Use the same Google account here and on the laptop.</p>
        {msg && <p className="sub" role="status">{msg}</p>}
      </div>
      <Notifications core={core} />
      <h3 className="group">This phone</h3>
      <div className="card">
        <p>{device ? `Signed in as ${device}.` : "Signed in."} It stays signed in while you use it. Your laptop can sign it out in Settings, Phone.</p>
        <button type="button" className="btn wide danger" onClick={signOut} disabled={out.busy}>
          {out.busy ? "Signing out…" : "Sign out of this phone"}
        </button>
        {out.error && <p className="err" role="alert">{out.error}</p>}
      </div>
    </div>
  );
}

function Notifications({ core }: { core: CoreClient }) {
  const on = useCore(core, (s) => !!s.phone?.push);
  const [state, setState] = useState<boolean | null>(null); // what a tap here changed
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const blocked = pushSupport();
  const isOn = (state ?? on) && !blocked;
  const toggle = async () => {
    setBusy(true);
    setMsg("");
    try {
      if (isOn) {
        await turnOffPush();
        setState(false);
      } else {
        const r = await turnOnPush();
        if (r.ok) setState(true);
        else setMsg(r.message ?? "");
      }
    } catch {
      setMsg("That didn't work. Try again.");
    }
    setBusy(false);
  };
  return (
    <>
      <h3 className="group">Notifications</h3>
      <div className="card">
        <p className="notif-row"><Bell size={18} aria-hidden />
          <span>Get a notification when Atlas or an agent needs your OK, when an agent finishes, and when a timer is done.</span>
        </p>
        {blocked ? <p className="sub">{pushMessage(blocked)}</p> : (
          <button type="button" className={`btn wide ${isOn ? "" : "primary"}`} disabled={busy} onClick={toggle} aria-pressed={isOn}>
            {busy ? "One moment…" : isOn ? "Turn off notifications" : "Turn on notifications"}
          </button>
        )}
        {msg && <p className="sub" role="status">{msg}</p>}
      </div>
    </>
  );
}

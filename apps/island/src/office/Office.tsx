/**
 * Agents Office, now CODIFY LABS.: a 3D building where every agent session is a person. Working at
 * a desk, needs you in the boardroom (with Atlas, the host), free in the lounge, coffee bar or game
 * room, done out of the door. Around it: the numbers, a box to start a new task, the team, and a
 * live feed of what really happened. Every request is answered right here, as before.
 * Used by the Office window and the phone's Agents tab. The pixel office stays as "Lite".
 */
import {
  BookOpen, Box, Check, FilePen, FolderOpen, Footprints, Globe, type LucideIcon, ListTodo, MessageSquareText, Plug, Search, Send,
  SquareTerminal, Trash2, Users, X,
} from "lucide-react";
import { lazy, Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { forgetQuestion, PermissionCard, permissionNotes } from "../island/Cards";
import { timeAgo, useCore, type AgentMessage, type AgentSession, type CoreClient, type Helper, type Permission } from "../lib/core";
import { agentName, useNowSec } from "../lib/sessions";
import { useActivity, type Line } from "./activity";
import { castOf } from "./cast";
import { deskName, helperName, nowLine, Seating, STATE_DOT, STATE_LABEL, stepOf, summary, type Desk, type Floor, type Step } from "./desks";
import { PixelOffice } from "./PixelOffice";
import { ATLAS_LOOK, lookFor } from "./three/look";
import { TABS, type RoomId } from "./three/plan";
import "@fontsource/archivo-black/400.css";

const Office3D = lazy(() => import("./three/Office3D"));

/** Narrower than this, everything stacks and a person opens as a sheet. */
const STACK = 780;
/** Wider than this, the controls get their own column on the left. */
const THREE_COLS = 1100;

const NO_MESSAGES: AgentMessage[] = [];
const LITE_KEY = "buddy.office.lite";

type View = RoomId | "overview";

function savedLite(): boolean {
  try {
    return localStorage.getItem(LITE_KEY) === "1";
  } catch {
    return false;
  }
}

export function Office({ core, touch = false, onSetup }: {
  core: CoreClient;
  /** On the phone: sized for fingers, and the app's own header names the page. */
  touch?: boolean;
  /** Opens Settings, where agents are connected. Not on the phone. */
  onSetup?: () => void;
}) {
  const { agents, permissions, hooks, connected } = useCore(core, (s) => ({
    agents: s.agents, permissions: s.permissions, hooks: s.hooks, connected: s.connected,
  }));
  // States expire on a clock ("Working" turns "Quiet"), so keep time while it's open.
  const now = useNowSec(true, 5_000);
  const seating = useRef<Seating>();
  seating.current ??= new Seating();
  const floor = seating.current.arrange(agents, permissions, now);
  const steps = useSteps(agents);
  const activity = useActivity(core);
  const [picked, setPicked] = useState<string | null>(null);
  const root = useRef<HTMLDivElement>(null);
  const width = useWidth(root, touch);
  const narrow = touch || width < STACK;
  const wide = !narrow && width >= THREE_COLS;
  const visit = useRef(0);
  const [lite, setLiteState] = useState(savedLite);
  const [noGl, setNoGl] = useState(false);
  const [view, setView] = useState<View>("overview");
  const [walk, setWalk] = useState<string | null>(null);
  const [viewKey, setViewKey] = useState(0);
  const onMail = useCallback((fn: (sid: string) => void) => core.onEvent((e) => {
    if (e.type === "agent.message.delivered") fn(e.payload.session_id);
  }), [core]);
  const setLite = (on: boolean) => {
    setLiteState(on);
    try { localStorage.setItem(LITE_KEY, on ? "1" : "0"); } catch { /* remembered until the window closes */ }
  };
  const flat = lite || noGl;

  const cast = useMemo(() => castOf(floor), [floor]);
  const board = useMemo(() => boardText(floor), [floor]);

  const atlas = picked === "atlas";
  const open = atlas ? null : floor.desks.find((d) => d.a.id === picked) ?? floor.resting.find((d) => d.a.id === picked) ?? null;
  useEffect(() => {
    if (picked && !atlas && !open) {
      // A helper was clicked: open the session it works for.
      const parent = cast.find((c) => c.id === picked)?.parent;
      setPicked(parent ?? null);
    }
  }, [picked, atlas, open, cast]);
  const close = () => {
    const id = picked;
    setPicked(null);
    // Back to where you came from, once the list is there again.
    requestAnimationFrame(() => document.getElementById(`row-${id}`)?.focus({ preventScroll: narrow }));
  };
  const toggle = useCallback((id: string | null) => setPicked((p) => (id === p ? null : id)), []);
  const pickInScene = useCallback((id: string) => {
    setPicked(id);
    setWalk((w) => (w ? id : w));  // in Walk in, the camera follows whoever you click
  }, []);

  // Until the core has answered once there is nothing true to say about who is here.
  const loaded = useRef(false);
  loaded.current ||= connected;
  if (!loaded.current) {
    return (
      <div className={`office ${touch ? "touch" : ""}`} ref={root}>
        <header className="cl-top"><Wordmark /><p className="of-summary" role="status">Connecting to Atlas…</p></header>
        <p className="of-note">If this stays here, start Atlas.</p>
      </div>
    );
  }

  const asking = floor.desks.filter((d) => d.state === "waiting");
  const needs = floor.orphans.length + asking.length;
  const anyHooks = hooks.claude || hooks.codex || !!hooks.antigravity;
  const empty = floor.desks.length === 0 && floor.orphans.length === 0;
  const showNext = () => {
    const ids = [...floor.orphans.map((p) => `ask-${p.id}`), ...asking.map((d) => `ask-${d.a.id}`)];
    const id = ids[visit.current++ % ids.length];
    setPicked(null);
    requestAnimationFrame(() => {
      const el = document.getElementById(id);
      el?.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
      el?.focus({ preventScroll: true });
    });
  };
  const goView = (v: View) => {
    setWalk(null);
    setView(v);
    setViewKey((k) => k + 1);
  };
  const goWalk = (id?: string | null) => {
    const who = id ?? picked ?? floor.desks.find((d) => d.state === "working")?.a.id ?? floor.desks[0]?.a.id ?? "atlas";
    setWalk(who);
    setViewKey((k) => k + 1);
  };
  /** Follow from a person's panel. On a phone the sheet covers the building, so it closes first. */
  const follow = (id: string) => {
    goWalk(id);
    if (!narrow) return;
    setPicked(null);
    requestAnimationFrame(() => root.current?.querySelector(".cl-stage")?.scrollIntoView({ block: "center" }));
  };

  const requests = needs > 0 && (
    <section className="of-needs" aria-label="Needs you">
      <div className="cl-sechead">
        <h2 className="of-label">Needs you</h2>
        {needs > 1 && !narrow && <button className="btn btn-quiet of-next" onClick={showNext}>Show next</button>}
      </div>
      {floor.orphans.map((p) => (
        <div key={p.id} id={`ask-${p.id}`} tabIndex={-1} className="of-ask"><PermissionCard p={p} core={core} more={0} /></div>
      ))}
      {asking.map((d) => (narrow
        ? <AskRow key={d.a.id} d={d} onOpen={() => setPicked(d.a.id)} />
        : <div key={d.a.id} id={`ask-${d.a.id}`} tabIndex={-1} className="of-ask"><Asking d={d} core={core} inList /></div>))}
    </section>
  );
  const others = open ? asking.filter((d) => d.a.id !== open.a.id).length + floor.orphans.length : 0;
  const team = (
    <section className="cl-panel cl-team" aria-label="Team">
      <h2 className="of-label">Team</h2>
      {floor.desks.length === 0 && floor.resting.length === 0 && <p className="of-note">Nobody here yet.</p>}
      {floor.desks.length > 0 && (
        <ul className="of-list">
          {floor.desks.map((d) => <Row key={d.a.id} d={d} on={picked === d.a.id} onOpen={() => toggle(d.a.id)} />)}
        </ul>
      )}
      {floor.resting.length > 0 && (
        <>
          <h3 className="of-label cl-sub">Away</h3>
          <ul className="of-list">{floor.resting.map((d) => <Resting key={d.a.id} d={d} core={core} onOpen={() => toggle(d.a.id)} />)}</ul>
        </>
      )}
    </section>
  );
  const detail = atlas ? <AtlasCard floor={floor} connected={connected} onClose={close} onFollow={flat ? undefined : () => follow("atlas")} />
    : open && (
      <Detail key={open.a.id} d={open} core={core} now={now} touch={touch} steps={steps.get(open.a.id) ?? []} onClose={close}
        resting={floor.resting.includes(open)} onFollow={flat || floor.resting.includes(open) ? undefined : () => follow(open.a.id)} />
    );
  const stats = <Stats floor={floor} />;
  // Not on the phone: starting a Claude Code session on the laptop is a laptop-only action (the phone gateway
  // refuses agent.new and agent.recent_dirs), so the box would only ever fail there.
  const newTask = touch ? null : <NewTask core={core} />;
  const feed = <Activity lines={activity} onOpen={(sid) => setPicked(sid)} known={(sid) => floor.desks.some((d) => d.a.id === sid) || floor.resting.some((d) => d.a.id === sid)} />;
  const following = walk ? (walk === "atlas" ? "Atlas" : cast.find((c) => c.id === walk)?.name ?? null) : null;

  const stage = (
    <div className={`of-stage cl-stage ${flat ? "flat" : ""}`}>
      {flat ? (
        <PixelOffice floor={floor} connected={connected} selected={open ? open.a.id : null} onPick={toggle} fill={!narrow} mail={onMail} />
      ) : (
        <Suspense fallback={<p className="cl-loading">Opening the building…</p>}>
          <Office3D cast={cast} selected={picked} onPick={pickInScene} view={view} walk={walk} viewKey={viewKey} board={board}
            touch={touch} onFail={() => setNoGl(true)} />
        </Suspense>
      )}
      {!flat && walk && (
        <div className="cl-follow">
          <Footprints size={14} aria-hidden />
          <label>
            <span className="sr-only">Follow</span>
            <select className="select" value={walk} onChange={(e) => goWalk(e.target.value)} aria-label="Who to follow">
              <option value="atlas">Atlas</option>
              {cast.filter((c) => c.place !== "out").map((c) => <option key={c.id} value={c.id}>{c.kind === "helper" ? `  ${c.name}` : c.name}</option>)}
            </select>
          </label>
          <span className="cl-follow-hint">{following ? "Drag to look around" : ""}</span>
        </div>
      )}
      {empty && (
        <div className="of-empty">
          <h2>{anyHooks ? "Every desk is free" : "No agents connected"}</h2>
          <p>{anyHooks ? "Start Claude Code, Codex or Antigravity, and it takes a desk here."
            : "Connect Claude Code, Codex or Antigravity in Settings to see them work here."}</p>
          {!anyHooks && onSetup && <button className="btn btn-primary" onClick={onSetup}>Open Settings</button>}
        </div>
      )}
    </div>
  );

  const modes = !flat && (
    <div className={`${touch ? "segments" : "segmented"} cl-modes`} role="radiogroup" aria-label="Camera">
      <button role="radio" aria-checked={!walk} onClick={() => goView(view)}>Overview</button>
      <button role="radio" aria-checked={!!walk} onClick={() => goWalk()}>Walk in</button>
    </div>
  );
  const tabs = !flat && (
    <nav className="cl-tabs" aria-label="Rooms">
      {TABS.map((t) => (
        <button key={t.id} className={!walk && view === t.id ? "on" : ""} aria-current={!walk && view === t.id ? "true" : undefined}
          onClick={() => goView(t.id)}>{t.label}</button>
      ))}
    </nav>
  );
  const liteBtn = (
    <button className="btn btn-quiet cl-lite" onClick={() => setLite(!lite)} disabled={noGl} aria-pressed={flat}
      title={noGl ? "This computer can't show the 3D office" : flat ? "Show the 3D office" : "Show the simple pixel office"}>
      <Box size={14} aria-hidden />{flat ? "3D" : "Lite"}
    </button>
  );
  const status = <p className="of-summary cl-status"><span aria-live="polite">{summary(floor)}</span></p>;

  return (
    <div ref={root} className={`office cl ${touch ? "touch" : ""} ${narrow ? "narrow" : wide ? "wide" : "mid"} ${connected ? "" : "offline"}`}>
      <header className="cl-top">
        <Wordmark />
        {!narrow && modes}
        {!narrow && tabs}
        <span className="cl-spacer" />
        {status}
        {liteBtn}
      </header>
      {!connected && <p className="of-banner" role="status">Atlas isn't connected. What you see may be out of date. Reconnecting…</p>}

      {narrow ? (
        <div className="cl-stack">
          {stats}
          {stage}
          {!flat && <div className="cl-under">{modes}{tabs}</div>}
          {requests}
          {team}
          {newTask}
          {feed}
        </div>
      ) : (
        <div className="cl-main">
          {wide && <aside className="cl-left" aria-label="Team and tasks">{stats}{newTask}{team}</aside>}
          {stage}
          <aside className="cl-right" aria-label={open || atlas ? "Details" : "Activity"}>
            {detail ? (
              <>
                {others > 0 && (
                  <button className="of-others" onClick={showNext}>
                    <i className="status-dot s-waiting" aria-hidden />{others === 1 ? "1 other request needs you" : `${others} other requests need you`}
                  </button>
                )}
                <div className="cl-panel">{detail}</div>
              </>
            ) : (
              <>
                {!wide && stats}
                {requests}
                {!wide && team}
                {feed}
                {!wide && newTask}
              </>
            )}
          </aside>
        </div>
      )}
      {narrow && (open || atlas) && <Sheet label={atlas ? "Atlas" : deskName(open!)} onClose={close}>{detail}</Sheet>}
    </div>
  );
}

function useWidth(root: React.RefObject<HTMLDivElement>, touch: boolean): number {
  const [w, setW] = useState(touch ? 0 : 9999);
  useLayoutEffect(() => {
    if (touch) return;
    const measure = () => setW(root.current?.clientWidth ?? 9999);
    measure();
    const ro = new ResizeObserver(measure);
    if (root.current) ro.observe(root.current);
    return () => ro.disconnect();
  }, [root, touch]);
  return w;
}

interface StepLine { text: string; at: number }
/** The last few steps of each session, as they came in while the Office is open. */
function useSteps(agents: AgentSession[]): Map<string, StepLine[]> {
  const ref = useRef(new Map<string, StepLine[]>());
  const m = ref.current;
  const ids = new Set(agents.map((a) => a.id));
  for (const id of m.keys()) if (!ids.has(id)) m.delete(id);
  for (const a of agents) {
    const lines = m.get(a.id) ?? [];
    if (a.last_action && lines[lines.length - 1]?.text !== a.last_action) {
      m.set(a.id, [...lines, { text: a.last_action, at: a.last_event_at }].slice(-12));
    }
  }
  return m;
}

// ------------------------------------------------------------------ the brand

/** "CODIFY LABS." in Archivo Black, with the square orange full stop. */
export function Wordmark() {
  return (
    <span className="cl-mark" role="img" aria-label="CODIFY LABS.">
      <span aria-hidden>CODIFY LABS</span><i aria-hidden />
    </span>
  );
}

// ------------------------------------------------------------------ numbers

/** Counts from the sessions and their helpers. Nothing is estimated. */
export function statsOf(floor: Floor) {
  const all = [...floor.desks, ...floor.resting];
  const helpers = floor.desks.flatMap((d) => d.helpers);
  const busy = (d: Desk) => d.state === "working" || d.state === "helping" || d.state === "waiting";
  const active = floor.desks.filter(busy).length;
  const running = floor.desks.filter((d) => d.state === "working" || d.state === "helping").length + helpers.filter((h) => h.status === "working").length;
  const waiting = floor.desks.filter((d) => d.state === "waiting").length + floor.orphans.length;
  const completed = all.filter((d) => d.a.status === "done").length + helpers.filter((h) => h.status === "done").length;
  const open = running + waiting;
  const progress = completed + open ? Math.round((completed / (completed + open)) * 100) : null;
  return { active, total: floor.desks.length, running, waiting, completed, progress };
}

function boardText(floor: Floor): { big: string; small: string } {
  const s = statsOf(floor);
  if (!floor.desks.length) return { big: "Nobody at work", small: "Start an agent and it takes a desk" };
  return { big: summary(floor), small: `${s.running} running · ${s.completed} done today${s.progress !== null ? ` · ${s.progress}%` : ""}` };
}

function Stats({ floor }: { floor: Floor }) {
  const s = statsOf(floor);
  return (
    <section className="cl-stats" aria-label="Numbers">
      <div className="cl-stat" title="Sessions working or waiting on you, out of those in the office">
        <span className="cl-stat-label">Active agents</span>
        <b className="t-ok-num">{s.active}<small>/{s.total}</small></b>
      </div>
      <div className="cl-stat" title="Sessions and helpers working right now">
        <span className="cl-stat-label">Running tasks</span>
        <b>{s.running}</b>
      </div>
      <div className="cl-stat" title="Sessions finished in the last 24 hours, and helpers that just finished">
        <span className="cl-stat-label">Completed</span>
        <b>{s.completed}</b>
      </div>
      <div className="cl-stat" title="Completed, out of completed plus still open">
        <span className="cl-stat-label">Progress</span>
        <b>{s.progress === null ? "–" : `${s.progress}%`}</b>
        <span className="cl-bar" aria-hidden><span style={{ width: `${s.progress ?? 0}%` }} /></span>
      </div>
    </section>
  );
}

// ------------------------------------------------------------------ a new task

const EXAMPLES = ["Fix the failing tests", "Write a README for this folder", "Review my last commit"];

/** Starts a new Claude Code chat on the laptop (the core's agent.new), in a folder Claude has used. */
function NewTask({ core }: { core: CoreClient }) {
  const [text, setText] = useState("");
  const [dirs, setDirs] = useState<string[]>([]);
  const [cwd, setCwd] = useState("");
  const [note, setNote] = useState<{ text: string; bad: boolean } | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    core.request<{ dirs?: string[] }>("agent.recent_dirs").then((r) => {
      const list = r.dirs ?? [];
      setDirs(list);
      setCwd((c) => c || list[0] || "");
    }).catch(() => {});
  }, [core]);

  const assign = async () => {
    if (busy || !text.trim()) return;
    setBusy(true);
    try {
      const payload: Record<string, string> = { target: "code", text: text.trim() };
      if (cwd) payload.cwd = cwd;
      const r = await core.request<{ error?: string; message?: string }>("agent.new", payload);
      setNote({ text: r.error ?? r.message ?? "Started", bad: !!r.error });
      if (!r.error) setText("");
    } catch (e) {
      setNote({ text: e instanceof Error ? e.message : "That didn't work", bad: true });
    } finally {
      setBusy(false);
    }
  };
  const folder = (p: string) => p.split(/[\\/]/).filter(Boolean).pop() ?? p;
  return (
    <section className="cl-panel cl-task" aria-label="New task for the team">
      <h2 className="of-label">New task for the team</h2>
      <form onSubmit={(e) => { e.preventDefault(); assign(); }}>
        <textarea className="field area" value={text} maxLength={4000} rows={3} placeholder="What should the team do?"
          aria-label="The task" aria-describedby="cl-task-note" onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); assign(); }
            if (e.key === "Escape") (e.target as HTMLTextAreaElement).blur();
          }} />
        <div className="cl-task-row">
          <FolderOpen size={14} aria-hidden className="cl-dim" />
          <select className="select" value={cwd} onChange={(e) => setCwd(e.target.value)} aria-label="Folder" title={cwd || "Your home folder"}>
            {dirs.length === 0 && <option value="">Home folder</option>}
            {dirs.map((d) => <option key={d} value={d}>{folder(d)}</option>)}
          </select>
          <button className="btn btn-primary" type="submit" disabled={busy || !text.trim()}>{busy ? "Assigning…" : "Assign"}</button>
        </div>
      </form>
      <div className="cl-examples" role="group" aria-label="Examples">
        {EXAMPLES.map((x) => <button key={x} type="button" className="cl-chip" onClick={() => setText(x)}>{x}</button>)}
      </div>
      <p id="cl-task-note" className={`of-note ${note?.bad ? "bad" : ""}`} role="status">
        {note?.text ?? "Opens a new Claude Code chat. It joins the team here."}
      </p>
    </section>
  );
}

// ------------------------------------------------------------------ the feed

function Activity({ lines, onOpen, known }: { lines: Line[]; onOpen: (sid: string) => void; known: (sid: string) => boolean }) {
  useNowSec(true, 30_000);  // keeps "2m" fresh
  return (
    <section className="cl-panel cl-feed" aria-label="Activity">
      <h2 className="of-label">Activity</h2>
      {lines.length === 0 ? <p className="of-note">What the team does shows up here as it happens.</p> : (
        <ol className="cl-lines">
          {lines.map((l) => {
            const body = (
              <>
                <span className={`cl-who tone-${l.tone}`}>{l.who}</span>
                <span className="cl-what">{l.text}</span>
                <time>{timeAgo(l.at)}</time>
              </>
            );
            return (
              <li key={l.key}>
                {l.sid && known(l.sid) ? <button className="cl-line" onClick={() => onOpen(l.sid!)}>{body}</button> : <div className="cl-line">{body}</div>}
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}

// ------------------------------------------------------------------ the list

/** A person's colour, as their shirt in the building. */
export function Avatar({ id, name, size = 28, away = false, atlas = false }: { id: string; name: string; size?: number; away?: boolean; atlas?: boolean }) {
  const look = atlas ? ATLAS_LOOK : lookFor(id);
  const letter = (name.match(/[A-Za-z0-9]/)?.[0] ?? "?").toUpperCase();
  return (
    <span className={`cl-avatar ${away ? "away" : ""} ${atlas ? "atlas" : ""}`} aria-hidden
      style={{ width: size, height: size, fontSize: size * 0.44, background: look.shirt, color: inkOn(look.shirt) }}>{letter}</span>
  );
}

/** White or near-black, whichever reads better on the colour. */
function inkOn(hex: string): string {
  const c = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255).map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
  const lum = 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
  return (1.05) / (lum + 0.05) >= (lum + 0.05) / 0.06 ? "#fff" : "#14120e";
}

function State({ d, now }: { d: Desk; now?: number }) {
  return (
    <span className={`of-state t-${STATE_DOT[d.state]}`}>
      <i className={`status-dot s-${STATE_DOT[d.state]}`} aria-hidden />{STATE_LABEL[d.state]}
      {now !== undefined && d.state !== "waiting" && now - d.a.last_event_at >= 45 && <span className="of-ago">{timeAgo(d.a.last_event_at)}</span>}
    </span>
  );
}

function Row({ d, on, onOpen }: { d: Desk; on: boolean; onOpen: () => void }) {
  const live = d.helpers.filter((h) => h.status !== "done").length;
  return (
    <li>
      <button id={`row-${d.a.id}`} className={`of-row ${on ? "on" : ""}`} onClick={onOpen} aria-pressed={on}>
        <Avatar id={d.a.id} name={deskName(d)} />
        <span className="of-row-text">
          <span className="of-row-top"><strong>{deskName(d)}</strong><State d={d} /></span>
          <span className="of-row-sub">{agentName(d.a.agent)} · {nowLine(d)}</span>
          {live > 0 && <span className="of-row-sub">{live === 1 ? "1 helper" : `${live} helpers`}</span>}
        </span>
      </button>
    </li>
  );
}

function Resting({ d, core, onOpen }: { d: Desk; core: CoreClient; onOpen: () => void }) {
  const name = deskName(d);
  return (
    <li className="of-resting">
      <button id={`row-${d.a.id}`} className="of-row" onClick={onOpen}>
        <Avatar id={d.a.id} name={name} away />
        <span className="of-row-text">
          <strong>{name}</strong>
          <span className="of-row-sub">{agentName(d.a.agent)} · {STATE_LABEL[d.state]} {timeAgo(d.a.last_event_at)}</span>
        </span>
      </button>
      <button className="icon-btn" aria-label={`Remove ${name}`} title="Remove"
        onClick={() => core.request("agent.session.remove", { session_id: d.a.id }).catch(() => {})}><X size={14} /></button>
    </li>
  );
}

/** On a narrow screen a request is one line that opens its sheet. */
function AskRow({ d, onOpen }: { d: Desk; onOpen: () => void }) {
  return (
    <button id={`ask-${d.a.id}`} className="of-askrow" onClick={onOpen}>
      <Avatar id={d.a.id} name={deskName(d)} />
      <span className="of-row-text">
        <strong>{deskName(d)}</strong>
        <span className="of-row-sub">{d.asks[0]?.summary ?? nowLine(d)}</span>
      </span>
      <b>{d.asks.length ? "Answer" : "Open"}</b>
    </button>
  );
}

/** What a session asks, with its answers; or where to answer when Atlas can't. */
function Asking({ d, core, inList = false }: { d: Desk; core: CoreClient; inList?: boolean }) {
  const ask: Permission | undefined = d.asks[0];
  if (!ask) {
    return (
      <p className="of-note">
        {inList && <><strong>{deskName(d)}</strong><br />{nowLine(d)}<br /></>}Answer it in {agentName(d.a.agent)}'s own window.
      </p>
    );
  }
  const asker = ask.agent_id ? d.helpers.find((h) => h.id === ask.agent_id) : undefined;
  const who = asker ? `${helperName(asker)} asks` : ask.agent_id ? "A helper asks" : `${agentName(d.a.agent)} asks`;
  return (
    <PermissionCard p={ask} core={core} more={d.asks.length - 1}
      desk={{ onScreen: !inList && !ask.agent_id, who: inList ? `${deskName(d)} · ${who}` : who }} />
  );
}

// ------------------------------------------------------------------ one person

function Detail({ d, core, now, touch, steps, resting, onClose, onFollow }: {
  d: Desk; core: CoreClient; now: number; touch: boolean; steps: StepLine[]; resting: boolean; onClose: () => void;
  /** Walk in behind this person (3D only). */
  onFollow?: () => void;
}) {
  const { a, state, helpers } = d;
  const head = useRef<HTMLHeadingElement>(null);
  useEffect(() => head.current?.focus({ preventScroll: true }), []);
  const messages = useCore(core, (s) => s.agentMessages[a.id] ?? NO_MESSAGES);
  const calm = state === "done" || state === "idle" || state === "quiet";
  const own = d.asks.some((p) => !p.agent_id);
  const past = steps.slice(0, -1).reverse().slice(0, 6);
  return (
    <section className={`of-detail is-${state}`} aria-label={deskName(d)}
      onKeyDown={(e) => { if (e.key === "Escape" && !(e.target instanceof HTMLInputElement)) onClose(); }}>
      <header className="of-detail-head">
        <Avatar id={a.id} name={deskName(d)} size={44} away={resting} />
        <span className="of-who">
          <h2 ref={head} tabIndex={-1} title={a.cwd ?? undefined}>{deskName(d)}</h2>
          <span className="of-agent">{agentName(a.agent)}</span>
          <State d={d} now={now} />
        </span>
        <button className="icon-btn" aria-label="Close" title="Close" onClick={onClose}><X size={16} /></button>
      </header>

      <div className={`of-term ${calm ? "dim" : ""}`}>
        <p className="of-term-now"><StepIcon d={d} /><span>{nowLine(d)}</span></p>
        {past.length > 0 && (
          <ol className="of-term-past" aria-label="Steps before that">
            {past.map((s, i) => <li key={i}><span>{s.text}</span><time>{timeAgo(s.at)}</time></li>)}
          </ol>
        )}
      </div>

      {state === "waiting" && <div className="of-ask"><Asking d={d} core={core} /></div>}
      {helpers.length > 0 && <Team helpers={helpers} sid={a.id} />}

      {messages.length > 0 && (
        <div>
          <h3 className="of-label">Your messages</h3>
          <ul className="of-msgs">
            {messages.map((m) => (
              <li key={m.id}>
                <span>{m.text}</span>
                <small className={m.delivered ? "t-done" : ""}>
                  {m.delivered ? "Delivered" : calm ? "Sent when you next type there" : "Waiting for its next step"}
                </small>
              </li>
            ))}
          </ul>
        </div>
      )}
      {a.agent === "claude" && <Composer a={a} core={core} finished={a.status === "done" || a.status === "idle"} canOpen={!touch} />}

      <footer className="of-detail-foot">
        {a.cwd && <span className="of-path" title={a.cwd}><FolderOpen size={13} aria-hidden />{a.cwd}</span>}
        {onFollow && (
          <button className="btn btn-quiet of-remove" onClick={onFollow} title="Walk in behind this agent">
            <Footprints size={13} aria-hidden />Follow
          </button>
        )}
        {calm && !own && (
          <button className="btn btn-quiet of-remove" title="Take it off this list. The session itself isn't touched."
            onClick={() => { core.request("agent.session.remove", { session_id: a.id }).catch(() => {}); onClose(); }}>
            <Trash2 size={13} aria-hidden />Remove
          </button>
        )}
      </footer>
    </section>
  );
}

/** Atlas, the host, when clicked in the building. */
function AtlasCard({ floor, connected, onClose, onFollow }: { floor: Floor; connected: boolean; onClose: () => void; onFollow?: () => void }) {
  const head = useRef<HTMLHeadingElement>(null);
  useEffect(() => head.current?.focus({ preventScroll: true }), []);
  const s = statsOf(floor);
  return (
    <section className="of-detail" aria-label="Atlas" onKeyDown={(e) => { if (e.key === "Escape") onClose(); }}>
      <header className="of-detail-head">
        <Avatar id="atlas" name="Atlas" size={44} atlas />
        <span className="of-who">
          <h2 ref={head} tabIndex={-1}>Atlas</h2>
          <span className="of-agent">Your host</span>
          <span className={`of-state ${connected ? "t-done" : "t-idle"}`}>
            <i className={`status-dot ${connected ? "s-done" : "s-idle"}`} aria-hidden />{connected ? "Here" : "Not connected"}
          </span>
        </span>
        <button className="icon-btn" aria-label="Close" title="Close" onClick={onClose}><X size={16} /></button>
      </header>
      <p className="of-note">
        Atlas keeps the office: when an agent needs you, it waits in the boardroom and Atlas brings the question to you.
      </p>
      <p className="of-note">{s.waiting ? `${s.waiting} waiting on you. ` : "Nobody is waiting on you. "}{s.running} running, {s.completed} completed.</p>
      {onFollow && (
        <footer className="of-detail-foot">
          <button className="btn btn-quiet of-remove" onClick={onFollow}><Footprints size={13} aria-hidden />Follow</button>
        </footer>
      )}
    </section>
  );
}

const ICON: Record<Step, LucideIcon> = {
  term: SquareTerminal, code: FilePen, read: BookOpen, find: Search, web: Globe, team: Users, list: ListTodo, plug: Plug, think: MessageSquareText,
};
function StepIcon({ d }: { d: Desk }) {
  const Icon = d.state === "done" ? Check : d.state === "helping" ? Users : ICON[stepOf(d.asks.find((p) => !p.agent_id)?.tool ?? d.a.last_tool)];
  return <Icon size={15} strokeWidth={1.9} aria-hidden />;
}

function Team({ helpers, sid }: { helpers: Helper[]; sid: string }) {
  const [all, setAll] = useState(false);
  // Cut short, the list still shows every helper that needs you.
  const keep = new Set([...helpers].sort((x, y) => Number(y.status === "waiting") - Number(x.status === "waiting"))
    .slice(0, Math.max(3, helpers.filter((h) => h.status === "waiting").length)).map((h) => h.id));
  const shown = all || helpers.length <= 4 ? helpers : helpers.filter((h) => keep.has(h.id));
  return (
    <div className="of-team">
      <h3 className="of-label">Helpers</h3>
      <ul>
        {shown.map((h) => (
          <li key={h.id} className="of-helper">
            <Avatar id={`${sid}/${h.id}`} name={helperName(h)} size={22} />
            <span className="of-row-text">
              <strong title={helperName(h)}>{helperName(h)}</strong>
              <span className="of-row-sub" title={h.last_action ?? undefined}>
                {h.status === "waiting" ? <b className="t-waiting">Needs you</b> : h.status === "done" ? <b className="t-done">Done</b>
                  : h.last_action ?? "Starting"}
              </span>
            </span>
          </li>
        ))}
      </ul>
      {helpers.length > 4 && (all || shown.length < helpers.length) && (
        <button className="btn btn-quiet of-more" aria-expanded={all} onClick={() => setAll(!all)}>
          {all ? "Show fewer" : `Show ${helpers.length - shown.length} more`}
        </button>
      )}
    </div>
  );
}

/** Claude Code reads a message at its next step; a finished chat can be opened again in a new window. */
function Composer({ a, core, finished, canOpen }: { a: AgentSession; core: CoreClient; finished: boolean; canOpen: boolean }) {
  const [text, setText] = useState("");
  const [note, setNote] = useState<{ text: string; bad: boolean } | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => setNote(null), [finished]);
  const run = async (type: "agent.message" | "agent.continue") => {
    if (busy || (type === "agent.message" && !text.trim())) return;
    setBusy(true);
    try {
      const r = await core.request<{ error?: string; message?: string }>(type, { session_id: a.id, text: text.trim() });
      if (r?.error) setNote({ text: r.error, bad: true });
      else {
        setText("");
        setNote(r?.message ? { text: r.message, bad: false } : null);
      }
    } catch (e) {
      setNote({ text: e instanceof Error ? e.message : "That didn't work", bad: true });
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="of-composer">
      <form onSubmit={(e) => { e.preventDefault(); run("agent.message"); }}>
        <input className="field" value={text} maxLength={4000} onChange={(e) => setText(e.target.value)} placeholder="Message Claude"
          aria-label={`Message Claude in ${a.project || "this session"}`} aria-describedby={`hint-${a.id}`}
          onKeyDown={(e) => e.key === "Escape" && (e.target as HTMLInputElement).blur()} />
        <button className="icon-btn" type="submit" aria-label="Send message" disabled={!text.trim() || busy}><Send size={15} /></button>
      </form>
      <p id={`hint-${a.id}`} className={`of-note ${note?.bad ? "bad" : ""}`} role="status">
        {note?.text ?? (finished ? "It reads this when you next type in its window." : "It reads this at its next step.")}
      </p>
      {finished && canOpen && (
        <button className="btn of-open" type="button" disabled={busy} onClick={() => run("agent.continue")} title="Opens a copy of this chat in a new window">
          <SquareTerminal size={14} aria-hidden />Continue in a new window
        </button>
      )}
    </div>
  );
}

function Sheet({ label, onClose, children }: { label: string; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  const closing = useRef(onClose);
  closing.current = onClose;
  useEffect(() => {
    const el = ref.current!;
    if (!el.open) el.showModal();
    return () => el.close();
  }, []);
  return (
    <dialog ref={ref} className="of-sheet" aria-label={label} onCancel={(e) => { e.preventDefault(); closing.current(); }}
      onClick={(e) => { if (e.target === e.currentTarget) closing.current(); }}>
      <div className="of-sheet-body"><span className="of-grip" aria-hidden />{children}</div>
    </dialog>
  );
}

/** Notes and half-typed answers belong to a request; drop them once it is closed. */
export function forgetClosed(core: CoreClient): () => void {
  return core.onEvent((e) => {
    if (e.type !== "agent.permission.closed") return;
    permissionNotes.delete(e.payload.id);
    forgetQuestion(e.payload.id);
  });
}

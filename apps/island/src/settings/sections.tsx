/** The Settings window's pages: General, Notch, Voice, Only my voice, Memory and routines, Privacy, Connections,
 *  Clipboard, Phone and Shortcuts. Brain is in BrainSettings.tsx, Apps and sites in AppsSettings.tsx. */
import { Trash2, X } from "lucide-react";
import { useEffect, useState } from "react";
import { useCore, type CoreClient } from "../lib/core";
import { invoke, inTauri } from "../lib/tauri";
import { clampDelay, openMode } from "../island/restRule";
import { ClipboardSettings } from "./ClipboardSettings";
import { APP_ONLY_NOTE, ConnectRow, Group, Row, SaveError, saveSetting, SettingSwitch, useSettings } from "./controls";
import { PhoneSettings } from "./PhoneSettings";
import { ScreenShareSettings } from "./ScreenShareSettings";
import { ShortcutSettings } from "./ShortcutSettings";
import { VoiceOutput } from "./VoiceSettings";
import { VoiceprintSettings } from "./VoiceprintSettings";

type Reply = { ok?: boolean; message?: string; error?: string };
const ask = (core: CoreClient, type: string, payload: Record<string, any> = {}) =>
  core.request<Reply>(type, payload).catch((e: Error) => ({ error: e.message } as Reply));

// ------------------------------------------------------------------ General

const VOICE_STATE: Record<string, string> = {
  off: "Off", muted: "Microphone off", idle: "Listening for “Hey Atlas”", listening: "Listening",
  thinking: "Thinking", speaking: "Speaking", followup: "Listening for a follow-up",
};

/** Whether Atlas starts with Windows, read from the Run key itself (the setting can be out of date). */
function useAutostart(saved: boolean): [boolean, (v: boolean) => void] {
  const [real, setReal] = useState<boolean | null>(null);
  useEffect(() => {
    if (!inTauri) return;
    invoke<boolean>("get_autostart").then((v) => setReal(v ?? null)).catch(() => setReal(null));
  }, []);
  return [real ?? saved, setReal];
}

export function GeneralPage({ core }: { core: CoreClient }) {
  const { settings, set } = useSettings(core);
  const { connected, voice } = useCore(core, (s) => ({ connected: s.connected, voice: s.voice }));
  const [autostart, setAutostart] = useAutostart(!!settings["app.autostart"]);
  const [autostartError, setAutostartError] = useState("");
  const [confirmQuit, setConfirmQuit] = useState(false);
  return (
    <>
      <Group title="Status" anchor="general.status">
        <Row label="Atlas" anchor="general.atlas">
          <span className={`small ${connected ? "s-text-done" : "muted"}`}>{connected ? "Running" : "Not connected"}</span>
        </Row>
        <Row label="Voice" detail={voice.error && voice.state !== "off" ? voice.error : undefined} anchor="general.voice">
          <span className="small muted">{voice.error && voice.state !== "off" ? "Waiting for the mic" : VOICE_STATE[voice.state] ?? voice.state}</span>
        </Row>
      </Group>
      <Group title="App" anchor="general.app">
        <SettingSwitch label="Chimes" detail="When an agent needs you, finishes, or a timer ends" anchor="general.chimes" k="sounds.enabled"
          on={settings["sounds.enabled"] !== false} onChange={(v) => set("sounds.enabled", v)} />
        <SettingSwitch label="Start Atlas when Windows starts" anchor="general.autostart" on={autostart} disabled={!inTauri}
          detail={inTauri ? undefined : APP_ONLY_NOTE}
          onChange={async (v) => {
            try {
              await invoke("set_autostart", { enabled: v });
              setAutostartError("");
              setAutostart(v);
              set("app.autostart", v);
            } catch (e) {
              setAutostartError(String(e));
            }
          }} />
        {autostartError && <p className="row-error small" role="alert">{autostartError}</p>}
        <Row label="Quit Atlas" detail="Closes the notch, this window and the voice assistant" anchor="general.quit">
          {confirmQuit ? (
            <>
              <button className="btn" autoFocus onClick={() => setConfirmQuit(false)}>Cancel</button>
              <button className="btn btn-danger" onClick={() => invoke("quit_app")}>Quit</button>
            </>
          ) : (
            <button className="btn" disabled={!inTauri} title={inTauri ? undefined : APP_ONLY_NOTE}
              onClick={() => setConfirmQuit(true)}>Quit Atlas…</button>
          )}
        </Row>
      </Group>
    </>
  );
}

// ------------------------------------------------------------------ Notch

export function NotchPage({ core }: { core: CoreClient }) {
  const { settings, set } = useSettings(core);
  return (
    <>
      <Group title="Opening" anchor="notch.opening"
        footer="Clicking the notch always opens it. Moving the pointer past it never does.">
        <NotchOpenRows settings={settings} set={set} />
      </Group>
      <Group title="While you work" anchor="notch.live">
        <SettingSwitch label="Live activity and agent dots" anchor="notch.dots" k="notch.live"
          detail="Music, timers, and a red dot on each side while a coding agent works or needs you"
          on={settings["notch.live"] !== false} onChange={(v) => set("notch.live", v)} />
      </Group>
    </>
  );
}

/** Rest times offered for opening the notch, in ms (notch.hover_delay_ms). */
const REST_TIMES = [300, 450, 600, 800, 1000];

/** How the pointer opens the notch: resting on it (with a rest time), or only a click. */
function NotchOpenRows({ settings, set }: { settings: Record<string, any>; set: (key: string, value: unknown) => void }) {
  const mode = openMode(settings["notch.hover_open"]);
  const delay = clampDelay(settings["notch.hover_delay_ms"]);
  const times = REST_TIMES.includes(delay) ? REST_TIMES : [...REST_TIMES, delay].sort((a, b) => a - b);
  return (
    <>
      <Row label="Open the notch" anchor="notch.open"
        detail={mode === "rest" ? "Rest the pointer on it for a moment" : "Only a click opens it"}>
        <div className="segmented" role="radiogroup" aria-label="Open the notch">
          <button type="button" role="radio" aria-checked={mode === "rest"} onClick={() => set("notch.hover_open", "rest")}>
            When I rest on it
          </button>
          <button type="button" role="radio" aria-checked={mode === "click"} onClick={() => set("notch.hover_open", "click")}>
            Only when I click
          </button>
        </div>
      </Row>
      <SaveError k="notch.hover_open" />
      {mode === "rest" && (
        <Row label="Rest time" detail="How long the pointer stays still before it opens" anchor="notch.delay">
          <select className="select" aria-label="Rest time" value={delay}
            onChange={(e) => set("notch.hover_delay_ms", Number(e.target.value))}>
            {times.map((ms) => (
              <option key={ms} value={ms}>{`${(ms / 1000).toFixed(ms % 100 ? 2 : 1)} s${ms === 450 ? " (default)" : ""}`}</option>
            ))}
          </select>
        </Row>
      )}
      <SaveError k="notch.hover_delay_ms" />
    </>
  );
}

// ------------------------------------------------------------------ Voice

/** Names Atlas should listen for, as one comma-separated field saved when you leave it. */
function NamesRow({ core, names }: { core: CoreClient; names: string[] }) {
  const saved = names.join(", ");
  const [text, setText] = useState(saved);
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => { if (!editing && !error) setText(saved); }, [saved, editing, error]);
  const commit = async () => {
    setEditing(false);
    const list = [...new Set(text.split(",").map((n) => n.trim()).filter(Boolean))].slice(0, 100);
    if (list.join(", ") === saved) return setError("");
    setError(await saveSetting(core, "voice.names", list)); // on an error the typed text stays
  };
  return (
    <Row vertical label="Names to know" anchor="voice.names" error={error ? `Not saved: ${error}` : undefined}
      detail="Friends, songs, places. Separate them with commas, or say “remember the name Varoon”">
      <input className="field" value={text} placeholder="Varoon, Andheri, Kesariya" aria-label="Names to know"
        onFocus={() => setEditing(true)} onChange={(e) => setText(e.target.value)} onBlur={commit}
        onKeyDown={(e) => { if (e.key === "Enter") e.currentTarget.blur(); }} />
    </Row>
  );
}

export function VoicePage({ core }: { core: CoreClient }) {
  const { settings, set } = useSettings(core);
  const models = useCore(core, (s) => s.models);
  const [busy, setBusy] = useState(false);
  return (
    <>
      <Group title="Wake word" anchor="voice.wake"
        footer="“Hey Atlas” always works. The listen shortcut and push to talk work too.">
        <SettingSwitch label="Also wake on just “Atlas”" detail="Can trigger by accident in conversation" anchor="voice.single" k="voice.single_word_buddy"
          on={!!settings["voice.single_word_buddy"]} onChange={(v) => set("voice.single_word_buddy", v)} />
      </Group>
      <Group title="Listening and speaking" anchor="voice.listening">
        <SettingSwitch label="Read answers aloud" anchor="voice.speak" k="voice.speak_replies"
          on={!!settings["voice.speak_replies"]} onChange={(v) => set("voice.speak_replies", v)} />
        <SettingSwitch label="Keep listening briefly after an answer" anchor="voice.followup" k="voice.follow_up_seconds"
          on={(settings["voice.follow_up_seconds"] ?? 0) > 0} onChange={(v) => set("voice.follow_up_seconds", v ? 8 : 0)} />
        <SettingSwitch label="Translate speech to English" anchor="voice.translate" k="voice.translate_to_english"
          on={!!settings["voice.translate_to_english"]} onChange={(v) => set("voice.translate_to_english", v)} />
      </Group>
      <VoiceOutput core={core} />
      <Group title="Speech to text" anchor="voice.stt">
        <Row label="Engine" anchor="voice.engine">
          <select className="select" value={settings["voice.stt_provider"] ?? "auto"} onChange={(e) => set("voice.stt_provider", e.target.value)}
            aria-label="Speech to text engine">
            <option value="auto">Automatic</option>
            <option value="groq">Groq (online)</option>
            <option value="local">On this laptop</option>
          </select>
        </Row>
        <Row label="On-laptop model" detail="Best handles accents and noise; Fast answers a little sooner" anchor="voice.model">
          <select className="select" value={settings["voice.local_stt_model"] ?? "large-v3-turbo"}
            onChange={(e) => set("voice.local_stt_model", e.target.value)} aria-label="On-laptop speech model">
            <option value="large-v3-turbo">Best</option>
            <option value="small">Fast</option>
          </select>
        </Row>
        <Row label="Language" detail="Hinglish writes Hindi in English letters and knows Indian names" anchor="voice.language">
          <select className="select" value={settings["voice.language"] ?? "hinglish"} onChange={(e) => set("voice.language", e.target.value)}
            aria-label="Language you speak">
            <option value="hinglish">English and Hinglish</option>
            <option value="auto">Any language</option>
          </select>
        </Row>
        <NamesRow core={core} names={settings["voice.names"] ?? []} />
        {!(models.vad && models.wake_word) && (
          <Row label="Voice models aren't downloaded" anchor="voice.download">
            <button className="btn" disabled={busy} onClick={async () => {
              setBusy(true);
              await core.request("models.download").catch(() => {});
              setBusy(false);
            }}>{busy ? "Downloading…" : "Download"}</button>
          </Row>
        )}
      </Group>
    </>
  );
}

export function VoiceprintPage({ core }: { core: CoreClient }) {
  return <VoiceprintSettings core={core} />;
}

// ------------------------------------------------------------------ Connections

export function ConnectionsPage({ core }: { core: CoreClient }) {
  const { hooks, settings } = useCore(core, (s) => ({ hooks: s.hooks, settings: s.settings }));
  const { set } = useSettings(core);
  const [msg, setMsg] = useState("");
  const install = async (agent: string, on: boolean) => {
    const r = await ask(core, on ? "hooks.install" : "hooks.uninstall", { agent });
    setMsg(r.message ?? r.error ?? "");
  };
  return (
    <>
      <Group title="Coding agents" anchor="connections.agents"
        footer={msg ? `${msg} New sessions pick this up; restart sessions already open.` : "Approvals and status show in the notch."}>
        <ConnectRow name="Claude Code" detail="Approvals and live status" on={hooks.claude} onToggle={(v) => install("claude", v)}
          anchor="connections.claude" />
        <ConnectRow name="Codex" detail={hooks.codex_available ? "Approvals and live status" : "Not installed on this laptop"}
          on={hooks.codex} disabled={!hooks.codex_available} onToggle={(v) => install("codex", v)} anchor="connections.codex" />
        <ConnectRow name="Antigravity" detail={hooks.antigravity_available ? "Live status" : "Not installed on this laptop"}
          on={!!hooks.antigravity} disabled={!hooks.antigravity_available} onToggle={(v) => install("antigravity", v)}
          anchor="connections.antigravity" />
        {hooks.antigravity && (
          <SettingSwitch label="Ask me before Antigravity runs a command" anchor="connections.agy-approvals" k="agents.antigravity_approvals"
            detail="Every terminal command waits for you in the notch"
            on={!!settings["agents.antigravity_approvals"]}
            onChange={(v) => set("agents.antigravity_approvals", v)} />
        )}
      </Group>
      <Group title="Extras for Claude Code" anchor="connections.extras">
        <ConnectRow name="Atlas tools in Claude Code" detail="Lets Claude read your clipboard, add to-dos and ask you here"
          on={!!hooks.mcp} onToggle={(v) => install("mcp", v)} anchor="connections.mcp" />
        <ConnectRow name="Plan usage" detail="Shows your plan limits in the notch; your status line stays the same"
          on={!!hooks.statusline} onToggle={(v) => install("statusline", v)} anchor="connections.statusline" />
      </Group>
    </>
  );
}

// ------------------------------------------------------------------ Clipboard

export function ClipboardPage({ core }: { core: CoreClient }) {
  return <ClipboardSettings core={core} />;
}

// ------------------------------------------------------------------ Memory and routines

export function MemoryPage({ core }: { core: CoreClient }) {
  const { settings, set } = useSettings(core);
  const facts: string[] = settings["memory.facts"] ?? [];
  return (
    <>
      <Group title="Things Atlas remembers" anchor="memory.facts">
        {facts.length === 0 && <p className="small muted note">Nothing yet. Say “Hey Atlas, remember that my editor is Cursor.”</p>}
        {facts.map((f, i) => (
          <Row key={i} label={<span className="fact">{f}</span>}>
            <button className="icon-btn" aria-label={`Forget: ${f}`} title="Forget"
              onClick={() => set("memory.facts", facts.filter((_, j) => j !== i))}>
              <X size={15} />
            </button>
          </Row>
        ))}
        <SaveError k="memory.facts" />
      </Group>
      <Group anchor="memory.suggest-group" footer="At most once a day. Nothing is kept unless you say Keep.">
        <SettingSwitch label="Suggest things to remember" detail="Atlas asks before remembering something you said" anchor="memory.suggest"
          k="memory.suggest" on={settings["memory.suggest"] !== false} onChange={(v) => set("memory.suggest", v)} />
      </Group>
      <Routines core={core} routines={settings["routines"] ?? {}} />
    </>
  );
}

// ---- when a routine runs on its own (core/buddy/routines.py)

type Schedule = { time?: string; weekdays?: number[]; once_at?: string };
type RunInfo = { slot: string; at: number; status: string; note: string };
const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const ALL_DAYS = [0, 1, 2, 3, 4, 5, 6];

function clock(hhmm: string): string {
  const [h, m] = hhmm.split(":").map(Number);
  return `${h % 12 || 12}:${String(m).padStart(2, "0")} ${h < 12 ? "AM" : "PM"}`;
}

function dayWord(d: Date): string {
  const today = new Date();
  const diff = Math.round((new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()
    - new Date(today.getFullYear(), today.getMonth(), today.getDate()).getTime()) / 86_400_000);
  if (diff === 0) return "today";
  if (diff === 1) return "tomorrow";
  if (diff === -1) return "yesterday";
  return d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" });
}

/** "Every weekday at 9:00 AM", "Once tomorrow at 8:30 AM" (the same words as the core's describe()). */
export function describeSchedule(s: Schedule): string {
  if (s.once_at) {
    const d = new Date(s.once_at);
    return `Once ${dayWord(d)} at ${clock(s.once_at.slice(11, 16))}`;
  }
  const days = s.weekdays?.length ? s.weekdays : ALL_DAYS;
  const key = days.join(",");
  const which = key === "0,1,2,3,4,5,6" ? "Every day" : key === "0,1,2,3,4" ? "Every weekday"
    : key === "5,6" ? "Every Saturday and Sunday" : `Every ${days.map((d) => DAYS[d].slice(0, 3)).join(", ")}`;
  return `${which} at ${clock(s.time ?? "09:00")}`;
}

function lastRun(r: RunInfo | undefined): string {
  if (!r) return "";
  const d = new Date(r.slot);
  const when = `${dayWord(d)} ${clock(r.slot.slice(11, 16))}`;
  return { running: `Running now (${when})`, ran: `Last ran ${when}`, skipped: `Skipped ${when}: more than 12 hours late`,
    stopped: `Stopped ${when}`, failed: `Didn't run ${when}` }[r.status] ?? "";
}

function localInput(d: Date): string {
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
}

function ScheduleEditor({ core, name, current, onDone }: {
  core: CoreClient; name: string; current?: Schedule; onDone: () => void;
}) {
  const [once, setOnce] = useState(!!current?.once_at);
  const [time, setTime] = useState(current?.time ?? "09:00");
  const [days, setDays] = useState<number[]>(current?.weekdays?.length ? current.weekdays : [0, 1, 2, 3, 4]);
  const [at, setAt] = useState(current?.once_at ?? localInput(new Date(Date.now() + 3_600_000)));
  const [error, setError] = useState("");
  const send = async (schedule: Schedule | null) => {
    const r = await core.request<{ ok?: boolean; error?: string }>("routine.schedule", { name, schedule })
      .catch((e: Error) => ({ error: e.message }));
    if (r.error) setError(r.error.charAt(0).toUpperCase() + r.error.slice(1) + ".");
    else onDone();
  };
  const ready = once ? !!at : !!time && days.length > 0;
  return (
    <form className="stack tight schedule-editor" aria-label={`When ${name} runs`}
      onSubmit={(e) => { e.preventDefault(); if (ready) send(once ? { once_at: at } : { time, weekdays: days }); }}>
      <div className="row wrap">
        <div className="segmented" role="radiogroup" aria-label="How often">
          <button type="button" role="radio" aria-checked={!once} onClick={() => setOnce(false)}>Repeat</button>
          <button type="button" role="radio" aria-checked={once} onClick={() => setOnce(true)}>Once</button>
        </div>
        <span className="spacer" />
        {once ? (
          <input className="field when" type="datetime-local" value={at} min={localInput(new Date())}
            onChange={(e) => setAt(e.target.value)} aria-label="Date and time" />
        ) : (
          <input className="field time" type="time" value={time} onChange={(e) => setTime(e.target.value)} aria-label="Time" />
        )}
      </div>
      {!once && (
        <div className="row day-chips" role="group" aria-label="Days">
          {DAYS.map((d, i) => {
            const on = days.includes(i);
            return (
              <button key={d} type="button" className={`day-chip ${on ? "on" : ""}`} aria-pressed={on} aria-label={d} title={d}
                onClick={() => setDays(on ? days.filter((x) => x !== i) : [...days, i].sort())}>
                {d.slice(0, 2)}
              </button>
            );
          })}
        </div>
      )}
      {error && <p className="row-error small" role="alert">{error}</p>}
      <div className="row wrap">
        {current && <button type="button" className="btn btn-quiet" onClick={() => send(null)}>Stop running on its own</button>}
        <span className="spacer" />
        <button type="button" className="btn" onClick={onDone}>Cancel</button>
        <button type="submit" className="btn btn-primary" disabled={!ready}>Save</button>
      </div>
    </form>
  );
}

function Routines({ core, routines }: { core: CoreClient; routines: Record<string, string[]> }) {
  const [name, setName] = useState("");
  const [steps, setSteps] = useState("");
  const [editing, setEditing] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [deleteError, setDeleteError] = useState("");
  const { schedules, runs } = useCore(core, (s) => ({
    schedules: (s.settings["routines.schedule"] ?? {}) as Record<string, Schedule>,
    runs: (s.settings["routines.runs"] ?? {}) as Record<string, RunInfo>,
  }));
  const save = (v: Record<string, string[]>) => saveSetting(core, "routines", v);
  const add = async () => {
    const list = steps.split(/\n|,/).map((x) => x.trim()).filter(Boolean);
    const key = name.trim().toLowerCase();
    if (!key || !list.length) return;
    setSaving(true);
    const why = await save({ ...routines, [key]: list });
    setSaving(false);
    // The core can refuse it (a routine that starts itself): keep what was typed and say why.
    if (why) return setError(why);
    setError("");
    setName("");
    setSteps("");
  };
  return (
    <Group title="Routines" anchor="memory.routines"
      footer={<>Say the name, like “Hey Atlas, work mode”, and Atlas runs each step. Steps that need your OK still ask.</>}>
      {Object.entries(routines).map(([n, list]) => (
        <div key={n} className="routine-block">
          <Row className="routine" label={<strong>{n}</strong>} detail={
            <>
              <span className="block">{list.join(" · ")}</span>
              {schedules[n] && <span className="block accent-text">{describeSchedule(schedules[n])}</span>}
              {lastRun(runs[n]) && <span className="block">{lastRun(runs[n])}</span>}
            </>}>
            {editing !== n && (
              <button className="btn" onClick={() => setEditing(n)} aria-label={`Schedule ${n}`}>
                {schedules[n] ? "Change" : "Schedule"}
              </button>
            )}
            <button className="icon-btn" aria-label={`Delete routine ${n}`} title="Delete"
              onClick={async () => {
                const next = { ...routines }; delete next[n];
                const why = await save(next);
                setDeleteError(why);
                if (!why) core.send("routine.schedule", { name: n, schedule: null });
              }}>
              <Trash2 size={15} />
            </button>
          </Row>
          {editing === n && <ScheduleEditor core={core} name={n} current={schedules[n]} onDone={() => setEditing("")} />}
        </div>
      ))}
      {deleteError && <p className="row-error small" role="alert">Not deleted: {deleteError}</p>}
      <form className="stack tight add-routine" data-anchor="memory.add-routine" onSubmit={(e) => { e.preventDefault(); add(); }}>
        <span className="srow-label">New routine</span>
        <input className="field" placeholder="Name, like focus mode" value={name} onChange={(e) => setName(e.target.value)}
          aria-label="Routine name" />
        <textarea className="field area" placeholder={"One command per line\nopen spotify\nset volume to 30"} value={steps}
          onChange={(e) => setSteps(e.target.value)} aria-label="Routine steps" />
        {error && <p className="row-error small" role="alert">Not saved: {error}</p>}
        <div className="row">
          <span className="spacer" />
          <button className="btn btn-primary" type="submit" disabled={saving || !name.trim() || !steps.trim()}>
            {saving ? "Adding…" : "Add routine"}
          </button>
        </div>
      </form>
    </Group>
  );
}

// ------------------------------------------------------------------ Privacy

export function PrivacyPage({ core }: { core: CoreClient }) {
  const { settings, set } = useSettings(core);
  return (
    <>
      <Group title="Pictures" anchor="privacy.vision">
        <SettingSwitch label="Private vision" detail="Camera and screen pictures go only to Claude, never to free services"
          anchor="privacy.private-vision" k="vision.private" on={!!settings["vision.private"]} onChange={(v) => set("vision.private", v)} />
      </Group>
      <Group title="Permissions" anchor="privacy.permissions"
        footer="Deleting or moving files, running commands, pasting, terminals, and anything after reading a web page, file or screen always ask.">
        <SettingSwitch label="Ask before typing and key presses" anchor="privacy.typing" k="confirm.basic_actions"
          detail="Off: Atlas types, presses keys and remembers things without asking"
          on={!!settings["confirm.basic_actions"]} onChange={(v) => set("confirm.basic_actions", v)} />
      </Group>
      <Group title="Agent approvals" anchor="privacy.approvals">
        <Row label="Wait for an approval" detail="How long a coding agent's question waits in the notch" anchor="privacy.wait">
          <select className="select" value={settings["agents.permission_hold_seconds"] ?? 60}
            onChange={(e) => set("agents.permission_hold_seconds", Number(e.target.value))} aria-label="How long to wait for an approval">
            {[15, 30, 60, 120, 300].map((n) => <option key={n} value={n}>{n < 60 ? `${n} seconds` : `${n / 60} minute${n > 60 ? "s" : ""}`}</option>)}
          </select>
        </Row>
        <SaveError k="agents.permission_hold_seconds" />
      </Group>
    </>
  );
}

// ------------------------------------------------------------------ Phone

export function PhonePage({ core }: { core: CoreClient }) {
  return (
    <>
      <PhoneSettings core={core} />
      <ScreenShareSettings core={core} />
    </>
  );
}

// ------------------------------------------------------------------ Shortcuts

export function ShortcutsPage({ core }: { core: CoreClient }) {
  return <ShortcutSettings core={core} />;
}

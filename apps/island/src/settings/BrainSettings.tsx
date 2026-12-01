/** Settings > Brain: which brain answers normal requests (ChatGPT, Antigravity or the backups) and which answers
 * code (Antigravity or ChatGPT); each brain's model, thinking level and sign-in; Claude, used only when named; the
 * backups (free AI services and the offline AI); and which coding agent builds new features and projects. */
import { useCallback, useEffect, useState } from "react";
import { useCore, type CoreClient } from "../lib/core";
import { BackupsGroups } from "./BackupsSettings";
import { Group, Pill, Row, SettingSwitch, useSettings } from "./controls";

type ChatgptModel = { id: string; name: string; description: string; efforts: string[] };
type ChatgptStatus = {
  installed: boolean; path: string; version: string; running: boolean; signed_in: boolean | null; plan: string | null;
  account: string | null; models: ChatgptModel[]; model: string; using: string | null; effort: string;
  using_effort: string | null; error: string; latency: number | null; first_words: number | null;
  limit: { used_percent: number | null; resets_at: number | null; window_minutes: number | null; reached: boolean } | null;
};
type BrainStatus = {
  installed: boolean; running: boolean; signed_in: boolean | null;
  plan: string | null; models: string[]; model: string; effort: string; error: string; latency: number | null;
  chatgpt?: ChatgptStatus; normal?: string; code?: string;
};
type BuildStatus = {
  agents: Record<string, boolean>; agent: string | null; picked: string | null; projects_dir: string;
  suggested_dir: string; jobs: { id: string; what: string; agent: string; state: string; note: string }[];
};

const MODEL_NAMES: Record<string, string> = {
  "gemini-3.8-flash": "Gemini 3.8 Flash (fastest)", "gemini-4-hydrogen": "Gemini 4 Hydrogen",
  "claude-sonnet-4-6": "Claude Sonnet 4.6", "claude-opus-4-6-thinking": "Claude Opus 4.6",
  "gpt-oss-120b-medium": "GPT-OSS 120B",
};
const EFFORTS: [string, string][] = [["low", "Low (fastest)"], ["medium", "Medium"], ["high", "High"], ["xhigh", "Extra"]];
const CHATGPT_EFFORTS: Record<string, string> = {
  minimal: "Minimal", low: "Low (fastest)", medium: "Medium", high: "High", xhigh: "Extra",
};
const NORMAL: [string, string][] = [["chatgpt", "ChatGPT"], ["antigravity", "Antigravity"], ["free", "Backups (free AI)"]];
const CODE: [string, string][] = [["antigravity", "Antigravity"], ["chatgpt", "ChatGPT"]];
const AGENTS: [string, string][] = [["antigravity", "Antigravity"], ["codex", "Codex"], ["claude", "Claude Code"]];
const STATES: Record<string, string> = {
  starting: "Starting", working: "Working", checking: "Running tests", waiting: "Waiting for your OK",
  merged: "Updated", kept: "Kept aside", failed: "Didn't finish", done: "Done",
};

/** "gemini-3.8-flash-low" -> base "gemini-3.8-flash" with levels; names without levels stay as they are. */
function baseModels(ids: string[]): { base: string; levels: boolean }[] {
  const out = new Map<string, boolean>();
  for (const id of ids) {
    const m = id.match(/^(.*)-(low|medium|high|xhigh)$/);
    if (m) out.set(m[1], true);
    else if (!out.has(id)) out.set(id, false);
  }
  return [...out].map(([base, levels]) => ({ base, levels }));
}

function statusLine(b: BrainStatus | null): { text: string; tone: string } {
  if (!b) return { text: "Checking…", tone: "muted" };
  if (!b.installed) return { text: "Antigravity isn't installed on this laptop", tone: "s-text-bad" };
  if (b.signed_in === false) return { text: "Not signed in. Open Antigravity once and sign in.", tone: "s-text-bad" };
  if (b.error && !b.signed_in) return { text: b.error, tone: "s-text-bad" };
  if (b.signed_in) return { text: `Signed in${b.plan ? ` · ${b.plan}` : ""}`, tone: "s-text-done" };
  return { text: "Starts with the first request", tone: "muted" };
}

const PLAN_NAMES: Record<string, string> = {
  free: "Free plan", go: "Go plan", plus: "Plus plan", pro: "Pro plan", team: "Team plan", business: "Business plan",
  enterprise: "Enterprise plan", edu: "Edu plan",
};

function chatgptLine(c: ChatgptStatus | undefined): { text: string; tone: string } {
  if (!c) return { text: "Checking…", tone: "muted" };
  if (!c.installed) return { text: "Codex isn't installed on this laptop, so the next brain answers", tone: "s-text-bad" };
  if (c.signed_in === false) return { text: "Not signed in to ChatGPT, so the next brain answers", tone: "s-text-bad" };
  if (c.limit?.reached) return { text: "Usage limit reached, so the next brain answers for now", tone: "s-text-bad" };
  if (c.error) return { text: c.error, tone: "s-text-bad" };
  if (c.signed_in) {
    const plan = c.plan ? PLAN_NAMES[c.plan.toLowerCase()] ?? c.plan : "";
    return { text: `Signed in${plan ? ` · ${plan}` : ""}`, tone: "s-text-done" };
  }
  return { text: "Starts with the first request", tone: "muted" };
}

function chatgptFooter(c: ChatgptStatus | undefined): string {
  if (!c?.installed) return "Uses the Codex app or CLI from OpenAI, signed in with your ChatGPT account.";
  const parts: string[] = [];
  if (c.first_words) parts.push(`The last answer started in ${c.first_words} s and took ${c.latency} s.`);
  else if (c.latency) parts.push(`The last answer took ${c.latency} seconds.`);
  if (c.limit?.used_percent != null) {
    const reset = c.limit.resets_at ? new Date(c.limit.resets_at * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short" }) : "";
    parts.push(`${Math.round(c.limit.used_percent)}% of your plan's limit used${reset ? `; it resets ${reset}` : ""}.`);
  }
  return parts.join(" ") || "Uses your own ChatGPT sign-in and plan, through Codex. Answers are short and spoken.";
}

// A build or new project still running: Settings can stop it (the agent ends with it).
const RUNNING = new Set(["starting", "working", "checking", "waiting"]);

export function BrainPage({ core }: { core: CoreClient }) {
  const connected = useCore(core, (s) => s.connected);
  const { settings, set } = useSettings(core);
  const [brain, setBrain] = useState<BrainStatus | null>(null);
  const [build, setBuild] = useState<BuildStatus | null>(null);
  const [busy, setBusy] = useState("");
  const [note, setNote] = useState("");

  const refresh = useCallback((check: boolean) => {
    core.request<BrainStatus>("brain.status", { check }).then(setBrain).catch(() => {});
    core.request<BuildStatus>("build.status").then(setBuild).catch(() => {});
  }, [core]);
  // Asked once Atlas is connected (the window may open first), and again when a build changes.
  useEffect(() => { if (connected) refresh(true); }, [connected, refresh]);
  useEffect(() => core.onEvent((e) => { if (e.type === "build.state") refresh(false); }), [core, refresh]);

  const normal = NORMAL.some(([id]) => id === settings["brain.normal"]) ? String(settings["brain.normal"]) : "chatgpt";
  const code = CODE.some(([id]) => id === settings["brain.code"]) ? String(settings["brain.code"]) : "antigravity";
  const model = String(settings["brain.antigravity_model"] ?? "gemini-3.8-flash");
  const effort = String(settings["brain.antigravity_effort"] ?? "low");
  const models = brain?.models.length ? baseModels(brain.models) : Object.keys(MODEL_NAMES).map((base) => ({ base, levels: base.startsWith("gemini") }));
  const hasLevels = models.find((m) => m.base === model)?.levels ?? model.startsWith("gemini");
  const st = statusLine(brain);
  const cx = brain?.chatgpt;
  const cxLine = chatgptLine(cx);
  const cxModel = String(settings["brain.chatgpt_model"] ?? "");
  const cxEffort = String(settings["brain.chatgpt_effort"] ?? "low");
  const cxModels = cx?.models ?? [];
  const cxUsing = cxModels.find((m) => m.id === (cxModel || cx?.using));
  const cxEfforts = cxUsing?.efforts.filter((e) => e in CHATGPT_EFFORTS) ?? Object.keys(CHATGPT_EFFORTS);
  const restart = async (which: "antigravity" | "chatgpt") => {
    setBusy(which);
    const r = await core.request<BrainStatus>("brain.restart", { which }).catch(() => null);
    if (r) setBrain(r);
    setBusy("");
  };
  const signIn = async () => {
    setBusy("login");
    type Reply = { message?: string; error?: string };
    const r = await core.request<Reply>("brain.chatgpt.login").catch((e: Error): Reply => ({ error: e.message }));
    setNote(r.error ?? r.message ?? "");
    setBusy("");
  };
  const check = async () => {
    setBusy("check");
    setNote("");
    const r = await core.request<BrainStatus>("brain.status", { check: true }).catch(() => null);
    if (r) setBrain(r);
    setBusy("");
  };
  const agent = String(settings["build.agent"] ?? "");
  const claudeOn = settings["llm.claude_enabled"] !== false;
  const onlyNamed = settings["llm.claude_only_when_asked"] !== false;
  const folder = String(settings["build.projects_dir"] ?? "");

  return (
    <>
      <Group title="Who answers" anchor="brain.who"
        footer="Simple commands run on this laptop. If a brain can't answer, the next one does: ChatGPT, Antigravity, then the backups.">
        <Row label="Normal requests" detail="Chat, questions, search, research" anchor="brain.normal">
          <select className="select" value={normal} onChange={(e) => set("brain.normal", e.target.value)} aria-label="Brain for normal requests">
            {NORMAL.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
          </select>
        </Row>
        <Row label="Code" detail="Writing, fixing or explaining code, building apps" anchor="brain.code">
          <select className="select" value={code} onChange={(e) => set("brain.code", e.target.value)} aria-label="Brain for code">
            {CODE.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
          </select>
        </Row>
      </Group>

      <Group title="ChatGPT" footer={chatgptFooter(cx)} anchor="brain.chatgpt">
        <div className="row srow" data-anchor="brain.chatgpt-status">
          <span className="srow-text">
            <span className="srow-label">Status</span>
            <span className={`small ${cxLine.tone}`} role={cxLine.tone === "s-text-bad" ? "alert" : undefined}>{cxLine.text}</span>
          </span>
          <span className="srow-controls">
          {cx?.installed && cx.signed_in === false
            ? <>
                <button className="btn" disabled={!!busy} onClick={check}>{busy === "check" ? "Checking…" : "Check"}</button>
                <button className="btn btn-primary" disabled={!!busy} onClick={signIn}>{busy === "login" ? "Opening…" : "Sign in"}</button>
              </>
            : <button className="btn" disabled={!!busy || !cx?.installed} onClick={() => restart("chatgpt")}>
                {busy === "chatgpt" ? "Restarting…" : "Restart"}
              </button>}
          </span>
        </div>
        {note && <p className="small note" role="status">{note}</p>}
        {cx?.installed && (
          <div className="row srow" data-anchor="brain.chatgpt-model">
            <span className="srow-label">Model</span>
            <span className="spacer" />
            <select className="select" value={cxModel} onChange={(e) => set("brain.chatgpt_model", e.target.value || null)} aria-label="ChatGPT model">
              <option value="">Automatic{cx.using && !cxModel ? ` (${cxModels.find((m) => m.id === cx.using)?.name ?? cx.using})` : ""}</option>
              {cxModels.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
              {cxModel && !cxModels.some((m) => m.id === cxModel) && <option value={cxModel}>{cxModel} (not on your plan)</option>}
            </select>
          </div>
        )}
        {cx?.installed && (
          <div className="row srow" data-anchor="brain.chatgpt-thinking">
            <span className="srow-label">Thinking</span>
            <span className="spacer" />
            <select className="select" value={cxEffort} onChange={(e) => set("brain.chatgpt_effort", e.target.value)} aria-label="ChatGPT thinking level">
              {cxEfforts.map((id) => <option key={id} value={id}>{CHATGPT_EFFORTS[id]}</option>)}
              {!cxEfforts.includes(cxEffort) && <option value={cxEffort}>{CHATGPT_EFFORTS[cxEffort] ?? cxEffort}</option>}
            </select>
          </div>
        )}
      </Group>

      <Group title="Antigravity" anchor="brain.antigravity"
        footer={brain?.latency ? `The last answer took ${brain.latency} seconds.` : "Low thinking answers fastest; higher levels think longer."}>
        <div className="row srow" data-anchor="brain.antigravity-status">
          <span className="srow-text">
            <span className="srow-label">Status</span>
            <span className={`small ${st.tone}`} role={st.tone === "s-text-bad" ? "alert" : undefined}>{st.text}</span>
          </span>
          <span className="srow-controls">
            <button className="btn" disabled={!!busy || !brain?.installed} onClick={() => restart("antigravity")}>{busy === "antigravity" ? "Restarting…" : "Restart"}</button>
          </span>
        </div>
        <div className="row srow" data-anchor="brain.antigravity-model">
          <span className="srow-label">Model</span>
          <span className="spacer" />
          <select className="select" value={model} onChange={(e) => set("brain.antigravity_model", e.target.value)} aria-label="Model">
            {models.map((m) => <option key={m.base} value={m.base}>{MODEL_NAMES[m.base] ?? m.base}</option>)}
            {!models.some((m) => m.base === model) && <option value={model}>{MODEL_NAMES[model] ?? model}</option>}
          </select>
        </div>
        {hasLevels && (
          <div className="row srow" data-anchor="brain.antigravity-thinking">
            <span className="srow-label">Thinking</span>
            <span className="spacer" />
            <select className="select" value={effort} onChange={(e) => set("brain.antigravity_effort", e.target.value)} aria-label="Thinking level">
              {EFFORTS.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
            </select>
          </div>
        )}
      </Group>

      <Group title="Claude" anchor="brain.claude"
        badge={<Pill tone={claudeOn ? "accent" : "neutral"}>{claudeOn ? (onlyNamed ? "Only when named" : "On") : "Off"}</Pill>}
        footer="Claude runs your signed-in Claude Code and counts toward your Claude plan.">
        <SettingSwitch label="Use Claude" detail="Off: never use Claude, even when you name it" anchor="brain.claude-use"
          k="llm.claude_enabled" on={claudeOn} onChange={(v) => set("llm.claude_enabled", v)} />
        <SettingSwitch label="Only when I name it" detail="Say “ask Claude…” to use it"
          anchor="brain.claude-named" k="llm.claude_only_when_asked" disabled={!claudeOn} on={onlyNamed}
          onChange={(v) => set("llm.claude_only_when_asked", v)} />
      </Group>

      <BackupsGroups core={core} />

      <Group title="Building" anchor="brain.building"
        footer={'Say "add a feature to yourself: …" or "create a new project called … that …". Atlas asks before it updates itself.'}>
        <div className="row srow" data-anchor="brain.agent">
          <span className="srow-text">
            <span className="srow-label">Coding agent</span>
            <span className="small muted">Naming one in the request ("with Claude Code") uses that one</span>
          </span>
          <span className="spacer" />
          <select className="select" value={agent} onChange={(e) => set("build.agent", e.target.value || null)} aria-label="Coding agent">
            <option value="">Automatic{build?.picked ? ` (${AGENTS.find(([id]) => id === build.picked)?.[1] ?? build.picked})` : ""}</option>
            {AGENTS.map(([id, name]) => (
              <option key={id} value={id} disabled={build ? !build.agents[id] : false}>
                {name}{build && !build.agents[id] ? " (not installed)" : ""}
              </option>
            ))}
          </select>
        </div>
        <div className="row srow" data-anchor="brain.projects">
          <span className="srow-text">
            <span className="srow-label">New projects go in</span>
            <span className="small muted">
              {folder || (build?.suggested_dir ? `Not chosen yet. Suggested: ${build.suggested_dir}` : "Asked the first time you start one")}
            </span>
          </span>
          <span className="spacer" />
          {folder
            ? <button className="btn" onClick={() => set("build.projects_dir", null)}>Ask again</button>
            : build?.suggested_dir && <button className="btn" onClick={() => set("build.projects_dir", build.suggested_dir)}>Use this folder</button>}
        </div>
        {build?.jobs.slice(-3).reverse().map((j) => (
          <div className="row srow" key={j.id}>
            <span className="srow-text">
              <span className="srow-label">{j.what}</span>
              <span className="small muted">{j.agent} · {STATES[j.state] ?? j.state}{j.state === "kept" && j.note ? ` · ${j.note}` : ""}</span>
            </span>
            {RUNNING.has(j.state) && (
              <>
                <span className="spacer" />
                <button className="btn" onClick={() => core.request("build.stop").then(() => refresh(false)).catch(() => {})}>Stop</button>
              </>
            )}
          </div>
        ))}
      </Group>
    </>
  );
}

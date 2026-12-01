/** Settings > Brain > Backups: free AI services used when ChatGPT and Antigravity can't answer, in order, and the
 *  optional offline AI on this laptop (Ollama). Keys stay in Windows Credential Manager. */
import { ChevronDown, ChevronUp } from "lucide-react";
import { useEffect, useState } from "react";
import { useCore, type CoreClient, type LlmProvider } from "../lib/core";
import { Group, Pill, Row, SettingSwitch, useSettings } from "./controls";

export function BackupsGroups({ core }: { core: CoreClient }) {
  const { providers, secrets } = useCore(core, (s) => ({ providers: s.llm_providers, secrets: s.secrets }));
  const [adding, setAdding] = useState("");
  // Check results live here: a newly added provider's row moves into the saved list (a new
  // component) before its key check answers, and the result must still show.
  const [checks, setChecks] = useState<Record<string, string>>({});
  const checkFor = (id: string) => ({ status: checks[id] ?? "", setStatus: (v: string) => setChecks((m) => ({ ...m, [id]: v })) });
  const saved = providers.filter((p) => secrets[p.secret] && (!p.account_secret || secrets[p.account_secret]));
  const notSaved = providers.filter((p) => !saved.includes(p));
  const move = (i: number, d: number) => {
    const ids = saved.map((p) => p.id);
    const j = i + d;
    if (j < 0 || j >= ids.length) return;
    [ids[i], ids[j]] = [ids[j], ids[i]];
    core.send("llm.order", { order: ids });
  };
  const addingP = providers.find((p) => p.id === adding && !saved.includes(p));
  return (
    <>
      <Group title="Backups" anchor="brain.backups"
        footer="Free services used when ChatGPT and Antigravity can't answer. Atlas tries them in this order.">
        {saved.length === 0 && <p className="small muted note">None yet. Add one below; Groq takes a minute and needs no card.</p>}
        {saved.map((p, i) => (
          <KeyRow key={p.id} core={core} p={p} saved {...checkFor(p.id)}
            order={{ first: i === 0, last: i === saved.length - 1, up: () => move(i, -1), down: () => move(i, 1) }} />
        ))}
        {notSaved.length > 0 && (
          <Row label="Add a backup" anchor="brain.add-backup">
            <select className="select" value={addingP ? adding : ""} onChange={(e) => setAdding(e.target.value)}
              aria-label="Choose a free AI to add">
              <option value="">Choose…</option>
              {notSaved.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
            </select>
          </Row>
        )}
        {addingP && <KeyRow key={addingP.id} core={core} p={addingP} saved={false} {...checkFor(addingP.id)} />}
      </Group>
      <LocalBrainGroup core={core} />
    </>
  );
}

type SelfTest = {
  ok: boolean; error?: string; model?: string; first_seconds?: number; seconds?: number; called?: string[];
  model_vram_mb?: number | null; gpu_used_mb?: number | null; gpu_total_mb?: number | null;
};

const gb = (bytes: number) => (bytes / 1e9).toFixed(1);

/** The offline brain: Ollama on this laptop. Shown as one quiet row until it is set up. */
function LocalBrainGroup({ core }: { core: CoreClient }) {
  const local = useCore(core, (s) => s.llm_local);
  const { settings, set } = useSettings(core);
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState("");
  const [test, setTest] = useState<SelfTest | null>(null);
  useEffect(() => { core.request("llm.local.refresh").catch(() => {}); }, [core]);
  const st = local;
  const pull = st?.pull;
  const setUp = !!(st?.installed && st.model);
  const status = !st ? "Checking…" : pull ? "Downloading" : st.ready ? "Ready" : !st.installed ? "Not set up"
    : !st.running ? "Not running" : !st.model ? "No model" : "Off";
  const run = async (what: string, type: string) => {
    setBusy(what);
    setMsg("");
    const r = await core.request<any>(type).catch((e: Error) => ({ error: e.message }));
    setBusy("");
    return r;
  };
  return (
    <Group title="Offline AI" anchor="brain.offline"
      badge={<Pill tone={st?.ready ? "ok" : "neutral"}>{status}</Pill>}
      footer={st?.offline && st.ready ? "No internet right now, so Atlas uses this first."
        : setUp ? "Used when there's no internet, or when every online AI is busy."
        : "Optional. Ollama runs an AI on your graphics card, free and private. Without it everything else works the same."}>
      <Row label={setUp ? `Model ${st!.model}` : "Ollama on this laptop"} anchor="brain.ollama"
        detail={st && !st.installed ? "Get it from ollama.com, then check again" : undefined}>
        {st && !pull && !st.installed && (
          <button className="btn" disabled={!!busy} onClick={async () => { await run("check", "llm.local.refresh"); }}>
            {busy === "check" ? "Checking…" : "Check again"}
          </button>
        )}
        {st && !pull && st.installed && !st.running && (
          <button className="btn" disabled={!!busy} onClick={async () => {
            const r = await run("start", "llm.local.start");
            setMsg(r.error ?? r.message ?? "");
          }}>{busy === "start" ? "Starting…" : "Start Ollama"}</button>
        )}
        {st && !pull && st.running && !st.model && (
          <button className="btn" disabled={!!busy} onClick={() => { core.send("llm.local.pull"); setMsg(""); }}>
            Download model ({st.size_gb} GB)
          </button>
        )}
        {st?.ready && !pull && (
          <button className="btn" disabled={!!busy} onClick={async () => {
            setTest(null);
            setTest(await run("test", "llm.local.test"));
          }}>{busy === "test" ? "Testing…" : "Test"}</button>
        )}
      </Row>
      {/* The switch means something only once a model is there to use. */}
      {setUp && (
        <SettingSwitch label="Use it" anchor="brain.offline-use" k="llm.local_enabled"
          on={settings["llm.local_enabled"] !== false} onChange={(v) => set("llm.local_enabled", v)} />
      )}
      {pull && (
        <div className="row srow local-progress">
          <progress max={pull.total || 1} value={pull.done} aria-label="Download progress" />
          <span className="small muted nowrap">{pull.total ? `${gb(pull.done)} of ${gb(pull.total)} GB` : "Starting…"}</span>
        </div>
      )}
      {st?.error && <p className="row-error small" role="alert">{st.error}</p>}
      {msg && !st?.error && <p className="small muted note" role="status">{msg}</p>}
      {test && (
        <p className={`small note ${test.ok ? "" : "s-text-bad"}`} role="status">
          {test.error ? `Problem: ${test.error}.` : <>
            {test.ok ? "Works: it chose the right action" : "It answered, but didn't choose the right action"} in {test.seconds} s
            {test.first_seconds !== test.seconds ? ` (first answer ${test.first_seconds} s, while loading)` : ""}.
            {test.model_vram_mb ? ` Uses ${(test.model_vram_mb / 1024).toFixed(1)} GB of graphics memory` : ""}
            {test.gpu_total_mb ? `; ${(test.gpu_used_mb! / 1024).toFixed(1)} of ${(test.gpu_total_mb / 1024).toFixed(1)} GB in use.` : "."}
          </>}
        </p>
      )}
    </Group>
  );
}

function KeyRow({ core, p, saved, order, status, setStatus }: {
  core: CoreClient; p: LlmProvider; saved: boolean;
  order?: { first: boolean; last: boolean; up: () => void; down: () => void };
  status: string; setStatus: (v: string) => void;
}) {
  const [val, setVal] = useState("");
  const [account, setAccount] = useState("");
  const [editing, setEditing] = useState(!saved || status.startsWith("Problem"));
  const needsAccount = !!p.account_secret;
  const ready = !!val.trim() && (!needsAccount || !!account.trim() || saved);
  const save = async () => {
    // Leave the field first: the row may be replaced while it has focus.
    (document.activeElement as HTMLElement | null)?.blur();
    if (needsAccount && account.trim()) core.send("secret.set", { name: p.account_secret, value: account.trim() });
    core.send("secret.set", { name: p.secret, value: val.trim() });
    setVal("");
    setAccount("");
    setStatus("Checking…");
    setTimeout(async () => {
      const r = await core.request<{ result: string }>("secret.test", { provider: p.id }).catch(() => ({ result: "couldn't check" }));
      setStatus(r.result === "ok" ? "Working" : `Problem: ${r.result}`);
      if (r.result === "ok") setEditing(false);
    }, 300);
  };
  const tone = status.startsWith("Problem") ? "bad" : status === "Working" || (saved && !status) ? "ok" : "neutral";
  return (
    <div className="key-row" data-anchor={`brain.backup-${p.id}`}>
      <Row label={p.label} detail={saved && p.model ? `Model ${p.model}` : p.note}>
        {(status || saved) && <span className={`small nowrap s-tone-${tone}`}>{status || "Saved"}</span>}
        {order && (
          <>
            <button className="icon-btn" aria-label={`Try ${p.label} earlier`} title="Try earlier" disabled={order.first}
              onClick={order.up}><ChevronUp size={15} /></button>
            <button className="icon-btn" aria-label={`Try ${p.label} later`} title="Try later" disabled={order.last}
              onClick={order.down}><ChevronDown size={15} /></button>
          </>
        )}
      </Row>
      {editing ? (
        <form className="stack tight key-form" onSubmit={(e) => { e.preventDefault(); if (ready) save(); }}>
          {!saved && (
            <div className="row small">
              <span className="muted">{p.note}</span>
              <span className="spacer" />
              <button type="button" className="link-btn accent-text nowrap" onClick={() => core.send("llm.get_key", { provider: p.id })}>
                Get a key
              </button>
            </div>
          )}
          {needsAccount && (
            <input className="field" autoComplete="off" placeholder="Account ID" value={account}
              onChange={(e) => setAccount(e.target.value)} aria-label={`${p.label} account ID`} />
          )}
          <div className="row">
            <input className="field" type="password" autoComplete="off" placeholder={saved ? "New key" : "Paste key"} value={val}
              onChange={(e) => setVal(e.target.value)} aria-label={`${p.label} API key`} />
            <button className="btn btn-primary" type="submit" disabled={!ready}>Save</button>
            {saved && <button className="btn" type="button" onClick={() => setEditing(false)}>Cancel</button>}
          </div>
        </form>
      ) : (
        <div className="row key-actions">
          <span className="spacer" />
          <button className="btn btn-quiet" onClick={() => setEditing(true)}>Change key</button>
          <button className="btn btn-quiet" onClick={() => {
            core.send("secret.set", { name: p.secret, value: null });
            if (p.account_secret) core.send("secret.set", { name: p.account_secret, value: null });
            setStatus("");
          }}>Remove</button>
        </div>
      )}
    </div>
  );
}

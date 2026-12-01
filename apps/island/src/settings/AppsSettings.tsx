/** Settings > Apps and sites: your own spoken names for apps and sites (the 'aliases' setting), like "my editor" for
 *  VS Code, with Test, which asks the core what "open <name>" would open (apps.preview) without opening anything. */
import { ArrowRight, Check, CircleAlert, Pencil, Trash2 } from "lucide-react";
import { useState } from "react";
import { useCore, type CoreClient } from "../lib/core";
import { Group, Row, saveSetting } from "./controls";

type Preview = { ok?: boolean; kind?: string; label?: string; text?: string; error?: string };

/** "  Open  My Editor " -> "my editor": how the core stores and looks up a spoken name. */
export const spokenName = (s: string) => s.toLowerCase().replace(/^\s*open\s+/, "").split(/\s+/).filter(Boolean).join(" ");

function usePreview(core: CoreClient) {
  const [result, setResult] = useState<Preview | null>(null);
  const [busy, setBusy] = useState(false);
  const test = async (name: string, target?: string) => {
    setBusy(true);
    setResult(null);
    const r = await core.request<Preview>("apps.preview", target === undefined ? { name } : { name, target })
      .catch((e: Error) => ({ error: e.message || "Atlas didn't answer" }));
    setResult(r);
    setBusy(false);
  };
  return { result, busy, test, clear: () => setResult(null) };
}

function Result({ r }: { r: Preview | null }) {
  if (!r) return null;
  const good = !r.error && r.ok;
  return (
    <p className={`test-result small ${good ? "good" : "bad"}`} role="status">
      {good ? <Check size={14} aria-hidden /> : <CircleAlert size={14} aria-hidden />}
      <span>{r.error ? `Couldn't test: ${r.error}` : r.text}</span>
    </p>
  );
}

function AliasRow({ core, name, target, aliases }: { core: CoreClient; name: string; target: string; aliases: Record<string, string> }) {
  const [editing, setEditing] = useState(false);
  const [n, setN] = useState(name);
  const [t, setT] = useState(target);
  const [error, setError] = useState("");
  const { result, busy, test, clear } = usePreview(core);
  const save = async () => {
    const key = spokenName(n);
    if (!key || !t.trim()) return;
    if (key !== name && aliases[key] !== undefined) return setError(`“${key}” is already in the list.`);
    const next = { ...aliases };
    delete next[name];
    next[key] = t.trim();
    const why = await saveSetting(core, "aliases", next);
    setError(why);
    if (!why) { setEditing(false); clear(); }
  };
  const remove = async () => {
    const next = { ...aliases };
    delete next[name];
    setError(await saveSetting(core, "aliases", next));
  };
  return (
    <div className="alias" data-anchor={`apps.alias-${name}`}>
      {editing ? (
        <form className="alias-form" onSubmit={(e) => { e.preventDefault(); save(); }}>
          <input className="field" value={n} onChange={(e) => setN(e.target.value)} aria-label="Spoken name" placeholder="Spoken name" />
          <ArrowRight size={15} className="muted alias-arrow" aria-hidden />
          <input className="field" value={t} onChange={(e) => setT(e.target.value)} aria-label={`What “${name}” opens`}
            placeholder="App or site" />
          <span className="alias-actions">
            <button type="button" className="btn" disabled={busy || !t.trim()} onClick={() => test(spokenName(n) || name, t)}>
              {busy ? "Testing…" : "Test"}
            </button>
            <button type="button" className="btn" onClick={() => { setEditing(false); setN(name); setT(target); setError(""); clear(); }}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={!spokenName(n) || !t.trim()}>Save</button>
          </span>
        </form>
      ) : (
        <div className="row srow">
          <span className="srow-text alias-text">
            <span className="srow-label">{name}</span>
            <span className="small muted">opens <strong className="alias-target">{target}</strong></span>
          </span>
          <span className="srow-controls">
            <button className="btn" disabled={busy} onClick={() => test(name, target)}>{busy ? "Testing…" : "Test"}</button>
            <button className="icon-btn" aria-label={`Change ${name}`} title="Change" onClick={() => setEditing(true)}>
              <Pencil size={15} />
            </button>
            <button className="icon-btn" aria-label={`Remove ${name}`} title="Remove" onClick={remove}>
              <Trash2 size={15} />
            </button>
          </span>
        </div>
      )}
      <Result r={result} />
      {error && <p className="row-error small" role="alert">Not saved: {error}</p>}
    </div>
  );
}

function AddAlias({ core, aliases }: { core: CoreClient; aliases: Record<string, string> }) {
  const [n, setN] = useState("");
  const [t, setT] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const { result, busy, test, clear } = usePreview(core);
  const key = spokenName(n);
  const add = async () => {
    if (!key || !t.trim()) return;
    if (aliases[key] !== undefined) return setError(`“${key}” is already in the list. Change that one instead.`);
    setSaving(true);
    const why = await saveSetting(core, "aliases", { ...aliases, [key]: t.trim() });
    setSaving(false);
    setError(why);
    // The core can refuse it: what was typed stays, with the reason.
    if (!why) { setN(""); setT(""); clear(); }
  };
  return (
    <div className="alias add" data-anchor="apps.add">
      <span className="srow-label">Add a name</span>
      <form className="alias-form" onSubmit={(e) => { e.preventDefault(); add(); }}>
        <input className="field" value={n} onChange={(e) => setN(e.target.value)} aria-label="New spoken name" placeholder="Name you say, like my editor" />
        <ArrowRight size={15} className="muted alias-arrow" aria-hidden />
        <input className="field" value={t} onChange={(e) => setT(e.target.value)} aria-label="App or site it opens"
          placeholder="App or site, like vs code or github.com" />
        <span className="alias-actions">
          <button type="button" className="btn" disabled={busy || !t.trim()} onClick={() => test(key || t, t)}>
            {busy ? "Testing…" : "Test"}
          </button>
          <button type="submit" className="btn btn-primary" disabled={saving || !key || !t.trim()}>{saving ? "Adding…" : "Add"}</button>
        </span>
      </form>
      <Result r={result} />
      {error && <p className="row-error small" role="alert">Not saved: {error}</p>}
    </div>
  );
}

function TryName({ core }: { core: CoreClient }) {
  const [q, setQ] = useState("");
  const { result, busy, test } = usePreview(core);
  return (
    <Group title="Try a name" anchor="apps.try" footer="Uses your names above, the apps installed on this laptop and the sites Atlas knows.">
      <Row vertical label="What does “open …” open?" anchor="apps.try-field">
        <form className="row try-form" onSubmit={(e) => { e.preventDefault(); if (spokenName(q)) test(spokenName(q)); }}>
          <input className="field" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Name to try" placeholder="vs code, spotify, downloads…" />
          <button type="submit" className="btn" disabled={busy || !spokenName(q)}>{busy ? "Testing…" : "Test"}</button>
        </form>
      </Row>
      <Result r={result} />
    </Group>
  );
}

export function AppsPage({ core }: { core: CoreClient }) {
  const aliases = useCore(core, (s) => (s.settings["aliases"] ?? {}) as Record<string, string>);
  const entries = Object.entries(aliases).sort(([a], [b]) => a.localeCompare(b));
  return (
    <>
      <Group title="Your names" anchor="apps.names"
        footer="Say “open my editor” and Atlas opens what you named. Test only checks; it never opens anything.">
        {entries.length === 0 && <p className="small muted note">No names yet.</p>}
        {entries.map(([name, target]) => (
          <AliasRow key={`${name}=${target}`} core={core} name={name} target={target} aliases={aliases} />
        ))}
        <AddAlias core={core} aliases={aliases} />
      </Group>
      <TryName core={core} />
    </>
  );
}

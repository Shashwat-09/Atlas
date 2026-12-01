/** Settings > History: what you asked and how Atlas answered, what Atlas did, and when you said it got it wrong. */
import { Search, Trash2 } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { useCore, type CoreClient, type Source } from "../lib/core";
import { Sources } from "../lib/Sources";

export interface HistoryItem {
  id: number; conv: string; request: string; reply: string | null; tier: string | null; tier_label: string; at: number;
  /** A web answer's pages, as links. */
  sources?: Source[];
}
export interface ActionItem {
  id: number; tool: string; args: Record<string, unknown>; risk: string; result: string | null; ok: boolean; by: string | null; at: number;
}

export interface CorrectionItem {
  id: number; request: string; reply: string; tier: string | null; tier_label: string; correction: string; at: number;
}

const PAGE = 50;
type View = "conversations" | "actions" | "corrections";

/** Pill colours by who answered: each brain its own quiet tint. Status colours (green, red) mean status only, so
 *  only an error is red. */
const TIERS = new Set(["claude", "chatgpt", "antigravity", "local", "error"]);
export const tierClass = (tier: string | null) => (tier && TIERS.has(tier) ? tier : "free");

const time = (at: number) => new Date(at * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });

/** "Today", "Yesterday", or a date, for the day headings. */
function dayLabel(at: number): string {
  const d = new Date(at * 1000);
  const today = new Date();
  const start = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const days = Math.round((start(today) - start(d)) / 86_400_000);
  if (days === 0) return "Today";
  if (days === 1) return "Yesterday";
  return d.toLocaleDateString([], { weekday: days < 7 ? "long" : undefined, day: "numeric", month: "long",
    year: d.getFullYear() === today.getFullYear() ? undefined : "numeric" });
}

/** Rows grouped under day headings, keeping their order. */
function byDay<T extends { at: number }>(items: T[]): { day: string; items: T[] }[] {
  const out: { day: string; items: T[] }[] = [];
  for (const it of items) {
    const day = dayLabel(it.at);
    if (out.length && out[out.length - 1].day === day) out[out.length - 1].items.push(it);
    else out.push({ day, items: [it] });
  }
  return out;
}

export function HistoryPage({ core }: { core: CoreClient }) {
  const [view, setView] = useState<View>("conversations");
  const [confirming, setConfirming] = useState(false);
  const [cleared, setCleared] = useState(0);
  const [error, setError] = useState("");

  // In Corrections, Clear empties only the corrections; elsewhere it clears all history.
  const onlyCorrections = view === "corrections";
  const clear = async () => {
    try {
      await core.request(onlyCorrections ? "corrections.clear" : "history.clear");
      setError("");
      setCleared((n) => n + 1);
    } catch (e) {
      setError((e as Error).message || "Atlas didn't answer");
    }
    setConfirming(false);
  };

  return (
    <div className="history">
      <div className="row wrap history-bar" data-anchor="history.view">
        <div className="segmented" role="radiogroup" aria-label="Show">
          {([["conversations", "Conversations"], ["actions", "Actions"], ["corrections", "Corrections"]] as const).map(([id, label]) => (
            <button key={id} role="radio" aria-checked={view === id} onClick={() => setView(id)}>{label}</button>
          ))}
        </div>
        <span className="spacer" />
        <button className="btn" onClick={() => setConfirming(true)}>{onlyCorrections ? "Clear…" : "Clear history…"}</button>
      </div>
      {error && <p className="small s-text-bad" role="alert">{error}</p>}
      {view === "conversations" && <Conversations core={core} reset={cleared} />}
      {view === "actions" && <Actions core={core} reset={cleared} />}
      {view === "corrections" && <Corrections core={core} reset={cleared} />}
      {confirming && (
        <div className="sheet-backdrop" onClick={() => setConfirming(false)}>
          <div className="sheet" role="alertdialog" aria-modal="true" aria-labelledby="clear-title" aria-describedby="clear-detail"
            onClick={(e) => e.stopPropagation()}
            onKeyDown={(e) => e.key === "Escape" && setConfirming(false)}>
            <h2 id="clear-title" className="sheet-title">{onlyCorrections ? "Clear all corrections?" : "Clear all history?"}</h2>
            <p id="clear-detail" className="small muted">
              {onlyCorrections
                ? "This deletes the list of times you told Atlas it got something wrong. Conversations stay."
                : "This deletes every conversation, the corrections and the log of what Atlas did. Notes, to-dos, clipboard and settings stay."}
              {" "}This can't be undone.
            </p>
            <div className="row">
              <span className="spacer" />
              <button className="btn" autoFocus onClick={() => setConfirming(false)}>Cancel</button>
              <button className="btn btn-danger" onClick={clear}>{onlyCorrections ? "Clear" : "Clear history"}</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

/** Refetch when Atlas is connected, when `reset` changes, and (debounced) when a new event arrives.
 *  `load` gets the event types seen since the last load, or nothing for a fresh start. */
function useLive(core: CoreClient, events: string[], load: (seen?: Set<string>) => void, deps: unknown[]) {
  const connected = useCore(core, (s) => s.connected);
  const loadRef = useRef(load);
  loadRef.current = load;
  useEffect(() => {
    if (connected) loadRef.current();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [connected, ...deps]);
  useEffect(() => {
    let t: number | undefined;
    let seen = new Set<string>();
    const off = core.onEvent((e) => {
      if (!events.includes(e.type)) return;
      seen.add(e.type);
      clearTimeout(t);
      t = window.setTimeout(() => { const s = seen; seen = new Set(); loadRef.current(s); }, 400);
    });
    return () => { off(); clearTimeout(t); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [core]);
}

function Conversations({ core, reset }: { core: CoreClient; reset: number }) {
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [items, setItems] = useState<HistoryItem[] | null>(null);
  const [more, setMore] = useState(false);
  const [error, setError] = useState("");
  const [open, setOpen] = useState<number | null>(null);

  useEffect(() => {
    const t = setTimeout(() => setQuery(q.trim()), 200);
    return () => clearTimeout(t);
  }, [q]);

  // How many rows are on screen, so a live refresh keeps the older pages the user opened.
  const loaded = useRef(0);
  loaded.current = items?.length ?? 0;

  const load = useCallback(async (seen?: Set<string>) => {
    // A new answer refreshes what is shown (the newest rows, plus every older page already
    // loaded). A first load, a new search, or Clear History starts again from one page.
    const live = !!seen && !seen.has("history.cleared");
    const limit = live ? Math.min(500, Math.max(PAGE, loaded.current)) : PAGE; // the core sends at most 500
    try {
      const r = await core.request<{ items: HistoryItem[] }>("history.list", { q: query || undefined, limit });
      setItems(r.items);
      setMore(r.items.length === limit);
      setError("");
    } catch (e) {
      setError((e as Error).message || "Atlas didn't answer");
    }
  }, [core, query]);
  useLive(core, ["assistant.reply", "history.cleared"], load, [load, reset]);

  const loadMore = async () => {
    if (!items?.length) return;
    try {
      const r = await core.request<{ items: HistoryItem[] }>("history.list",
        { q: query || undefined, limit: PAGE, before: items[items.length - 1].at });
      setItems([...items, ...r.items.filter((n) => !items.some((o) => o.id === n.id))]);
      setMore(r.items.length === PAGE);
    } catch (e) {
      setError((e as Error).message || "Atlas didn't answer");
    }
  };

  return (
    <>
      <label className="search">
        <Search size={14} className="muted" aria-hidden />
        <input className="field bare" type="search" placeholder="Search conversations" value={q}
          onChange={(e) => setQ(e.target.value)} aria-label="Search conversations" />
      </label>
      {error && <p className="small s-text-bad" role="alert">{error}</p>}
      {items === null && !error && <p className="empty">Loading…</p>}
      {items?.length === 0 && (
        <p className="empty">{query ? "Nothing matches." : "Nothing yet. What you ask Atlas, by voice or typing, shows up here."}</p>
      )}
      {items && byDay(items).map((g) => (
        <section key={g.day} className="group" aria-label={g.day}>
          <h3 className="section-title">{g.day}</h3>
          <ul className="inset list history-list">
            {g.items.map((it) => (
              <li key={it.id} className={`convo ${open === it.id ? "open" : ""}`}>
                <button className="convo-head" aria-expanded={open === it.id} onClick={() => setOpen(open === it.id ? null : it.id)}>
                  <span className="convo-request">{it.request}</span>
                  <span className="convo-meta">
                    {it.tier_label && <span className={`tier-pill tier-${tierClass(it.tier)}`}>{it.tier_label}</span>}
                    <span className="muted small nowrap">{time(it.at)}</span>
                  </span>
                </button>
                <p className={`convo-reply ${it.reply ? "" : "muted"}`}>{it.reply ?? "No answer"}</p>
                <Sources sources={it.sources} core={core} max={open === it.id ? 8 : 3} />
              </li>
            ))}
          </ul>
        </section>
      ))}
      {more && <div className="row"><span className="spacer" /><button className="btn" onClick={loadMore}>Show older</button><span className="spacer" /></div>}
    </>
  );
}

function Actions({ core, reset }: { core: CoreClient; reset: number }) {
  const [items, setItems] = useState<ActionItem[] | null>(null);
  const [limit, setLimit] = useState(100);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try {
      const r = await core.request<{ items: ActionItem[] }>("actions.list", { limit });
      setItems(r.items);
      setError("");
    } catch (e) {
      setError((e as Error).message || "Atlas didn't answer");
    }
  }, [core, limit]);
  useLive(core, ["action.done", "history.cleared"], load, [load, reset]);

  return (
    <>
      {error && <p className="small s-text-bad" role="alert">{error}</p>}
      {items === null && !error && <p className="empty">Loading…</p>}
      {items?.length === 0 && <p className="empty">Nothing yet. When Atlas opens an app, sets a timer or runs a tool, it's listed here.</p>}
      {items && byDay(items).map((g) => (
        <section key={g.day} className="group" aria-label={g.day}>
          <h3 className="section-title">{g.day}</h3>
          <ul className="inset list history-list">
            {g.items.map((a) => (
              <li key={a.id} className="action-row">
                <span className={`dot ${a.ok ? "dot-ok" : "dot-bad"}`} aria-hidden />
                <span className="agent-main grow">
                  <span className="row">
                    <strong className="mono small">{a.tool}</strong>
                    <span className={`small nowrap ${a.ok ? "s-text-done" : "s-text-bad"}`}>{a.ok ? "Done" : "Failed"}</span>
                    <span className="spacer" />
                    {a.by && <span className="muted small nowrap">{a.by}</span>}
                    <span className="muted small nowrap">{time(a.at)}</span>
                  </span>
                  {a.result && <span className="small muted action-result">{a.result}</span>}
                </span>
              </li>
            ))}
          </ul>
        </section>
      ))}
      {items && items.length === limit && (
        <div className="row"><span className="spacer" /><button className="btn" onClick={() => setLimit(limit + 100)}>Show older</button><span className="spacer" /></div>
      )}
    </>
  );
}

/** Times you told Atlas it got something wrong, newest first, so you can see which commands to fix. */
function Corrections({ core, reset }: { core: CoreClient; reset: number }) {
  const [items, setItems] = useState<CorrectionItem[] | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try {
      const r = await core.request<{ items: CorrectionItem[] }>("corrections.list", { limit: 200 });
      setItems(r.items);
      setError("");
    } catch (e) {
      setError((e as Error).message || "Atlas didn't answer");
    }
  }, [core]);
  useLive(core, ["corrections.changed", "history.cleared"], load, [load, reset]);

  const remove = async (id: number) => {
    setItems((cur) => cur?.filter((c) => c.id !== id) ?? cur);
    try {
      await core.request("corrections.delete", { id });
    } catch (e) {
      setError((e as Error).message || "Atlas didn't answer");
      load();
    }
  };

  return (
    <>
      {error && <p className="small s-text-bad" role="alert">{error}</p>}
      {items === null && !error && <p className="empty">Loading…</p>}
      {items?.length === 0 && (
        <p className="empty">Nothing yet. When you say “no, that's wrong” or “not what I asked”, the request and Atlas's answer show up here.</p>
      )}
      {items && byDay(items).map((g) => (
        <section key={g.day} className="group" aria-label={g.day}>
          <h3 className="section-title">{g.day}</h3>
          <ul className="inset list history-list">
            {g.items.map((c) => (
              <li key={c.id} className="convo correction">
                <div className="convo-head">
                  <span className="convo-request">{c.request}</span>
                  <span className="convo-meta">
                    {c.tier_label && <span className={`tier-pill tier-${tierClass(c.tier)}`}>{c.tier_label}</span>}
                    <span className="muted small nowrap">{time(c.at)}</span>
                    <button className="icon-btn sm" aria-label={`Delete correction: ${c.correction}`} title="Delete"
                      onClick={() => remove(c.id)}>
                      <Trash2 size={13} />
                    </button>
                  </span>
                </div>
                <p className={`convo-reply ${c.reply ? "" : "muted"}`}>{c.reply || "No answer"}</p>
                <p className="small correction-said">You said: “{c.correction}”</p>
              </li>
            ))}
          </ul>
        </section>
      ))}
    </>
  );
}

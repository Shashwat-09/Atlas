/** The Settings window: a grouped sidebar with search on the left, the chosen page on the right.
 *
 * Which page opens: the page the shell was asked for (open_settings with a page, taken once through
 * settings_page_take), else the address's #page (or #page/anchor), else the last page used. When the window is
 * already open, the shell sends a "settings.page" event instead. */
import { Search, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ErrorBoundary } from "../island/ErrorBoundary";
import { useCore, type CoreClient } from "../lib/core";
import { invoke, listen } from "../lib/tauri";
import { GROUPS, MOVED, PAGES, pageById, searchRows, type PageId, type SearchRow } from "./registry";

const PAGE_KEY = "buddy.settings.page";

function savedPage(): PageId {
  try {
    const p = localStorage.getItem(PAGE_KEY) ?? "";
    return (pageById(p)?.id ?? MOVED[p]?.[0] ?? "general") as PageId;
  } catch {
    return "general";
  }
}

/** "connections", "brain/brain.backups" or an old id ("free-ai") -> [page, anchor]; null when it names nothing,
 *  including an address that isn't valid percent-encoding ("#%"), which would otherwise stop the window drawing. */
export function parseTarget(raw: string | null | undefined): [PageId, string] | null {
  let t: string;
  try {
    t = decodeURIComponent(String(raw ?? "")).replace(/^#/, "").trim();
  } catch {
    return null;
  }
  if (!t) return null;
  const [p, anchor = ""] = t.split("/");
  if (MOVED[p]) return [MOVED[p][0], anchor || MOVED[p][1]];
  const page = pageById(p);
  return page ? [page.id, anchor] : null;
}

const reduceMotion = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

/** Scrolls to a row once the page has drawn it (pages load some rows after asking the core), then highlights it
 *  and moves keyboard focus to its first control. */
function revealAnchor(root: HTMLElement, anchors: string[]): () => void {
  let tries = 0;
  let timer = 0;
  let flashed: Element | null = null;
  const tick = () => {
    const el = anchors.map((a) => a && root.querySelector(`[data-anchor="${CSS.escape(a)}"]`)).find(Boolean) as HTMLElement | undefined;
    if (!el && tries++ < 40) {
      timer = window.setTimeout(tick, 50);
      return;
    }
    if (!el) return;
    el.scrollIntoView({ block: "center", behavior: reduceMotion() ? "auto" : "smooth" });
    el.classList.remove("flash");
    void el.offsetWidth; // restart the highlight
    el.classList.add("flash");
    flashed = el;
    timer = window.setTimeout(() => el.classList.remove("flash"), 2200);
    // A row gets keyboard focus on its control; a whole group only scrolls into view.
    if (el.tagName !== "SECTION") el.querySelector<HTMLElement>("button:not(:disabled), input, select, textarea")?.focus({ preventScroll: true });
  };
  tick();
  return () => { clearTimeout(timer); flashed?.classList.remove("flash"); };
}

export function SettingsApp({ core }: { core: CoreClient }) {
  const connected = useCore(core, (s) => s.connected);
  const [page, setPageState] = useState<PageId>(() => parseTarget(location.hash)?.[0] ?? savedPage());
  const [anchor, setAnchor] = useState<{ ids: string[]; n: number } | null>(() => {
    const t = parseTarget(location.hash);
    return t?.[1] ? { ids: [t[1]], n: 0 } : null;
  });
  const content = useRef<HTMLElement>(null);
  const searchBox = useRef<HTMLInputElement>(null);
  const [scrolled, setScrolled] = useState(false);

  const go = useCallback((p: PageId, anchors: string[] = []) => {
    setPageState(p);
    try { localStorage.setItem(PAGE_KEY, p); } catch { /* remembered for this window only */ }
    const hash = `#${p}`;
    if (location.hash !== hash) history.replaceState(null, "", hash);
    setAnchor(anchors.some(Boolean) ? { ids: anchors, n: Date.now() } : null);
  }, []);

  // Asked for by the shell (the notch's "Open Settings" link, the tray), or the address.
  useEffect(() => {
    const open = (raw: string | null | undefined) => {
      const t = parseTarget(raw);
      if (t) go(t[0], [t[1]]);
    };
    invoke<string | null>("settings_page_take").then(open).catch(() => {});
    let off: (() => void) | undefined;
    let gone = false;
    listen<string>("settings.page", open).then((f) => (gone ? f() : (off = f)));
    const onHash = () => open(location.hash);
    window.addEventListener("hashchange", onHash);
    return () => { gone = true; off?.(); window.removeEventListener("hashchange", onHash); };
  }, [go]);

  useEffect(() => {
    if (!anchor && content.current) content.current.scrollTo({ top: 0 });
  }, [page, anchor]);
  useEffect(() => {
    if (!anchor || !content.current) return;
    return revealAnchor(content.current, anchor.ids);
  }, [page, anchor]);

  // ------------------------------------------------ search
  const [q, setQ] = useState("");
  const [active, setActive] = useState(0);
  const results = useMemo(() => searchRows(q), [q]);
  useEffect(() => setActive(0), [q]);
  const pick = (r: SearchRow) => {
    setQ("");
    go(r.page, [r.anchor, r.groupAnchor ?? ""]);
  };
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "f") {
        e.preventDefault();
        searchBox.current?.focus();
        searchBox.current?.select();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  const onSearchKey = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") { setQ(""); return; }
    if (!results.length) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      setActive((i) => (i + (e.key === "ArrowDown" ? 1 : results.length - 1)) % results.length);
    } else if (e.key === "Enter") {
      e.preventDefault();
      pick(results[active]);
    }
  };

  // Up and down arrows move through the sidebar, as in a system list.
  const onNavKey = (e: React.KeyboardEvent) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    const i = PAGES.findIndex((p) => p.id === page);
    const next = PAGES[(i + (e.key === "ArrowDown" ? 1 : PAGES.length - 1)) % PAGES.length];
    go(next.id);
    document.getElementById(`nav-${next.id}`)?.focus();
  };

  const current = pageById(page)!;
  const { Page } = current;
  const searching = q.trim().length > 0;
  return (
    <div className="settings-app">
      <aside className="sidebar">
        <div className="sidebar-brand">
          <span className="brand-mark" aria-hidden><span /><span /></span>
          <span className="brand-text">
            <strong>Atlas</strong>
            <span className="brand-status small">
              <span className={`dot ${connected ? "dot-ok" : "dot-warn"}`} aria-hidden />
              {connected ? "Running" : "Connecting…"}
            </span>
          </span>
        </div>
        <div className="side-search" role="search">
          <Search size={14} className="muted" aria-hidden />
          <input ref={searchBox} className="field bare" type="search" placeholder="Search settings" value={q}
            onChange={(e) => setQ(e.target.value)} onKeyDown={onSearchKey} aria-label="Search settings"
            role="combobox" aria-expanded={searching} aria-controls="search-results" aria-autocomplete="list"
            aria-activedescendant={searching && results.length ? `result-${active}` : undefined} />
          {q && (
            <button className="icon-btn clear" aria-label="Clear search" onClick={() => { setQ(""); searchBox.current?.focus(); }}>
              <X size={14} />
            </button>
          )}
        </div>
        {searching ? (
          <div className="search-results">
            {results.length === 0 ? (
              <p className="small muted no-results" role="status">No settings match “{q.trim()}”.</p>
            ) : (
              <ul id="search-results" role="listbox" aria-label="Settings found" className="nav-list">
                {results.map((r, i) => (
                  <li key={r.anchor + r.label} id={`result-${i}`} role="option" aria-selected={i === active}
                    className={`result ${i === active ? "on" : ""}`} onMouseDown={(e) => e.preventDefault()}
                    onMouseEnter={() => setActive(i)} onClick={() => pick(r)}>
                    <span className="result-label">{r.label}</span>
                    <span className="result-path small muted">{pageById(r.page)?.label} › {r.group}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        ) : (
          <nav aria-label="Settings pages" onKeyDown={onNavKey} className="side-nav">
            {GROUPS.map((g) => (
              <div key={g.title} className="nav-group">
                <h2 className="nav-group-title" id={`navg-${g.title}`}>{g.title}</h2>
                <ul className="nav-list" aria-labelledby={`navg-${g.title}`}>
                  {g.pages.map((p) => (
                    <li key={p.id}>
                      <button id={`nav-${p.id}`} aria-current={page === p.id ? "page" : undefined} tabIndex={page === p.id ? 0 : -1}
                        className={`nav-item ${page === p.id ? "on" : ""}`} onClick={() => go(p.id)}>
                        <p.icon size={16} strokeWidth={1.9} className="nav-icon" aria-hidden />
                        <span className="truncate">{p.label}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </nav>
        )}
      </aside>
      <main className="content" ref={content} id="settings-page" aria-labelledby="page-title"
        onScroll={(e) => setScrolled((e.currentTarget as HTMLElement).scrollTop > 4)}>
        <header className={`content-head ${scrolled ? "scrolled" : ""}`}>
          <div className="column">
            <h1 id="page-title">{current.label}</h1>
            <p className="subtitle">{current.subtitle}</p>
          </div>
        </header>
        <div className="column content-body">
          {!connected && (
            <p className="banner small" role="status">
              Atlas isn't connected, so changes can't be saved yet. This window reconnects on its own.
            </p>
          )}
          <ErrorBoundary resetKey={page}>
            <Page key={page} core={core} />
          </ErrorBoundary>
        </div>
      </main>
    </div>
  );
}

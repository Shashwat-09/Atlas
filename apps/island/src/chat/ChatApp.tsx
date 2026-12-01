/**
 * Atlas Chat: the desktop chat window. Sidebar (New chat, search, conversations by day, right-click Rename / Pin /
 * Delete with Undo), a title row, the thread and the composer. Below 760 px the sidebar folds behind a button in
 * the title row. Follows the system's light or dark look; solid surfaces only.
 */
import { Menu, MoreHorizontal, Pin, PinOff, Search, SquarePen, Telescope, Trash2, Pencil, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent as RKeyboardEvent, type MouseEvent as RMouseEvent } from "react";
import { useCore, type CoreClient } from "../lib/core";
import { invoke, listen } from "../lib/tauri";
import { Eyes } from "../island/Eyes";
import {
  ChatStore, Composer, ConfirmInline, EmptyState, groupConvs, NEW_KEY, plainText, shortWhen, Thread, useChat,
  type ChatMsg, type ComposerHandle, type ConvItem, type ResearchInfo, type ThreadActions,
} from "../lib/chat";

const COMPACT_W = 760;

type MenuAt = { conv: ConvItem; x: number; y: number } | null;
type Toast = { text: string; action?: { label: string; run: () => void }; key: number } | null;

function useWide() {
  const [wide, setWide] = useState(() => window.innerWidth >= COMPACT_W);
  useEffect(() => {
    const on = () => setWide(window.innerWidth >= COMPACT_W);
    window.addEventListener("resize", on);
    return () => window.removeEventListener("resize", on);
  }, []);
  return wide;
}

export function ChatApp({ core, store }: { core: CoreClient; store: ChatStore }) {
  const connected = useCore(core, (s) => s.connected);
  const listening = useCore(core, (s) => s.voice.state === "listening");
  const confirms = useCore(core, (s) => s.confirms);
  const current = useChat(store, (s) => s.current);
  const threads = useChat(store, (s) => s.threads);
  const jobsAll = useChat(store, (s) => s.jobs);
  const convs = useChat(store, (s) => s.convs);
  const thread = threads[current ?? NEW_KEY] ?? { conv: current, title: "", items: [], more: false, loading: true };
  const jobs = useMemo(() => Object.values(jobsAll).filter((j) => current && j.conv === current
    && (j.state === "queued" || j.state === "running")), [jobsAll, current]);
  const item = convs.find((c) => c.conv === current);
  const title = current ? (item?.title || thread.title || "Chat") : "New chat";
  const working = thread.items.some((m) => m.role === "assistant" && m.status === "working");

  const wide = useWide();
  const [drawer, setDrawer] = useState(false);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [toast, setToast] = useState<Toast>(null);
  const composer = useRef<ComposerHandle>(null);
  const search = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!toast) return;
    const t = window.setTimeout(() => setToast(null), toast.action ? 6000 : 3500);
    return () => clearTimeout(t);
  }, [toast]);
  const say = useCallback((text: string, action?: { label: string; run: () => void }) => setToast({ text, action, key: Date.now() }), []);

  useEffect(() => { document.title = current ? `${title} · Atlas Chat` : "Atlas Chat"; }, [current, title]);

  const openConv = useCallback((conv: string | null) => {
    store.open(conv);
    setDrawer(false);
    requestAnimationFrame(() => composer.current?.focus());
  }, [store]);

  // Opened at a conversation: by the shell ("Continue in chat", a research notice), or ?conv= in a browser preview.
  useEffect(() => {
    const fromUrl = new URLSearchParams(location.search).get("conv");
    if (fromUrl) openConv(fromUrl);
    invoke<string | null>("chat_take_pending").then((c) => { if (c) openConv(c); }).catch(() => {});
    const off = listen<string | null>("chat_open", (c) => { if (c) openConv(c); else requestAnimationFrame(() => composer.current?.focus()); });
    return () => { off.then((f) => f()); };
  }, [openConv]);

  const newChat = useCallback(() => {
    store.newChat();
    setDrawer(false);
    requestAnimationFrame(() => composer.current?.focus());
  }, [store]);

  // Ctrl+N new chat, Ctrl+F search. Esc closes the folded sidebar (it never closes the window).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const k = e.key.toLowerCase();
      if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && k === "n") {
        e.preventDefault();
        newChat();
      } else if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && k === "f") {
        e.preventDefault();
        if (!wide) setDrawer(true);
        requestAnimationFrame(() => { search.current?.focus(); search.current?.select(); });
      } else if (e.key === "Escape" && drawer) {
        setDrawer(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [newChat, wide, drawer]);

  // ---- actions on a conversation (sidebar menu, the title row's menu)
  const remove = async (c: ConvItem) => {
    const err = await store.remove(c.conv);
    if (err) return say(err);
    say(`Deleted “${c.title}”`, { label: "Undo", run: async () => {
      const e2 = await store.restore(c.conv);
      if (e2) say(e2);
    } });
  };
  const togglePin = async (c: ConvItem) => {
    const err = await store.pin(c.conv, !c.pinned);
    if (err) say(err);
  };
  const [renaming, setRenaming] = useState<string | null>(null);

  const actions: ThreadActions = {
    openLink: async (url) => {
      try {
        const r = await core.request<{ error?: string }>("source.open", { url });
        if (r?.error) {
          // The core opens only links it gave as sources; anything else is copied for the owner to open.
          await navigator.clipboard?.writeText(url).catch(() => {});
          say("Atlas opens only its own sources, so the link was copied.");
        }
      } catch (e) {
        say((e as Error).message);
      }
    },
    retry: (m) => store.retry(current, m),
    discard: (m) => store.discard(current, m),
    readAloud: async (m: ChatMsg) => {
      try {
        const r = await core.request<{ ok?: boolean; error?: string }>("voice.say_text", { text: plainText(m.content) });
        if (r?.error) say(r.error);
      } catch (e) {
        say((e as Error).message);
      }
    },
    stopResearch: (id) => store.stopResearch(id),
    openFile: async (r: ResearchInfo) => {
      try {
        const res = await core.request<{ error?: string }>("research.open", { id: r.id });
        if (res?.error) say(res.error);
      } catch (e) {
        say((e as Error).message);
      }
    },
    stop: () => store.stop(),
  };

  const draftKey = current ?? NEW_KEY;
  const note = !connected ? "Atlas isn't connected. What you send waits until it is." : undefined;
  const showConfirms = confirms.length > 0 && (working || jobs.length > 0);

  const sidebar = (
    <Sidebar store={store} current={current} onOpen={openConv} onNew={newChat} searchRef={search}
      connected={connected} renaming={renaming} setRenaming={setRenaming}
      onRename={async (c, t) => { const e = await store.rename(c.conv, t); if (e) say(e); }}
      onPin={togglePin} onDelete={remove} onClose={wide ? undefined : () => setDrawer(false)} />
  );

  return (
    <div className={`chat-app ${wide ? "is-wide" : "is-compact"}`}>
      {wide ? sidebar : drawer && (
        <>
          <div className="drawer-scrim" onClick={() => setDrawer(false)} aria-hidden />
          <div className="drawer" role="dialog" aria-label="Chats" aria-modal="true">{sidebar}</div>
        </>
      )}
      <main className="chat-main" aria-label={title}>
        <header className="chat-titlebar">
          {!wide && (
            <button type="button" className="icon-button" aria-label="Show chats" title="Chats" onClick={() => setDrawer(true)}>
              <Menu size={18} aria-hidden />
            </button>
          )}
          <h1 className="chat-title" title={title}>{title}</h1>
          {item?.research && <span className="badge-research"><Telescope size={12} aria-hidden /> Research</span>}
          <span className="titlebar-spacer" />
          {!connected && <span className="conn-state" role="status"><span className="conn-dot" aria-hidden /> Connecting…</span>}
          {!wide && (
            <button type="button" className="icon-button" aria-label="New chat" title="New chat (Ctrl+N)" onClick={newChat}>
              <SquarePen size={17} aria-hidden />
            </button>
          )}
          {item && <ConvMenuButton c={item} onRename={() => { setRenaming(item.conv); if (!wide) setDrawer(true); }}
            onPin={() => togglePin(item)} onDelete={() => remove(item)} />}
        </header>
        <Thread
          thread={thread}
          jobs={jobs}
          actions={actions}
          onLoadOlder={current ? () => store.loadOlder(current) : undefined}
          empty={!current ? <EmptyState onPick={(t) => store.send(t)} mood={connected ? "idle" : "offline"} /> : undefined}
          footer={showConfirms ? (
            <div className="chat-confirms">
              {confirms.map((c) => (
                <ConfirmInline key={c.id} c={c} onAnswer={(choice) => core.send("confirm.answer", { id: c.id, choice })} />
              ))}
            </div>
          ) : undefined}
        />
        <Composer
          ref={composer}
          value={drafts[draftKey] ?? ""}
          onChange={(t) => setDrafts((d) => ({ ...d, [draftKey]: t }))}
          onSend={(t, mode) => store.send(t, mode)}
          busy={working}
          onStop={() => store.stop()}
          onMicDown={() => core.send("voice.ptt", { down: true })}
          onMicUp={() => core.send("voice.ptt", { down: false })}
          listening={listening}
          note={note}
        />
      </main>
      {toast && (
        <div className="chat-toast" role="status" key={toast.key}>
          <span>{toast.text}</span>
          {toast.action && (
            <button type="button" className="toast-btn" onClick={() => { toast.action!.run(); setToast(null); }}>{toast.action.label}</button>
          )}
          <button type="button" className="toast-close" aria-label="Dismiss" onClick={() => setToast(null)}><X size={14} aria-hidden /></button>
        </div>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ sidebar

function Sidebar({ store, current, onOpen, onNew, searchRef, connected, renaming, setRenaming, onRename, onPin, onDelete, onClose }: {
  store: ChatStore; current: string | null; onOpen: (c: string) => void; onNew: () => void;
  searchRef: React.RefObject<HTMLInputElement>; connected: boolean;
  renaming: string | null; setRenaming: (c: string | null) => void;
  onRename: (c: ConvItem, title: string) => void; onPin: (c: ConvItem) => void; onDelete: (c: ConvItem) => void;
  onClose?: () => void;
}) {
  const convs = useChat(store, (s) => s.convs);
  const loaded = useChat(store, (s) => s.convsLoaded);
  const more = useChat(store, (s) => s.convsMore);
  const error = useChat(store, (s) => s.convsError);
  const query = useChat(store, (s) => s.query);
  const results = useChat(store, (s) => s.results);
  const [menu, setMenu] = useState<MenuAt>(null);
  const groups = useMemo(() => (results ? [{ group: "Results" as const, items: results }] : groupConvs(convs)), [convs, results]);

  const openMenu = (c: ConvItem, x: number, y: number) => setMenu({ conv: c, x, y });

  return (
    <nav className="chat-sidebar" aria-label="Chats">
      <div className="side-head">
        <span className="side-mark"><Eyes mood={connected ? "idle" : "offline"} size={0.8} decorative /></span>
        <span className="side-name">Atlas</span>
        <span className="titlebar-spacer" />
        <button type="button" className="icon-button" aria-label="New chat" title="New chat (Ctrl+N)" onClick={onNew}>
          <SquarePen size={17} aria-hidden />
        </button>
        {onClose && (
          <button type="button" className="icon-button" aria-label="Close chats" title="Close" onClick={onClose}>
            <X size={17} aria-hidden />
          </button>
        )}
      </div>
      <label className="side-search">
        <Search size={14} aria-hidden />
        <input ref={searchRef} type="search" placeholder="Search chats" aria-label="Search chats (Ctrl+F)" value={query}
          onChange={(e) => store.search(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Escape" && query) { e.stopPropagation(); store.search(""); } }} />
      </label>
      <div className="side-list">
        {!loaded && connected && <p className="side-note">Loading…</p>}
        {!connected && !convs.length && <p className="side-note">Your chats show here once Atlas is connected.</p>}
        {error && <p className="side-note" role="alert">{error}</p>}
        {results && !results.length && <p className="side-note">No chats match “{query}”.</p>}
        {loaded && !results && !convs.length && !error && <p className="side-note">No chats yet.</p>}
        {groups.map((g) => (
          <section key={g.group} className="side-group" aria-label={g.group}>
            <h2 className="side-group-title">{g.group}</h2>
            <ul>
              {g.items.map((c) => (
                <li key={c.conv}>
                  {renaming === c.conv ? (
                    <RenameField c={c} onDone={(t) => { setRenaming(null); if (t && t !== c.title) onRename(c, t); }} />
                  ) : (
                    <ConvRow c={c} on={c.conv === current} onOpen={() => onOpen(c.conv)}
                      onMenu={(x, y) => openMenu(c, x, y)} />
                  )}
                </li>
              ))}
            </ul>
          </section>
        ))}
        {more && !results && (
          <button type="button" className="side-more" onClick={() => store.loadConversations(true)}>Show older chats</button>
        )}
      </div>
      {menu && (
        <ContextMenu at={menu} onClose={() => setMenu(null)}
          onRename={() => setRenaming(menu.conv.conv)} onPin={() => onPin(menu.conv)} onDelete={() => onDelete(menu.conv)} />
      )}
    </nav>
  );
}

function ConvRow({ c, on, onOpen, onMenu }: { c: ConvItem; on: boolean; onOpen: () => void; onMenu: (x: number, y: number) => void }) {
  const ref = useRef<HTMLButtonElement>(null);
  const onContext = (e: RMouseEvent) => {
    e.preventDefault();
    onMenu(e.clientX, e.clientY);
  };
  const onKey = (e: RKeyboardEvent) => {
    // The menu key, or Shift+F10, opens the same menu from the keyboard.
    if (e.key === "ContextMenu" || (e.shiftKey && e.key === "F10")) {
      e.preventDefault();
      const r = ref.current!.getBoundingClientRect();
      onMenu(r.left + 24, r.bottom - 4);
    }
  };
  return (
    <button ref={ref} type="button" className={`conv-row ${on ? "on" : ""}`} aria-current={on ? "page" : undefined}
      onClick={onOpen} onContextMenu={onContext} onKeyDown={onKey} title={c.preview || c.title}>
      <span className="conv-line">
        <span className="conv-title">{c.title}</span>
        <span className="conv-time">{shortWhen(c.last_at || c.updated_at)}</span>
      </span>
      {(c.research || c.pinned) && (
        <span className="conv-badges">
          {c.pinned && <span className="conv-badge"><Pin size={11} aria-hidden /> Pinned</span>}
          {c.research && <span className="conv-badge is-research"><Telescope size={11} aria-hidden /> Research</span>}
        </span>
      )}
    </button>
  );
}

function RenameField({ c, onDone }: { c: ConvItem; onDone: (t: string | null) => void }) {
  const [t, setT] = useState(c.title);
  const done = useRef(false);
  const finish = (v: string | null) => {
    if (done.current) return;
    done.current = true;
    onDone(v === null ? null : v.trim());
  };
  return (
    <input className="conv-rename" autoFocus value={t} aria-label={`Rename “${c.title}”`} maxLength={80}
      onFocus={(e) => e.currentTarget.select()}
      onChange={(e) => setT(e.target.value)}
      onKeyDown={(e) => {
        if (e.key === "Enter") finish(t);
        else if (e.key === "Escape") { e.stopPropagation(); finish(null); }
      }}
      onBlur={() => finish(t)} />
  );
}

function ContextMenu({ at, onClose, onRename, onPin, onDelete }: {
  at: NonNullable<MenuAt>; onClose: () => void; onRename: () => void; onPin: () => void; onDelete: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState({ x: at.x, y: at.y });
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    // Keep it on screen, and put the keyboard in it; focus goes back where it was when the menu closes.
    const back = document.activeElement as HTMLElement | null;
    const r = el.getBoundingClientRect();
    setPos({ x: Math.max(8, Math.min(at.x, window.innerWidth - r.width - 8)), y: Math.max(8, Math.min(at.y, window.innerHeight - r.height - 8)) });
    el.querySelector<HTMLButtonElement>("button")?.focus();
    const close = () => closeRef.current();
    const away = (e: Event) => { if (!el.contains(e.target as Node)) close(); };
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") { e.stopPropagation(); close(); back?.focus?.(); }
      else if (e.key === "Tab") { e.preventDefault(); }
    };
    window.addEventListener("pointerdown", away, true);
    window.addEventListener("keydown", key, true);
    window.addEventListener("blur", close);
    return () => {
      window.removeEventListener("pointerdown", away, true);
      window.removeEventListener("keydown", key, true);
      window.removeEventListener("blur", close);
    };
  }, [at]);
  const onKey = (e: RKeyboardEvent) => {
    const items = [...(ref.current?.querySelectorAll<HTMLButtonElement>("button") ?? [])];
    const i = items.indexOf(document.activeElement as HTMLButtonElement);
    if (e.key === "ArrowDown") { e.preventDefault(); items[(i + 1) % items.length]?.focus(); }
    if (e.key === "ArrowUp") { e.preventDefault(); items[(i - 1 + items.length) % items.length]?.focus(); }
  };
  const run = (f: () => void) => () => { onClose(); f(); };
  return (
    <div ref={ref} className="ctx-menu" role="menu" aria-label={`“${at.conv.title}”`} style={{ left: pos.x, top: pos.y }} onKeyDown={onKey}>
      <button type="button" role="menuitem" onClick={run(onRename)}><Pencil size={14} aria-hidden /> Rename</button>
      <button type="button" role="menuitem" onClick={run(onPin)}>
        {at.conv.pinned ? <PinOff size={14} aria-hidden /> : <Pin size={14} aria-hidden />} {at.conv.pinned ? "Unpin" : "Pin"}
      </button>
      <div className="ctx-sep" role="separator" />
      <button type="button" role="menuitem" className="is-bad" onClick={run(onDelete)}><Trash2 size={14} aria-hidden /> Delete</button>
    </div>
  );
}

function ConvMenuButton({ c, onRename, onPin, onDelete }: { c: ConvItem; onRename: () => void; onPin: () => void; onDelete: () => void }) {
  const [at, setAt] = useState<MenuAt>(null);
  return (
    <>
      <button type="button" className="icon-button" aria-label="Chat options" aria-haspopup="menu" aria-expanded={!!at} title="More"
        onClick={(e) => {
          const r = e.currentTarget.getBoundingClientRect();
          setAt(at ? null : { conv: c, x: r.right - 180, y: r.bottom + 4 });
        }}>
        <MoreHorizontal size={18} aria-hidden />
      </button>
      {at && <ContextMenu at={at} onClose={() => setAt(null)} onRename={onRename} onPin={onPin} onDelete={onDelete} />}
    </>
  );
}

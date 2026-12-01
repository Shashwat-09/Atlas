/**
 * Atlas on the phone, dark only. A tab bar for the five places you need away from the laptop (HIG tab-bars.md: tabs
 * navigate, they don't act), Atlas's eyes in the header as the signature (they scan while Atlas works), and Stop
 * there while it works. The tab bar is an opaque strip and steps aside while you type.
 */
import { Bell, Bot, Check, ClipboardList, Laptop, MessageCircle, MessagesSquare, Square, SquarePen, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { useCore, type CoreClient, type Notice } from "../lib/core";
import { useChat, type ChatStore } from "../lib/chat";
import { Eyes } from "../island/Eyes";
import { AtlasTab, ChatsSheet, useChatView } from "./AtlasTab";
import { AgentsTab, ClipTab, LaptopTab, NotesTab } from "./Tabs";
import { useViewport } from "./viewport";

export type PTab = "buddy" | "agents" | "notes" | "clipboard" | "laptop";
export const TABS: PTab[] = ["buddy", "agents", "notes", "clipboard", "laptop"];

const TITLES: Record<PTab, string> = { buddy: "Atlas", agents: "Agents", notes: "Notes", clipboard: "Clipboard", laptop: "Laptop" };

export function Phone({ core, store, initialTab = "buddy", onSignOut }: {
  core: CoreClient; store: ChatStore; initialTab?: PTab; onSignOut: () => Promise<string>;
}) {
  const [tab, setTab] = useState<PTab>(initialTab);
  const [chats, setChats] = useState(false);
  const closeChats = useCallback(() => setChats(false), []);
  const connected = useCore(core, (s) => s.connected);
  const waiting = useCore(core, (s) => s.permissions.length + s.confirms.length);
  const firstAsk = useCore(core, (s) => s.permissions[0]?.summary ?? s.confirms[0]?.title ?? "");
  const voiceBusy = useCore(core, (s) => s.phase === "thinking" || ["thinking", "speaking"].includes(s.voice.state));
  const researching = useChat(store, (s) => Object.values(s.jobs).some((j) => j.state === "queued" || j.state === "running"));
  const { title: convTitle, working } = useChatView(store);
  const { typing } = useViewport();
  const busy = working || voiceBusy;

  // A tapped notification opens its screen. The laptop only sends notifications while this app is out of sight.
  useEffect(() => {
    const onMsg = (e: MessageEvent) => {
      if (e.data?.type === "open-tab" && TABS.includes(e.data.tab)) setTab(e.data.tab);
    };
    navigator.serviceWorker?.addEventListener("message", onMsg);
    return () => navigator.serviceWorker?.removeEventListener("message", onMsg);
  }, []);

  // On screen or not, said on every change, again on every (re)connect, and every 30 s while on screen: the laptop
  // treats an app that hasn't said so lately as closed, and notifies it. Back on screen or back online, connect again
  // at once instead of waiting out the backoff.
  useEffect(() => {
    const visible = () => core.send("phone.visible", { visible: document.visibilityState === "visible" });
    const wake = () => {
      if (document.visibilityState === "visible") core.kick();
      visible();
    };
    document.addEventListener("visibilitychange", wake);
    window.addEventListener("online", wake);
    const offHello = core.onEvent((e) => { if (e.type === "hello") visible(); });
    const beat = window.setInterval(() => { if (document.visibilityState === "visible") visible(); }, 30_000);
    return () => {
      document.removeEventListener("visibilitychange", wake);
      window.removeEventListener("online", wake);
      offHello();
      window.clearInterval(beat);
    };
  }, [core]);

  const stop = () => {
    store.stop();
    core.stopped();
  };

  const openNotice = (n: Notice) => {
    core.dismissNotice(n.id);
    if (n.conv) {
      store.open(n.conv);
      setTab("buddy");
    } else if (n.kind === "agent_done" || n.kind === "agent" || n.session_id) setTab("agents");
    else if (n.kind === "timer" || n.kind === "todo" || n.kind === "event") setTab("notes");
  };

  const mood = !connected ? "offline" : busy || researching ? "thinking" : waiting ? "alert" : "idle";
  const onAtlas = tab === "buddy";

  return (
    <div className={typing ? "app typing" : "app"}>
      <header className="top">
        <span className="top-eyes" role="img" aria-label={!connected ? "Atlas: not connected" : busy ? "Atlas is working" : "Atlas"}>
          <Eyes mood={mood} size={1.15} decorative />
        </span>
        <div className="top-titles">
          <h1>{TITLES[tab]}</h1>
          {onAtlas && convTitle && <p className="top-sub">{convTitle}</p>}
          {!connected && <p className="top-sub conn" role="status">Connecting…</p>}
        </div>
        {busy && (
          <button type="button" className="stop-btn" onClick={stop} aria-label="Stop Atlas">
            <Square size={11} fill="currentColor" strokeWidth={0} aria-hidden />Stop
          </button>
        )}
        {onAtlas && (
          <>
            <button type="button" className="icon-btn" aria-label="Chats" onClick={() => setChats(true)}>
              <MessagesSquare size={22} aria-hidden />
            </button>
            <button type="button" className="icon-btn" aria-label="New chat" onClick={() => store.newChat()}>
              <SquarePen size={21} aria-hidden />
            </button>
          </>
        )}
      </header>
      <Notices core={core} onOpen={openNotice} />
      {waiting > 0 && tab !== "agents" && (
        <button type="button" className="attention" onClick={() => setTab("agents")}>
          <span className="attention-dot" aria-hidden />
          <strong>{waiting === 1 ? "1 request" : `${waiting} requests`}</strong>
          <span className="clamp1">{firstAsk || "needs your answer"}</span>
        </button>
      )}
      <main className={`content ${onAtlas ? "is-chat" : ""}`}>
        {/* Kept mounted: the thread's scroll and the drafts survive a look at another tab. */}
        <AtlasTab core={core} store={store} hidden={!onAtlas} />
        {tab === "agents" && <AgentsTab core={core} />}
        {tab === "notes" && <NotesTab core={core} />}
        {tab === "clipboard" && <ClipTab core={core} />}
        {tab === "laptop" && <LaptopTab core={core} onSignOut={onSignOut} />}
      </main>
      <nav className="tabbar" role="tablist" aria-label="Atlas">
        {([
          ["buddy", MessageCircle], ["agents", Bot], ["notes", Check], ["clipboard", ClipboardList], ["laptop", Laptop],
        ] as const).map(([id, Icon]) => (
          <button key={id} type="button" role="tab" aria-selected={tab === id} className={tab === id ? "on" : ""}
            onClick={() => setTab(id)}>
            <span className="tab-icon">
              <Icon size={24} strokeWidth={tab === id ? 2.3 : 1.7} aria-hidden />
              {id === "agents" && waiting > 0 && <span className="badge" aria-label={`${waiting} waiting`}>{waiting}</span>}
            </span>
            <span>{TITLES[id]}</span>
          </button>
        ))}
      </nav>
      {chats && <ChatsSheet store={store} onClose={closeChats} />}
    </div>
  );
}

/** In-app notices (timer done, agent finished, research ready): push is off while the app is open, so they show
 * here as a banner. The newest shows; tap opens its place, X dismisses; each goes by itself after 12 s. */
function Notices({ core, onOpen }: { core: CoreClient; onOpen: (n: Notice) => void }) {
  const notices = useCore(core, (s) => s.notices);
  const n = notices[notices.length - 1];
  useEffect(() => {
    if (!n) return;
    const t = window.setTimeout(() => core.dismissNotice(n.id), 12_000);
    return () => clearTimeout(t);
  }, [n, core]);
  if (!n) return null;
  return (
    <div className="notice" role="status" aria-live="polite">
      <button type="button" className="notice-main" onClick={() => onOpen(n)}>
        <Bell size={18} aria-hidden className="notice-icon" />
        <span className="li-main">
          <strong className="clamp1">{n.title}</strong>
          {n.body && <span className="sub clamp1">{n.body}</span>}
        </span>
        {notices.length > 1 && <span className="notice-more">+{notices.length - 1}</span>}
      </button>
      <button type="button" className="icon-btn" aria-label="Dismiss" onClick={() => core.dismissNotice(n.id)}>
        <X size={18} aria-hidden />
      </button>
    </div>
  );
}

/**
 * The Atlas tab: the same chat as the desktop window (src/lib/chat: ChatStore, Thread, Composer, EmptyState),
 * with the history from the laptop, a conversation switcher sheet and New chat in the header, streaming answers,
 * the step line, research cards and sources in 44 px rows. Typed requests go as chat.send into the open chat;
 * the mic records here, the laptop turns it into words (/api/voice?only=text), and those words are sent like typed
 * ones, so a spoken request lands in the same conversation.
 *
 * Laptop-only bits are left out: Open file (reports live on the laptop), Read aloud, rename, pin and delete.
 */
import { Check, Search, SquarePen, Telescope, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useCore, type CoreClient } from "../lib/core";
import {
  Composer, ConfirmInline, EmptyState, groupConvs, NEW_KEY, shortWhen, Thread, useChat, type ChatStore, type ComposerHandle,
  type ConvItem, type ThreadActions, type ThreadData,
} from "../lib/chat";

const PHONE_EXAMPLES = [
  "Open YouTube on the laptop",
  "Research the best laptops under 80,000",
  "What's on today?",
  "Remind me in 10 minutes to stretch",
];

/** A recording longer than this stops by itself and is sent. */
const MAX_RECORDING_MS = 60_000;

export function useChatView(store: ChatStore) {
  const current = useChat(store, (s) => s.current);
  const threads = useChat(store, (s) => s.threads);
  const jobsAll = useChat(store, (s) => s.jobs);
  const convs = useChat(store, (s) => s.convs);
  const thread: ThreadData = threads[current ?? NEW_KEY] ?? { conv: current, title: "", items: [], more: false, loading: true };
  const jobs = useMemo(() => Object.values(jobsAll).filter((j) => current && j.conv === current
    && (j.state === "queued" || j.state === "running")), [jobsAll, current]);
  const item = convs.find((c) => c.conv === current);
  const title = current ? (item?.title || thread.title || "Chat") : "";
  const working = thread.items.some((m) => m.role === "assistant" && m.status === "working");
  return { current, thread, jobs, item, title, working };
}

export function AtlasTab({ core, store, hidden }: { core: CoreClient; store: ChatStore; hidden: boolean }) {
  const connected = useCore(core, (s) => s.connected);
  const confirms = useCore(core, (s) => s.confirms);
  const { current, thread, jobs, working } = useChatView(store);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [toast, setToast] = useState("");
  const composer = useRef<ComposerHandle>(null);
  const mic = useUploadMic((words) => store.send(words), setToast);

  useEffect(() => {
    if (!toast) return;
    const t = window.setTimeout(() => setToast(""), 4000);
    return () => clearTimeout(t);
  }, [toast]);

  const actions: ThreadActions = {
    // The phone opens links itself: a source should open here, not on the laptop.
    openLink: (url) => {
      if (!/^https?:\/\//i.test(url)) return;
      window.open(url, "_blank", "noopener,noreferrer");
    },
    retry: (m) => store.retry(current, m),
    discard: (m) => store.discard(current, m),
    stopResearch: (id) => store.stopResearch(id),
    // No stop here: Stop is in the header while Atlas works (one Stop, always in the same place).
    copy: async (text) => {
      try {
        await navigator.clipboard.writeText(text);
      } catch {
        setToast("Couldn't copy on this phone.");
        throw new Error("no clipboard");
      }
    },
  };

  const draftKey = current ?? NEW_KEY;
  const note = mic.recording ? `Listening… ${mic.elapsed}. Let go to send.`
    : mic.reading ? "Reading what you said…"
    : toast || (!connected ? "Not connected. What you send waits until the laptop is back." : undefined);
  const showConfirms = confirms.length > 0 && (working || jobs.length > 0);

  return (
    <section className="atlas-tab" hidden={hidden} aria-label="Atlas">
      <Thread
        className="phone-thread"
        thread={thread}
        jobs={jobs}
        actions={actions}
        onLoadOlder={current ? () => store.loadOlder(current) : undefined}
        empty={!current ? (
          <EmptyState onPick={(t) => store.send(t)} mood={connected ? "idle" : "offline"} examples={PHONE_EXAMPLES} />
        ) : undefined}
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
        className="phone-composer"
        placeholder="Message Atlas"
        maxHeight={140}
        value={drafts[draftKey] ?? ""}
        onChange={(t) => setDrafts((d) => ({ ...d, [draftKey]: t }))}
        onSend={(t, mode) => store.send(t, mode)}
        onMicDown={mic.down}
        onMicUp={mic.up}
        listening={mic.recording}
        note={note}
      />
    </section>
  );
}

// ------------------------------------------------------------------ the mic: hold to talk, words into the chat

function useUploadMic(onWords: (text: string) => void, onError: (message: string) => void) {
  const [startedAt, setStartedAt] = useState<number | null>(null);
  const [reading, setReading] = useState(false);
  const [, tick] = useState(0);
  const live = useRef<{ want: boolean; rec?: MediaRecorder; timer?: number }>({ want: false });
  const words = useRef(onWords);
  words.current = onWords;
  const fail = useRef(onError);
  fail.current = onError;

  useEffect(() => {
    if (startedAt === null) return;
    const t = window.setInterval(() => tick((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, [startedAt]);

  const upload = useCallback(async (blob: Blob) => {
    setReading(true);
    try {
      const res = await fetch("/api/voice?only=text", { method: "POST", body: blob, credentials: "same-origin",
        headers: { "Content-Type": blob.type || "audio/mp4" } });
      if (res.status === 401) fail.current("Sign in again to talk to Atlas.");
      else if (res.status === 413) fail.current("That was too long. Keep it under a minute.");
      else if (!res.ok) fail.current("Atlas couldn't hear that. Try again.");
      else {
        const text = String((await res.json())?.text ?? "").trim();
        if (text) words.current(text);
        else fail.current("Atlas didn't catch any words. Try again.");
      }
    } catch {
      fail.current("Can't reach your laptop. Try again.");
    } finally {
      setReading(false);
    }
  }, []);

  const up = useCallback(() => {
    const l = live.current;
    l.want = false;
    window.clearTimeout(l.timer);
    const rec = l.rec;
    l.rec = undefined;
    if (rec && rec.state !== "inactive") rec.stop();
    setStartedAt(null);
  }, []);

  const down = useCallback(async () => {
    const l = live.current;
    if (l.want || l.rec) return;
    l.want = true;
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      l.want = false;
      fail.current(window.isSecureContext ? "This browser can't record. Type instead." : "The microphone needs the https link.");
      return;
    }
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      l.want = false;
      fail.current("Allow the microphone for Atlas, then hold the mic again.");
      return;
    }
    // Let go before the mic was ready (the permission prompt took the touch): nothing to send.
    if (!l.want) {
      stream.getTracks().forEach((t) => t.stop());
      fail.current("Hold the mic while you talk.");
      return;
    }
    const rec = new MediaRecorder(stream);
    const chunks: Blob[] = [];
    const began = Date.now();
    rec.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
    rec.onstop = () => {
      stream.getTracks().forEach((t) => t.stop());
      const blob = new Blob(chunks, { type: rec.mimeType || "audio/mp4" });
      if (Date.now() - began < 500 || !blob.size) {
        fail.current("Hold the mic while you talk.");
        return;
      }
      upload(blob);
    };
    rec.start();
    l.rec = rec;
    l.timer = window.setTimeout(up, MAX_RECORDING_MS);
    setStartedAt(began);
  }, [up, upload]);

  const secs = startedAt === null ? 0 : Math.floor((Date.now() - startedAt) / 1000);
  return {
    down, up, reading, recording: startedAt !== null,
    elapsed: `${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, "0")}`,
  };
}

// ------------------------------------------------------------------ the conversation switcher

export function ChatsSheet({ store, onClose }: { store: ChatStore; onClose: () => void }) {
  const convs = useChat(store, (s) => s.convs);
  const loaded = useChat(store, (s) => s.convsLoaded);
  const more = useChat(store, (s) => s.convsMore);
  const error = useChat(store, (s) => s.convsError);
  const query = useChat(store, (s) => s.query);
  const results = useChat(store, (s) => s.results);
  const current = useChat(store, (s) => s.current);
  const heading = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    store.loadConversations();
    heading.current?.focus();
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      if (store.get().query) store.search("");
    };
  }, [store, onClose]);

  const pick = (conv: string) => {
    store.open(conv);
    onClose();
  };
  const groups = results ? [{ group: "Results", items: results }] : groupConvs(convs);

  return (
    <div className="sheet-layer">
      <div className="sheet-scrim" onClick={onClose} aria-hidden />
      <div className="sheet" role="dialog" aria-modal="true" aria-labelledby="chats-title">
        <div className="sheet-grabber" aria-hidden />
        <header className="sheet-head">
          <h2 id="chats-title" ref={heading} tabIndex={-1}>Chats</h2>
          <button type="button" className="sheet-done" onClick={onClose}>Done</button>
        </header>
        <button type="button" className="sheet-new" onClick={() => { store.newChat(); onClose(); }}>
          <SquarePen size={20} aria-hidden /> New chat
        </button>
        <label className="sheet-search">
          <Search size={17} aria-hidden />
          <input type="search" value={query} placeholder="Search chats" aria-label="Search chats" enterKeyHint="search"
            onChange={(e) => store.search(e.target.value)} />
          {query && (
            <button type="button" className="sheet-clear" aria-label="Clear search" onClick={() => store.search("")}>
              <X size={16} aria-hidden />
            </button>
          )}
        </label>
        <div className="sheet-body">
          {error && <p className="empty" role="alert">{error}</p>}
          {!loaded && !error && <p className="empty">Loading your chats…</p>}
          {loaded && !groups.length && (
            <p className="empty">{query ? `No chats match “${query}”.` : "No chats yet. Ask Atlas something to start one."}</p>
          )}
          {groups.map((g) => (
            <section key={g.group} aria-label={g.group}>
              <h3 className="group">{g.group}</h3>
              <ul className="group-list">
                {g.items.map((c) => <ConvRow key={c.conv} c={c} on={c.conv === current} onPick={pick} />)}
              </ul>
            </section>
          ))}
          {more && !results && (
            <button type="button" className="btn wide" onClick={() => store.loadConversations(true)}>Show older chats</button>
          )}
        </div>
      </div>
    </div>
  );
}

function ConvRow({ c, on, onPick }: { c: ConvItem; on: boolean; onPick: (conv: string) => void }) {
  return (
    <li className="conv-li">
      <button type="button" className="conv-btn" aria-current={on ? "page" : undefined} onClick={() => onPick(c.conv)}>
        <span className="li-main">
          <span className="conv-title">
            {c.research && <Telescope size={14} aria-label="Research" className="conv-research" />}
            <span className="clamp1">{c.title || "Chat"}</span>
          </span>
          {c.preview && <span className="sub clamp1">{c.preview}</span>}
        </span>
        <span className="conv-when">{shortWhen(c.last_at || c.updated_at)}</span>
        {on && <Check size={18} aria-hidden className="conv-on" />}
      </button>
    </li>
  );
}

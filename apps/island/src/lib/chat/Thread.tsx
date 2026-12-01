/**
 * One conversation: the user's requests on the right on an accent bubble, Atlas's answers on the left beside small
 * eyes with no bubble (long answers read like a document), a specific step line while Atlas works, the brain that
 * answered, Copy / Read aloud / Retry, numbered sources, and research as a card that becomes the report.
 *
 * Window-agnostic: colours come from tokens (--text, --accent, --surface...), and every action is a callback, so
 * the desktop chat window and the phone's Atlas tab use the same component.
 */
import { AlertCircle, Check, Copy, ExternalLink, FileText, RotateCcw, Square, Volume2, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import type { Confirm, Source } from "../core";
import { Eyes } from "../../island/Eyes";
import { Markdown } from "./markdown";
import {
  clockTime, RESEARCH_PHASES, tierLabel, type ChatMsg, type ResearchInfo, type ResearchJob, type Thread as ThreadData,
} from "./store";
import "../../styles/chat-thread.css";

export interface ThreadActions {
  /** Open a source or a link in an answer (the core's source.open on the laptop). */
  openLink: (url: string) => void;
  /** Send a request again (a failed one, or the request an answer belongs to). */
  retry: (m: ChatMsg) => void;
  /** Drop a request that was never sent. */
  discard?: (m: ChatMsg) => void;
  /** Read an answer aloud. Leave out where it can't be done. */
  readAloud?: (m: ChatMsg) => void;
  stopResearch: (id: string) => void;
  /** Open a research report's saved file (laptop only). */
  openFile?: (r: ResearchInfo) => void;
  /** Stop the answer being worked on. */
  stop?: () => void;
  copy?: (text: string) => Promise<void> | void;
}

export interface ThreadProps {
  thread: ThreadData;
  /** Research jobs still running in this conversation. */
  jobs: ResearchJob[];
  actions: ThreadActions;
  /** Older messages: shown as a button at the top. */
  onLoadOlder?: () => void;
  /** Cards that need an answer now (confirm.request), shown at the end of the thread. */
  footer?: ReactNode;
  /** Shown instead of the thread when it has nothing in it. */
  empty?: ReactNode;
  /** Scroll container (defaults to the thread itself). */
  className?: string;
}

export function Thread({ thread, jobs, actions, onLoadOlder, footer, empty, className }: ThreadProps) {
  const scroller = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  const items = thread.items;
  const last = items[items.length - 1];
  const contentKey = `${items.length}:${last?.content.length ?? 0}:${last?.status}:${jobs.length}:${jobs.map((j) => j.phase).join()}`;

  // Follow the newest text while the reader is at the bottom; leave them where they are if they scrolled up.
  useEffect(() => {
    const el = scroller.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  }, [contentKey, footer]);
  useEffect(() => {
    stick.current = true;
    const el = scroller.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [thread.conv]);

  const onScroll = () => {
    const el = scroller.current;
    if (!el) return;
    stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
  };

  if (!items.length && !jobs.length && !thread.loading && empty) {
    return <div className={`chat-thread chat-thread-empty ${className ?? ""}`}>{empty}{footer}</div>;
  }

  return (
    <div ref={scroller} className={`chat-thread ${className ?? ""}`} onScroll={onScroll} role="log" aria-live="polite"
      aria-label={thread.title || "Conversation"}>
      <div className="chat-col">
        {thread.more && onLoadOlder && (
          <button type="button" className="chat-older" onClick={onLoadOlder} disabled={thread.loading}>
            {thread.loading ? "Loading…" : "Show earlier messages"}
          </button>
        )}
        {thread.error && !items.length && (
          <p className="chat-note" role="alert"><AlertCircle size={14} aria-hidden /> {thread.error}</p>
        )}
        {items.map((m) => (m.role === "user"
          ? <UserMessage key={m.key} m={m} actions={actions} />
          : <AtlasMessage key={m.key} m={m} actions={actions} />))}
        {jobs.map((j) => <ResearchCard key={j.id} job={j} onStop={() => actions.stopResearch(j.id)} />)}
        {footer}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ the user's request

function UserMessage({ m, actions }: { m: ChatMsg; actions: ThreadActions }) {
  return (
    <div className={`msg msg-user ${m.status === "failed" ? "is-failed" : ""}`}>
      <div className="bubble">
        {m.mode === "research" && <span className="bubble-tag">Research</span>}
        {m.content}
      </div>
      {m.status === "queued" && <p className="msg-state">Waiting for Atlas to connect…</p>}
      {m.status === "sending" && <p className="msg-state">Sending…</p>}
      {m.status === "failed" && (
        <p className="msg-state is-bad" role="alert">
          <AlertCircle size={13} aria-hidden />
          <span>Not sent{m.error ? `: ${m.error}` : ""}</span>
          <button type="button" className="chat-link-btn" onClick={() => actions.retry(m)}>Retry</button>
          {actions.discard && <button type="button" className="chat-link-btn" onClick={() => actions.discard!(m)}>Remove</button>}
        </p>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ Atlas's answer

function AtlasMessage({ m, actions }: { m: ChatMsg; actions: ThreadActions }) {
  const working = m.status === "working";
  const cites = useMemo(() => new Set(m.sources.map((s) => s.n)), [m.sources]);
  const openCite = (n: number) => {
    const s = m.sources.find((x) => x.n === n);
    if (s) actions.openLink(s.url);
  };
  const research = m.kind === "research" ? m.research : undefined;
  return (
    <div className={`msg msg-atlas ${working ? "is-working" : ""}`}>
      <div className="msg-eyes" aria-hidden>
        <Eyes mood={working ? "thinking" : m.status === "stopped" ? "asleep" : "idle"} size={0.72} decorative />
      </div>
      <div className="msg-body">
        {research && research.status === "done" ? (
          <ResearchReport m={m} r={research} actions={actions} cites={cites} openCite={openCite} />
        ) : (
          <>
            {m.content && (
              <Markdown text={m.content} onLink={actions.openLink} onCite={openCite} cites={cites}
                className={working ? "is-streaming" : ""} />
            )}
            {working && <StepLine m={m} />}
            {m.status === "stopped" && <p className="msg-state">Stopped.</p>}
            {m.status === "failed" && (
              <p className="msg-state is-bad" role="alert">
                <AlertCircle size={13} aria-hidden /> <span>{m.error ?? "The answer didn't finish."}</span>
                <button type="button" className="chat-link-btn" onClick={() => actions.retry(m)}>Retry</button>
              </p>
            )}
            {!working && <SourceList sources={m.sources} onOpen={actions.openLink} />}
          </>
        )}
        {!working && m.status !== "failed" && <AnswerFooter m={m} actions={actions} />}
        {working && actions.stop && (
          <div className="msg-foot">
            <button type="button" className="chat-btn chat-btn-quiet" onClick={actions.stop}>
              <Square size={11} fill="currentColor" aria-hidden /> Stop
            </button>
          </div>
        )}
      </div>
    </div>
  );
}

/** What Atlas is doing right now, in words: "Searching the web", "Asking ChatGPT", not "Thinking…". */
function StepLine({ m }: { m: ChatMsg }) {
  const who = tierLabel(m.tier);
  const text = m.step || (who && who !== "On this laptop" ? `Asking ${who}` : m.content ? "Writing" : "Working on it");
  return (
    <p className="step-line" role="status">
      <span className="step-dot" aria-hidden />
      {text}…
    </p>
  );
}

function AnswerFooter({ m, actions }: { m: ChatMsg; actions: ThreadActions }) {
  const [copied, setCopied] = useState(false);
  const who = tierLabel(m.tier);
  const copy = async () => {
    try {
      await (actions.copy ? actions.copy(m.content) : navigator.clipboard?.writeText(m.content));
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      /* the clipboard was busy: nothing to show */
    }
  };
  return (
    <div className="msg-foot">
      <span className="msg-meta">
        {who && <span>{who}</span>}
        {who && <span aria-hidden> · </span>}
        <time dateTime={new Date(m.created_at * 1000).toISOString()}>{clockTime(m.created_at)}</time>
      </span>
      {m.content && (
        <button type="button" className="chat-btn chat-btn-quiet" onClick={copy} aria-label={copied ? "Copied" : "Copy answer"}>
          {copied ? <Check size={13} aria-hidden /> : <Copy size={13} aria-hidden />} {copied ? "Copied" : "Copy"}
        </button>
      )}
      {actions.readAloud && m.content && (
        <button type="button" className="chat-btn chat-btn-quiet" onClick={() => actions.readAloud!(m)}>
          <Volume2 size={13} aria-hidden /> Read aloud
        </button>
      )}
      <button type="button" className="chat-btn chat-btn-quiet" onClick={() => actions.retry(m)} aria-label="Ask again">
        <RotateCcw size={13} aria-hidden /> Retry
      </button>
    </div>
  );
}

export function SourceList({ sources, onOpen, max = 8 }: { sources: Source[]; onOpen: (url: string) => void; max?: number }) {
  const [all, setAll] = useState(false);
  if (!sources?.length) return null;
  const shown = all ? sources : sources.slice(0, max);
  return (
    <section className="chat-sources" aria-label="Sources">
      <h3 className="chat-sources-title">Sources</h3>
      <ol className="chat-sources-list">
        {shown.map((s) => (
          <li key={`${s.n}-${s.url}`}>
            <button type="button" className="chat-source" title={s.url} onClick={() => onOpen(s.url)}>
              <span className="chat-source-n" aria-hidden>{s.n}</span>
              <span className="chat-source-site">{s.site}</span>
              <span className="chat-source-title">{s.title}</span>
              <ExternalLink size={12} aria-hidden className="chat-source-icon" />
            </button>
            {s.quote && <q className="chat-source-quote">{s.quote}</q>}
          </li>
        ))}
      </ol>
      {sources.length > max && (
        <button type="button" className="chat-link-btn" onClick={() => setAll(!all)}>
          {all ? "Show fewer" : `Show all ${sources.length}`}
        </button>
      )}
    </section>
  );
}

// ------------------------------------------------------------------ research

function useElapsed(since: number, running: boolean): string {
  const [now, setNow] = useState(Date.now() / 1000);
  useEffect(() => {
    if (!running) return;
    const t = window.setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => clearInterval(t);
  }, [running]);
  const s = Math.max(0, Math.round(now - since));
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, "0")} s`;
}

/** A research job while it runs: its topic, the four phases with the current one marked, its detail, time so far. */
export function ResearchCard({ job, onStop }: { job: ResearchJob; onStop: () => void }) {
  const running = job.state === "queued" || job.state === "running";
  const elapsed = useElapsed(job.created_at, running);
  const at = RESEARCH_PHASES.findIndex((p) => p.id === job.phase);
  const saving = job.phase === "saving";
  const phaseNow = job.state === "queued" || job.phase === "queued" ? "Waiting for the research before it"
    : saving ? "Saving the report" : RESEARCH_PHASES[at]?.label ?? "Starting";
  return (
    <section className="research-card" aria-label={`Research: ${job.topic}`}>
      <header className="research-head">
        <span className="research-eyebrow">Research</span>
        <span className="research-time" aria-label={`Running for ${elapsed}`}>{elapsed}</span>
      </header>
      <h3 className="research-topic">{job.topic}</h3>
      <ol className="research-phases" aria-label="Progress">
        {RESEARCH_PHASES.map((p, i) => {
          const state = saving || i < at ? "done" : i === at ? "now" : "next";
          return (
            <li key={p.id} className={`phase phase-${state}`} aria-current={state === "now" ? "step" : undefined}>
              <span className="phase-mark" aria-hidden>{state === "done" ? <Check size={11} /> : i + 1}</span>
              <span className="phase-label">{p.label}</span>
              {state === "done" && <span className="sr-only"> (done)</span>}
            </li>
          );
        })}
      </ol>
      <p className="research-detail" role="status">
        <span className="step-dot" aria-hidden />
        {phaseNow}{job.detail && job.phase !== "planning" ? `: ${job.detail}` : ""}
      </p>
      <div className="research-actions">
        <button type="button" className="chat-btn" onClick={onStop} disabled={!running || job.stopping}>
          <X size={13} aria-hidden /> {job.stopping ? "Stopping…" : "Stop research"}
        </button>
      </div>
    </section>
  );
}

const REPORT_FOLD = 900;

/** A finished report: summary first, then the report (folded when long), numbered sources and Open file. */
function ResearchReport({ m, r, actions, cites, openCite }: {
  m: ChatMsg; r: ResearchInfo; actions: ThreadActions; cites: Set<number>; openCite: (n: number) => void;
}) {
  const long = m.content.length > REPORT_FOLD * 2;
  const [open, setOpen] = useState(!long);
  return (
    <section className="research-report" aria-label={`Research report: ${r.title ?? r.topic ?? ""}`}>
      <header className="research-head">
        <span className="research-eyebrow">Research report</span>
      </header>
      <h3 className="research-topic">{r.title || r.topic}</h3>
      {r.summary && <p className="research-summary">{r.summary}</p>}
      <div className={`research-body ${open ? "" : "is-folded"}`}>
        <Markdown text={m.content} onLink={actions.openLink} onCite={openCite} cites={cites} />
      </div>
      {long && (
        <button type="button" className="chat-link-btn" onClick={() => setOpen(!open)} aria-expanded={open}>
          {open ? "Show less" : "Read the whole report"}
        </button>
      )}
      <SourceList sources={m.sources} onOpen={actions.openLink} />
      {actions.openFile && r.file && (
        <div className="research-actions">
          <button type="button" className="chat-btn" onClick={() => actions.openFile!(r)}>
            <FileText size={13} aria-hidden /> Open file
          </button>
          <span className="research-file" title={r.file}>{r.file}</span>
        </div>
      )}
    </section>
  );
}

// ------------------------------------------------------------------ approvals

/** An approval Atlas needs before it acts (confirm.request), inline in the thread. */
export function ConfirmInline({ c, onAnswer }: { c: Confirm; onAnswer: (choice: "allow" | "deny") => void }) {
  const question = c.kind === "question";
  // Nothing takes focus by itself: the owner may be typing, and a stray Enter must never approve anything.
  return (
    <section className="chat-confirm" role="alertdialog" aria-labelledby={`cf-${c.id}`}
      aria-describedby={c.detail ? `cfd-${c.id}` : undefined}>
      <span className="chat-confirm-eyebrow">{question ? "Atlas asks" : "Atlas needs your OK"}</span>
      <h3 id={`cf-${c.id}`} className="chat-confirm-title">{c.title}</h3>
      {c.detail && <pre id={`cfd-${c.id}`} className="chat-confirm-detail">{c.detail}</pre>}
      <div className="chat-confirm-actions">
        <button type="button" className="chat-btn" onClick={() => onAnswer("deny")}>{question ? "No" : "Don't allow"}</button>
        <button type="button" className="chat-btn chat-btn-primary" onClick={() => onAnswer("allow")}>
          {question ? "Yes" : "Allow"}
        </button>
      </div>
    </section>
  );
}

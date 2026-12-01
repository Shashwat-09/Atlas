/** Cards that interrupt: agent permission requests and Atlas's own "are you sure?" questions. */
import { useEffect, useRef, useState, type CSSProperties } from "react";
import type { Confirm, CoreClient, MemorySuggestion, Permission } from "../lib/core";
import { focusProps, setFocusable } from "../lib/focus";
import { AGENT_NAME } from "../lib/sessions";

function useSecondsLeft(expiresAt: number) {
  const [left, setLeft] = useState(() => Math.max(0, expiresAt - Date.now() / 1000));
  useEffect(() => {
    const t = setInterval(() => setLeft(Math.max(0, expiresAt - Date.now() / 1000)), 500);
    return () => clearInterval(t);
  }, [expiresAt]);
  return Math.round(left);
}

/**
 * Notes typed on a permission card, by permission id. The Ctrl+Alt+Y / N shortcuts
 * answer from outside the card, so they read the note from here.
 */
export const permissionNotes = new Map<string, string>();

/**
 * Picks and typed answers on a question card, by permission id. The card remounts when it
 * moves between the island and the Agents panel, so its own state alone would be lost.
 */
export const questionDrafts = new Map<string, { picked: string[][]; other: string[] }>();
/**
 * Answers ready to send, by permission id, present only once every question has one.
 * Ctrl+Alt+Y answers from outside the card, so it reads them from here.
 */
export const questionAnswers = new Map<string, Record<string, string>>();
/** The reason Claude gets when a question is skipped, from the card or the shortcut. */
export const SKIP_NOTE = "The user skipped this question.";

export function forgetQuestion(id: string) {
  questionDrafts.delete(id);
  questionAnswers.delete(id);
}

/**
 * focusProps for a card's fields, plus a cleanup. A card can vanish while its field has
 * focus (answered with Enter, timed out, the shortcut, the phone); no blur arrives then,
 * so without this the notch window would keep holding the keyboard.
 */
function useCardFocus() {
  const focused = useRef(false);
  useEffect(() => () => {
    if (focused.current) setFocusable(false);
  }, []);
  return () => focusProps((f) => { focused.current = f; });
}

/**
 * The note to send with an answer, or undefined. Only Claude can read a note with
 * every choice; other agents only see it as the reason for "Don't allow".
 */
export function noteFor(agent: string, choice: string, note: string | undefined): string | undefined {
  const text = (note ?? "").trim().slice(0, 2000);
  if (!text) return undefined;
  if (agent !== "claude" && choice !== "deny") return undefined;
  return text;
}

/**
 * Set when the card sits at a desk in the Office. The desk already names the project, and
 * Ctrl+Alt+Y / N answer the notch's card, so neither is repeated there.
 */
export interface DeskAsk {
  who: string;
  /** The desk's screen already shows the request's summary right above the card. */
  onScreen: boolean;
}

/** Claude's questions get their own card; everything else is a yes/no permission. */
export function PermissionCard({ p, core, more, desk }: { p: Permission; core: CoreClient; more: number; desk?: DeskAsk }) {
  if (p.kind === "question" && p.questions?.length) return <QuestionCard key={p.id} p={p} core={core} more={more} desk={desk} />;
  return <YesNoCard key={p.id} p={p} core={core} more={more} desk={desk} />;
}

function CardHead({ p, more, desk }: { p: Permission; more: number; desk?: DeskAsk }) {
  const left = useSecondsLeft(p.expires_at);
  return (
    <header className="card-head">
      <span className="dot dot-warn" aria-hidden />
      <span className="card-eyebrow">
        {desk?.who ?? `${AGENT_NAME[p.agent] ?? p.agent}${p.project ? ` · ${p.project}` : ""}`}
      </span>
      <span className="card-meta">{more > 0 ? `+${more} more · ` : ""}{left}s, then the terminal asks</span>
    </header>
  );
}

const optionStyle = (on: boolean): CSSProperties => ({
  display: "block", width: "100%", textAlign: "left", padding: "6px 10px", borderRadius: 8,
  border: `1px solid ${on ? "var(--accent)" : "transparent"}`,
  background: on ? "rgba(139, 156, 255, 0.14)" : "var(--surface-2)", color: "var(--text)",
  font: "inherit", lineHeight: 1.35, cursor: "pointer",
});

/** Claude's AskUserQuestion: pick an option (or type one) for every question, then send. */
function QuestionCard({ p, core, more, desk }: { p: Permission; core: CoreClient; more: number; desk?: DeskAsk }) {
  const questions = p.questions ?? [];
  const fieldFocus = useCardFocus();
  // Chosen option labels and typed "Other" text, by question index. Start from the draft
  // so moving the card between the island and the panel keeps what was chosen.
  const draft = questionDrafts.get(p.id);
  const fits = draft && draft.picked.length === questions.length && draft.other.length === questions.length;
  const [picked, setPicked] = useState<string[][]>(() => (fits ? draft.picked : questions.map(() => [])));
  const [other, setOther] = useState<string[]>(() => (fits ? draft.other : questions.map(() => "")));

  const answerOf = (i: number) => {
    const typed = other[i].trim();
    const parts = questions[i].multiSelect ? [...picked[i], ...(typed ? [typed] : [])] : typed ? [typed] : picked[i];
    return parts.join(", ").slice(0, 2000);
  };
  const ready = questions.every((_, i) => answerOf(i) !== "");
  const collect = () => {
    const answers: Record<string, string> = {};
    questions.forEach((q, i) => { answers[q.question] = answerOf(i); });
    return answers;
  };

  // Keep the draft and the ready answers current for the next mount and for Ctrl+Alt+Y.
  useEffect(() => {
    questionDrafts.set(p.id, { picked, other });
    if (ready) questionAnswers.set(p.id, collect());
    else questionAnswers.delete(p.id);
    // collect and ready derive from picked and other, so these are the real inputs.
  }, [p.id, picked, other]);

  const reply = (payload: Record<string, unknown>) => {
    forgetQuestion(p.id);
    core.send("agent.permission.answer", { id: p.id, ...payload });
  };

  const pick = (i: number, label: string) => {
    setPicked((all) => all.map((cur, j) => {
      if (j !== i) return cur;
      if (questions[i].multiSelect) return cur.includes(label) ? cur.filter((l) => l !== label) : [...cur, label];
      return [label];
    }));
    // In a one-answer question a click replaces whatever was typed.
    if (!questions[i].multiSelect) setOther((all) => all.map((t, j) => (j === i ? "" : t)));
  };
  const type = (i: number, text: string) => {
    setOther((all) => all.map((t, j) => (j === i ? text : t)));
    // Typing your own answer to a one-answer question replaces the picked option.
    if (!questions[i].multiSelect && text) setPicked((all) => all.map((cur, j) => (j === i ? [] : cur)));
  };

  const send = () => {
    if (!ready) return;
    reply({ choice: "answer", answers: collect() });
  };

  return (
    <section className="card card-alert" aria-live="assertive" aria-label="Claude asks">
      <CardHead p={p} more={more} desk={desk} />
      {!desk && <h2 className="card-title">Claude asks</h2>}
      <div className="stack" style={{ maxHeight: 300, overflowY: "auto", gap: 12 }}>
        {questions.map((q, i) => {
          const labelId = `${p.id}-q${i}`;
          return (
            <div key={i} role="group" aria-labelledby={labelId} style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              {q.header && <span className="section-title" style={{ margin: 0 }}>{q.header}</span>}
              <p id={labelId} style={{ margin: 0, fontWeight: 500, lineHeight: 1.4 }}>
                {q.question}{q.multiSelect && <span className="muted small"> (pick any)</span>}
              </p>
              {q.options.map((o) => {
                const on = picked[i].includes(o.label);
                return (
                  <button key={o.label} type="button" style={optionStyle(on)} aria-pressed={on} onClick={() => pick(i, o.label)}>
                    <strong style={{ display: "block", fontWeight: 600 }}>{o.label}</strong>
                    {o.description && <span className="muted small" style={{ display: "block" }}>{o.description}</span>}
                  </button>
                );
              })}
              <input className="field card-note" value={other[i]} maxLength={2000} placeholder="Other (type your own answer)"
                aria-label={`Your own answer to: ${q.question}`} onChange={(e) => type(i, e.target.value)} {...fieldFocus()}
                onKeyDown={(e) => {
                  if (e.key === "Escape") (e.target as HTMLInputElement).blur();
                  if (e.key === "Enter" && ready) send();
                }} />
            </div>
          );
        })}
      </div>
      <div className="card-actions">
        <button className="btn btn-quiet" onClick={() => reply({ choice: "terminal" })}
          title="Answer in Claude's own prompt">
          Answer in terminal
        </button>
        <span className="spacer" />
        <button className="btn" onClick={() => reply({ choice: "deny", note: SKIP_NOTE })}>Skip</button>
        <button className="btn btn-primary" disabled={!ready} onClick={send}
          title={ready ? undefined : "Answer every question first"}>Send</button>
      </div>
    </section>
  );
}

function YesNoCard({ p, core, more, desk }: { p: Permission; core: CoreClient; more: number; desk?: DeskAsk }) {
  const fieldFocus = useCardFocus();
  const [note, setNote] = useState(() => permissionNotes.get(p.id) ?? "");
  // For Claude, with "Don't allow" the note is the reason; with any other choice it
  // arrives as a message at its next step.
  const answer = (choice: string) => {
    const text = noteFor(p.agent, choice, note);
    core.send("agent.permission.answer", text ? { id: p.id, choice, note: text } : { id: p.id, choice });
    permissionNotes.delete(p.id);
  };
  const claude = p.agent === "claude";
  const who = claude ? "Claude" : AGENT_NAME[p.agent] ?? "the agent";
  const plan = p.kind === "plan";
  return (
    <section className="card card-alert" aria-live="assertive" aria-label={plan ? "Plan approval" : "Permission request"}>
      <CardHead p={p} more={more} desk={desk} />
      {!(desk?.onScreen && p.detail) && <h2 className="card-title">{plan ? "Approve Claude's plan" : p.summary}</h2>}
      {p.detail && <pre className="card-detail">{p.detail}</pre>}
      <input className="field card-note" value={note} maxLength={2000}
        placeholder={claude ? `Add a note for ${who} (optional)` : "Reason if you don't allow (optional)"}
        onChange={(e) => {
          setNote(e.target.value);
          if (e.target.value) permissionNotes.set(p.id, e.target.value);
          else permissionNotes.delete(p.id);
        }}
        aria-label={claude ? `Note for ${who}` : `Reason for ${who} if you don't allow`} {...fieldFocus()}
        onKeyDown={(e) => e.key === "Escape" && (e.target as HTMLInputElement).blur()} />
      <div className="card-actions">
        <button className="btn btn-quiet" onClick={() => answer("terminal")} title="Leave this to the agent's own prompt">
          Answer in terminal
        </button>
        <span className="spacer" />
        <button className="btn" onClick={() => answer("deny")}>{plan ? "Not yet" : "Don't allow"}</button>
        {p.can_always && !plan && (
          <button className="btn" onClick={() => answer("always")} title="Allow and don't ask again for this">
            Always allow
          </button>
        )}
        <button className="btn btn-primary" onClick={() => answer("allow")}>{plan ? "Approve" : "Allow"}</button>
      </div>
      {!desk && (plan ? <KeyHint yes="approve" no="not yet" /> : <KeyHint yes="allow" />)}
    </section>
  );
}

export function ConfirmCard({ c, core }: { c: Confirm; core: CoreClient }) {
  const answer = (choice: string) => core.send("confirm.answer", { id: c.id, choice });
  const question = c.kind === "question";
  // An update Atlas built for itself: "Update and restart" / "Keep it aside" say what each button does.
  const build = c.kind === "build" && c.title.startsWith("Atlas built");
  // A new phone signing in (core/buddy/phone_auth.py): its text says "press Deny" if it wasn't you.
  const signin = c.kind === "phone_signin";
  const eyebrow = c.kind === "claude" ? "Claude asks" : c.kind === "antigravity" ? "Antigravity asks"
    : c.kind === "build" ? "Atlas update" : signin ? "New phone" : question ? "An agent asks" : "Atlas asks";
  return (
    <section className="card card-alert" aria-live="assertive" aria-label="Confirm action">
      <header className="card-head">
        <span className="dot dot-warn" aria-hidden />
        <span className="card-eyebrow">{eyebrow}</span>
      </header>
      <h2 className="card-title">{c.title}</h2>
      {c.detail && <pre className="card-detail">{c.detail}</pre>}
      <div className="card-actions">
        <span className="spacer" />
        <button className="btn" onClick={() => answer("deny")}>{build ? "Keep it aside" : signin ? "Deny" : question ? "No" : "Don't allow"}</button>
        <button className="btn btn-primary" onClick={() => answer("allow")}>{build ? "Update and restart" : question ? "Yes" : "Allow"}</button>
      </div>
      <KeyHint yes={question ? "yes" : "allow"} />
    </section>
  );
}

/**
 * "Remember this?" Low priority: it never interrupts, and leaves on its own if ignored.
 * Keep stores it through Atlas's normal memory; Dismiss means it is never suggested again.
 */
export function SuggestionCard({ m, core, onLater }: { m: MemorySuggestion; core: CoreClient; onLater: () => void }) {
  const [busy, setBusy] = useState(false);
  const answer = (choice: "keep" | "dismiss") => {
    if (busy) return;
    setBusy(true);
    // The core closes the card for every client once it has the answer.
    core.request(`memory.suggestion.${choice}`, { id: m.id }).catch(() => setBusy(false));
  };
  return (
    <section className="card" aria-live="polite" aria-label="Memory suggestion">
      <h2 className="card-title">Remember this?</h2>
      <p className="suggest-fact">“{m.fact}”</p>
      <div className="card-actions">
        <button className="btn btn-quiet" onClick={onLater}>Not now</button>
        <span className="spacer" />
        <button className="btn" disabled={busy} onClick={() => answer("dismiss")}>Dismiss</button>
        <button className="btn btn-primary" disabled={busy} onClick={() => answer("keep")}>Keep</button>
      </div>
    </section>
  );
}

function KeyHint({ yes, no }: { yes: string; no?: string }) {
  return (
    <p className="key-hint">
      <kbd>Ctrl</kbd>+<kbd>Alt</kbd>+<kbd>Y</kbd> {yes} · <kbd>Ctrl</kbd>+<kbd>Alt</kbd>+<kbd>N</kbd> {no ?? (yes === "yes" ? "no" : "don't allow")}
    </p>
  );
}

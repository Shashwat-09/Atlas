/**
 * The chat composer: an auto-growing field (Enter sends, Shift+Enter starts a new line), a Research toggle (the
 * request goes as chat.send mode "research"), a mic held to talk (the existing push-to-talk), and Send, which
 * becomes Stop while Atlas works on this conversation's answer.
 */
import { ArrowUp, Mic, Square, Telescope } from "lucide-react";
import { forwardRef, useImperativeHandle, useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";
import "../../styles/chat-thread.css";

export interface ComposerProps {
  onSend: (text: string, mode: "chat" | "research") => void;
  /** Atlas is working on an answer here: Send becomes Stop. */
  busy?: boolean;
  onStop?: () => void;
  /** Hold to talk. Leave both out where there is no mic. */
  onMicDown?: () => void;
  onMicUp?: () => void;
  /** Atlas is listening now (the mic shows it). */
  listening?: boolean;
  /** A line under the field, e.g. "Atlas isn't connected; messages wait until it is." */
  note?: string;
  placeholder?: string;
  /** The tallest the field grows before it scrolls, in px. */
  maxHeight?: number;
  /** The text to start with, and a callback as it changes (keeps a draft per conversation). */
  value?: string;
  onChange?: (text: string) => void;
  className?: string;
}

export interface ComposerHandle {
  focus: () => void;
  setText: (t: string) => void;
}

export const Composer = forwardRef<ComposerHandle, ComposerProps>(function Composer(
  { onSend, busy, onStop, onMicDown, onMicUp, listening, note, placeholder = "Ask Atlas…", maxHeight = 220, value, onChange, className },
  ref,
) {
  const [own, setOwn] = useState("");
  const text = value ?? own;
  const setText = (t: string) => {
    if (value === undefined) setOwn(t);
    onChange?.(t);
  };
  const [research, setResearch] = useState(false);
  const field = useRef<HTMLTextAreaElement>(null);
  const micHeld = useRef(false);

  useImperativeHandle(ref, () => ({
    focus: () => field.current?.focus(),
    setText: (t: string) => {
      setText(t);
      requestAnimationFrame(() => {
        const el = field.current;
        if (el) {
          el.focus();
          el.setSelectionRange(t.length, t.length);
        }
      });
    },
  }));

  // Grow with the text, up to maxHeight.
  useLayoutEffect(() => {
    const el = field.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, maxHeight)}px`;
    el.style.overflowY = el.scrollHeight > maxHeight ? "auto" : "hidden";
  }, [text, maxHeight]);

  const send = () => {
    const t = text.trim();
    if (!t) return;
    onSend(t, research ? "research" : "chat");
    setText("");
    setResearch(false);
  };

  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    // An IME still composing (Hindi, Japanese...) keeps its Enter.
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      send();
    }
  };

  const micDown = () => {
    if (micHeld.current) return;
    micHeld.current = true;
    onMicDown?.();
  };
  const micUp = () => {
    if (!micHeld.current) return;
    micHeld.current = false;
    onMicUp?.();
  };

  const canSend = text.trim().length > 0;
  return (
    <div className={`composer ${className ?? ""}`}>
      <div className="composer-box">
        <textarea
          ref={field}
          className="composer-field"
          rows={1}
          value={text}
          placeholder={research ? "What should Atlas research?" : placeholder}
          aria-label={research ? "Research topic" : "Message Atlas"}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={onKey}
        />
        <div className="composer-row">
          <button type="button" className={`composer-toggle ${research ? "on" : ""}`} aria-pressed={research}
            onClick={() => setResearch(!research)} title="Research: Atlas reads many pages and writes a report">
            <Telescope size={15} aria-hidden /> Research
          </button>
          <span className="composer-spacer" />
          {onMicDown && (
            <button type="button" className={`composer-icon ${listening ? "on" : ""}`}
              aria-label={listening ? "Listening. Release to send" : "Hold to talk"} title="Hold to talk"
              aria-pressed={!!listening}
              onPointerDown={(e) => { e.currentTarget.setPointerCapture?.(e.pointerId); micDown(); }}
              onPointerUp={micUp} onPointerCancel={micUp} onLostPointerCapture={micUp}
              onKeyDown={(e) => { if ((e.key === " " || e.key === "Enter") && !e.repeat) { e.preventDefault(); micDown(); } }}
              onKeyUp={(e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); micUp(); } }}
              onBlur={micUp}>
              <Mic size={17} aria-hidden />
            </button>
          )}
          {busy && !canSend && onStop ? (
            <button type="button" className="composer-send is-stop" aria-label="Stop" title="Stop" onClick={onStop}>
              <Square size={13} fill="currentColor" aria-hidden />
            </button>
          ) : (
            <button type="button" className="composer-send" aria-label={research ? "Start research" : "Send"} title="Send (Enter)"
              disabled={!canSend} onClick={send}>
              <ArrowUp size={18} aria-hidden />
            </button>
          )}
        </div>
      </div>
      {note && <p className="composer-note" role="status">{note}</p>}
    </div>
  );
});

/** Shown in an empty conversation: large eyes, the question, and four example requests. */
export const EXAMPLES = [
  "Research the best laptops under 80,000",
  "Open Spotify and play Kesariya",
  "What's on today?",
  "Summarise the PDF in my Downloads",
];

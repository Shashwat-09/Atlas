/**
 * The island. One black shape that morphs between presentations, the way the
 * Dynamic Island grows from compact to expanded (HIG live-activities.md:
 * "The expanded presentation is an enlarged version of the compact ... presentation").
 *
 * Priority, highest first: agent approval > Atlas confirmation > open panel >
 * listening > thinking > answer > notice > phone viewing the screen > memory suggestion > compact.
 * While a phone views the screen, every other presentation also carries a strip that says so.
 */
import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import { CalendarClock, Camera, Copy, MessageSquare, Square, Timer as TimerIcon, X } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { countdown, useCore, type CoreClient, type Notice, type State } from "../lib/core";
import { inTauri, invoke, listen, onFileDrop } from "../lib/tauri";
import { DEFAULT_LISTEN_SHORTCUT } from "../settings/ShortcutSettings";
import {
  ConfirmCard, forgetQuestion, noteFor, PermissionCard, permissionNotes, questionAnswers, questionDrafts, SKIP_NOTE,
  SuggestionCard,
} from "./Cards";
import { ErrorBoundary } from "./ErrorBoundary";
import { Eyes, type Look, type Mood } from "./Eyes";
import { sessionFreshness, useNowSec } from "../lib/sessions";
import { openChat, Panel, type Tab } from "./Panels";
import { clampDelay, hitRectFor, inRect, openMode, RestRule, takesMouseOverFullscreen, type HitRect } from "./restRule";
import { chime } from "../lib/sound";
import { Sources } from "../lib/Sources";

type Mode = "compact" | "listening" | "thinking" | "reply" | "permission" | "confirm" | "panel" | "notice" | "drop"
  | "suggest" | "screen";

const WIDTH: Record<Mode, number> = {
  compact: 60, listening: 280, thinking: 400, reply: 440, permission: 460, confirm: 440, panel: 480, notice: 360, drop: 320,
  suggest: 380, screen: 330,
};
/** The listening pill grows to this once the words heard so far show in it. */
const LISTENING_WORDS_WIDTH = 420;
/** A notice with buttons (research ready) opens to this width. */
const NOTICE_CARD_WIDTH = 420;
/** A memory suggestion nobody answers goes away after this long (it can come back after a restart). */
const SUGGEST_SHOW_MS = 20000;
/** An unpinned panel closes this long after the pointer leaves it. */
const HOVER_OUT_MS = 380;
/** Resting the pointer opens the panel only from these views. Elsewhere hovering just holds what shows
 * (an answer, a notice), shows Stop, or does nothing (an approval card). */
const REST_OPENS = new Set<Mode>(["compact", "screen"]);
/** Development only: ?debughit outlines the part of the window that takes the mouse (for screenshots). */
const DEBUG_HIT = import.meta.env.DEV && new URLSearchParams(location.search).has("debughit");

function moodFor(s: State, mode: Mode): Mood {
  if (!s.connected) return "offline";
  if (mode === "permission" || mode === "confirm") return "alert";
  if (s.voice.state === "muted") return "asleep";
  if (s.voice.state === "listening" || s.voice.state === "followup") return "listening";
  if (s.phase === "thinking" || s.voice.state === "thinking") return "thinking";
  if (s.voice.state === "speaking") return "speaking";
  if (mode === "reply") return "happy";
  // Working on a request from the chat window: a quiet sign only, the answer shows there.
  if (s.elsewhere?.length) return "thinking";
  return "idle";
}

/** What the resting island shows beside the eyes, like a Live Activity in the Dynamic Island's compact view. */
type Activity =
  | { kind: "timer"; label: string; at: number }
  | { kind: "music"; title: string; artist: string }
  | { kind: "next"; title: string; at: number };

/** How soon an event or a reminder must be to show on the resting island. */
const NEXT_WITHIN_S = 60 * 60;

/** The one live thing worth showing at rest: a running timer, then music playing, then what is next within the hour. */
function liveActivity(s: State, now: number): Activity | null {
  const timer = [...s.timers].filter((t) => t.fires_at > now).sort((a, b) => a.fires_at - b.fires_at)[0];
  if (timer) return { kind: "timer", label: timer.label, at: timer.fires_at };
  if (s.media?.playing && (s.media.title || s.media.artist)) {
    return { kind: "music", title: s.media.title || s.media.artist, artist: s.media.title ? s.media.artist : "" };
  }
  const soon = [
    ...s.events.filter((e) => e.end_at > now && e.start_at - now <= NEXT_WITHIN_S).map((e) => ({ title: e.title, at: e.start_at })),
    ...s.todos.filter((t) => !t.done && t.due_at && t.due_at > now && t.due_at - now <= NEXT_WITHIN_S)
      .map((t) => ({ title: t.text, at: t.due_at! })),
  ].sort((a, b) => a.at - b.at)[0];
  return soon ? { kind: "next", ...soon } : null;
}

/** Fresh agent sessions: how many need the user, how many are working. */
export type AgentCount = { waiting: number; working: number };

function agentCount(s: State, now: number): AgentCount {
  const out = { waiting: 0, working: 0 };
  for (const a of s.agents) {
    const f = sessionFreshness(a, now);
    if (f === "waiting" || f === "working") out[f] += 1;
  }
  return out;
}

/** One label for the pair of red dots. */
export function agentLabel(n: AgentCount): string {
  const working = n.working ? `${n.working} agent${n.working > 1 ? "s" : ""} working` : "";
  if (!n.waiting) return working;
  const need = n.waiting > 1 ? `${n.waiting} agents need you` : "An agent needs you";
  return working ? `${need}, ${working}` : need;
}

let measurer: CanvasRenderingContext2D | null | undefined;
/** The width of a line of the notch's small text, so the resting island fits what it shows. */
function textWidth(text: string, weight: number, px = 12): number {
  if (measurer === undefined) measurer = document.createElement("canvas").getContext("2d");
  if (!measurer) return text.length * px * 0.55;
  measurer.font = `${weight} ${px}px ${getComputedStyle(document.body).fontFamily}`;
  return Math.ceil(measurer.measureText(text).width);
}

/** "in 40 min" / "now": how soon the next thing is. */
const soonLabel = (at: number) => {
  const mins = Math.max(0, Math.round((at - Date.now() / 1000) / 60));
  return mins ? `in ${mins} min` : "now";
};

/** Width of the resting island for what it shows: it hugs the content, up to MAX (then the label is cut). */
const COMPACT_MAX = 300;
function compactWidth(a: Activity | null, agents: boolean, camera: boolean): number {
  if (!a && !agents) return camera ? 88 : 60;
  // In order: [dot] eyes [camera] [activity] [spacer] [music bars] [dot], 9 px apart, 13 px padding on both sides
  // (styles/island.css, .bar.compact.live). The dots are 7 px, the eyes 19, the camera 13, the music bars 13.
  const items: number[] = [];
  if (agents) items.push(7);
  items.push(19);
  if (camera) items.push(13);
  if (a?.kind === "timer") {
    // The countdown is measured as "0:00"-shaped digits, so the pill doesn't twitch as it ticks.
    items.push(13 + 7 + textWidth(countdown(a.at).replace(/\d/g, "0"), 600, 13));
  }
  if (a?.kind === "music") items.push(textWidth(a.title, 600) + (a.artist ? textWidth(` · ${a.artist}`, 400) : 0));
  if (a?.kind === "next") items.push(13 + 7 + textWidth(a.title, 600) + textWidth(` · ${soonLabel(a.at)}`, 400));
  if (a) items.push(0);
  if (a?.kind === "music") items.push(13);
  if (agents) items.push(7);
  const w = 26 + items.reduce((x, y) => x + y, 0) + 9 * (items.length - 1);
  return Math.min(COMPACT_MAX, Math.ceil(w) + 4);
}

export function Island({ core }: { core: CoreClient }) {
  const s = useCore(core, (x) => x);
  const reduce = useReducedMotion();
  // A coarse clock for what shows at rest (countdowns tick on their own).
  const nowSec = useNowSec(true, 5000);
  const showLive = s.settings["notch.live"] !== false;
  const activity = showLive ? liveActivity(s, nowSec) : null;
  const agents = showLive ? agentCount(s, nowSec) : { waiting: 0, working: 0 };
  const [panelOpen, setPanelOpen] = useState(false);
  const [tab, setTab] = useState<Tab>("now");
  const [typing, setTyping] = useState(false);
  const [hidden, setHidden] = useState(false);
  const [focusCommand, setFocusCommand] = useState(0);
  const [replyVisible, setReplyVisible] = useState(false);
  const [hovering, setHovering] = useState(false);
  // While the pointer is on the resting island, the eyes glance toward it.
  const [glance, setGlance] = useState<Look>(null);
  const [dragging, setDragging] = useState(0);
  // A click pins the panel open; a panel opened by resting on the island stays only while the pointer does.
  const [pinned, setPinned] = useState(false);
  const [openSession, setOpenSession] = useState<string | null>(null);
  const openedAt = useRef(0);
  const islandRef = useRef<HTMLDivElement>(null);
  // How the pointer opens the notch (Settings > General): rest on it, or only a click.
  const hoverMode = openMode(s.settings["notch.hover_open"]);
  const hoverDelay = clampDelay(s.settings["notch.hover_delay_ms"]);
  const hoverModeRef = useRef(hoverMode);
  hoverModeRef.current = hoverMode;
  const hoverDelayRef = useRef(hoverDelay);
  hoverDelayRef.current = hoverDelay;
  const hiddenRef = useRef(hidden);
  hiddenRef.current = hidden;
  /** The rectangle last reported as the island's (window coordinates). */
  const hitRef = useRef<HitRect>({ x: 0, y: 0, w: 0, h: 0 });
  const [debugHit, setDebugHit] = useState<HitRect | null>(null);
  // The memory suggestion the user put off ("Not now", or ignored): not shown again this session.
  const [laterId, setLaterId] = useState<number | null>(null);
  const suggestion = s.memory_suggestion;
  const voiceBusy = ["listening", "thinking", "speaking", "followup"].includes(s.voice.state);
  const viewing = (s.screen?.viewers ?? 0) > 0;
  const stopViewing = useCallback(() => core.send("screen.stop"), [core]);

  // ---- what to show
  let mode: Mode = "compact";
  if (dragging) mode = "drop";
  // Pinned on the Agents tab, approvals are answered in the panel, which lists them first.
  else if (s.permissions.length && !(panelOpen && pinned && tab === "agents")) mode = "permission";
  else if (s.confirms.length) mode = "confirm";
  else if (panelOpen) mode = "panel";
  else if (s.voice.state === "listening") mode = "listening";
  else if (s.phase === "thinking" || s.voice.state === "thinking") mode = "thinking";
  else if (replyVisible && s.reply) mode = "reply";
  else if (s.notices.length) mode = "notice";
  // A phone viewing the screen is never hidden: idle, it is the whole island; otherwise a strip.
  else if (viewing) mode = "screen";
  // Lowest of all: only when the notch is otherwise idle.
  else if (suggestion && suggestion.id !== laterId && s.settings["memory.suggest"] !== false && !voiceBusy)
    mode = "suggest";

  const modeRef = useRef<Mode>(mode);
  modeRef.current = mode;

  // ---- answers stay up long enough to read, and don't leave while the pointer is on them
  useEffect(() => {
    if (s.reply) setReplyVisible(true);
  }, [s.reply]);

  // The reading time starts only once the answer is really on screen as the "reply" view. Behind
  // an open panel (say, after typing in the ask bar) it waits, so it can't expire unseen.
  const behindPanel = mode === "panel";
  useEffect(() => {
    if (!replyVisible || hovering || !s.reply || behindPanel) return;
    const words = s.reply.text.split(/\s+/).length;
    const t = window.setTimeout(() => setReplyVisible(false), Math.min(30000, Math.max(6000, words * 330)));
    return () => clearTimeout(t);
  }, [replyVisible, hovering, s.reply, behindPanel]);

  /** Ends whatever Atlas is doing: listening, working out an answer, or reading one aloud. */
  const stop = useCallback(() => {
    core.send("assistant.stop");
    core.stopped();
  }, [core]);

  const dismissReply = useCallback(() => {
    setReplyVisible(false);
    core.clearReply();
  }, [core]);

  useEffect(() => {
    if (mode !== "suggest" || hovering || !suggestion) return;
    const id = suggestion.id;
    const t = window.setTimeout(() => setLaterId(id), SUGGEST_SHOW_MS);
    return () => clearTimeout(t);
  }, [mode, hovering, suggestion]);

  useEffect(() => {
    if (!s.notices.length || hovering) return;
    const n = s.notices[0];
    // One with buttons (research ready) stays longer, so there is time to reach them.
    const t = window.setTimeout(() => core.dismissNotice(n.id), n.actions?.length ? 20000 : 6000);
    return () => clearTimeout(t);
  }, [s.notices, core, hovering]);

  // ---- approvals can be answered from the keyboard without focusing the notch.
  // Ctrl+Alt+Y / Ctrl+Alt+N are claimed only while a card is showing.
  const asking = s.permissions.length + s.confirms.length > 0;
  useEffect(() => {
    invoke("set_answer_shortcuts", { on: asking });
  }, [asking]);

  // ---- the listen shortcut is a setting: register the saved key at startup and whenever it
  // changes (from Settings here, the phone, or another window). The shell keeps the old key
  // if the new one can't be had.
  const listenKey: string = s.settings["voice.listen_shortcut"] ?? DEFAULT_LISTEN_SHORTCUT;
  useEffect(() => {
    invoke("set_listen_shortcut", { accel: listenKey }).catch((e) => console.warn("listen shortcut:", e));
  }, [listenKey]);

  // ---- the pointer (from the Rust watcher, or the same rule on DOM events in a browser preview)
  // Hovering alone never opens the panel: the notch sits over browser tabs and title bars, and passing over it
  // or clicking near it must not get in the way. Hovering holds an answer or a notice on screen (so Copy and
  // Dismiss can be clicked) and shows Stop while Atlas listens or thinks. An unpinned panel closes once the
  // pointer leaves (the effect below). These callbacks never change, so the listeners subscribe once.
  const glanceAt = useCallback((x: number) => {
    const el = islandRef.current;
    if (!el) return;
    const r = el.getBoundingClientRect();
    const off = x - (r.left + r.width / 2);
    setGlance(off < -r.width * 0.18 ? "left" : off > r.width * 0.18 ? "right" : "ahead");
  }, []);
  /** x: where the pointer came in (window px), so the eyes can glance at it before it moves again. */
  const onHover = useCallback((inside: boolean, x?: number) => {
    setHovering(inside);
    if (!inside) setGlance(null);
    else if (typeof x === "number" && x >= 0) glanceAt(x);
  }, [glanceAt]);

  // Resting on the island (hover.rs / restRule.ts) opens the panel, not pinned, from the resting island only,
  // and not while the pointer waits on a button (Stop, while a phone views the screen) to click it.
  const overButton = useRef(false);
  const onRest = useCallback(() => {
    if (hoverModeRef.current !== "rest" || !REST_OPENS.has(modeRef.current) || overButton.current) return;
    openedAt.current = Date.now();
    setPanelOpen(true);
  }, []);

  // The eyes glance toward the pointer resting on the island: quiet feedback that it has been noticed.
  const onPointerMove = (e: React.PointerEvent) => {
    overButton.current = !!(e.target as HTMLElement).closest?.("button");
    if (mode === "compact" && hovering) glanceAt(e.clientX);
  };

  // ---- clicking pins the panel open; a second click on its header closes it
  const closePanel = useCallback(() => {
    setPinned(false);
    setPanelOpen(false);
    setOpenSession(null);
  }, []);

  const pinOpen = useCallback((chooseTab: boolean) => {
    if (chooseTab) {
      const st = core.get();
      // A stored "working" or "waiting" can be hours old; only a fresh one means the agents need a look.
      const now = Date.now() / 1000;
      const busy = st.permissions.length > 0 || st.agents.some((a) => {
        const f = sessionFreshness(a, now);
        return f === "working" || f === "waiting";
      });
      setTab(busy ? "agents" : "now");
    }
    setPinned(true);
    setPanelOpen(true);
  }, [core]);

  const onIslandClick = (e: { target: EventTarget }) => {
    const t = e.target as HTMLElement;
    // Only the island itself: a click on the transparent edge around it does nothing.
    if (!t.closest(".island") || t.closest(".stop-btn")) return;
    // Clicking the resting island opens the panel and pins it: the explicit way in, at once.
    if (mode === "compact" || mode === "screen") return pinOpen(true);
    if (mode === "thinking" || mode === "listening") return pinOpen(false);
    if (mode === "notice") {
      const n = s.notices[0];
      if (n?.kind === "agent_done") {
        core.dismissNotice(n.id);
        setTab("agents");
        setOpenSession(n.session_id ?? null);
        pinOpen(false);
      }
      return;
    }
    if (mode !== "panel") return;
    const control = !!t.closest("button, input, select, textarea, a");
    const bareTabBar = !!t.closest(".tabs") && !control;
    if (pinned) {
      // Once pinned, only the empty part of the tab bar counts as "the island" and closes it;
      // everything else in the panel does its own thing.
      if (bareTabBar) closePanel();
      return;
    }
    // A panel opened by resting on the island: any click in it means "keep it open". A click on the
    // bare tab bar right after it opened was aimed at the small island, so pick the tab for it;
    // a tab button has already picked its own.
    pinOpen(bareTabBar && Date.now() - openedAt.current < 700);
  };

  useEffect(() => {
    if (!pinned) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      // Inside a text field, Escape first just leaves the field.
      if ((e.target as HTMLElement)?.closest?.("input, textarea, select")) return;
      closePanel();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [pinned, closePanel]);

  useEffect(() => {
    const offs: Promise<() => void>[] = [
      listen<{ inside: boolean; x?: number }>("hover", (p) => onHover(p.inside, p.x)),
      listen<null>("hover_rest", () => onRest()),
      listen<boolean>("fullscreen", (fs) => {
        setHidden(fs);
        // An open panel keeps its hit rectangle, which would swallow clicks meant
        // for the fullscreen app underneath.
        if (fs) closePanel();
      }),
      // Drag a file onto the island to put it on the shelf.
      onFileDrop((e) => {
        if (e.type === "enter") setDragging(e.paths?.length || 1);
        else if (e.type === "leave") setDragging(0);
        else if (e.type === "drop") {
          setDragging(0);
          if (e.paths?.length) {
            core.send("shelf.add", { paths: e.paths });
            setPanelOpen(true);
            setTab("now");
          }
        }
      }),
      listen<{ name: string; pressed: boolean }>("shortcut", (p) => {
        if (p.name === "command_bar" && p.pressed) {
          setPanelOpen(true);
          setTab("now");
          setFocusCommand((n) => n + 1);
        } else if (p.name === "listen" && p.pressed) {
          core.send("voice.listen", {});
        } else if (p.name === "push_to_talk") {
          core.send("voice.ptt", { down: p.pressed });
        } else if (p.name === "dictate") {
          core.send("voice.ptt", { down: p.pressed, mode: "dictate" });
        } else if ((p.name === "answer_yes" || p.name === "answer_no") && p.pressed) {
          const st = core.get();
          const yes = p.name === "answer_yes";
          const perm = st.permissions[0];
          if (perm?.kind === "question") {
            // "Allow" would throw Claude's question away, so Y sends the card's answers, and
            // only once every question has one. N skips, like the card's Skip button.
            const answers = questionAnswers.get(perm.id);
            if (yes && answers) core.send("agent.permission.answer", { id: perm.id, choice: "answer", answers });
            else if (!yes) core.send("agent.permission.answer", { id: perm.id, choice: "deny", note: SKIP_NOTE });
            if (!yes || answers) forgetQuestion(perm.id);
          } else if (perm) {
            // Send whatever was typed on the card, as its own buttons would.
            const choice = yes ? "allow" : "deny";
            const note = noteFor(perm.agent, choice, permissionNotes.get(perm.id));
            permissionNotes.delete(perm.id);
            core.send("agent.permission.answer", note ? { id: perm.id, choice, note } : { id: perm.id, choice });
          } else if (st.confirms[0]) core.send("confirm.answer", { id: st.confirms[0].id, choice: yes ? "allow" : "deny" });
        } else if (p.name === "mute_toggle" && p.pressed) {
          core.send("voice.mute", { muted: core.get().voice.state !== "muted" });
        }
      }),
    ];
    return () => offs.forEach((o) => o.then((f) => f()));
  }, [core, onHover, onRest, closePanel]);

  // ---- the shell applies the rest rule; tell it the setting, and when the panel closes
  // (it doesn't open again from a rest within 600 ms of closing, nor before the pointer moves).
  useEffect(() => {
    invoke("set_hover_open", { mode: hoverMode, delay_ms: hoverDelay }).catch((e) => console.warn("hover open:", e));
  }, [hoverMode, hoverDelay]);
  const previewRule = useRef<RestRule | null>(null);
  const wasOpen = useRef(false);
  useEffect(() => {
    if (panelOpen === wasOpen.current) return;
    wasOpen.current = panelOpen;
    invoke("set_panel_open", { open: panelOpen }).catch(() => {});
    if (!panelOpen) previewRule.current?.panelClosed(performance.now());
  }, [panelOpen]);

  // ---- a browser preview has no shell: the same rule runs here on pointer events, so it can be checked
  useEffect(() => {
    if (inTauri) return;
    const rule = (previewRule.current = new RestRule());
    let x = -1;
    let y = -1;
    let held = false;
    let pressed = false;
    let typed = false;
    let inside = false;
    const move = (e: PointerEvent) => {
      x = e.clientX;
      y = e.clientY;
      held = e.buttons !== 0;
    };
    const down = (e: PointerEvent) => {
      move(e);
      held = true;
      pressed = true;
    };
    const key = () => {
      typed = true;
    };
    const out = () => {
      x = -1;
      y = -1;
    };
    const tick = window.setInterval(() => {
      const now = inRect(hitRef.current, x, y);
      if (now !== inside) {
        inside = now;
        onHover(now, x);
      }
      rule.mode = hoverModeRef.current;
      rule.delayMs = hoverDelayRef.current;
      const fire = rule.step({
        at: performance.now(), x, y, inside: now, button: held || pressed, fullscreen: hiddenRef.current,
        typing: typed && !(held || pressed),
      });
      pressed = false;
      typed = false;
      if (fire) onRest();
    }, 16);
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerdown", down);
    window.addEventListener("pointerup", move);
    window.addEventListener("keydown", key);
    window.addEventListener("wheel", key, { passive: true });
    document.documentElement.addEventListener("pointerleave", out);
    window.addEventListener("blur", out);
    return () => {
      clearInterval(tick);
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerdown", down);
      window.removeEventListener("pointerup", move);
      window.removeEventListener("keydown", key);
      window.removeEventListener("wheel", key);
      document.documentElement.removeEventListener("pointerleave", out);
      window.removeEventListener("blur", out);
      previewRule.current = null;
    };
  }, [onHover, onRest]);

  // Drop notes for approvals that closed without an answer from here (timed out, answered in the terminal).
  useEffect(() => {
    const open = new Set(s.permissions.map((p) => p.id));
    for (const id of permissionNotes.keys()) if (!open.has(id)) permissionNotes.delete(id);
    for (const id of questionDrafts.keys()) if (!open.has(id)) forgetQuestion(id);
  }, [s.permissions]);

  // Chimes double the visual change: rising when an agent needs you, falling when one finishes.
  // The "listening" sound is played by the core, at the moment recording starts.
  useEffect(() => core.onEvent((e) => {
    if (core.get().settings["sounds.enabled"] === false) return;
    if (e.type === "agent.permission" || e.type === "confirm.request") chime("attention");
    else if (e.type === "notify" && e.payload.kind === "agent_done") chime("done");
    else if (e.type === "notify" && e.payload.kind === "timer") chime("timer");
    else if (e.type === "notify" && e.payload.kind === "event") chime("attention");
  }), [core]);

  // The core asks for the chat window ("open chat" said or typed); the notch is the one that can open windows.
  useEffect(() => core.onEvent((e) => {
    if (e.type === "ui.open" && e.payload?.window === "chat") openChat(e.payload.conv);
  }), [core]);

  /** A notice's button: a finished research opens in the chat, or its saved file opens. */
  const noticeAction = useCallback((n: Notice, id: string) => {
    core.dismissNotice(n.id);
    if (id === "open_chat") openChat(n.conv);
    else if (id === "open_file" && n.research) core.request("research.open", { id: n.research }).catch(() => {});
  }, [core]);
  const continueInChat = useCallback(() => {
    const conv = core.get().reply?.conv;
    openChat(conv);
    setReplyVisible(false);
    core.clearReply();
  }, [core]);

  useEffect(() => {
    if (!typing && !hovering && panelOpen && !pinned) {
      const t = window.setTimeout(() => setPanelOpen(false), HOVER_OUT_MS);
      return () => clearTimeout(t);
    }
  }, [typing, hovering, panelOpen, pinned]);

  // A session opened from a notice is shown expanded once, not every time the panel opens.
  useEffect(() => {
    if (!panelOpen) setOpenSession(null);
  }, [panelOpen]);

  // ---- report the island's rectangle so only it takes the mouse: the island's own box and a few px. Over a
  // fullscreen app the idle island hides, and the rest (an answer, a notice, listening) still shows but lets the
  // mouse through to the app, so it never holds the top centre of a video or a game; only cards that need the
  // owner (an approval, a confirmation) or a file being dropped take it. Layout offsets ignore the stage's slide
  // transform, so the rectangle is right at once when it slides back in (a ResizeObserver doesn't see transforms).
  const stageHidden = hidden && mode === "compact";
  const passThrough = hidden && !takesMouseOverFullscreen(mode);
  useLayoutEffect(() => {
    const el = islandRef.current;
    if (!el) return;
    const report = () => {
      const box = { left: el.offsetLeft, width: el.offsetWidth, bottom: el.offsetTop + el.offsetHeight };
      hitRef.current = hitRectFor(box, mode === "compact", passThrough);
      invoke("set_hit_rect", hitRef.current);
      if (DEBUG_HIT) setDebugHit(hitRef.current);
    };
    report();
    const ro = new ResizeObserver(report);
    ro.observe(el);
    return () => ro.disconnect();
  }, [mode, passThrough]);

  const mood = moodFor(s, mode);
  const spring = reduce ? { duration: 0 } : { type: "spring" as const, stiffness: 420, damping: 34, mass: 0.9 };
  const noticeCard = mode === "notice" && !!s.notices[0]?.actions?.length;
  const expanded = !["compact", "listening", "thinking", "notice", "drop"].includes(mode) || (mode === "thinking" && !!s.partial)
    || noticeCard;

  const busyAgents = agents.waiting + agents.working > 0;
  return (
    // Clicks are caught on the stage but count only on the island itself (onIslandClick).
    <div className={`stage ${stageHidden ? "stage-hidden" : ""}`} onClick={onIslandClick} onPointerMove={onPointerMove}>
      <motion.div
        ref={islandRef}
        className={`island mode-${mode} tint-${mood} ${expanded ? "expanded" : ""}`}
        layout
        initial={false}
        animate={{ width: mode === "compact" ? compactWidth(activity, busyAgents, !!s.capturing)
          : mode === "listening" && s.heard ? LISTENING_WORDS_WIDTH : noticeCard ? NOTICE_CARD_WIDTH : WIDTH[mode],
          borderRadius: expanded ? 26 : 17 }}
        transition={spring}
        role="region"
        aria-label="Atlas"
      >
        <AnimatePresence mode="popLayout" initial={false}>
          <motion.div
            key={mode}
            className="island-content"
            // A plain crossfade with a 2 px settle: crisp text the whole way, no blur.
            initial={reduce ? false : { opacity: 0, y: -2 }}
            animate={{ opacity: 1, y: 0, transition: { delay: reduce ? 0 : 0.08, duration: 0.18, ease: "easeOut" } }}
            exit={reduce ? { opacity: 0, transition: { duration: 0 } } : { opacity: 0, transition: { duration: 0.1 } }}
          >
            {mode === "compact" && (
              <Compact s={s} mood={mood} activity={activity} agents={agents} glance={hovering ? glance : null} />
            )}
            {mode === "screen" && <Viewing mood={mood} onStop={stopViewing} />}
            {mode === "listening" && <Listening heard={s.heard} mood={mood} onStop={hovering ? stop : undefined} />}
            {mode === "thinking" && <Thinking s={s} mood={mood} onStop={hovering ? stop : undefined} />}
            {mode === "reply" && s.reply && (
              <Reply s={s} mood={mood} onClose={dismissReply} onStop={s.voice.state === "speaking" ? stop : undefined}
                onCopy={() => navigator.clipboard?.writeText(s.reply!.text)} core={core}
                onContinue={s.reply.conv ? continueInChat : undefined} />
            )}
            {mode === "permission" && (
              <div className="expanded-body"><PermissionCard p={s.permissions[0]} core={core} more={s.permissions.length - 1} /></div>
            )}
            {mode === "confirm" && <div className="expanded-body"><ConfirmCard c={s.confirms[0]} core={core} /></div>}
            {mode === "suggest" && suggestion && (
              <div className="expanded-body">
                <SuggestionCard m={suggestion} core={core} onLater={() => setLaterId(suggestion.id)} />
              </div>
            )}
            {mode === "panel" && (
              <ErrorBoundary resetKey={tab}>
                <Panel core={core} tab={tab} setTab={setTab} onTyping={setTyping} focusCommand={focusCommand}
                  pinned={pinned} onClose={closePanel} openSession={openSession} />
                {/* The panel hides the thinking and answer views, so on Now (where the ask bar is)
                    a compact row shows the work in progress and the answer. */}
                {tab === "now" && s.voice.state === "listening" && (
                  <div className="inset row" style={{ margin: "0 14px 14px" }} role="status">
                    <span className="muted small">Listening</span>
                    <span className="spacer" />
                    <StopButton onStop={stop} />
                  </div>
                )}
                {tab === "now" && (s.phase === "thinking" || (replyVisible && s.reply)) && (
                  <PanelAnswer s={s} onClose={dismissReply} onStop={stop} onCopy={() => navigator.clipboard?.writeText(s.reply?.text ?? "")}
                    core={core} onContinue={s.reply?.conv ? continueInChat : undefined} />
                )}
              </ErrorBoundary>
            )}
            {mode === "drop" && (
              <div className="bar drop-bar">
                <Eyes mood="listening" />
                <span className="bar-label">
                  <strong>Drop to put {dragging > 1 ? `${dragging} files` : "it"} on the shelf</strong>
                </span>
              </div>
            )}
            {mode === "notice" && s.notices[0]?.actions?.length ? (
              // A notice with buttons (research ready: Open in chat / Open file) opens up so they can be pressed.
              <div className="expanded-body notice-card" role="status">
                <div className="row">
                  <Eyes mood="happy" size={0.8} />
                  <strong className="truncate">{s.notices[0].title}</strong>
                  <span className="spacer" />
                  <button className="icon-btn sm" aria-label="Dismiss" title="Dismiss"
                    onClick={(e) => { e.stopPropagation(); core.dismissNotice(s.notices[0].id); }}><X size={14} /></button>
                </div>
                {s.notices[0].body && <p className="notice-body">{s.notices[0].body}</p>}
                <div className="card-actions">
                  <span className="spacer" />
                  {s.notices[0].actions.map((a, i) => (
                    <button key={a.id} className={`btn ${i === 0 ? "btn-primary" : ""}`}
                      onClick={(e) => { e.stopPropagation(); noticeAction(s.notices[0], a.id); }}>{a.label}</button>
                  ))}
                </div>
              </div>
            ) : mode === "notice" && s.notices[0] && (
              <div className={`bar ${s.notices[0].kind === "agent_done" ? "clickable" : ""}`}
                title={s.notices[0].kind === "agent_done" ? "Open in Agents" : undefined}>
                {/* A notice that needs the user: the eyes turn toward its words. */}
                <Eyes mood={{ agent_done: "happy", welcome: "idle", message: "idle" }[s.notices[0].kind] as Mood ?? "alert"}
                  look={["agent_done", "welcome", "message"].includes(s.notices[0].kind) ? null : "right"} />
                <span className="bar-label truncate">
                  <strong>{s.notices[0].title}</strong>
                  {s.notices[0].body ? <span className="muted"> · {s.notices[0].body}</span> : null}
                </span>
              </div>
            )}
          </motion.div>
        </AnimatePresence>
        {viewing && mode !== "screen" && <ViewingStrip onStop={stopViewing} />}
      </motion.div>
      {debugHit && (
        <div aria-hidden className="debug-hit" style={{ position: "fixed", left: debugHit.x, top: debugHit.y, width: debugHit.w,
          height: debugHit.h, outline: "1px dashed #ff453a", pointerEvents: "none" }} />
      )}
    </div>
  );
}

/** A phone is viewing the screen (core/buddy/screenshare.py). The orange dot is the same privacy cue
 * as a phone's "in use" dot; Stop cuts every viewer off at once. */
function Viewing({ mood, onStop }: { mood: Mood; onStop: () => void }) {
  return (
    <div className="bar" role="status">
      <Eyes mood={mood} />
      <span className="share-dot" aria-hidden />
      <span className="bar-label truncate"><strong>Phone is viewing your screen</strong></span>
      <span className="spacer" />
      <button type="button" className="stop-btn" aria-label="Stop the phone viewing your screen"
        onClick={(e) => { e.stopPropagation(); onStop(); }}>
        <Square size={9} fill="currentColor" aria-hidden /> Stop
      </button>
    </div>
  );
}

/** The same news under any other presentation (listening, an answer, an approval, the panel). */
function ViewingStrip({ onStop }: { onStop: () => void }) {
  return (
    <div className="share-strip" role="status">
      <span className="share-dot" aria-hidden />
      <span className="truncate">Phone is viewing your screen</span>
      <span className="spacer" />
      <button type="button" className="stop-btn" aria-label="Stop the phone viewing your screen"
        onClick={(e) => { e.stopPropagation(); onStop(); }}>Stop</button>
    </div>
  );
}

function Compact({ s, mood, activity, agents, glance }: {
  s: State; mood: Mood; activity: Activity | null; agents: AgentCount; glance: Look;
}) {
  // At rest the island is Atlas's face, plus at most one live thing (a timer, music playing, what's next within
  // the hour), and a red dot at each end while agents work. Their controls are in the panel, a rest or a click
  // away. Anything that needs the user (an approval, a finished agent, a timer going off) still grows the island
  // on its own. The camera, while on, always shows beside the eyes: using it must never be invisible.
  const soonTimer = activity?.kind === "timer" && activity.at - Date.now() / 1000 < 60;
  // The eyes glance at the pointer resting on the island, else turn toward a timer about to ring.
  const look: Look = glance ?? (soonTimer ? "right" : null);
  const busy = agents.waiting + agents.working > 0;
  const camera = s.capturing && <Camera size={13} className="cam-on" aria-label="Camera in use" />;
  if (!activity && !busy) {
    return (
      <div className="bar compact centered">
        <Eyes mood={mood} look={look} />
        {camera}
      </div>
    );
  }
  // Agents at work: one red dot at each end, both pulsing when one needs the user. One label for the pair.
  const dot = (side: "left" | "right") => (
    <span className={`edge-dot ${side}${agents.waiting ? " waiting" : ""}`}
      {...(side === "left" ? { role: "img", "aria-label": agentLabel(agents) } : { "aria-hidden": true })} />
  );
  return (
    <div className={`bar compact live${activity ? "" : " centered"}`}>
      {busy && dot("left")}
      <Eyes mood={mood} look={look} />
      {camera}
      {activity && <LiveActivity a={activity} />}
      {activity && <span className="spacer" />}
      {/* Music: the moving bars sit at the trailing end, as in the Dynamic Island, apart from the eyes. */}
      {activity?.kind === "music" && <span className="eq eq-live" aria-hidden><span /><span /><span /></span>}
      {busy && dot("right")}
    </div>
  );
}

function LiveActivity({ a }: { a: Activity }) {
  if (a.kind === "timer") {
    return (
      <span className="live-item" title={a.label}>
        <TimerIcon size={13} className="live-icon timer-icon" aria-hidden />
        <Countdown at={a.at} label={a.label} />
      </span>
    );
  }
  if (a.kind === "music") {
    return (
      <span className="live-item" title={[a.title, a.artist].filter(Boolean).join(" · ")}>
        <span className="truncate"><strong>{a.title}</strong>{a.artist && <span className="muted"> · {a.artist}</span>}</span>
      </span>
    );
  }
  return (
    <span className="live-item" title={a.title}>
      <CalendarClock size={13} className="live-icon" aria-hidden />
      <span className="truncate"><strong>{a.title}</strong><span className="muted"> · {soonLabel(a.at)}</span></span>
    </span>
  );
}

/** A countdown that ticks every second by itself, so the island doesn't re-render for it. */
export function Countdown({ at, label }: { at: number; label?: string }) {
  const [, tick] = useState(0);
  useEffect(() => {
    const t = setInterval(() => tick((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, []);
  const left = countdown(at);
  return <span className="mono countdown" aria-label={label ? `${label}: ${left} left` : undefined}>{left}</span>;
}

/** The listening pill. While a command is said, the words heard so far replace "Listening"; the newest words
 * stay in view. The final words replace them in the thinking view. */
function Listening({ heard, mood, onStop }: { heard: string; mood: Mood; onStop?: () => void }) {
  return (
    <div className="bar">
      <Eyes mood={mood} />
      {heard
        ? <span className="bar-label truncate heard" aria-live="polite" title={heard}>{lastWords(heard, 52)}</span>
        : <span className="bar-label">Listening</span>}
      <span className="spacer" />
      {onStop ? <StopButton onStop={onStop} /> : <Wave />}
    </div>
  );
}

/** The end of the text, cut at a word, so the newest words are the ones that show. */
export function lastWords(text: string, max: number): string {
  const t = text.trim();
  if (t.length <= max) return t;
  const cut = t.slice(t.length - max);
  const space = cut.indexOf(" ");
  return "…" + (space > 0 && space < 16 ? cut.slice(space + 1) : cut);
}

/** Shown while the pointer is on the notch and Atlas is busy. */
function StopButton({ onStop }: { onStop: () => void }) {
  return (
    <button className="stop-btn" aria-label="Stop Atlas" onClick={(e) => { e.stopPropagation(); onStop(); }}>
      <Square size={9} fill="currentColor" aria-hidden /> Stop
    </button>
  );
}

function Thinking({ s, mood, onStop }: { s: State; mood: Mood; onStop?: () => void }) {
  const label = s.phase !== "thinking" ? "Got it" : s.step ? `Using ${s.step.replace(/_/g, " ")}` : s.tier === "claude" ? "Asking Claude" : "Thinking";
  return (
    <div>
      <div className="bar">
        <Eyes mood={mood} />
        <span className="bar-label truncate">{s.phase === "thinking" ? s.request || s.transcript : ""}</span>
        <span className="spacer" />
        {onStop ? <StopButton onStop={onStop} /> : <span className="working-label small">{label}</span>}
      </div>
      {s.partial && <p className="reply-text partial">{s.partial}</p>}
    </div>
  );
}

function Reply({ s, mood, onClose, onCopy, onStop, core, onContinue }: {
  s: State; mood: Mood; onClose: () => void; onCopy: () => void; onStop?: () => void; core: CoreClient;
  /** Open this conversation in the chat window. */
  onContinue?: () => void;
}) {
  return (
    <div className="expanded-body">
      <div className="row">
        <Eyes mood={mood} size={0.8} />
        <span className="muted small truncate">{s.request}</span>
        <span className="spacer" />
        {onStop && <StopButton onStop={onStop} />}
        {onContinue && <ContinueButton onClick={onContinue} />}
        <button className="icon-btn sm" aria-label="Copy answer" title="Copy" onClick={onCopy}><Copy size={13} /></button>
        <button className="icon-btn sm" aria-label="Dismiss" title="Dismiss" onClick={() => { if (onStop) onStop(); onClose(); }}><X size={14} /></button>
      </div>
      <p className="reply-text" aria-live="polite">{s.reply?.text}</p>
      <Sources sources={s.reply?.sources} core={core} />
    </div>
  );
}

/** Thinking or the answer, as one row under the open panel. */
/** "Continue in chat": the answer's conversation opens in the chat window. */
function ContinueButton({ onClick }: { onClick: () => void }) {
  return (
    <button className="icon-btn sm" aria-label="Continue in chat" title="Continue in chat"
      onClick={(e) => { e.stopPropagation(); onClick(); }}>
      <MessageSquare size={13} />
    </button>
  );
}

function PanelAnswer({ s, onClose, onCopy, onStop, core, onContinue }: {
  s: State; onClose: () => void; onCopy: () => void; onStop: () => void; core: CoreClient; onContinue?: () => void;
}) {
  const thinking = s.phase === "thinking";
  const label = s.step ? `Using ${s.step.replace(/_/g, " ")}` : s.tier === "claude" ? "Asking Claude" : "Working on it…";
  return (
    <div className="inset" style={{ margin: "0 14px 14px" }} role="status" aria-live="polite">
      <div className="row">
        <span className="muted small truncate">{s.request || s.transcript}</span>
        <span className="spacer" />
        {thinking ? (
          <>
            <span className="working-label small nowrap">{label}</span>
            <StopButton onStop={onStop} />
          </>
        ) : (
          <>
            {s.voice.state === "speaking" && <StopButton onStop={onStop} />}
            {s.reply?.tier && <span className="muted small nowrap">{tierName(s.reply.tier)}</span>}
            {onContinue && <ContinueButton onClick={onContinue} />}
            <button className="icon-btn sm" aria-label="Copy answer" title="Copy" onClick={onCopy}><Copy size={13} /></button>
            <button className="icon-btn sm" aria-label="Dismiss" title="Dismiss" onClick={onClose}><X size={14} /></button>
          </>
        )}
      </div>
      {thinking
        ? s.partial && <p className="reply-text" style={{ margin: 0, fontSize: "var(--fs-body)", maxHeight: 160 }}>{s.partial}</p>
        : <p className="reply-text" style={{ margin: 0, fontSize: "var(--fs-body)", maxHeight: 200 }}>{s.reply?.text}</p>}
      {!thinking && <Sources sources={s.reply?.sources} core={core} max={3} />}
    </div>
  );
}

/** Short names for the tier an answer came from; free providers keep their own name. */
function tierName(tier: string): string {
  return ({ claude: "Claude", local: "Local", error: "Error" } as Record<string, string>)[tier] ?? tier;
}

function Wave() {
  return (
    <span className="wave" aria-hidden>
      {[0, 1, 2, 3, 4].map((i) => <span key={i} style={{ animationDelay: `${i * 0.11}s` }} />)}
    </span>
  );
}

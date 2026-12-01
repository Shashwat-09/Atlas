/**
 * The laptop screen, full screen on the phone (core/buddy/screenshare.py).
 *
 * The picture is the content; a small header (status, which monitor, Done) and a bottom toolbar
 * (Keyboard, Scroll, Back, Start, Esc) stay visible, because they are needed to finish the job
 * (HIG going-full-screen.md: "Continue to provide access to essential features and controls").
 *
 * Gestures, all on the picture:
 *   tap = click, double tap = double-click, press and hold = right-click,
 *   one-finger drag = scroll the laptop (or move the picture while zoomed in, unless Scroll is on),
 *   pinch = zoom (up to 6x) and move.
 * View only (the laptop's "Allow tapping and scrolling from the phone" is off): pinch and drag still
 * zoom and move the picture, double tap zooms, and a tap says why nothing happened.
 */
import { ArrowLeft, ArrowUpDown, CornerDownLeft, Delete, Keyboard, LayoutGrid, Lock, Send, X } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type PointerEvent as RPointerEvent } from "react";
import { initialStreamState, ScreenStream, type StreamState, type UrlMaker } from "./ScreenStream";

const MAX_ZOOM = 6;
const LONG_PRESS_MS = 550;
const DOUBLE_TAP_MS = 280;
const MOVE_SLOP = 10;
const SCROLL_PX_PER_NOTCH = 45;
const HINT_KEY = "atlas.screen.hint";

interface View { z: number; tx: number; ty: number }
interface Box { x: number; y: number; w: number; h: number }
interface Ripple { id: number; x: number; y: number; kind: string }

/** Where the picture sits in the stage before zoom: as large as fits, centred. */
function fit(stageW: number, stageH: number, fw: number, fh: number): Box {
  if (!fw || !fh || !stageW || !stageH) return { x: 0, y: 0, w: stageW, h: stageH };
  const s = Math.min(stageW / fw, stageH / fh);
  const w = fw * s;
  const h = fh * s;
  return { x: (stageW - w) / 2, y: (stageH - h) / 2, w, h };
}

/** Keep the zoomed picture over the stage: no empty band on a side it could cover. */
function clampView(v: View, base: Box, stageW: number, stageH: number): View {
  const z = Math.min(MAX_ZOOM, Math.max(1, v.z));
  const w = base.w * z;
  const h = base.h * z;
  const clampAxis = (t: number, size: number, stage: number, origin: number) => {
    if (size <= stage) return (stage - size) / 2 - origin; // smaller than the stage: centred
    return Math.min(-origin, Math.max(stage - size - origin, t));
  };
  return { z, tx: clampAxis(v.tx, w, stageW, base.x), ty: clampAxis(v.ty, h, stageH, base.y) };
}

export function ScreenView({ url, onClose }: { url: UrlMaker; onClose: () => void }) {
  const [st, setSt] = useState<StreamState>(initialStreamState);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const stageRef = useRef<HTMLDivElement>(null);
  const streamRef = useRef<ScreenStream | null>(null);
  const [stage, setStage] = useState({ w: 0, h: 0 });
  const [view, setView] = useState<View>({ z: 1, tx: 0, ty: 0 });
  const viewRef = useRef(view);
  viewRef.current = view;
  const [scrollMode, setScrollMode] = useState(false);
  const [keyboard, setKeyboard] = useState(false);
  const [text, setText] = useState("");
  const [toast, setToast] = useState("");
  const [ripples, setRipples] = useState<Ripple[]>([]);
  const [hint, setHint] = useState(false);
  const toastTimer = useRef(0);
  const inputRef = useRef<HTMLInputElement>(null);

  // ---- the stream
  useEffect(() => {
    const s = new ScreenStream(url, (img, w, h) => {
      const c = canvasRef.current;
      if (!c) return;
      if (c.width !== w || c.height !== h) {
        c.width = w;
        c.height = h;
      }
      c.getContext("2d")?.drawImage(img, 0, 0, w, h);
    }, setSt);
    streamRef.current = s;
    s.start();
    // The phone app went to the background (or the phone locked): stop viewing; come back on return.
    const vis = () => (document.visibilityState === "visible" ? s.resume() : s.pause());
    document.addEventListener("visibilitychange", vis);
    window.addEventListener("pagehide", vis);
    return () => {
      document.removeEventListener("visibilitychange", vis);
      window.removeEventListener("pagehide", vis);
      s.stop();
      streamRef.current = null;
    };
  }, [url]);

  // ---- the stage's size (rotation, the keyboard bar opening)
  useLayoutEffect(() => {
    const el = stageRef.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setStage({ w: el.clientWidth, h: el.clientHeight }));
    ro.observe(el);
    setStage({ w: el.clientWidth, h: el.clientHeight });
    return () => ro.disconnect();
  }, []);

  const base = fit(stage.w, stage.h, st.frameW, st.frameH);
  const baseRef = useRef(base);
  baseRef.current = base;
  const stageSize = useRef(stage);
  stageSize.current = stage;

  const applyView = useCallback((v: View) => {
    setView(clampView(v, baseRef.current, stageSize.current.w, stageSize.current.h));
  }, []);

  // A new monitor shape or a rotation: back to the whole screen. (Sharper pictures of the same screen, which
  // come while zoomed in, keep the zoom: only the shape counts.)
  const shape = st.frameW && st.frameH ? (st.frameW / st.frameH).toFixed(2) : "";
  useEffect(() => applyView({ z: 1, tx: 0, ty: 0 }), [shape, st.monitor, stage.w, stage.h, applyView]);

  // Sharper pictures while zoomed in: as many laptop pixels as the phone shows at this zoom (its real
  // pixels), up to the monitor's own width, so small text stays readable however far it is pinched.
  const monW = st.monitors.find((m) => m.index === st.monitor)?.width ?? 0;
  useEffect(() => {
    const want = Math.ceil((base.w * view.z * (window.devicePixelRatio || 1)) / 160) * 160;
    const width = Math.max(720, monW ? Math.min(monW, want) : Math.min(want, 1920));
    const t = window.setTimeout(() => streamRef.current?.setWidth(width), 400);
    return () => clearTimeout(t);
  }, [view.z, base.w, monW]);
  // Held upright, a wide laptop screen fills only a band of the phone: say how to make it bigger.
  const turnHint = stage.h > stage.w * 1.2 && st.frameW > st.frameH * 1.2 && view.z <= 1.01;

  // A one-time hint on how to use it.
  useEffect(() => {
    if (st.status !== "live") return;
    let seen = false;
    try { seen = localStorage.getItem(HINT_KEY) === "1"; } catch { /* private mode */ }
    if (seen) return;
    setHint(true);
    const t = window.setTimeout(() => {
      setHint(false);
      try { localStorage.setItem(HINT_KEY, "1"); } catch { /* private mode */ }
    }, 4500);
    return () => clearTimeout(t);
  }, [st.status]);

  const say = useCallback((msg: string) => {
    setToast(msg);
    clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToast(""), 3200);
  }, []);

  const canInput = st.status === "live" && st.allowInput && !st.locked;
  const canInputRef = useRef(canInput);
  canInputRef.current = canInput;

  const send = useCallback(async (msg: Record<string, unknown>) => {
    const s = streamRef.current;
    if (!s) return;
    const r = await s.input(msg);
    if (!r.ok && r.error) say(r.error);
  }, [say]);

  const ripple = useCallback((x: number, y: number, kind: string) => {
    const id = Date.now() + Math.random();
    setRipples((r) => [...r.slice(-3), { id, x, y, kind }]);
    window.setTimeout(() => setRipples((r) => r.filter((p) => p.id !== id)), 650);
  }, []);

  // ---- stage point (px from the stage's top left) -> picture fraction (0..1), or null when off it
  const toFrame = useCallback((sx: number, sy: number) => {
    const b = baseRef.current;
    const v = viewRef.current;
    const fx = (sx - b.x - v.tx) / (b.w * v.z);
    const fy = (sy - b.y - v.ty) / (b.h * v.z);
    if (fx < 0 || fx > 1 || fy < 0 || fy > 1) return null;
    return { x: fx, y: fy };
  }, []);

  // ---- gestures
  const g = useRef({
    pointers: new Map<number, { x: number; y: number }>(),
    start: { x: 0, y: 0, t: 0 },
    moved: false,
    multi: false,
    longFired: false,
    longTimer: 0,
    tapTimer: 0,
    lastTap: { x: 0, y: 0, t: 0 },
    pinch: null as null | { d: number; mx: number; my: number; v: View },
    drag: null as null | { x: number; y: number; v: View; mode: "pan" | "scroll"; acc: number; sentAt: number; at: { x: number; y: number } | null },
  });

  const local = (e: RPointerEvent) => {
    const r = stageRef.current!.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  };

  const startPinch = () => {
    const pts = [...g.current.pointers.values()];
    const [a, b] = pts;
    g.current.pinch = { d: Math.hypot(a.x - b.x, a.y - b.y) || 1, mx: (a.x + b.x) / 2, my: (a.y + b.y) / 2, v: viewRef.current };
  };

  const onDown = (e: RPointerEvent) => {
    if (e.pointerType === "mouse" && e.button !== 0) return;
    try { (e.currentTarget as Element).setPointerCapture(e.pointerId); } catch { /* not a live pointer */ }
    const p = local(e);
    const gs = g.current;
    gs.pointers.set(e.pointerId, p);
    clearTimeout(gs.longTimer);
    if (gs.pointers.size >= 2) {
      gs.multi = true;
      gs.drag = null;
      startPinch();
      return;
    }
    gs.multi = false;
    gs.moved = false;
    gs.longFired = false;
    gs.start = { x: p.x, y: p.y, t: Date.now() };
    gs.drag = null;
    gs.longTimer = window.setTimeout(() => {
      if (gs.moved || gs.multi || !canInputRef.current) return;
      const f = toFrame(p.x, p.y);
      if (!f) return;
      gs.longFired = true;
      navigator.vibrate?.(12);
      ripple(p.x, p.y, "long");
      void send({ action: "long_press", ...f });
    }, LONG_PRESS_MS);
  };

  const onMove = (e: RPointerEvent) => {
    const gs = g.current;
    if (!gs.pointers.has(e.pointerId)) return;
    const p = local(e);
    gs.pointers.set(e.pointerId, p);
    if (gs.pinch && gs.pointers.size >= 2) {
      const [a, b] = [...gs.pointers.values()];
      const d = Math.hypot(a.x - b.x, a.y - b.y);
      const mx = (a.x + b.x) / 2;
      const my = (a.y + b.y) / 2;
      const { v, d: d0, mx: mx0, my: my0 } = gs.pinch;
      const z = Math.min(MAX_ZOOM, Math.max(1, v.z * (d / d0)));
      const bs = baseRef.current;
      // The picture point under the fingers' first midpoint follows the midpoint.
      const px = (mx0 - bs.x - v.tx) / v.z;
      const py = (my0 - bs.y - v.ty) / v.z;
      applyView({ z, tx: mx - bs.x - px * z, ty: my - bs.y - py * z });
      return;
    }
    if (gs.multi) return;
    const dx = p.x - gs.start.x;
    const dy = p.y - gs.start.y;
    if (!gs.moved && Math.hypot(dx, dy) < MOVE_SLOP) return;
    if (!gs.moved) {
      gs.moved = true;
      clearTimeout(gs.longTimer);
      const zoomed = viewRef.current.z > 1.01;
      const mode = scrollMode || !zoomed ? (canInputRef.current ? "scroll" : zoomed ? "pan" : null) : "pan";
      if (!mode) return;
      gs.drag = { x: p.x, y: p.y, v: viewRef.current, mode, acc: 0, sentAt: 0, at: toFrame(gs.start.x, gs.start.y) };
      return;
    }
    const dr = gs.drag;
    if (!dr) return;
    if (dr.mode === "pan") {
      applyView({ z: dr.v.z, tx: dr.v.tx + (p.x - dr.x), ty: dr.v.ty + (p.y - dr.y) });
      return;
    }
    // Scroll: the finger moves the page, as on the phone itself. Wheel up (+) moves the page down.
    dr.acc += p.y - dr.y;
    dr.y = p.y;
    const now = Date.now();
    const notches = dr.acc / SCROLL_PX_PER_NOTCH;
    if (Math.abs(notches) >= 0.5 && now - dr.sentAt > 70) {
      dr.sentAt = now;
      dr.acc = 0;
      const at = dr.at ?? { x: 0.5, y: 0.5 };
      void send({ action: "scroll", x: at.x, y: at.y, dy: Math.round(notches * 10) / 10 });
    }
  };

  const onUp = (e: RPointerEvent) => {
    const gs = g.current;
    if (!gs.pointers.has(e.pointerId)) return;
    gs.pointers.delete(e.pointerId);
    clearTimeout(gs.longTimer);
    if (gs.pointers.size === 1 && gs.multi) {
      startPinch(); // still one finger down: ignore it until it lifts
      gs.pinch = null;
      return;
    }
    if (gs.pointers.size > 0) return;
    gs.pinch = null;
    gs.drag = null;
    if (gs.multi || gs.moved || gs.longFired || e.type === "pointercancel") return;
    if (Date.now() - gs.start.t > LONG_PRESS_MS) return;
    const { x, y } = gs.start;
    const now = Date.now();
    const second = now - gs.lastTap.t < DOUBLE_TAP_MS + 120 && Math.hypot(x - gs.lastTap.x, y - gs.lastTap.y) < 30;
    if (second) {
      clearTimeout(gs.tapTimer);
      gs.lastTap.t = 0;
      if (!canInputRef.current) {
        // View only: double tap zooms in on that spot, or back out.
        const v = viewRef.current;
        const bs = baseRef.current;
        if (v.z > 1.01) applyView({ z: 1, tx: 0, ty: 0 });
        else {
          const z = 2.5;
          const px = (x - bs.x - v.tx) / v.z;
          const py = (y - bs.y - v.ty) / v.z;
          applyView({ z, tx: x - bs.x - px * z, ty: y - bs.y - py * z });
        }
        return;
      }
      const f = toFrame(x, y);
      if (f) {
        ripple(x, y, "double");
        void send({ action: "double_tap", ...f });
      }
      return;
    }
    gs.lastTap = { x, y, t: now };
    clearTimeout(gs.tapTimer);
    gs.tapTimer = window.setTimeout(() => {
      if (!canInputRef.current) {
        if (st.status === "live") say(st.locked ? "The laptop is locked." : "View only. Turn on tapping in Atlas Settings on the laptop.");
        return;
      }
      const f = toFrame(x, y);
      if (!f) return;
      ripple(x, y, "tap");
      void send({ action: "tap", ...f });
    }, DOUBLE_TAP_MS);
  };

  // ---- toolbar
  const key = (k: string) => {
    if (!canInput) return;
    void send({ action: "key", key: k });
  };
  const sendText = () => {
    if (!canInput) return;
    if (text) {
      void send({ action: "text", text });
      setText("");
    } else {
      void send({ action: "key", key: "enter" });
    }
  };
  const toggleKeyboard = () => {
    const next = !keyboard;
    setKeyboard(next);
    // Focus inside the tap itself, or iOS won't raise the keyboard.
    if (next) inputRef.current?.focus();
  };
  useEffect(() => { if (keyboard) inputRef.current?.focus(); }, [keyboard]);

  const statusText = st.status === "live"
    ? (st.locked ? "Laptop is locked" : st.allowInput ? "Live" : "Live · view only")
    : st.status === "connecting" ? "Connecting…" : st.status === "paused" ? "Paused" : "Not viewing";

  const showViewOnly = st.status === "live" && !st.allowInput;

  return (
    <div className="sv" role="dialog" aria-label="Laptop screen">
      <header className="sv-top">
        <span className={`sv-dot ${st.status === "live" && !st.locked ? "on" : ""}`} aria-hidden />
        <div className="sv-title">
          <strong>Laptop screen</strong>
          <span className="sv-sub" role="status">{statusText}</span>
        </div>
        {st.monitors.length > 1 && (
          <select className="sv-monitor" value={st.monitor} aria-label="Which screen"
            onChange={(e) => streamRef.current?.setMonitor(Number(e.target.value))}>
            {st.monitors.map((m) => <option key={m.index} value={m.index}>{m.label}</option>)}
          </select>
        )}
        <button className="sv-done" onClick={onClose}>Done</button>
      </header>

      {showViewOnly && (
        <p className="sv-banner">
          View only. To tap from here, turn on “Allow tapping and scrolling from the phone” in Atlas Settings on the laptop.
        </p>
      )}

      <div ref={stageRef} className="sv-stage" onPointerDown={onDown} onPointerMove={onMove} onPointerUp={onUp}
        onPointerCancel={onUp} onContextMenu={(e) => e.preventDefault()}>
        <canvas ref={canvasRef} className="sv-canvas" aria-label="Your laptop's screen"
          style={{ left: base.x, top: base.y, width: base.w, height: base.h,
            transform: `translate(${view.tx}px, ${view.ty}px) scale(${view.z})`,
            visibility: st.frameW ? "visible" : "hidden" }} />
        {ripples.map((r) => <span key={r.id} className={`sv-ripple ${r.kind}`} style={{ left: r.x, top: r.y }} />)}
        {view.z > 1.01 && <span className="sv-zoom" aria-hidden>{view.z.toFixed(1)}×</span>}
        {turnHint && st.status === "live" && !hint && <p className="sv-turn">Turn your phone sideways for a bigger picture, or pinch to zoom.</p>}
        {st.status === "live" && st.locked && (
          <div className="sv-over"><Lock size={28} aria-hidden /><p>The laptop is locked.</p><p className="sub">The picture comes back once it's unlocked.</p></div>
        )}
        {st.status === "connecting" && !st.frameW && <div className="sv-over"><span className="sv-spin" aria-hidden /><p>Connecting to the laptop…</p></div>}
        {st.status === "ended" && (
          <div className="sv-over">
            <p>{st.message || "Not viewing the screen."}</p>
            {st.canRetry && <button className="sv-btn" onClick={() => streamRef.current?.start()}>Try Again</button>}
          </div>
        )}
        {hint && st.status === "live" && (
          <p className="sv-hint">{canInput ? "Tap to click · Hold to right-click · Drag to scroll · Pinch to zoom" : "Pinch to zoom · Double-tap to zoom in"}</p>
        )}
        {toast && <p className="sv-toast" role="alert">{toast}</p>}
      </div>

      {keyboard && (
        <form className="sv-keys" onSubmit={(e) => { e.preventDefault(); sendText(); }}>
          <input ref={inputRef} value={text} onChange={(e) => setText(e.target.value)} disabled={!canInput}
            placeholder={canInput ? "Type on the laptop" : "Tapping is off"} aria-label="Text to type on the laptop"
            enterKeyHint="send" autoCapitalize="off" autoComplete="off" spellCheck={false} />
          <button type="button" className="sv-key" aria-label="Backspace" disabled={!canInput} onClick={() => key("backspace")}>
            <Delete size={20} />
          </button>
          {text ? (
            <button type="submit" className="sv-key accent" aria-label="Type it" disabled={!canInput}><Send size={18} /></button>
          ) : (
            <button type="submit" className="sv-key" aria-label="Enter" disabled={!canInput}><CornerDownLeft size={20} /></button>
          )}
        </form>
      )}

      <nav className="sv-tools" aria-label="Laptop keys">
        <button aria-pressed={keyboard} className={keyboard ? "on" : ""} disabled={!canInput} onClick={toggleKeyboard}>
          <Keyboard size={22} /><span>Keyboard</span>
        </button>
        <button aria-pressed={scrollMode} className={scrollMode ? "on" : ""} disabled={!canInput} onClick={() => setScrollMode((v) => !v)}>
          <ArrowUpDown size={22} /><span>Scroll</span>
        </button>
        <button disabled={!canInput} onClick={() => key("back")}><ArrowLeft size={22} /><span>Back</span></button>
        <button disabled={!canInput} onClick={() => key("win")}><LayoutGrid size={22} /><span>Start</span></button>
        <button disabled={!canInput} onClick={() => key("esc")}><X size={22} /><span>Esc</span></button>
      </nav>
    </div>
  );
}

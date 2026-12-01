/**
 * Atlas's eyes: the one signature element. They carry state at a glance, the
 * way the Dynamic Island's compact view carries a timer or a score.
 * Colour is never the only signal: shape changes with every state too.
 *
 * At rest they look slowly from side to side, right to left, like someone glancing around a room: a slow glide,
 * a pause of a second or three, now and then a rest in the middle, and a blink. When something needs the user,
 * they turn toward it (`look`). With reduced motion they stay still and don't blink.
 */
import { motion, useReducedMotion } from "motion/react";
import { useEffect, useState } from "react";

export type Mood = "idle" | "listening" | "thinking" | "speaking" | "happy" | "alert" | "asleep" | "offline"
  /** Reading the screen to its right (Agents Office). */
  | "working";

/** Where something wants attention, seen from the eyes: they turn that way ("ahead": up, straight at you). */
export type Look = "left" | "right" | "ahead" | null;

const COLOR: Record<Mood, string> = {
  idle: "var(--accent)", listening: "var(--accent)", thinking: "var(--accent)", speaking: "var(--accent)",
  happy: "var(--ok)", alert: "var(--warn)", asleep: "var(--text-3)", offline: "var(--text-3)", working: "var(--accent)",
};

/** How far the gaze goes, in eye-widths times size (the eyes are 6 px wide at size 1). */
const REACH = 2.4;

type Gaze = { x: number; secs: number };

/** The next place to look while scanning, and how long the glide there takes. */
function nextGaze(from: number): Gaze {
  // Mostly a sweep to the other side (right to left, then back); sometimes a rest in the middle.
  const middle = from !== 0 && Math.random() < 0.15;
  const x = middle ? 0 : from > 0 ? -(0.7 + Math.random() * 0.3) : 0.7 + Math.random() * 0.3;
  return { x, secs: 1.1 + Math.abs(x - from) * (0.7 + Math.random() * 0.5) };
}

/** decorative: the state is written next to the eyes, so screen readers skip them. */
export function Eyes({ mood, size = 1, decorative = false, look = null }: {
  mood: Mood; size?: number; decorative?: boolean; look?: Look;
}) {
  const reduce = useReducedMotion();
  const [blink, setBlink] = useState(false);
  const [gaze, setGaze] = useState<Gaze>({ x: 0, secs: 0.6 });
  const scanning = mood === "idle" && !look && !reduce;

  useEffect(() => {
    if (reduce || mood === "asleep" || mood === "offline") return;
    let t: number;
    const timers: number[] = [];
    const loop = () => {
      t = window.setTimeout(() => {
        setBlink(true);
        timers.push(window.setTimeout(() => setBlink(false), 130));
        // Now and then a double blink, as people do.
        if (Math.random() < 0.18) {
          timers.push(window.setTimeout(() => setBlink(true), 260));
          timers.push(window.setTimeout(() => setBlink(false), 390));
        }
        loop();
      }, 3200 + Math.random() * 3800);
    };
    loop();
    return () => { clearTimeout(t); timers.forEach(clearTimeout); };
  }, [mood, reduce]);

  // Scanning: glide, pause, glide. The first move starts from the right, so it reads right to left.
  useEffect(() => {
    if (!scanning) {
      setGaze({ x: 0, secs: 0.5 });
      return;
    }
    let t: number;
    let at = 0;
    const step = (first: boolean) => {
      const g = first ? { x: 0.8, secs: 1.4 } : nextGaze(at);
      at = g.x;
      setGaze(g);
      // Rest once the glide is over: a short look, or a longer one.
      const rest = 700 + Math.random() * (Math.random() < 0.3 ? 2600 : 1300);
      t = window.setTimeout(() => step(false), g.secs * 1000 + rest);
    };
    t = window.setTimeout(() => step(true), 900 + Math.random() * 1200);
    return () => clearTimeout(t);
  }, [scanning]);

  const w = 6 * size;
  const h = 11 * size;
  const shape = {
    idle: { scaleY: 1, y: 0, x: 0 },
    listening: { scaleY: 1.25, y: 0, x: 0 },
    thinking: { scaleY: 0.85, y: -1.5 * size, x: 1.5 * size },
    speaking: { scaleY: 1, y: 0, x: 0 },
    happy: { scaleY: 0.4, y: -1 * size, x: 0 },
    alert: { scaleY: 0.7, y: -2 * size, x: 0 },  // raised brows, not just a colour change
    asleep: { scaleY: 0.16, y: 2 * size, x: 0 },
    offline: { scaleY: 0.5, y: 1 * size, x: 0 },
    working: { scaleY: 0.85, y: 1 * size, x: 2.5 * size },
  }[mood];

  // Turned toward what needs attention, else scanning at rest, else the mood's own place.
  const lookX = look === "right" ? REACH * size : look === "left" ? -REACH * size : look === "ahead" ? 0 : null;
  const x = lookX ?? (scanning ? gaze.x * REACH * size : shape.x);
  const spring = { type: "spring" as const, stiffness: 500, damping: 28 };
  const xMove = lookX !== null ? { type: "spring" as const, stiffness: 260, damping: 22 }
    : scanning ? { duration: gaze.secs, ease: [0.45, 0, 0.35, 1] as const } : spring;

  return (
    <div className="eyes" {...(decorative ? { "aria-hidden": true } : { role: "img", "aria-label": `Atlas is ${mood}` })}
      style={{ display: "inline-flex", alignItems: "center", height: 18 * size, flex: "none", gap: 7 * size }}>
      {[0, 1].map((i) => (
        <motion.span
          key={i}
          className={`eye eye-${mood}`}
          style={{ display: "block", width: w, height: h, borderRadius: w, background: COLOR[mood], transformOrigin: "center" }}
          animate={{
            ...shape,
            // Speaking: a gentle bounce (still under reduced motion: the colour and position carry it).
            scaleY: blink ? 0.1 : mood === "speaking" && !reduce ? [1, 0.75, 1] : shape.scaleY,
            // Working: the gaze moves along the screen, as in reading.
            x: mood === "working" && !reduce ? [1 * size, 4 * size, 1 * size] : x,
            // Looking toward something lifts the gaze a little.
            y: lookX !== null ? shape.y - 0.5 * size : shape.y,
          }}
          transition={reduce ? { duration: 0 }
            : mood === "speaking" && !blink ? { duration: 0.45, repeat: Infinity, ease: "easeInOut", x: xMove }
            : mood === "working" ? { default: spring, x: { duration: 2.8, repeat: Infinity, ease: "easeInOut" } }
            : { default: spring, x: xMove }}
        />
      ))}
    </div>
  );
}

/**
 * The pixel office on a canvas. It only shows; everything in it can also be reached from the
 * list beside it, so it is hidden from screen readers and the keyboard.
 */
import { useEffect, useRef, useState, type PointerEvent } from "react";
import { counts, deskName, type Floor } from "./desks";
import { hit, paintFrame, paintNames, paintRoom, type Scene, type Theme } from "./paint";
import { daypart, lookFor, person, PERSON_W, type Sprite } from "./sprites";
import { makeLayout, WIDE_COLS, World } from "./world";

const FAST_MS = 33;
const SLOW_MS = 125;
const STILL_MS = 1000;

function useMedia(query: string): boolean {
  const [on, setOn] = useState(() => matchMedia(query).matches);
  useEffect(() => {
    const m = matchMedia(query);
    const f = () => setOn(m.matches);
    f();
    m.addEventListener("change", f);
    return () => m.removeEventListener("change", f);
  }, [query]);
  return on;
}

/** Whole device pixels per art pixel: as large as it goes while the desks still fit. */
function chooseScale(cssW: number, cssH: number | null, dpr: number, need: number): number {
  const least = Math.max(1, Math.round(1.5 * dpr));
  const most = Math.max(least, Math.round(3.2 * dpr));
  const minCols = cssW >= 560 ? WIDE_COLS + 1 : 11;
  for (let S = most; S > least; S--) {
    const W = Math.floor((cssW * dpr) / S);
    if (Math.floor((W - 10) / 16) < minCols) continue;
    if (cssH !== null && makeLayout(W, 0, need).H * S > cssH * dpr) continue;
    return S;
  }
  return least;
}

export function PixelOffice({ floor, connected, selected, onPick, fill, mail }: {
  floor: Floor;
  connected: boolean;
  selected: string | null;
  onPick: (sid: string | null) => void;
  /** Fill the height there is (and scroll inside); otherwise be as tall as the room. */
  fill: boolean;
  /** Told about every message a session picks up, so its envelope can fly. */
  mail: (fn: (sid: string) => void) => () => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const world = useRef<World>();
  world.current ??= new World();
  const [hovered, setHovered] = useState<string | null>(null);
  const [size, setSize] = useState<{ w: number; h: number; dpr: number } | null>(null);
  const theme: Theme = useMedia("(prefers-color-scheme: dark)") ? "dark" : "light";
  const reduced = useMedia("(prefers-reduced-motion: reduce)");
  const room = useRef<{ key: string; img: Sprite }>();
  const view = useRef<{ S: number; dpr: number }>({ S: 1, dpr: 1 });
  const wake = useRef<() => void>(() => {});
  // What the next frame draws; kept in a ref so the loop outlives renders.
  const now = useRef({ floor, connected, selected, hovered, theme, reduced });
  now.current = { floor, connected, selected, hovered, theme, reduced };

  useEffect(() => {
    const el = box.current!;
    const measure = () => {
      const next = { w: el.clientWidth, h: el.clientHeight, dpr: window.devicePixelRatio || 1 };
      setSize((p) => (p && p.w === next.w && p.dpr === next.dpr && (!fill || p.h === next.h) ? p : next));
    };
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    window.addEventListener("resize", measure);
    measure();
    return () => {
      ro.disconnect();
      window.removeEventListener("resize", measure);
    };
  }, [fill]);

  // A floor plan for this size, with a desk for everyone.
  const need = Math.max(floor.desks.length, 4);
  const planned = useRef(0);
  const plan = useRef("");
  if (size && size.w > 0) {
    if (need > planned.current) planned.current = need;
    const key = `${size.w}:${fill ? size.h : "auto"}:${size.dpr}:${planned.current}`;
    if (key !== plan.current) {
      plan.current = key;
      const h = fill ? size.h : null;
      const S = chooseScale(size.w, h, size.dpr, planned.current);
      const W = Math.floor((size.w * size.dpr) / S);
      const H = h === null ? 0 : Math.floor((h * size.dpr) / S);
      view.current = { S, dpr: size.dpr };
      world.current.setLayout(makeLayout(W, H, planned.current));
    }
  }
  const ready = plan.current !== "";

  useEffect(() => {
    world.current!.setReduced(reduced);
    wake.current();
  }, [reduced]);

  useEffect(() => {
    if (!ready) return;
    world.current!.sync(floor.desks);
    wake.current();
  }, [floor, ready]);

  useEffect(() => wake.current(), [connected, selected, hovered, theme, size]);

  useEffect(() => mail((sid) => {
    world.current!.mail("note", sid, false);
    wake.current();
  }), [mail]);

  useEffect(() => {
    let raf = 0;
    let timer = 0;
    let last = 0;
    const draw = (time: number) => {
      raf = 0;
      const cv = canvas.current, w = world.current!;
      if (!cv || !w.layout || document.hidden) return;
      const { S, dpr } = view.current;
      const since = last ? time - last : 0;
      if (last && since < FAST_MS - 4) return void (raf = requestAnimationFrame(draw));
      last = time;
      w.step(since);
      const l = w.layout;
      if (cv.width !== l.W * S || cv.height !== l.H * S) {
        cv.width = l.W * S;
        cv.height = l.H * S;
        cv.style.width = `${(l.W * S) / dpr}px`;
        cv.style.height = `${(l.H * S) / dpr}px`;
      }
      const n = now.current;
      const date = new Date();
      const part = daypart(date.getHours());
      const key = `${l.W}x${l.H}:${l.cols}:${l.stations.length}:${n.theme}:${part}`;
      if (room.current?.key !== key) room.current = { key, img: paintRoom(l, n.theme, part) };
      const g = cv.getContext("2d", { alpha: false })!;
      const scene: Scene = { world: w, desks: n.floor.desks, counts: counts(n.floor), connected: n.connected, theme: n.theme, part,
        selected: n.selected, hovered: n.hovered, reduced: n.reduced, now: date };
      g.imageSmoothingEnabled = false;
      g.setTransform(S, 0, 0, S, 0, 0);
      g.drawImage(room.current.img, 0, 0);
      paintFrame(g, scene);
      g.setTransform(1, 0, 0, 1, 0, 0);
      paintNames(g, scene, S, dpr, deskName);
      const pace = w.pace();
      if (pace === "fast") raf = requestAnimationFrame(draw);
      else timer = window.setTimeout(() => { raf = requestAnimationFrame(draw); }, pace === "slow" ? SLOW_MS : n.reduced ? 20 * STILL_MS : STILL_MS);
    };
    const start = () => {
      clearTimeout(timer);
      if (!raf && !document.hidden) raf = requestAnimationFrame(draw);
    };
    const visible = () => {
      if (document.hidden) return;
      last = 0;  // the room was paused, not fast-forwarded
      world.current!.layout && world.current!.snap();
      start();
    };
    wake.current = start;
    document.addEventListener("visibilitychange", visible);
    start();
    return () => {
      wake.current = () => {};
      cancelAnimationFrame(raf);
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", visible);
    };
  }, []);

  const under = (e: PointerEvent) => {
    const r = canvas.current!.getBoundingClientRect();
    const { S, dpr } = view.current;
    return hit(world.current!, floor.desks, ((e.clientX - r.left) * dpr) / S, ((e.clientY - r.top) * dpr) / S);
  };
  return (
    <div ref={box} className={`of-room ${fill ? "fill" : ""}`} aria-hidden>
      <canvas ref={canvas} style={{ cursor: hovered ? "pointer" : "default" }}
        onPointerMove={(e) => e.pointerType === "mouse" && setHovered(under(e))} onPointerLeave={() => setHovered(null)}
        onClick={(e) => onPick(under(e as unknown as PointerEvent))} />
    </div>
  );
}

/** One person's portrait, for the list and the panel. */
export function Portrait({ id, agent, scale = 2, asleep = false }: { id: string; agent: string; scale?: number; asleep?: boolean }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const g = ref.current!.getContext("2d")!;
    g.clearRect(0, 0, 16, 16);
    g.drawImage(person(lookFor(id), agent, "down", "stand", 0), 0, 0);
  }, [id, agent]);
  return <canvas ref={ref} className={`of-face ${asleep ? "away" : ""}`} width={PERSON_W} height={16} aria-hidden
    style={{ width: PERSON_W * scale, height: 16 * scale }} />;
}

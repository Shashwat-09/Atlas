/** Paints the office: the still room once, then people, screens and mail every frame. */
import { onScreen, type Desk } from "./desks";
import {
  bake, bubble, buddy, BUDDY_H, BUDDY_W, C, chair, clock, desk, envelope, FURNITURE, hash, monitor, MON_H, Pen, person,
  personKey, PERSON_W, ringDesk, RING_W, ROOM, screen, silhouette, small, whiteboard, windowPane, type BuddyMood, type Counts, type Daypart,
  type Dir, type Pose, type Sprite,
} from "./sprites";
import { MAIL_MS, T, WALL, type Actor, type Layout, type World } from "./world";

export type Theme = "light" | "dark";

// ------------------------------------------------------------------ the still room

export function paintRoom(l: Layout, theme: Theme, part: Daypart): Sprite {
  return bake(l.W, l.H, (p) => {
    const room = ROOM[theme];
    const g = p.g;
    const right = l.ox + l.cols * T;
    const floorY = WALL * T;
    const [f0, f1, f2] = room.floor;

    // Floor: planks, two shades, with staggered joints.
    p.r(0, floorY, l.W, l.H - floorY, f0);
    const seam = blend(f1, f2, 0.6), grain = blend(f1, f2, 0.4);
    for (let y = floorY, row = 0; y < l.H; y += 8, row++) {
      let x = -(hash(`plank${row}`) % 70);
      for (let i = 0; x < l.W; i++) {
        const w = 62 + (hash(`${row}:${i}`) % 34);
        const v = hash(`${row}/${i}`) % 6;
        p.r(x, y, w, 8, [f0, f1, f0, blend(f0, f1, 0.5), f1, f0][v]);
        if (v % 2) p.r(x + 10, y + 3, 12, 1, grain);
        if (v > 2) p.r(x + 38, y + 5, 7, 1, grain);
        p.r(x, y, 1, 8, seam);
        x += w;
      }
      p.r(0, y + 7, l.W, 1, seam);
    }

    // Sunlight through the windows.
    if (part === "day" || part === "dawn" || part === "dusk") {
      const c = part === "day" ? "rgba(255,246,214,0.20)" : "rgba(255,190,120,0.20)";
      const lean = part === "day" ? 8 : part === "dawn" ? 22 : -22;
      for (const w of l.windows) {
        g.fillStyle = c;
        for (let y = 0; y < 44; y++) {
          const x = Math.round(w.x + 3 + (lean * y) / 44);
          const gap = Math.max(1, Math.round(w.w / 18));
          const pane = Math.floor((w.w - 6) / gap);
          if (y % 22 === 21) continue;
          for (let i = 0; i < gap; i++) g.fillRect(x + i * pane, floorY + 4 + y, pane - 2, 1);
        }
      }
    }

    // Rugs.
    const { rug, rug2 } = l;
    p.ell(rug.x, rug.y, rug.rx, rug.ry, room.rug[2]);
    p.ell(rug.x, rug.y, rug.rx - 2, rug.ry - 2, room.rug[0]);
    p.ell(rug.x, rug.y, rug.rx - 6, rug.ry - 5, room.rug[1]);
    p.ell(rug.x, rug.y, rug.rx - 8, rug.ry - 7, room.rug[0]);
    p.r(rug2.x, rug2.y, rug2.w, rug2.h, room.rug2[2]);
    p.r(rug2.x + 2, rug2.y + 2, rug2.w - 4, rug2.h - 4, room.rug2[0]);
    for (let x = rug2.x + 5; x < rug2.x + rug2.w - 6; x += 6) {
      p.r(x, rug2.y + 4, 3, 1, room.rug2[1]);
      p.r(x, rug2.y + rug2.h - 5, 3, 1, room.rug2[1]);
    }
    for (let y = rug2.y + 1; y < rug2.y + rug2.h - 1; y += 2) {
      p.r(rug2.x - 2, y, 2, 1, room.rug2[1]);
      p.r(rug2.x + rug2.w, y, 2, 1, room.rug2[1]);
    }

    // The back wall.
    p.r(0, 0, l.W, floorY, room.wall);
    for (let x = l.ox - 4; x < right + 4; x += 12) p.r(x, 4, 1, 30, shade(room.wall, theme === "light" ? -6 : 5));
    p.r(0, 34, l.W, 11, room.wallLow);
    p.r(0, 33, l.W, 1, room.trim);
    for (let x = l.ox; x < right; x += 16) p.r(x, 36, 1, 8, shade(room.wallLow, -14));
    p.r(0, 44, l.W, 4, room.trim);
    p.r(0, 44, l.W, 1, shade(room.trim, 24));
    p.r(0, 0, l.W, 4, room.cap);
    p.r(0, 3, l.W, 1, shade(room.cap, 22));
    g.fillStyle = room.shade;
    g.fillRect(0, floorY, l.W, 4);
    g.fillRect(0, floorY, l.W, 2);

    for (const w of l.windows) g.drawImage(windowPane(w.w, part), w.x, 5);
    for (const pic of l.pictures) g.drawImage(FURNITURE.picture(pic.v), pic.x, 10);
    g.drawImage(FURNITURE.mat(), l.doorX + 1, floorY + 4);

    // Side and front walls.
    p.r(0, 0, l.ox - 2, l.H, room.cap);
    p.r(right + 2, 0, l.W - right - 2, l.H, room.cap);
    p.r(l.ox - 3, 3, 1, l.H, shade(room.cap, 22));
    p.r(right + 2, 3, 1, l.H, shade(room.cap, 22));
    const foot = l.rows * T + 1;
    p.r(0, foot, l.W, l.H - foot, room.cap);
    p.r(l.ox - 3, foot, l.cols * T + 6, 1, shade(room.cap, 22));
    g.fillStyle = room.shade;
    g.fillRect(l.ox - 2, floorY, 2, foot - floorY);

    // Shadows under everything that stands.
    const under = (x: number, y: number, rx: number, ry: number) => p.ell(Math.round(x), Math.round(y), rx, ry, room.shade);
    under(l.buddy.x, l.buddy.y + 18, 34, 18);
    for (const s of l.stations) {
      g.fillStyle = room.shade;
      const x = l.ox + s.c * T, y = s.r * T;
      g.fillRect(x + 2, y + 18, 46, 9);
      under(x + 24, y + 34, 10, 3);
    }
    for (const it of l.items) {
      const w = { sofa: 29, table: 18, plant: 9, fern: 8, shelf: 20, counter: 24, cooler: 7, lamp: 7, pingpong: 24, beanbag: 10 }[it.kind];
      under(it.x + w + (it.kind === "plant" ? 3 : 1), it.base, w, it.kind === "sofa" || it.kind === "counter" ? 4 : 3);
    }

    // The hour.
    const tint = { dawn: "rgba(255,176,150,0.08)", day: "", dusk: "rgba(190,80,90,0.12)", night: theme === "light" ? "rgba(58,34,66,0.20)" : "rgba(14,12,48,0.14)" }[part];
    if (tint) p.r(0, 0, l.W, l.H, tint);
    if (part === "night" || part === "dusk" || theme === "dark") {
      const glow = (x: number, y: number, r: number) => {
        for (const k of [1, 0.72, 0.46]) p.ell(Math.round(x), Math.round(y), Math.round(r * k), Math.round(r * k * 0.62), "rgba(255,204,120,0.10)");
      };
      const lamp = l.items.find((i) => i.kind === "lamp");
      if (lamp) glow(lamp.x + 7, lamp.base - 6, 46);
      for (const k of [1, 0.8]) p.ell(rug.x, rug.y, Math.round(rug.rx * k), Math.round(rug.ry * k), "rgba(139,156,255,0.10)");
      if (part === "night") for (const w of l.windows) p.r(w.x + 3, 8, w.w - 6, 22, "rgba(140,160,255,0.06)");
    }
  });
}

function blend(a: string, b: string, k: number): string {
  const m = parseInt(a.slice(1), 16), n = parseInt(b.slice(1), 16);
  const f = (s: number) => Math.round(((m >> s) & 255) * (1 - k) + ((n >> s) & 255) * k);
  return `rgb(${f(16)},${f(8)},${f(0)})`;
}

function shade(hex: string, by: number): string {
  const n = parseInt(hex.slice(1), 16);
  const f = (v: number) => Math.max(0, Math.min(255, v + by));
  return `rgb(${f(n >> 16)},${f((n >> 8) & 255)},${f(n & 255)})`;
}

// ------------------------------------------------------------------ every frame

export interface Scene {
  world: World;
  desks: Desk[];
  counts: Counts;
  connected: boolean;
  theme: Theme;
  part: Daypart;
  selected: string | null;
  hovered: string | null;
  reduced: boolean;
  /** Local time, for the clock on the wall. */
  now: Date;
}

function poseOf(a: Actor): { dir: Dir; pose: Pose } {
  if (a.path.length) return { dir: a.dir, pose: "walk" };
  if (a.helper) return { dir: a.dir, pose: "stand" };
  if (a.goal === "seat") return a.state === "working" ? { dir: "up", pose: "type" } : { dir: a.dir, pose: "sit" };
  return { dir: a.dir, pose: a.spot.sit ? "sit" : "stand" };
}

export function paintFrame(g: CanvasRenderingContext2D, s: Scene) {
  const { world, theme } = s;
  const l = world.layout;
  const t = s.reduced ? 0 : world.t;
  const f = Math.floor(t / 125);
  const pen = new Pen(g);
  const list: { base: number; draw: () => void }[] = [];
  const add = (base: number, draw: () => void) => { list.push({ base, draw }); };
  const actors = [...world.actors.values()].filter((a) => !a.out);
  const byDesk = new Map<number, Desk>();
  for (const d of s.desks) {
    const n = world.seatOf(d.a.id);
    if (n >= 0) byDesk.set(n, d);
  }
  const focus = s.selected ?? s.hovered;

  // The wall: what changes on it.
  const nearDoor = actors.some((a) => a.path.length && Math.abs(a.x - (l.doorX + 16)) < 18 && a.y < WALL * T + 26);
  g.drawImage(FURNITURE.door(nearDoor), l.doorX, 2);
  g.drawImage(whiteboard(s.counts), l.boardX, 4);
  if (l.clockX > 0) g.drawImage(clock(s.now.getHours(), s.now.getMinutes()), l.clockX, 5);

  for (const it of l.items) {
    const spr = it.kind === "lamp" ? FURNITURE.lamp(s.part === "night" || s.part === "dusk" || theme === "dark") : FURNITURE[it.kind]();
    add(it.base - (it.kind === "sofa" ? 14 : it.kind === "beanbag" ? 8 : 0), () => g.drawImage(spr, it.x, it.y));
  }

  // Workstations.
  l.stations.forEach((st, n) => {
    const d = byDesk.get(n);
    const x = l.ox + st.c * T + 1, y = st.r * T - 2;
    const agent = d?.a.agent ?? null;
    const what = d ? onScreen(d) : "off";
    const seed = d ? hash(d.a.id) : n * 7 + 1;
    const sat = actors.find((a) => !a.helper && a.sid === d?.a.id && a.goal === "seat" && !a.path.length);
    const front = sat && sat.state !== "working";
    if (what !== "off" && (s.part === "night" || theme === "dark")) {
      g.save();
      g.beginPath();
      g.rect(l.ox - 2, WALL * T, l.cols * T + 4, (l.rows - WALL) * T + 1);
      g.clip();
      for (const k of [1, 0.7]) pen.ell(x + 23, y + 16, Math.round(40 * k), Math.round(26 * k), "rgba(255,206,130,0.07)");
      g.restore();
    }
    add(st.r * T + 12, () => {
      g.drawImage(desk(agent, seed), x, y);
      g.drawImage(monitor(what !== "off"), x + 8, y - MON_H + 4);
      if (what !== "off" && agent) screen(pen, x + 10, y - MON_H + 6, what, agent, f, seed);
      if (what !== "off") {
        // its light on the desk
        g.fillStyle = what === "wait" ? "rgba(255,159,10,0.22)" : what === "done" ? "rgba(48,209,88,0.16)" : "rgba(190,205,255,0.18)";
        g.fillRect(x + 9, y + 3, 28, 2);
        g.fillRect(x + 11, y + 5, 24, 2);
      }
    });
    const cy = (st.r + 1) * T + (front ? 1 : 5);
    add((st.r + 1) * T + (front ? 8 : 14), () => g.drawImage(chair(agent, !front), x + 14, cy));
    if (d && focus === d.a.id) add(9998, () => brackets(pen, x - 2, y - MON_H, 50, 62, s.selected === d.a.id ? C.cream : "rgba(255,244,224,0.6)"));
  });

  // Atlas and the ring desk.
  const bx = l.buddy.x, by = l.buddy.y;
  const asker = actors.find((a) => !a.helper && a.state === "waiting");
  const lately = !s.reduced && actors.some((a) => a.state === "done" && world.t - a.doneAt < 5000);
  const blink = !s.reduced && world.t % 4300 < 130;
  const mood: BuddyMood = !s.connected ? "offline" : asker ? "alert" : s.desks.length === 0 ? "asleep" : lately ? "happy" : blink ? "blink" : "idle";
  const lookAt = asker ? asker.x : world.mails[0]?.to.x === bx ? world.mails[0].from.x : null;
  const look = lookAt !== null ? (lookAt < bx - 8 ? -1 : lookAt > bx + 8 ? 1 : 0) : s.reduced ? 0 : ([0, 0, 1, 0, -1, 0] as const)[Math.floor(world.t / 2100) % 6];
  const hop = asker && !asker.path.length && !s.reduced ? (Math.floor(t / 260) % 4 === 0 ? 1 : 0) : 0;
  add(by + 4, () => {
    g.drawImage(ringDesk("back"), bx - RING_W / 2, by - 18);
    g.drawImage(buddy(mood, look as -1 | 0 | 1), 0, 0, BUDDY_W, BUDDY_H - 1, bx - BUDDY_W / 2, by - 26 - hop, BUDDY_W, BUDDY_H - 1);
    g.drawImage(ringDesk("front"), bx - RING_W / 2, by - 18);
  });

  // People.
  for (const a of actors) {
    const { dir, pose } = poseOf(a);
    const frame = pose === "walk" ? Math.floor(a.walked / 7) % 4 : pose === "type" && !s.reduced ? (Math.floor(t / 170) + hash(a.id)) % 5 % 2 : 0;
    const key = personKey(a.look, a.agent, dir, pose, frame) + (a.helper ? ":s" : "");
    const full = person(a.look, a.agent, dir, pose, frame);
    const spr = a.helper ? small(full, key) : full;
    const x = Math.round(a.x - PERSON_W / 2) + (a.helper ? 1 : 0), y = Math.round(a.y) - spr.height + 1;
    const seated = !a.path.length && (a.goal === "seat" || a.spot.sit);
    const base = seated && a.goal === "seat" ? (Math.floor(a.y / T)) * T + 11 : a.y;
    const fade = a.y < WALL * T + 14 ? Math.max(0.15, (a.y - (WALL * T + 4)) / 10) : 1;
    add(base, () => {
      g.globalAlpha = fade;
      if (!seated) pen.ell(Math.round(a.x), Math.round(a.y), a.helper ? 5 : 6, 2, "rgba(30,16,40,0.30)");
      if (focus === a.sid) {
        const sil = silhouette(spr, s.selected === a.sid ? "#ffffff" : "#ffe9c2", key);
        for (const [dx, dy] of [[-1, 0], [1, 0], [0, -1], [0, 1]]) g.drawImage(sil, x + dx, y + dy);
      }
      g.drawImage(spr, x, y);
      if (a.goal.startsWith("coffee") && !a.path.length) {
        pen.r(x + 12, y + 13, 3, 4, C.ink);
        pen.r(x + 12, y + 13, 3, 3, C.cream);
      }
      g.globalAlpha = 1;
    });
    const bub = a.state === "waiting" ? "ask" : a.state === "done" && a.goal !== "door" ? "done" : a.helper ? null
      : a.state === "quiet" && !a.path.length ? "quiet" : a.state === "helping" ? "team" : null;
    if (bub) {
      const up = bub === "ask" && !s.reduced ? (Math.floor(t / 180) % 6 < 2 ? 1 : 0) : 0;
      add(9000 + a.y, () => g.drawImage(bubble(bub, f), x + (bub === "quiet" ? 9 : 2) + (a.helper ? -1 : 0), y - (bub === "quiet" ? 10 : 13) - up));
    }
  }

  list.sort((p, q) => p.base - q.base);
  for (const e of list) e.draw();

  // Mail.
  for (const m of world.mails) {
    const k = Math.min(1, (world.t - m.t) / MAIL_MS);
    const e = k < 0.5 ? 2 * k * k : 1 - (2 - 2 * k) ** 2 / 2;
    const gx = m.from.x + (m.to.x - m.from.x) * e, gy = m.from.y + (m.to.y - m.from.y) * e;
    const high = Math.sin(k * Math.PI) * 22;
    pen.ell(Math.round(gx), Math.round(gy + 4), 5, 2, "rgba(30,16,40,0.22)");
    g.drawImage(envelope(m.kind), Math.round(gx) - 6, Math.round(gy - high) - 6);
    for (let i = 1; i < 4; i++) {
      const kk = Math.max(0, e - i * 0.05);
      const hh = Math.sin(Math.max(0, k - i * 0.04) * Math.PI) * 22;
      pen.r(Math.round(m.from.x + (m.to.x - m.from.x) * kk), Math.round(m.from.y + (m.to.y - m.from.y) * kk - hh), 1, 1, "rgba(255,244,224,0.75)");
    }
  }

  // Evening falls on the furniture and people too, a little.
  if (s.part === "night") {
    g.fillStyle = theme === "light" ? "rgba(40,30,100,0.10)" : "rgba(20,16,60,0.10)";
    g.fillRect(0, 0, l.W, l.H);
  }
}

function brackets(p: Pen, x: number, y: number, w: number, h: number, c: string) {
  for (const [cx, cy, sx, sy] of [[x, y, 1, 1], [x + w, y, -1, 1], [x, y + h, 1, -1], [x + w, y + h, -1, -1]]) {
    for (let i = 0; i < 6; i++) p.r(cx + sx * i, cy, 1, 1, c);
    for (let i = 1; i < 6; i++) p.r(cx, cy + sy * i, 1, 1, c);
  }
}

// ------------------------------------------------------------------ names, at the screen's own resolution

const DOT: Record<string, string> = { waiting: C.amber, working: "#a9b6ff", helping: "#a9b6ff", done: C.green, quiet: "#a3a3b5", idle: "#a3a3b5" };
const widths = new Map<string, string>();

/** The text that fits, with an ellipsis. */
function fit(g: CanvasRenderingContext2D, text: string, max: number): string {
  const key = `${g.font}|${max}|${text}`;
  let out = widths.get(key);
  if (out === undefined) {
    out = text;
    while (out.length > 1 && g.measureText(out).width > max) out = `${out.replace(/…$/, "").slice(0, -1)}…`;
    if (widths.size > 400) widths.clear();
    widths.set(key, out);
  }
  return out;
}

export function paintNames(g: CanvasRenderingContext2D, s: Scene, S: number, dpr: number, name: (d: Desk) => string) {
  const { world } = s;
  const l = world.layout;
  const px = Math.max(11, Math.min(13, (S / dpr) * 4.4)) * dpr;
  g.font = `600 ${px}px "Segoe UI Variable Text", "Segoe UI", system-ui, -apple-system, sans-serif`;
  g.textBaseline = "middle";
  const h = Math.round(px * 1.42), padX = Math.round(px * 0.5), dot = Math.round(px * 0.5);
  const tag = (text: string, x: number, y: number, state: string | null, faint: boolean, on: boolean) => {
    const max = (T * (on ? 9 : 4) - 4) * S - padX * 2 - (state ? dot + padX * 0.7 : 0);
    const label = fit(g, text, max);
    const tw = g.measureText(label).width;
    const w = Math.round(tw + padX * 2 + (state ? dot + padX * 0.7 : 0));
    let bx = Math.round(x * S - w / 2);
    bx = Math.max(2, Math.min(l.W * S - w - 2, bx));
    const byy = Math.round(y * S);
    g.globalAlpha = faint ? 0.85 : 1;
    g.fillStyle = on ? C.cream : "rgba(27,20,36,0.90)";
    g.beginPath();
    g.roundRect(bx, byy, w, h, Math.round(h * 0.3));
    g.fill();
    let tx = bx + padX;
    if (state) {
      const cx = tx + dot / 2, cy = byy + h / 2;
      g.fillStyle = g.strokeStyle = on ? { [C.amber]: "#a84b00", [C.green]: "#1f7a35", "#a9b6ff": "#4554c9" }[DOT[state]] ?? "#5c5a68" : DOT[state];
      g.beginPath();
      if (state === "waiting") {
        g.moveTo(cx, cy - dot * 0.62); g.lineTo(cx + dot * 0.62, cy); g.lineTo(cx, cy + dot * 0.62); g.lineTo(cx - dot * 0.62, cy);
        g.fill();
      } else if (state === "done") {
        g.lineWidth = Math.max(1, dot * 0.26);
        g.arc(cx, cy, dot * 0.38, 0, Math.PI * 2);
        g.stroke();
      } else {
        g.arc(cx, cy, dot * 0.48, 0, Math.PI * 2);
        g.fill();
      }
      tx += dot + padX * 0.7;
    }
    g.fillStyle = on ? C.ink : "#ffffff";
    g.fillText(label, tx, byy + h / 2 + 0.5);
    g.globalAlpha = 1;
  };
  tag("Atlas", l.buddy.x, l.buddy.y + 28, null, false, false);
  const focus = s.selected ?? s.hovered;
  const last: (() => void)[] = [];
  for (const d of s.desks) {
    const st = world.station(d.a.id);
    const a = world.actors.get(d.a.id);
    const here = a && !a.out;
    const atDesk = !here || (a.goal === "seat" && !a.path.length);
    if (!here && !st) continue;
    const x = atDesk && st ? l.ox + st.c * T + 24 : a!.x;
    const y = atDesk && st ? (st.r + 1) * T + 17 : a!.y + 3;
    const draw = () => tag(name(d), x, y, d.state, !here, focus === d.a.id);
    if (focus === d.a.id || !atDesk) last.push(draw);
    else draw();
  }
  last.forEach((fn) => fn());
}

// ------------------------------------------------------------------ what's under the pointer

/** The session drawn at this art pixel: a person first, then a desk. */
export function hit(world: World, desks: Desk[], x: number, y: number): string | null {
  const people = [...world.actors.values()].filter((a) => !a.out).sort((p, q) => q.y - p.y);
  for (const a of people) if (Math.abs(x - a.x) <= 9 && y >= a.y - 24 && y <= a.y + 3) return a.sid;
  const l = world.layout;
  for (const d of desks) {
    const st = world.station(d.a.id);
    if (!st) continue;
    const sx = l.ox + st.c * T, sy = st.r * T;
    if (x >= sx - 2 && x <= sx + 50 && y >= sy - 24 && y <= sy + 42) return d.a.id;
  }
  return null;
}


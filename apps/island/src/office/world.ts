/**
 * The office as a place: a floor plan made to fit the window, and the people walking on it.
 * No drawing here. Given the same sessions and the same clock it always does the same thing:
 * chance (how long a coffee break takes, which seat on the sofa) comes from the session's id.
 */
import { hash, lookFor, type Dir, type Look, type MailKind } from "./sprites";
import type { Desk, DeskState } from "./desks";

export const T = 16;
/** The back wall's height, in tiles. */
export const WALL = 3;

/** A place to be: a tile, a nudge within it, and which way you face there. */
export interface Spot { c: number; r: number; dx: number; dy: number; dir: Dir; sit: boolean }

export interface Station {
  /** The desk's left tile and its row; its chair is one row down, in the middle. */
  c: number; r: number; seat: Spot; helpers: Spot[];
}

export type ItemKind = "sofa" | "table" | "plant" | "fern" | "shelf" | "counter" | "cooler" | "lamp" | "pingpong" | "beanbag";
export interface Item { kind: ItemKind; x: number; y: number; base: number }

export interface Layout {
  cols: number; rows: number;
  /** In art pixels. ox: where the first column starts. */
  W: number; H: number; ox: number;
  blocked: Uint8Array;
  stations: Station[];
  /** The ring desk's middle. */
  buddy: { x: number; y: number };
  queue: Spot[]; coffee: Spot[]; sofa: Spot[]; door: Spot;
  items: Item[];
  windows: { x: number; w: number }[];
  pictures: { x: number; v: number }[];
  doorX: number; boardX: number; clockX: number;
  rug: { x: number; y: number; rx: number; ry: number };
  rug2: { x: number; y: number; w: number; h: number };
}

const spot = (c: number, r: number, dir: Dir, dx = 0, dy = 0, sit = false): Spot => ({ c, r, dir, dx, dy, sit });

/** How many tile columns the plan needs at least to put desks on both sides of Atlas. */
export const WIDE_COLS = 18;

/**
 * A plan for a canvas of W x H art pixels with room for `need` desks. It can come out taller
 * than H: then the view scrolls.
 */
export function makeLayout(W: number, H: number, need: number): Layout {
  let cols = Math.max(8, Math.floor((W - 10) / T));
  if (cols >= WIDE_COLS && cols % 2 === 0) cols--;  // so Atlas stands exactly in the middle
  const ox = Math.floor((W - cols * T) / 2);
  const wide = cols >= WIDE_COLS;
  const avail = Math.floor((H - 5) / T);
  const cx = cols >> 1;
  const stations: Station[] = [];
  const addStation = (c: number, r: number) => stations.push({
    c, r, seat: spot(c + 1, r + 1, "up", 0, -3, true),
    helpers: [spot(c, r + 1, "right", -3, 3), spot(c + 2, r + 1, "left", 3, 3), spot(c + 3, r, "left", 2, 8), spot(c - 1, r, "right", -2, 8),
      spot(c, r + 2, "up", -2, 2), spot(c + 2, r + 2, "up", 2, 2)].filter((s) => s.c >= 0 && s.c < cols),
  });

  let rows: number, br: number, sofaRow: number, sofaC: number;
  let play: { left: number; right: number } | null = null;
  if (wide) {
    const side = Math.max(1, Math.min(3, Math.floor((cols - 5) / 8)));
    const bands = Math.max(2, Math.ceil(Math.max(need + 1, 6) / (side * 2)));
    // A row further down when it fits, so whoever gets a coffee is in full view.
    const top = avail >= 6 + (bands - 1) * 4 + 3 ? 6 : 5;
    const pitch = Math.max(4, Math.min(5, Math.floor((avail - top - 3) / Math.max(1, bands - 1))));
    rows = Math.max(avail, top + (bands - 1) * pitch + 3, 17);
    // Spare width goes between the desks and the walls first, so the sides don't hug them.
    const spare = cols - (side * 8 + 5);
    const edge = Math.min(2, spare >> 1);
    for (let b = 0; b < bands; b++) {
      for (let s = 0; s < side; s++) {
        addStation(edge + s * 4, top + b * pitch);
        addStation(cols - edge - 3 - s * 4, top + b * pitch);
      }
    }
    sofaRow = rows - 5;
    br = Math.max(6, Math.min(8, 4 + Math.floor((sofaRow - 5) / 2) - 1));
    sofaC = cx - 1;
    const c = edge + ((side * 4 - 4) >> 1);
    if (rows - 4 >= top + (bands - 1) * pitch + 4) play = { left: c, right: cols - c - 3 };
  } else {
    const per = Math.floor((cols + 1) / 4);
    const off = (cols - (per * 4 - 1)) >> 1;
    const bands = Math.max(2, Math.ceil(need / per));
    br = 6;
    for (let b = 0; b < bands; b++) for (let s = 0; s < per; s++) addStation(off + s * 4, 11 + b * 4);
    sofaRow = 11 + bands * 4;
    rows = Math.max(avail, sofaRow + 4);
    sofaC = Math.min(cols - 4, Math.max(5, cols - 6));
  }
  const H2 = Math.max(H, rows * T + 5);
  const blocked = new Uint8Array(cols * rows);
  const block = (c: number, r: number, w = 1, h = 1) => {
    for (let j = r; j < r + h; j++) for (let i = c; i < c + w; i++) if (i >= 0 && j >= 0 && i < cols && j < rows) blocked[j * cols + i] = 1;
  };
  block(0, 0, cols, WALL);
  for (const s of stations) {
    block(s.c, s.r, 3);
    block(s.seat.c, s.seat.r);
  }
  const mid = ox + cx * T + 8;

  // How far the rug reaches: to the nearest desks, or the walls.
  const clear = Math.min((W >> 1) - 12, ...stations.filter((s) => s.r < br + 4).map((s) => Math.abs(ox + s.c * T + 24 - mid) - 30));

  // Atlas's ring desk, and where to stand when you need something.
  const buddy = { x: mid, y: br * T + 10 };
  block(cx - 2, br, 5, 2);
  const queue = [
    spot(cx - 3, br, "right", 2, 2), spot(cx + 3, br, "left", -2, 2), spot(cx - 2, br + 2, "up", -4, 11), spot(cx + 2, br + 2, "up", 4, 11),
    spot(cx, br + 3, "up", 0, 2), spot(cx - 3, br + 3, "up", -6, 4), spot(cx + 3, br + 3, "up", 6, 4), spot(cx - 3, br + 1, "right", 4, 2),
    spot(cx + 3, br + 1, "left", -4, 2), spot(cx - 1, br + 2, "up", 0, 4), spot(cx + 1, br + 2, "up", 0, 4),
  ].filter((s) => s.c >= 0 && s.c < cols);

  const items: Item[] = [];
  const put = (kind: ItemKind, x: number, w: number, h: number, baseRow: number, dy = -2) => {
    const base = (baseRow + 1) * T + dy;
    items.push({ kind, x: Math.round(x - w / 2), y: base - h, base });
  };
  const at = (c: number, w: number) => ox + c * T + (w * T) / 2;

  // The lounge: a sofa, a table in front of it, a lamp and plants.
  block(sofaC - 1, sofaRow, 5);
  const sofaX = at(sofaC, 3);
  put("sofa", sofaX, 58, 30, sofaRow, -1);
  const sofa = [0, 2, 1].map((i) => spot(sofaC + i, sofaRow, "down", i === 1 ? 0 : (i - 1) * -2, -2, true));
  put("table", sofaX, 36, 18, sofaRow + 2, 2);
  block(sofaC, sofaRow + 2, 3);
  put("lamp", sofaX - 38, 14, 40, sofaRow, 0);
  if (sofaC + 4 < cols) put("plant", sofaX + 42, 22, 32, sofaRow, -1);
  const rug2 = { x: Math.round(sofaX - 46), y: sofaRow * T + 2, w: 92, h: 58 };

  // The coffee corner: by the back wall, or beside the sofa when the wall is short.
  const coffeeC = wide ? cols - 4 : 0;
  const coffeeR = wide ? WALL : sofaRow;
  const bar = wide || cols >= 10;  // no room for it in the narrowest plan
  if (bar) put("counter", at(coffeeC, 3), 48, 40, coffeeR, 0);
  if (bar) block(coffeeC, coffeeR, 3);
  const coffee = (bar ? [0, 1, 2] : []).map((i) => spot(coffeeC + i, coffeeR + 1, "up", i === 0 ? 4 : i === 2 ? -4 : 0, 2));
  if (wide) {
    put("cooler", at(cols - 1, 1), 14, 34, WALL, 0);
    block(cols - 1, WALL);
  }

  // Room to spare: a ping-pong table on one side, beanbags on the other.
  if (play) {
    const r = rows - 4;
    put("pingpong", at(play.left, 3), 50, 34, r + 1, -6);
    block(play.left, r, 3, 2);
    for (const c of [play.right, play.right + 2]) {
      put("beanbag", at(c, 1), 22, 18, r, -1);
      block(c, r);
      sofa.push(spot(c, r, "down", 0, -4, true));
    }
  }

  // Corners.
  if (rows > sofaRow + 3) {
    if (wide && rows - 1 >= Math.max(...stations.map((s) => s.r)) + 3) {
      put("plant", at(0, 1) + 3, 22, 32, rows - 1, -2);
      block(0, rows - 1);
      put("plant", at(cols - 1, 1) - 3, 22, 32, rows - 1, -2);
      block(cols - 1, rows - 1);
    } else if (!wide) {
      put("fern", at(0, 1), 18, 23, rows - 1, -2);
      block(0, rows - 1);
    }
  }

  // The wall: door, whiteboard over Atlas, and windows in whatever is left.
  const doorX = ox + T;
  const boardX = mid - 31;
  const windows: { x: number; w: number }[] = [];
  const pictures: { x: number; v: number }[] = [];
  const fill = (from: number, to: number) => {
    let room = to - from;
    if (room < 28) {
      if (room >= 22) pictures.push({ x: Math.round(from + (room - 18) / 2), v: pictures.length % 2 });
      return;
    }
    if (room >= 84 && room < 110) {
      pictures.push({ x: from + 4, v: pictures.length % 2 });
      from += 26;
      room -= 26;
    }
    const n = Math.max(1, Math.round(room / 72));
    const w = Math.min(64, Math.floor((room - (n - 1) * 10) / n));
    const gap = n > 1 ? (room - w * n) / (n - 1) : 0;
    for (let i = 0; i < n; i++) windows.push({ x: Math.round(n > 1 ? from + i * (w + gap) : from + (room - w) / 2), w });
  };
  let left = doorX + 32 + 8;
  if (wide && boardX - left > 80) {
    put("shelf", left + 19, 38, 46, WALL, -4);
    block(Math.floor((left - ox) / T), WALL, 3);
    left += 46;
  }
  fill(left, boardX - 8);
  fill(boardX + 62 + 8, wide ? ox + coffeeC * T - 4 : W - ox - 4);
  if (wide) {
    put("fern", boardX - 6 - 4, 18, 23, WALL, -6);
    block(Math.floor((boardX - 10 - ox) / T), WALL);
  }

  return {
    cols, rows, W, H: H2, ox, blocked,
    stations: wide ? stations.sort((p, q) => dist(p, cx, br) - dist(q, cx, br) || p.c - q.c) : stations,
    buddy, queue, coffee, sofa, door: spot(1, WALL, "down", 8, 0), items, windows, pictures, doorX, boardX,
    clockX: wide ? ox + coffeeC * T + 17 : -99,
    rug: { x: mid, y: br * T + 16, rx: Math.min(80, clear + 6), ry: Math.min(42, Math.round((clear + 6) * 0.62)) }, rug2,
  };
}
const dist = (s: Station, cx: number, br: number) => Math.abs(s.c + 1 - cx) + Math.abs(s.r - br) * 1.5;

export const spotXY = (l: Layout, s: Spot) => ({ x: l.ox + s.c * T + 8 + s.dx, y: s.r * T + 14 + s.dy });

/** Shortest way on the grid, never through furniture. Only the goal itself may be a seat. */
export function findPath(l: Layout, from: { c: number; r: number }, to: { c: number; r: number }): { c: number; r: number }[] | null {
  const { cols, rows, blocked } = l;
  const start = from.r * cols + from.c, goal = to.r * cols + to.c;
  if (start === goal) return [to];
  const prev = new Int32Array(cols * rows).fill(-1);
  prev[start] = start;
  let edge = [start];
  while (edge.length && prev[goal] < 0) {
    const next: number[] = [];
    for (const i of edge) {
      const c = i % cols, r = (i - c) / cols;
      for (const [dc, dr] of [[0, 1], [0, -1], [1, 0], [-1, 0]]) {
        const cc = c + dc, rr = r + dr;
        if (cc < 0 || rr < 0 || cc >= cols || rr >= rows) continue;
        const j = rr * cols + cc;
        if (prev[j] >= 0 || (blocked[j] && j !== goal)) continue;
        prev[j] = i;
        next.push(j);
      }
    }
    edge = next;
  }
  if (prev[goal] < 0) return null;
  const path: { c: number; r: number }[] = [];
  for (let i = goal; i !== start; i = prev[i]) path.push({ c: i % cols, r: Math.floor(i / cols) });
  return path.reverse();
}

// ------------------------------------------------------------------ people

type Trip = "" | "coffee" | "sofa";

export interface Actor {
  id: string;
  /** The session this is, or the one it helps. */
  sid: string;
  helper: boolean;
  agent: string;
  look: Look;
  state: DeskState;
  x: number; y: number; dir: Dir;
  /** Where to; the rest of the way there. */
  goal: string; spot: Spot; path: { x: number; y: number }[];
  /** Art pixels walked: picks the walking frame. */
  walked: number;
  /** Walked out of the door. Still listed, its desk kept, until it is back or removed. */
  out: boolean;
  trip: Trip; trips: number; until: number;
  /** When it last finished, on the world's clock. */
  doneAt: number;
  /** No longer on the floor: it walks out, then it's forgotten. */
  leaving: boolean;
}

export interface Mail { kind: MailKind; from: { x: number; y: number }; to: { x: number; y: number }; t: number }

const SPEED = 46;           // art pixels a second
export const MAIL_MS = 1600;
/** Finished people stay a moment with a tick over their head, then go home. */
const GO_HOME_MS = 60_000;

export class World {
  layout!: Layout;
  actors = new Map<string, Actor>();
  mails: Mail[] = [];
  /** Milliseconds on this world's own clock; it stops while nobody looks. */
  t = 0;
  private seats = new Map<string, number>();
  private desks: Desk[] = [];
  private first = true;
  private reduced = false;

  setLayout(l: Layout) {
    this.layout = l;
    for (const [id, n] of this.seats) if (n >= l.stations.length) this.seats.delete(id);
    for (const d of this.desks) this.seatOf(d.a.id);
    this.snap();
  }

  setReduced(on: boolean) {
    this.reduced = on;
    if (on) {
      this.mails = [];
      if (this.layout) this.snap();
    }
  }

  /** The desk a session sits at; it keeps it for as long as it is on the floor. */
  seatOf(sid: string): number {
    let n = this.seats.get(sid);
    if (n === undefined) {
      const taken = new Set(this.seats.values());
      n = 0;
      while (taken.has(n)) n++;
      if (n >= this.layout.stations.length) return -1;  // until the layout grows
      this.seats.set(sid, n);
    }
    return n;
  }
  station(sid: string): Station | undefined {
    return this.layout.stations[this.seatOf(sid)];
  }

  /** Bring the room in line with the sessions as they are now. */
  sync(desks: Desk[]) {
    this.desks = desks;
    const ids = new Set(desks.map((d) => d.a.id));
    for (const id of this.seats.keys()) if (!ids.has(id)) this.seats.delete(id);
    const alive = new Set<string>();
    for (const d of desks) {
      alive.add(d.a.id);
      let a = this.actors.get(d.a.id);
      if (!a || a.leaving) {
        a = this.enter(d.a.id, d.a.id, d.a.agent, false, d.state);
        if (this.first && d.state === "done") a.doneAt = -GO_HOME_MS;  // finished before you looked
        if (this.first && (d.state === "quiet" || d.state === "idle")) a.trip = hash(`start:${a.id}`) % 2 ? "sofa" : "";
      } else if (a.state !== d.state) {
        this.mailFor(a, d.state);
        if (d.state === "done") a.doneAt = this.t;
        a.state = d.state;
        a.trip = "";
        a.until = 0;
      }
      a.agent = d.a.agent;
      for (const h of d.helpers) {
        const id = `${d.a.id}/${h.id}`;
        alive.add(id);
        const state: DeskState = h.status === "waiting" ? "waiting" : h.status === "done" ? "done" : "working";
        let b = this.actors.get(id);
        if (!b || b.leaving) b = this.enter(id, d.a.id, d.a.agent, true, state);
        else if (b.state !== state) {
          if (state === "done") b.doneAt = this.t;
          b.state = state;
        }
      }
    }
    for (const a of this.actors.values()) if (!alive.has(a.id)) a.leaving = true;
    this.plan();
    if (this.first || this.reduced) this.snap();
    this.first = false;
  }

  private enter(id: string, sid: string, agent: string, helper: boolean, state: DeskState): Actor {
    const door = this.layout.door;
    const p = spotXY(this.layout, door);
    const a: Actor = { id, sid, helper, agent, look: lookFor(id), state, x: p.x, y: p.y - 8, dir: "down", goal: "", spot: door, path: [],
      walked: 0, out: state === "done", trip: "", trips: 0, until: 0, doneAt: this.t, leaving: false };
    this.actors.set(id, a);
    return a;
  }

  private mailFor(a: Actor, to: DeskState) {
    const was = a.state;
    if (to === "waiting") this.mail("ask", a.sid, true);
    else if (to === "done") this.mail("done", a.sid, true);
    else if (to === "working" && was !== "quiet" && was !== "helping") this.mail("start", a.sid, false);
  }

  /** An envelope between a session's desk and Atlas. */
  mail(kind: MailKind, sid: string, toBuddy: boolean) {
    const s = this.station(sid);
    if (this.reduced || !s) return;
    const at = { x: this.layout.ox + s.c * T + 24, y: s.r * T + 4 };
    const b = { x: this.layout.buddy.x, y: this.layout.buddy.y - 6 };
    this.mails.push({ kind, from: toBuddy ? at : b, to: toBuddy ? b : at, t: this.t });
  }

  /** Where everyone should be right now. */
  private plan() {
    const l = this.layout;
    const queueing = [...this.actors.values()].filter((a) => !a.helper && a.state === "waiting" && !a.leaving);
    const near = new Map<string, number>();
    // Whoever stands in the queue keeps the place they have.
    const places = new Set<number>();
    for (const a of queueing) {
      const m = /^queue:(\d+)$/.exec(a.goal);
      if (m && +m[1] < l.queue.length) { near.set(a.id, +m[1]); places.add(+m[1]); }
    }
    for (const a of queueing) {
      if (near.has(a.id)) continue;
      let n = 0;
      while (places.has(n)) n++;
      places.add(n);
      near.set(a.id, n);
    }
    const used = new Set<string>();
    for (const a of this.actors.values()) if (a.trip && a.goal.startsWith(a.trip)) used.add(a.goal);
    const helperNo = new Map<string, number>();

    for (const a of this.actors.values()) {
      const st = this.station(a.sid);
      let goal = "door", at: Spot = l.door;
      const home = a.leaving || (a.state === "done" && this.t - a.doneAt >= (a.helper ? 20_000 : GO_HOME_MS));
      if (!home && a.helper) {
        const n = helperNo.get(a.sid) ?? 0;
        helperNo.set(a.sid, n + 1);
        const p = st?.helpers[n];
        if (p) { goal = `help:${n}`; at = p; }
      } else if (!home && a.state === "waiting") {
        const n = near.get(a.id)!;
        if (l.queue[n]) { goal = `queue:${n}`; at = l.queue[n]; }
      } else if (!home && st) {
        goal = "seat";
        at = st.seat;
        if (a.trip && !this.reduced) {
          const list = a.trip === "sofa" ? l.sofa : l.coffee;
          let n = a.goal.startsWith(`${a.trip}:`) ? +a.goal.split(":")[1] : -1;
          if (n < 0) n = list.findIndex((_, i) => !used.has(`${a.trip}:${i}`));
          if (n >= 0 && list[n]) {
            goal = `${a.trip}:${n}`;
            at = list[n];
            used.add(goal);
          }
        }
      }
      if (goal === a.goal && at === a.spot) continue;
      a.goal = goal;
      a.spot = at;
      if (goal === "door") {
        if (a.out) { a.path = []; continue; }
      } else if (a.out) {  // back through the door
        const p = spotXY(l, l.door);
        a.out = false;
        a.x = p.x;
        a.y = p.y - 8;
      }
      this.route(a);
    }
  }

  private route(a: Actor) {
    const l = this.layout;
    const c = Math.max(0, Math.min(l.cols - 1, Math.floor((a.x - l.ox) / T)));
    const r = Math.max(WALL, Math.min(l.rows - 1, Math.floor((a.y - 2) / T)));
    const path = findPath(l, { c, r }, a.spot);
    const end = spotXY(l, a.spot);
    a.path = path ? path.slice(0, -1).map((p) => ({ x: l.ox + p.c * T + 8, y: p.r * T + 14 })) : [];
    a.path.push(end);
    if (a.goal === "door") a.path.push({ x: end.x, y: end.y - 10 });
  }

  /** Everyone where they are going, at once: on opening, resizing, and under reduced motion. */
  snap() {
    for (const a of this.actors.values()) a.goal = "";
    this.plan();
    for (const a of [...this.actors.values()]) {
      a.path = [];
      if (a.goal === "door") this.leave(a);
      else {
        Object.assign(a, spotXY(this.layout, a.spot));
        this.arrive(a);
      }
    }
  }

  private leave(a: Actor) {
    a.out = true;
    if (a.leaving) this.actors.delete(a.id);
  }

  private arrive(a: Actor) {
    a.dir = a.spot.dir;
    if (a.goal === "seat" && a.state !== "working") a.dir = "down";  // turned to the room
    if (a.trip) a.until = this.t + 14_000 + (hash(`stay:${a.id}:${a.trips}`) % 16_000) * (a.trip === "sofa" ? 2 : 1);
    else if (a.goal === "seat") a.until = this.t + 22_000 + (hash(`sit:${a.id}:${a.trips}`) % 30_000);
  }

  step(ms: number) {
    for (let left = Math.min(ms, 1000); left > 0; left -= 50) this.tick(Math.min(50, left));
  }

  private tick(ms: number) {
    this.t += ms;
    let replan = false;
    for (const a of [...this.actors.values()]) {
      if (a.out) {
        if (a.leaving) this.actors.delete(a.id);
        continue;
      }
      if (a.path.length) {
        let d = (SPEED * ms) / 1000;
        while (d > 0 && a.path.length) {
          const p = a.path[0];
          const dx = p.x - a.x, dy = p.y - a.y;
          const far = Math.abs(dx) + Math.abs(dy);
          const go = Math.min(d, far);
          // One axis at a time, the longer first, so feet stay on the grid.
          if (Math.abs(dx) >= Math.abs(dy) && dx) {
            const s = Math.sign(dx) * Math.min(go, Math.abs(dx));
            a.x += s;
            a.dir = s > 0 ? "right" : "left";
            a.walked += Math.abs(s);
            d -= Math.abs(s);
          } else if (dy) {
            const s = Math.sign(dy) * Math.min(go, Math.abs(dy));
            a.y += s;
            a.dir = s > 0 ? "down" : "up";
            a.walked += Math.abs(s);
            d -= Math.abs(s);
          }
          if (Math.abs(p.x - a.x) + Math.abs(p.y - a.y) < 0.01) a.path.shift();
        }
        if (!a.path.length) {
          if (a.goal === "door") this.leave(a);
          else this.arrive(a);
        }
      } else if ((a.state === "quiet" || a.state === "idle") && !a.helper && a.until && this.t >= a.until && !this.reduced) {
        a.until = 0;
        a.trips++;
        a.trip = a.trip ? "" : (hash(`trip:${a.id}:${a.trips}`) % 2 ? "coffee" : "sofa");
        replan = true;
      } else if (a.state === "done" && a.goal !== "door") {
        replan ||= this.t - a.doneAt >= (a.helper ? 20_000 : GO_HOME_MS);
      }
    }
    if (this.mails.length) this.mails = this.mails.filter((m) => this.t - m.t < MAIL_MS);
    if (replan) this.plan();
  }

  /** How often the room needs drawing: someone moves, a screen moves, or nothing does. */
  pace(): "fast" | "slow" | "still" {
    if (this.reduced) return "still";
    if (this.mails.length) return "fast";
    let busy = false;
    for (const a of this.actors.values()) {
      if (a.path.length && !a.out) return "fast";
      busy ||= !a.out && a.state !== "idle";
    }
    return busy ? "slow" : "still";
  }
}

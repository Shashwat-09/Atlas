/**
 * The CODIFY LABS. building as plain data: rooms, walls with their doorways, the places people go
 * (desks, boardroom chairs, sofas, the coffee bar, the pool table), and a walking grid for paths.
 * Metres; x to the right, z towards the viewer, y up. Nothing here knows about three.js.
 */

export type RoomId = "workspace" | "boardroom" | "devoffice" | "hall" | "kitchen" | "lounge" | "games" | "office2" | "bath";

export interface Room {
  id: RoomId;
  label: string;
  x0: number; x1: number; z0: number; z1: number;
  floor: "carpet" | "board" | "wood" | "woodDark" | "tile" | "hall";
}

export const ROOMS: Room[] = [
  { id: "devoffice", label: "Developer office", x0: -18, x1: -11, z0: -12, z1: -2, floor: "wood" },
  { id: "boardroom", label: "Boardroom", x0: -11, x1: -1, z0: -12, z1: -2, floor: "board" },
  { id: "workspace", label: "Workspace", x0: -1, x1: 18, z0: -12, z1: -2, floor: "carpet" },
  { id: "hall", label: "Hall", x0: -18, x1: 18, z0: -2, z1: 1, floor: "hall" },
  { id: "kitchen", label: "Kitchen", x0: -18, x1: -9, z0: 1, z1: 12, floor: "tile" },
  { id: "lounge", label: "Lounge", x0: -9, x1: 3, z0: 1, z1: 12, floor: "wood" },
  { id: "games", label: "Game room", x0: 3, x1: 11, z0: 1, z1: 12, floor: "woodDark" },
  { id: "office2", label: "Private office", x0: 11, x1: 18, z0: 1, z1: 6.5, floor: "wood" },
  { id: "bath", label: "Restrooms", x0: 11, x1: 18, z0: 6.5, z1: 12, floor: "tile" },
];
export const room = (id: RoomId) => ROOMS.find((r) => r.id === id)!;

/** The tabs over the scene, in order. */
export const TABS: { id: RoomId | "overview"; label: string }[] = [
  { id: "overview", label: "Overview" },
  { id: "workspace", label: "Workspace" },
  { id: "boardroom", label: "Boardroom" },
  { id: "devoffice", label: "Developer office" },
  { id: "lounge", label: "Lounge" },
  { id: "kitchen", label: "Kitchen" },
  { id: "games", label: "Game room" },
];

export const BOUNDS = { x0: -18, x1: 18, z0: -12, z1: 12 };
export const WALL_H = 2.3;
/** Walls on the two sides that face the viewer are cut low, like a dollhouse. */
export const LOW_H = 0.9;

export interface Wall {
  a: [number, number]; b: [number, number];
  /** Gaps along the wall, as [from, to] distances from a. */
  gaps?: [number, number][];
  h?: number;
  glass?: boolean;
  /** Outer walls get windows. */
  outer?: boolean;
}

export const WALLS: Wall[] = [
  // outside
  { a: [-18, -12], b: [18, -12], outer: true },
  { a: [-18, -12], b: [-18, 12], outer: true },
  { a: [18, -12], b: [18, 12], h: LOW_H, gaps: [[10.2, 12.8]], outer: true },
  { a: [-18, 12], b: [18, 12], h: LOW_H, outer: true },
  // back rooms to the hall
  { a: [-18, -2], b: [-11, -2], gaps: [[3.6, 5.0]] },
  { a: [-11, -2], b: [-1, -2], gaps: [[4.2, 5.8]], glass: true },
  { a: [-1, -2], b: [18, -2], gaps: [[1.6, 3.6], [12.6, 14.6]], glass: true },
  { a: [-11, -12], b: [-11, -2] },
  { a: [-1, -12], b: [-1, -2] },
  // front rooms to the hall
  { a: [-18, 1], b: [-9, 1], gaps: [[2.2, 6.8]] },
  { a: [-9, 1], b: [3, 1], gaps: [[2.0, 8.6]] },
  { a: [3, 1], b: [11, 1], gaps: [[2.6, 4.2]] },
  { a: [11, 1], b: [18, 1], gaps: [[1.8, 3.2]] },
  { a: [-9, 1], b: [-9, 12], gaps: [[4.0, 7.0]] },
  { a: [3, 1], b: [3, 12], gaps: [[3.0, 4.6]] },
  { a: [11, 1], b: [11, 12], gaps: [[7.6, 8.9]] },
  { a: [11, 6.5], b: [18, 6.5] },
  { a: [14.5, 6.5], b: [14.5, 12], h: 1.9 },
];

/** Where a person stands, sits or works. face: the angle they look along (0 = towards -z, the back wall). */
export interface Spot {
  key: string;
  room: RoomId;
  x: number; z: number;
  face: number;
  pose: "type" | "sit" | "stand" | "coffee" | "play" | "host";
  /** Height of the seat for sitting poses. */
  seat?: number;
}

const TOWARD_BACK = 0;            // facing -z
const TOWARD_FRONT = Math.PI;     // facing +z
const TOWARD_LEFT = Math.PI / 2;  // facing -x
const TOWARD_RIGHT = -Math.PI / 2;

/** Desks, in the order they are given out: the workspace first, then the offices. */
export interface DeskSpot extends Spot { desk: { x: number; z: number; rot: number } }
export const DESKS: DeskSpot[] = (() => {
  const out: DeskSpot[] = [];
  const rows = [-10.2, -7.2, -4.4];
  const cols = [1.6, 4.8, 8.0, 11.2, 14.4];
  for (const z of rows) {
    for (const x of cols) {
      out.push({ key: `desk-${out.length}`, room: "workspace", x, z: z + 0.78, face: TOWARD_BACK, pose: "type", seat: 0.5,
        desk: { x, z, rot: 0 } });
    }
  }
  out.push({ key: "desk-dev-0", room: "devoffice", x: -16.2, z: -8.5, face: TOWARD_RIGHT, pose: "type", seat: 0.5, desk: { x: -15.4, z: -8.5, rot: -Math.PI / 2 } });
  out.push({ key: "desk-dev-1", room: "devoffice", x: -16.2, z: -5.0, face: TOWARD_RIGHT, pose: "type", seat: 0.5, desk: { x: -15.4, z: -5.0, rot: -Math.PI / 2 } });
  out.push({ key: "desk-off-0", room: "office2", x: 16.4, z: 3.6, face: TOWARD_LEFT, pose: "type", seat: 0.5, desk: { x: 15.6, z: 3.6, rot: Math.PI / 2 } });
  return out;
})();

/** The boardroom: a long table towards the screen on the back wall; Atlas stands by the screen. */
export const BOARD_TABLE = { x: -6, z: -7.0, w: 1.8, d: 5.4 };
export const BOARD_SEATS: Spot[] = (() => {
  const out: Spot[] = [];
  for (let i = 0; i < 4; i++) {
    const z = -8.9 + i * 1.3;
    out.push({ key: `board-l${i}`, room: "boardroom", x: -7.45, z, face: TOWARD_RIGHT, pose: "sit", seat: 0.5 });
    out.push({ key: `board-r${i}`, room: "boardroom", x: -4.55, z, face: TOWARD_LEFT, pose: "sit", seat: 0.5 });
  }
  out.push({ key: "board-end", room: "boardroom", x: -6, z: -3.7, face: TOWARD_BACK, pose: "sit", seat: 0.5 });
  return out;
})();
export const ATLAS_SPOT: Spot = { key: "atlas", room: "boardroom", x: -7.9, z: -10.7, face: TOWARD_FRONT - 0.5, pose: "host" };

export const LOUNGE_SPOTS: Spot[] = [
  { key: "sofa-a0", room: "lounge", x: -6.0, z: 10.5, face: TOWARD_BACK, pose: "sit", seat: 0.45 },
  { key: "sofa-a1", room: "lounge", x: -4.9, z: 10.5, face: TOWARD_BACK, pose: "sit", seat: 0.45 },
  { key: "sofa-a2", room: "lounge", x: -3.8, z: 10.5, face: TOWARD_BACK, pose: "sit", seat: 0.45 },
  { key: "sofa-b0", room: "lounge", x: -8.1, z: 6.2, face: TOWARD_RIGHT, pose: "sit", seat: 0.45 },
  { key: "sofa-b1", room: "lounge", x: -8.1, z: 7.4, face: TOWARD_RIGHT, pose: "sit", seat: 0.45 },
  { key: "arm-0", room: "lounge", x: -1.65, z: 9.8, face: TOWARD_BACK - 0.6, pose: "sit", seat: 0.45 },
  { key: "bean-0", room: "lounge", x: 0.6, z: 6.4, face: TOWARD_LEFT, pose: "sit", seat: 0.3 },
  { key: "bean-1", room: "lounge", x: 1.2, z: 8.4, face: TOWARD_LEFT + 0.4, pose: "sit", seat: 0.3 },
];
export const KITCHEN_SPOTS: Spot[] = [
  { key: "coffee-0", room: "kitchen", x: -16.4, z: 3.4, face: TOWARD_LEFT, pose: "coffee" },
  { key: "coffee-1", room: "kitchen", x: -16.4, z: 4.6, face: TOWARD_LEFT, pose: "coffee" },
  { key: "stool-0", room: "kitchen", x: -13.9, z: 6.1, face: TOWARD_LEFT, pose: "sit", seat: 0.7 },
  { key: "stool-1", room: "kitchen", x: -13.9, z: 7.3, face: TOWARD_LEFT, pose: "sit", seat: 0.7 },
  { key: "table-0", room: "kitchen", x: -13.9, z: 10.3, face: TOWARD_RIGHT, pose: "sit", seat: 0.48 },
  { key: "table-1", room: "kitchen", x: -11.1, z: 10.3, face: TOWARD_LEFT, pose: "sit", seat: 0.48 },
  { key: "table-2", room: "kitchen", x: -12.5, z: 9.0, face: TOWARD_FRONT, pose: "sit", seat: 0.48 },
];
export const GAME_SPOTS: Spot[] = [
  { key: "pool-0", room: "games", x: 5.0, z: 6.0, face: TOWARD_RIGHT, pose: "play" },
  { key: "pool-1", room: "games", x: 9.1, z: 7.0, face: TOWARD_LEFT, pose: "play" },
  { key: "pool-2", room: "games", x: 7.0, z: 4.1, face: TOWARD_FRONT, pose: "stand" },
  { key: "arcade-0", room: "games", x: 9.95, z: 3.0, face: TOWARD_RIGHT, pose: "play" },
  { key: "arcade-1", room: "games", x: 9.95, z: 4.2, face: TOWARD_RIGHT, pose: "play" },
  { key: "foos-0", room: "games", x: 5.0, z: 9.5, face: TOWARD_FRONT, pose: "play" },
  { key: "foos-1", room: "games", x: 5.0, z: 10.9, face: TOWARD_BACK, pose: "play" },
  { key: "games-sofa", room: "games", x: 9.6, z: 11.35, face: TOWARD_BACK, pose: "sit", seat: 0.45 },
];
/** Just outside the front door: where people go when they leave, and come in from. */
export const DOOR_OUT = { x: 21.5, z: -0.5 };

// ---------------------------------------------------------------- walking grid

const CELL = 0.4;
const GX0 = -19, GX1 = 24, GZ0 = -13, GZ1 = 13;
const GW = Math.ceil((GX1 - GX0) / CELL);
const GH = Math.ceil((GZ1 - GZ0) / CELL);

export class Grid {
  private blocked = new Uint8Array(GW * GH);

  block(x0: number, z0: number, x1: number, z1: number) {
    const [a, b] = [this.cell(Math.min(x0, x1), Math.min(z0, z1)), this.cell(Math.max(x0, x1), Math.max(z0, z1))];
    for (let j = a[1]; j <= b[1]; j++) for (let i = a[0]; i <= b[0]; i++) if (this.inside(i, j)) this.blocked[j * GW + i] = 1;
  }

  /** Walls, with their gaps left open. */
  wall(w: Wall) {
    const [ax, az] = w.a, [bx, bz] = w.b;
    const len = Math.hypot(bx - ax, bz - az);
    for (let d = 0; d <= len; d += CELL / 2) {
      if (w.gaps?.some(([g0, g1]) => d > g0 + 0.15 && d < g1 - 0.15)) continue;
      const x = ax + ((bx - ax) * d) / len, z = az + ((bz - az) * d) / len;
      this.block(x - 0.2, z - 0.2, x + 0.2, z + 0.2);
    }
  }

  private cell(x: number, z: number): [number, number] {
    return [Math.floor((x - GX0) / CELL), Math.floor((z - GZ0) / CELL)];
  }
  private inside(i: number, j: number) { return i >= 0 && j >= 0 && i < GW && j < GH; }
  private free(i: number, j: number) { return this.inside(i, j) && !this.blocked[j * GW + i]; }
  private centre(i: number, j: number): [number, number] { return [GX0 + (i + 0.5) * CELL, GZ0 + (j + 0.5) * CELL]; }

  private nearestFree(i: number, j: number): [number, number] {
    if (this.free(i, j)) return [i, j];
    for (let r = 1; r < 8; r++) {
      for (let dj = -r; dj <= r; dj++) for (let di = -r; di <= r; di++) {
        if (Math.max(Math.abs(di), Math.abs(dj)) === r && this.free(i + di, j + dj)) return [i + di, j + dj];
      }
    }
    return [i, j];
  }

  private clear(ax: number, az: number, bx: number, bz: number): boolean {
    const n = Math.ceil(Math.hypot(bx - ax, bz - az) / (CELL / 3));
    for (let k = 1; k < n; k++) {
      const [i, j] = this.cell(ax + ((bx - ax) * k) / n, az + ((bz - az) * k) / n);
      if (!this.free(i, j)) return false;
    }
    return true;
  }

  /** A short walkable path from a to b (A* on the grid, then straightened), ending exactly at b. */
  path(ax: number, az: number, bx: number, bz: number): [number, number][] {
    const s = this.nearestFree(...this.cell(ax, az));
    const t = this.nearestFree(...this.cell(bx, bz));
    const si = s[1] * GW + s[0], ti = t[1] * GW + t[0];
    const g = new Float32Array(GW * GH).fill(Infinity);
    const from = new Int32Array(GW * GH).fill(-1);
    const heap = new Heap();
    g[si] = 0;
    heap.push(si, 0);
    const h = (k: number) => Math.hypot((k % GW) - t[0], Math.floor(k / GW) - t[1]);
    let found = false;
    while (heap.size) {
      const k = heap.pop();
      if (k === ti) { found = true; break; }
      const i = k % GW, j = Math.floor(k / GW);
      for (let dj = -1; dj <= 1; dj++) for (let di = -1; di <= 1; di++) {
        if (!di && !dj) continue;
        const ni = i + di, nj = j + dj;
        if (!this.free(ni, nj)) continue;
        if (di && dj && (!this.free(i + di, j) || !this.free(i, j + dj))) continue;  // no corner cutting
        const nk = nj * GW + ni;
        const cost = g[k] + (di && dj ? Math.SQRT2 : 1);
        if (cost < g[nk]) {
          g[nk] = cost;
          from[nk] = k;
          heap.push(nk, cost + h(nk));
        }
      }
    }
    if (!found) return [[bx, bz]];
    const cells: [number, number][] = [];
    for (let k = ti; k !== -1; k = from[k]) cells.push(this.centre(k % GW, Math.floor(k / GW)));
    cells.reverse();
    cells[0] = [ax, az];
    // Straighten: keep a point only when the line of sight from the last kept one breaks.
    const out: [number, number][] = [];
    let anchor = cells[0];
    for (let k = 1; k < cells.length; k++) {
      if (!this.clear(anchor[0], anchor[1], cells[k][0], cells[k][1])) {
        anchor = cells[k - 1];
        out.push(anchor);
      }
    }
    out.push([bx, bz]);
    return out;
  }
}

class Heap {
  private k: number[] = [];
  private p: number[] = [];
  get size() { return this.k.length; }
  push(key: number, pri: number) {
    const { k, p } = this;
    k.push(key); p.push(pri);
    let i = k.length - 1;
    while (i > 0) {
      const up = (i - 1) >> 1;
      if (p[up] <= p[i]) break;
      [k[up], k[i]] = [k[i], k[up]];
      [p[up], p[i]] = [p[i], p[up]];
      i = up;
    }
  }
  pop(): number {
    const { k, p } = this;
    const top = k[0];
    const lk = k.pop()!, lp = p.pop()!;
    if (k.length) {
      k[0] = lk; p[0] = lp;
      let i = 0;
      for (;;) {
        const l = 2 * i + 1, r = l + 1;
        let m = i;
        if (l < k.length && p[l] < p[m]) m = l;
        if (r < k.length && p[r] < p[m]) m = r;
        if (m === i) break;
        [k[m], k[i]] = [k[i], k[m]];
        [p[m], p[i]] = [p[i], p[m]];
        i = m;
      }
    }
    return top;
  }
}

/**
 * Builds the CODIFY LABS. building from plan.ts: floors, walls, furniture, trees and the sign.
 * Everything that never moves is merged into one mesh per colour, so the whole building is a few
 * dozen draw calls. Monitors and the boardroom screen stay separate: they change with the agents.
 */
import * as THREE from "three";
import { mergeGeometries } from "three/examples/jsm/utils/BufferGeometryUtils.js";
import {
  BOARD_TABLE, BOUNDS, DESKS, Grid, ROOMS, WALL_H, WALLS, type Room, type Wall,
} from "./plan";

export type Theme = "night" | "day";

/** Static geometry, collected per material and merged at the end. */
class Batch {
  private parts = new Map<string, { geos: THREE.BufferGeometry[]; shadow: boolean; emissive?: string }>();
  private m = new THREE.Matrix4();
  private q = new THREE.Quaternion();
  private e = new THREE.Euler();

  add(color: string, g: THREE.BufferGeometry, x: number, y: number, z: number, rotY = 0, opts: { shadow?: boolean; glow?: boolean; rotX?: number; rotZ?: number } = {}) {
    this.e.set(opts.rotX ?? 0, rotY, opts.rotZ ?? 0);
    this.m.compose(new THREE.Vector3(x, y, z), this.q.setFromEuler(this.e), new THREE.Vector3(1, 1, 1));
    const geo = (g.index ? g.toNonIndexed() : g.clone()).applyMatrix4(this.m);
    const key = `${color}|${opts.glow ? "g" : ""}|${opts.shadow === false ? "n" : "s"}`;
    let p = this.parts.get(key);
    if (!p) this.parts.set(key, (p = { geos: [], shadow: opts.shadow !== false, emissive: opts.glow ? color : undefined }));
    p.geos.push(geo);
  }

  box(color: string, w: number, h: number, d: number, x: number, y: number, z: number, rotY = 0, opts: { shadow?: boolean; glow?: boolean } = {}) {
    this.add(color, new THREE.BoxGeometry(w, h, d), x, y + h / 2, z, rotY, opts);
  }

  cyl(color: string, r0: number, r1: number, h: number, seg: number, x: number, y: number, z: number, opts: { shadow?: boolean; glow?: boolean } = {}) {
    this.add(color, new THREE.CylinderGeometry(r0, r1, h, seg), x, y + h / 2, z, 0, opts);
  }

  finish(into: THREE.Group, glowMats: THREE.MeshStandardMaterial[]) {
    for (const [key, p] of this.parts) {
      const color = key.split("|")[0];
      const merged = mergeGeometries(p.geos, false);
      if (!merged) continue;
      const material = new THREE.MeshStandardMaterial({ color, roughness: 0.82, metalness: 0.02, flatShading: true });
      if (p.emissive) {
        material.emissive = new THREE.Color(p.emissive);
        material.emissiveIntensity = 1;
        glowMats.push(material);
      }
      const mesh = new THREE.Mesh(merged, material);
      mesh.castShadow = p.shadow;
      mesh.receiveShadow = true;
      into.add(mesh);
      p.geos.forEach((g) => g.dispose());
    }
    this.parts.clear();
  }
}

// ---------------------------------------------------------------- textures drawn in code

function canvas(w: number, h: number): [HTMLCanvasElement, CanvasRenderingContext2D] {
  const c = document.createElement("canvas");
  c.width = w;
  c.height = h;
  return [c, c.getContext("2d")!];
}

function rng(seed: number) {
  let s = seed >>> 0;
  return () => ((s = (Math.imul(s, 1664525) + 1013904223) >>> 0) / 4294967296);
}

function floorTexture(kind: Room["floor"]): THREE.Texture {
  const [c, g] = canvas(256, 256);
  const r = rng(kind.length * 977);
  switch (kind) {
    case "wood":
    case "woodDark":
    case "hall": {
      const base = kind === "wood" ? [176, 124, 82] : kind === "woodDark" ? [112, 74, 50] : [150, 112, 80];
      for (let row = 0; row < 8; row++) {
        let x = -r() * 120;
        while (x < 256) {
          const len = 90 + r() * 90;
          const k = 0.86 + r() * 0.22;
          g.fillStyle = `rgb(${base[0] * k},${base[1] * k},${base[2] * k})`;
          g.fillRect(x, row * 32, len, 32);
          g.fillStyle = "rgba(0,0,0,0.25)";
          g.fillRect(x, row * 32, 1.5, 32);
          x += len;
        }
        g.fillStyle = "rgba(0,0,0,0.3)";
        g.fillRect(0, row * 32, 256, 1.5);
      }
      break;
    }
    case "carpet":
    case "board": {
      g.fillStyle = kind === "carpet" ? "#7a2f2a" : "#3b3f52";
      g.fillRect(0, 0, 256, 256);
      for (let i = 0; i < 2600; i++) {
        g.fillStyle = `rgba(${r() > 0.5 ? "255,255,255" : "0,0,0"},${0.04 + r() * 0.06})`;
        g.fillRect(r() * 256, r() * 256, 2, 2);
      }
      g.strokeStyle = "rgba(0,0,0,0.18)";
      g.lineWidth = 2;
      for (let i = 0; i <= 256; i += 64) {
        g.beginPath(); g.moveTo(i, 0); g.lineTo(i, 256); g.stroke();
        g.beginPath(); g.moveTo(0, i); g.lineTo(256, i); g.stroke();
      }
      break;
    }
    case "tile": {
      for (let y = 0; y < 8; y++) for (let x = 0; x < 8; x++) {
        g.fillStyle = (x + y) % 2 ? "#e9e4da" : "#c9c1b2";
        g.fillRect(x * 32, y * 32, 32, 32);
      }
      g.strokeStyle = "rgba(0,0,0,0.12)";
      for (let i = 0; i <= 256; i += 32) {
        g.beginPath(); g.moveTo(i, 0); g.lineTo(i, 256); g.stroke();
        g.beginPath(); g.moveTo(0, i); g.lineTo(256, i); g.stroke();
      }
      break;
    }
  }
  const t = new THREE.CanvasTexture(c);
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 4;
  return t;
}

/** A soft round pool of light, laid on the floor (additive). */
let poolTex: THREE.Texture | null = null;
function lightPool(): THREE.Texture {
  if (poolTex) return poolTex;
  const [c, g] = canvas(128, 128);
  const grd = g.createRadialGradient(64, 64, 0, 64, 64, 64);
  grd.addColorStop(0, "rgba(255,255,255,1)");
  grd.addColorStop(0.45, "rgba(255,255,255,0.45)");
  grd.addColorStop(1, "rgba(255,255,255,0)");
  g.fillStyle = grd;
  g.fillRect(0, 0, 128, 128);
  poolTex = new THREE.CanvasTexture(c);
  return poolTex;
}

/** What a monitor can show; one texture each, shared by every desk. */
export type Screen = "code" | "term" | "read" | "web" | "team" | "list" | "plug" | "think" | "wait" | "done" | "idle" | "off";
export function screenTextures(): Record<Screen, THREE.Texture> {
  const make = (draw: (g: CanvasRenderingContext2D, r: () => number) => void, seed: number) => {
    const [c, g] = canvas(128, 80);
    draw(g, rng(seed));
    const t = new THREE.CanvasTexture(c);
    t.colorSpace = THREE.SRGBColorSpace;
    t.wrapT = THREE.RepeatWrapping;
    return t;
  };
  const lines = (bg: string, cols: string[]) => (g: CanvasRenderingContext2D, r: () => number) => {
    g.fillStyle = bg;
    g.fillRect(0, 0, 128, 80);
    for (let y = 4; y < 80; y += 6) {
      let x = 6 + Math.floor(r() * 3) * 6;
      const n = 1 + Math.floor(r() * 4);
      for (let k = 0; k < n && x < 120; k++) {
        const w = 8 + r() * 30;
        g.fillStyle = cols[Math.floor(r() * cols.length)];
        g.fillRect(x, y, Math.min(w, 122 - x), 3);
        x += w + 4;
      }
    }
  };
  return {
    code: make(lines("#141a2e", ["#8b9cff", "#f78c6c", "#c3e88d", "#89ddff", "#e6e6f0"]), 1),
    term: make(lines("#07100a", ["#3ddc84", "#3ddc84", "#9ef0b8", "#2e7d4f"]), 2),
    read: make(lines("#eef0f6", ["#5a6072", "#9aa0b2", "#5a6072"]), 3),
    web: make((g, r) => {
      lines("#f4f6fb", ["#9aa0b2", "#c5c9d6"])(g, r);
      g.fillStyle = "#3a86ff";
      g.fillRect(0, 0, 128, 12);
      g.fillStyle = "#d8def0";
      g.fillRect(8, 18, 50, 30);
    }, 4),
    team: make((g) => {
      g.fillStyle = "#231a3a";
      g.fillRect(0, 0, 128, 80);
      ["#e4572e", "#2bb38a", "#3a86ff", "#f2b134"].forEach((c, i) => {
        g.fillStyle = c;
        g.beginPath(); g.arc(22 + i * 28, 40, 10, 0, Math.PI * 2); g.fill();
      });
    }, 5),
    list: make(lines("#f6f3ea", ["#2bb38a", "#5a6072", "#5a6072"]), 6),
    plug: make(lines("#1c1430", ["#c77dff", "#e6e6f0", "#89ddff"]), 7),
    think: make(lines("#18182a", ["#8b9cff", "#5c6199"]), 8),
    wait: make((g) => {
      g.fillStyle = "#ff9f0a";
      g.fillRect(0, 0, 128, 80);
      g.fillStyle = "#2a1600";
      g.fillRect(58, 14, 12, 36);
      g.fillRect(58, 56, 12, 11);
    }, 9),
    done: make((g) => {
      g.fillStyle = "#123322";
      g.fillRect(0, 0, 128, 80);
      g.strokeStyle = "#30d158";
      g.lineWidth = 9;
      g.beginPath(); g.moveTo(42, 42); g.lineTo(58, 56); g.lineTo(88, 24); g.stroke();
    }, 10),
    idle: make((g) => {
      g.fillStyle = "#11142a";
      g.fillRect(0, 0, 128, 80);
      g.fillStyle = "#ec6636";
      g.fillRect(60, 36, 8, 8);
    }, 11),
    off: make((g) => {
      g.fillStyle = "#06070a";
      g.fillRect(0, 0, 128, 80);
    }, 12),
  };
}

export const WORDMARK_FONT = '"Archivo Black", "Segoe UI Black", system-ui, sans-serif';
export const BRAND_ORANGE = "#ec6636";

/** The boardroom screen: what is going on, in big type. Real numbers only. */
export class BoardScreen {
  readonly texture: THREE.CanvasTexture;
  private c: HTMLCanvasElement;
  private g: CanvasRenderingContext2D;
  private last = "";
  constructor() {
    [this.c, this.g] = canvas(640, 360);
    this.texture = new THREE.CanvasTexture(this.c);
    this.texture.colorSpace = THREE.SRGBColorSpace;
    this.draw("", "");
  }
  draw(big: string, small: string) {
    const key = `${big}|${small}`;
    if (key === this.last) return;
    this.last = key;
    const g = this.g;
    g.fillStyle = "#0d1020";
    g.fillRect(0, 0, 640, 360);
    g.fillStyle = "#f4f1ea";
    g.font = `40px ${WORDMARK_FONT}`;
    g.textBaseline = "alphabetic";
    g.fillText("CODIFY LABS", 40, 78);
    const w = g.measureText("CODIFY LABS").width;
    g.fillStyle = BRAND_ORANGE;
    g.fillRect(40 + w + 6, 62, 14, 14);
    g.fillStyle = "#ffffff";
    g.font = `600 52px "Segoe UI Variable Display", "Segoe UI", system-ui, sans-serif`;
    g.fillText(big, 40, 210, 560);
    g.fillStyle = "rgba(255,255,255,0.66)";
    g.font = `400 30px "Segoe UI Variable Text", "Segoe UI", system-ui, sans-serif`;
    g.fillText(small, 40, 266, 560);
    this.texture.needsUpdate = true;
  }
}

/** The sign on the lawn. Drawn again once the font has loaded. */
export function signTexture(): THREE.CanvasTexture {
  const [c, g] = canvas(1024, 256);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  const draw = () => {
    g.fillStyle = "#14120e";
    g.fillRect(0, 0, 1024, 256);
    g.fillStyle = "#f6f3ed";
    g.font = `128px ${WORDMARK_FONT}`;
    g.textBaseline = "alphabetic";
    const text = "CODIFY LABS";
    const w = g.measureText(text).width;
    const x = (1024 - w - 44) / 2;
    g.fillText(text, x, 176);
    g.fillStyle = BRAND_ORANGE;
    g.fillRect(x + w + 12, 138, 38, 38);
    t.needsUpdate = true;
  };
  draw();
  document.fonts?.load(`128px ${WORDMARK_FONT}`).then(draw).catch(() => {});
  return t;
}

// ---------------------------------------------------------------- the building

export interface Building {
  group: THREE.Group;
  grid: Grid;
  /** One screen material per desk, in DESKS order. */
  monitors: THREE.MeshBasicMaterial[];
  /** A glow on the desk in front of each monitor, shown while someone works there. */
  deskGlow: THREE.Mesh[];
  board: BoardScreen;
  /** Walls, each its own mesh, so the walk-in camera can see through the ones in the way. */
  walls: THREE.Mesh[];
  /** Night-only: warm pools of light, window glow, room lamps. */
  night: THREE.Object3D[];
  nightLights: THREE.PointLight[];
  /** Window glass: dark blue at night, sky by day. */
  windows: THREE.MeshStandardMaterial;
  ground: THREE.MeshStandardMaterial;
  foliage: THREE.MeshStandardMaterial;
  glowMats: THREE.MeshStandardMaterial[];
}

const C = {
  wallIn: "#e7ddcc", wallOut: "#5d4636", wallTop: "#2a211b", frame: "#3a2f28",
  desk: "#d8c3a0", deskDark: "#6b4a33", metal: "#30323a", chair: "#262a33", divider: "#3f6266",
  monitor: "#1b1d22", sofa: "#5a6b8c", sofa2: "#a2533d", cushion: "#e3d6c1", rug: "#8a3b34", rug2: "#2f4f5f",
  plant: "#3f8a4c", plant2: "#2f6e3c", pot: "#c9b79a", counter: "#f0ebe2", cabinet: "#3d4a57", fridge: "#d9dde2",
  felt: "#1f7a4d", wood: "#8b5a3c", red: "#c0392b", book: ["#c0392b", "#2b6cb0", "#d69e2e", "#2f855a", "#805ad5", "#e2e8f0"],
};

export function buildOffice(): Building {
  const group = new THREE.Group();
  const s = new Batch();
  const grid = new Grid();
  const night: THREE.Object3D[] = [];
  const nightLights: THREE.PointLight[] = [];
  const glowMats: THREE.MeshStandardMaterial[] = [];
  const blk = (x: number, z: number, w: number, d: number, pad = 0.15) => grid.block(x - w / 2 - pad, z - d / 2 - pad, x + w / 2 + pad, z + d / 2 + pad);

  // ground, path, and the slab the building stands on
  const ground = new THREE.MeshStandardMaterial({ color: "#1d2a1f", roughness: 1 });
  const gm = new THREE.Mesh(new THREE.PlaneGeometry(220, 220), ground);
  gm.rotation.x = -Math.PI / 2;
  gm.position.y = -0.02;
  gm.receiveShadow = true;
  group.add(gm);
  s.box("#3a3632", BOUNDS.x1 - BOUNDS.x0 + 0.8, 0.12, BOUNDS.z1 - BOUNDS.z0 + 0.8, 0, -0.125, 0, 0, { shadow: false });
  s.box("#8f8a80", 13, 0.04, 2.6, 24.6, -0.03, -0.5, 0, { shadow: false });
  s.box("#8f8a80", 2.6, 0.04, 40, 32.4, -0.03, 2, 0, { shadow: false });

  // floors
  for (const r of ROOMS) {
    const w = r.x1 - r.x0, d = r.z1 - r.z0;
    const tex = floorTexture(r.floor);
    const rep = r.floor === "tile" ? 0.5 : r.floor === "carpet" || r.floor === "board" ? 0.3 : 0.28;
    tex.repeat.set(w * rep, d * rep);
    const m = new THREE.Mesh(new THREE.PlaneGeometry(w, d), new THREE.MeshStandardMaterial({ map: tex, roughness: 0.9 }));
    m.rotation.x = -Math.PI / 2;
    m.position.set((r.x0 + r.x1) / 2, 0.005, (r.z0 + r.z1) / 2);
    m.receiveShadow = true;
    group.add(m);
  }

  // walls
  const walls: THREE.Mesh[] = [];
  const windows = new THREE.MeshStandardMaterial({ color: "#1d2846", emissive: "#0c1430", roughness: 0.2, metalness: 0.1 });
  const glass = new THREE.MeshStandardMaterial({ color: "#9fc3d6", transparent: true, opacity: 0.18, roughness: 0.05, depthWrite: false });
  const wallMat = new THREE.MeshStandardMaterial({ color: C.wallIn, roughness: 0.92 });
  const outMat = new THREE.MeshStandardMaterial({ color: C.wallOut, roughness: 0.92 });
  const addWall = (w: Wall) => {
    grid.wall(w);
    const [ax, az] = w.a, [bx, bz] = w.b;
    const len = Math.hypot(bx - ax, bz - az);
    const ang = Math.atan2(bz - az, bx - ax);
    const h = w.h ?? WALL_H;
    const t = w.outer ? 0.3 : 0.14;
    // solid pieces between the gaps
    const cuts: [number, number][] = [];
    let at = 0;
    for (const [g0, g1] of [...(w.gaps ?? [])].sort((p, q) => p[0] - q[0])) {
      if (g0 > at) cuts.push([at, g0]);
      at = g1;
    }
    if (at < len) cuts.push([at, len]);
    for (const [c0, c1] of cuts) {
      const mid = (c0 + c1) / 2, l = c1 - c0;
      const x = ax + Math.cos(ang) * mid, z = az + Math.sin(ang) * mid;
      if (w.glass) {
        // a low wooden base, glass above it, a post at each end
        const base = new THREE.Mesh(new THREE.BoxGeometry(l, 0.5, t), wallMat);
        base.position.set(x, 0.25, z);
        base.rotation.y = -ang;
        base.castShadow = base.receiveShadow = true;
        group.add(base);
        walls.push(base);
        const pane = new THREE.Mesh(new THREE.BoxGeometry(l, h - 0.5, 0.04), glass);
        pane.position.set(x, 0.5 + (h - 0.5) / 2, z);
        pane.rotation.y = -ang;
        group.add(pane);
        walls.push(pane);
        for (const e of [c0, c1]) s.box(C.frame, 0.08, h, 0.16, ax + Math.cos(ang) * e, 0, az + Math.sin(ang) * e, -ang);
        s.box(C.frame, l, 0.06, 0.16, x, h - 0.06, z, -ang);
        continue;
      }
      const mesh = new THREE.Mesh(new THREE.BoxGeometry(l, h, t), w.outer && h <= 1 ? outMat : wallMat);
      mesh.position.set(x, h / 2, z);
      mesh.rotation.y = -ang;
      mesh.castShadow = mesh.receiveShadow = true;
      group.add(mesh);
      walls.push(mesh);
      s.box(C.wallTop, l + 0.01, 0.03, t + 0.01, x, h, z, -ang, { shadow: false });
      // windows on the tall outer walls, seen from inside
      if (w.outer && h > 1) {
        const inward = 1;  // the back wall's inside faces +z, the left wall's +x
        for (let d = c0 + 1.4; d < c1 - 1; d += 3) {
          const wx = ax + Math.cos(ang) * d, wz = az + Math.sin(ang) * d;
          const off = (t / 2 + 0.01) * inward;
          const pane = new THREE.Mesh(new THREE.BoxGeometry(1.8, 1.1, 0.02), windows);
          pane.position.set(wx + (ang === 0 ? 0 : off), 1.45, wz + (ang === 0 ? off : 0));
          pane.rotation.y = -ang;
          group.add(pane);
          s.box(C.frame, 1.9, 0.06, 0.06, pane.position.x, 0.87, pane.position.z, -ang, { shadow: false });
          s.box(C.frame, 0.05, 1.1, 0.05, pane.position.x, 0.9, pane.position.z, -ang, { shadow: false });
        }
      }
    }
  };
  WALLS.forEach(addWall);

  // ---------------- workspace: rows of desks with dividers
  const monitors: THREE.MeshBasicMaterial[] = [];
  const deskGlow: THREE.Mesh[] = [];
  const screenGeo = new THREE.PlaneGeometry(0.6, 0.36);
  const glowGeo = new THREE.PlaneGeometry(1.2, 0.8);
  const deskAt = (x: number, z: number, rot: number, open: boolean) => {
    // rot: 0 = the person sits on the +z side, facing -z
    const fx = Math.sin(rot), fz = Math.cos(rot);   // towards the person
    const along = (a: number, b: number): [number, number] => [x + Math.cos(rot) * a + fx * b, z - Math.sin(rot) * a + fz * b];
    s.box(C.desk, 1.5, 0.05, 0.78, x, 0.72, z, rot);
    for (const [a, b] of [[-0.68, -0.33], [0.68, -0.33], [-0.68, 0.33], [0.68, 0.33]]) {
      const [px, pz] = along(a, b);
      s.box(C.metal, 0.05, 0.72, 0.05, px, 0, pz, rot);
    }
    if (open) {
      const [dx, dz] = along(0, -0.42);
      s.box(C.divider, 1.5, 0.5, 0.05, dx, 0.74, dz, rot);
    }
    // monitor on a stand
    const [mx, mz] = along(0, -0.2);
    s.box(C.metal, 0.06, 0.2, 0.06, mx, 0.77, mz, rot);
    s.box(C.metal, 0.22, 0.02, 0.16, mx, 0.77, mz, rot);
    s.box(C.monitor, 0.66, 0.42, 0.04, mx, 0.95, mz, rot);
    const screen = new THREE.MeshBasicMaterial({ color: "#ffffff", toneMapped: false });
    const sm = new THREE.Mesh(screenGeo, screen);
    sm.position.set(mx + fx * 0.022, 1.16, mz + fz * 0.022);
    sm.rotation.y = rot;
    group.add(sm);
    monitors.push(screen);
    // keyboard and mug
    const [kx, kz] = along(0, 0.12);
    s.box("#d9dbe0", 0.44, 0.02, 0.14, kx, 0.77, kz, rot);
    const [cx, cz] = along(0.5, 0.05);
    s.cyl("#f4f1ea", 0.04, 0.04, 0.09, 8, cx, 0.77, cz);
    // the light the screen throws on the desk
    const glow = new THREE.Mesh(glowGeo, new THREE.MeshBasicMaterial({ map: lightPool(), color: "#8b9cff", transparent: true, opacity: 0.5,
      blending: THREE.AdditiveBlending, depthWrite: false }));
    glow.rotation.x = -Math.PI / 2;
    glow.rotation.z = rot;
    glow.position.set(mx + fx * 0.25, 0.755, mz + fz * 0.25);
    glow.visible = false;
    group.add(glow);
    deskGlow.push(glow);
    // chair
    const [hx, hz] = along(0, 0.78);
    chair(s, hx, hz, rot);
    blk(x, z, Math.abs(Math.cos(rot)) * 1.5 + Math.abs(Math.sin(rot)) * 0.8, Math.abs(Math.sin(rot)) * 1.5 + Math.abs(Math.cos(rot)) * 0.8, 0.1);
  };
  DESKS.forEach((d) => deskAt(d.desk.x, d.desk.z, d.desk.rot, d.room === "workspace"));
  // workspace extras: whiteboard, printer, plants, shelf
  s.box("#f7f7f2", 0.06, 1.1, 2.6, 17.75, 0.9, -7.2, 0);
  s.box(C.frame, 0.08, 0.06, 2.7, 17.72, 0.86, -7.2, 0);
  for (const [y, c] of [[1.6, "#3a86ff"], [1.4, "#e4572e"], [1.2, "#2bb38a"]] as const) s.box(c, 0.07, 0.03, 0.9 + y * 0.3, 17.7, y, -7.6, 0, { shadow: false });
  s.box("#d6d8dc", 0.7, 0.9, 0.6, 17.3, 0, -11.2, 0);
  s.box("#3a3d44", 0.6, 0.1, 0.5, 17.3, 0.9, -11.2, 0);
  blk(17.3, -11.2, 0.7, 0.6);
  for (const [x, z] of [[-0.4, -11.4], [17.4, -2.6], [6.4, -11.5], [9.6, -11.5]]) plant(s, x, z, 1, blk);

  // ---------------- boardroom
  const t = BOARD_TABLE;
  s.box(C.deskDark, t.w, 0.08, t.d, t.x, 0.72, t.z);
  s.box(C.metal, 0.3, 0.72, t.d - 1.2, t.x, 0, t.z);
  blk(t.x, t.z, t.w, t.d, 0.05);
  for (let i = 0; i < 4; i++) {
    const z = -8.9 + i * 1.3;
    chair(s, -7.45, z, -Math.PI / 2, true);
    chair(s, -4.55, z, Math.PI / 2, true);
  }
  chair(s, -6, -3.7, 0, true);
  // the screen on the back wall
  s.box("#101114", 3.3, 1.9, 0.08, -6, 0.65, -11.8);
  const board = new BoardScreen();
  const tv = new THREE.Mesh(new THREE.PlaneGeometry(3.1, 1.74), new THREE.MeshBasicMaterial({ map: board.texture, toneMapped: false }));
  tv.position.set(-6, 1.6, -11.75);
  group.add(tv);
  s.box(C.deskDark, 2.6, 0.5, 0.45, -6, 0, -11.55);
  blk(-6, -11.55, 2.6, 0.45);
  plant(s, -10.4, -11.4, 1.2, blk);
  plant(s, -1.6, -11.4, 1.2, blk);
  plant(s, -10.4, -2.6, 0.9, blk);

  // ---------------- developer office: desks along the left wall, shelves, a rug
  rug(s, -14.5, -6.8, 4.2, 6, C.rug2);
  shelf(s, -14.5, -11.75, 3.6, 0, blk);
  s.box(C.sofa2, 1.0, 0.45, 0.9, -12.0, 0, -10.6);
  s.box(C.sofa2, 1.0, 0.5, 0.2, -12.0, 0.4, -11.0);
  blk(-12, -10.6, 1, 0.9);
  plant(s, -11.6, -2.6, 1.1, blk);
  plant(s, -17.4, -2.6, 0.9, blk);

  // ---------------- hall: plants, a bench, the door mat
  plant(s, -17.3, -0.5, 1.2, blk);
  s.box(C.wood, 2.2, 0.42, 0.5, -3.8, 0, 0.55);
  blk(-3.8, 0.55, 2.2, 0.5, 0.05);
  s.box("#3b3530", 0.06, 0.02, 2.0, 17.6, 0, -0.5, 0, { shadow: false });
  s.box("#5a4a3f", 1.4, 0.02, 2.2, 17.0, 0, -0.5, 0, { shadow: false });
  plant(s, 9.0, -1.6, 1.0, blk);

  // ---------------- kitchen
  s.box(C.cabinet, 0.72, 0.88, 8.6, -17.5, 0, 6.6);
  s.box(C.counter, 0.78, 0.06, 8.7, -17.48, 0.88, 6.6);
  s.box(C.cabinet, 0.4, 0.7, 8.6, -17.65, 1.5, 6.6);
  blk(-17.5, 6.6, 0.72, 8.6, 0.1);
  s.box(C.red, 0.38, 0.42, 0.34, -17.45, 0.94, 3.9);           // coffee machine
  s.box("#1c1c22", 0.3, 0.06, 0.2, -17.3, 1.2, 3.9);
  s.cyl("#f4f1ea", 0.05, 0.05, 0.1, 8, -17.25, 0.94, 4.5);
  s.box(C.fridge, 0.8, 1.95, 0.75, -17.5, 0, 1.6);
  s.box("#a9afb6", 0.04, 0.5, 0.04, -17.08, 0.9, 1.85);
  blk(-17.5, 1.6, 0.8, 0.75);
  s.box("#9aa0a6", 0.5, 0.04, 0.4, -17.45, 0.9, 8.6, 0, { shadow: false });   // sink
  // island with stools
  s.box(C.cabinet, 0.9, 0.95, 2.6, -14.7, 0, 6.7);
  s.box(C.counter, 1.05, 0.05, 2.75, -14.7, 0.95, 6.7);
  blk(-14.7, 6.7, 0.9, 2.6, 0.08);
  for (const z of [6.1, 7.3]) {
    s.cyl(C.metal, 0.05, 0.05, 0.66, 6, -13.9, 0, z);
    s.cyl("#c9b79a", 0.2, 0.2, 0.06, 10, -13.9, 0.66, z);
  }
  s.box("#e8c25a", 0.24, 0.12, 0.24, -14.7, 1.0, 6.0);   // fruit bowl
  // dining table
  s.box(C.wood, 2.0, 0.06, 1.0, -12.5, 0.72, 10.3);
  s.box(C.metal, 0.08, 0.72, 0.08, -13.3, 0, 10.3);
  s.box(C.metal, 0.08, 0.72, 0.08, -11.7, 0, 10.3);
  blk(-12.5, 10.3, 2.0, 1.0, 0.05);
  chair(s, -13.9, 10.3, -Math.PI / 2, true);
  chair(s, -11.1, 10.3, Math.PI / 2, true);
  chair(s, -12.5, 9.0, Math.PI, true);
  plant(s, -9.6, 11.4, 1.1, blk);
  plant(s, -9.6, 1.6, 0.8, blk);

  // ---------------- lounge: two sofas on a rug, a screen, beanbags
  rug(s, -4.4, 7.6, 6.6, 5.4, C.rug);
  sofa(s, -4.9, 10.7, 0, 3.6, C.sofa, blk);
  sofa(s, -8.3, 6.8, -Math.PI / 2, 2.6, C.sofa, blk);
  s.box(C.sofa2, 0.95, 0.42, 0.9, -1.6, 0, 9.9, -0.6);
  s.box(C.sofa2, 0.95, 0.5, 0.22, -1.38, 0.4, 10.27, -0.6);
  blk(-1.6, 9.9, 1.0, 1.0);
  s.box(C.deskDark, 1.6, 0.4, 0.9, -4.7, 0, 7.3);       // coffee table
  s.box("#e8e2d6", 0.3, 0.03, 0.22, -4.4, 0.4, 7.2, 0.3, { shadow: false });
  blk(-4.7, 7.3, 1.6, 0.9);
  s.box(C.deskDark, 3.0, 0.5, 0.5, -4.8, 0, 3.0);       // media console and the screen
  s.box("#101114", 2.2, 1.25, 0.06, -4.8, 0.6, 3.05);
  s.box("#24304e", 2.06, 1.1, 0.02, -4.8, 0.68, 3.09, 0, { glow: true, shadow: false });
  blk(-4.8, 3.0, 3.0, 0.5);
  for (const [x, z, c] of [[0.6, 6.4, "#f2b134"], [1.2, 8.4, "#2bb38a"]] as const) {
    s.add(c, new THREE.SphereGeometry(0.42, 8, 6), x + 0.15, 0.2, z, 0, {});
  }
  shelf(s, 2.7, 4.4, 2.4, -Math.PI / 2, blk);
  s.cyl(C.metal, 0.03, 0.03, 1.5, 6, -8.4, 0, 10.9);    // floor lamp
  s.cyl("#f6e7c8", 0.18, 0.24, 0.3, 10, -8.4, 1.45, 10.9, { glow: true });
  plant(s, 2.3, 11.3, 1.3, blk);

  // ---------------- game room: pool table, arcade, foosball
  s.box(C.wood, 1.5, 0.12, 2.7, 7, 0.7, 6.5);
  s.box(C.felt, 1.3, 0.03, 2.5, 7, 0.82, 6.5, 0, { shadow: false });
  for (const [x, z] of [[6.4, 5.4], [7.6, 5.4], [6.4, 7.6], [7.6, 7.6]]) s.box(C.deskDark, 0.16, 0.7, 0.16, x, 0, z);
  for (const [x, z, c] of [[6.9, 6.0, "#f4f1ea"], [7.2, 6.9, "#d69e2e"], [6.8, 7.2, "#c0392b"], [7.1, 7.4, "#2b6cb0"]] as const) {
    s.add(c, new THREE.SphereGeometry(0.04, 6, 4), x, 0.88, z, 0, { shadow: false });
  }
  s.cyl("#c9a46c", 0.012, 0.012, 1.5, 4, 7.9, 0.84, 6.2);
  blk(7, 6.5, 1.5, 2.7, 0.2);
  for (const z of [3.0, 4.2]) {
    s.box("#2a2140", 0.75, 1.75, 0.8, 10.65, 0, z);
    s.box("#c77dff", 0.04, 0.5, 0.6, 10.26, 1.05, z, 0, { glow: true, shadow: false });
    s.box("#ff4f7b", 0.06, 0.06, 0.7, 10.26, 1.68, z, 0, { glow: true, shadow: false });
    blk(10.65, z, 0.75, 0.8);
  }
  s.box(C.wood, 1.3, 0.2, 0.7, 5.0, 0.62, 10.2);
  s.box(C.felt, 1.2, 0.02, 0.6, 5.0, 0.82, 10.2, 0, { shadow: false });
  for (const x of [4.5, 5.5]) s.box(C.metal, 0.1, 0.62, 0.6, x, 0, 10.2);
  for (const x of [4.6, 4.9, 5.2, 5.5]) s.cyl("#c0c4cc", 0.015, 0.015, 1.1, 4, x, 0.75, 10.2);
  blk(5.0, 10.2, 1.3, 0.7);
  s.box(C.sofa, 2.2, 0.42, 0.85, 9.6, 0, 11.4);
  s.box(C.sofa, 2.2, 0.45, 0.2, 9.6, 0.4, 11.75);
  blk(9.6, 11.4, 2.2, 0.85);
  s.add("#f4f1ea", new THREE.CylinderGeometry(0.3, 0.3, 0.03, 16), 3.1, 1.5, 8.0, 0, { rotZ: Math.PI / 2, shadow: false });  // dartboard
  s.add("#c0392b", new THREE.CylinderGeometry(0.12, 0.12, 0.035, 12), 3.1, 1.5, 8.0, 0, { rotZ: Math.PI / 2, shadow: false });
  plant(s, 3.6, 1.6, 1.0, blk);

  // ---------------- private office and restrooms
  rug(s, 15.0, 3.8, 3.6, 3.4, "#5b4b7a");
  shelf(s, 14.5, 1.25, 2.4, Math.PI, blk);
  s.box(C.sofa2, 1.8, 0.42, 0.8, 12.4, 0, 5.6);
  s.box(C.sofa2, 1.8, 0.45, 0.2, 12.4, 0.4, 5.95);
  blk(12.4, 5.6, 1.8, 0.8);
  plant(s, 17.4, 6.0, 1.0, blk);
  s.box(C.counter, 2.6, 0.85, 0.6, 12.6, 0, 7.1);
  for (const x of [12.0, 13.2]) s.box("#c3c9cf", 0.42, 0.05, 0.34, x, 0.85, 7.1, 0, { shadow: false });
  s.box("#cfd8e2", 2.4, 0.8, 0.04, 12.6, 1.2, 6.62, 0, { glow: false, shadow: false });
  blk(12.6, 7.1, 2.6, 0.6);
  s.box("#d9d2c4", 3.5, 1.9, 0.06, 16.25, 0, 9.25);
  for (const z of [7.9, 10.6]) {
    s.box("#f4f4f2", 0.5, 0.42, 0.65, 17.5, 0, z);
    s.box("#f4f4f2", 0.2, 0.5, 0.55, 17.75, 0.35, z);
  }
  grid.block(14.5, 6.5, 18, 12);

  // ---------------- outside: trees, lamps, the sign
  const trunks: THREE.Matrix4[] = [];
  const leaves: THREE.Matrix4[] = [];
  const r = rng(77);
  const m4 = new THREE.Matrix4();
  for (let i = 0; i < 150; i++) {
    const ang = r() * Math.PI * 2;
    const rad = 27 + r() * 34;
    const x = Math.cos(ang) * rad * 1.05, z = Math.sin(ang) * rad * 0.82;
    if (Math.abs(z + 0.5) < 3.5 && x > 18 && x < 34) continue;  // keep the path clear
    if (x > 30 && x < 35 && z > -16 && z < 22) continue;
    const sc = 0.8 + r() * 0.9;
    trunks.push(m4.clone().compose(new THREE.Vector3(x, 0.6 * sc, z), new THREE.Quaternion(), new THREE.Vector3(sc, sc, sc)));
    for (let k = 0; k < 3; k++) {
      const q = new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(0, 1, 0), r() * 3);
      const ks = sc * (1.25 - k * 0.3);
      leaves.push(m4.clone().compose(new THREE.Vector3(x, (1.6 + k * 1.05) * sc, z), q, new THREE.Vector3(ks, ks, ks)));
    }
  }
  for (const [x, z, sc] of [[21, 9.5, 1], [22.5, -8, 1.2], [-21, 4, 1.1], [-22, -6, 1.3], [-6, 15.5, 0.9], [8, 15.8, 1], [20.5, 13.5, 0.8], [-14, -15.5, 1.2], [4, -15.8, 1.1]]) {
    trunks.push(m4.clone().compose(new THREE.Vector3(x, 0.6 * sc, z), new THREE.Quaternion(), new THREE.Vector3(sc, sc, sc)));
    for (let k = 0; k < 3; k++) {
      const ks = sc * (1.25 - k * 0.3);
      leaves.push(m4.clone().compose(new THREE.Vector3(x, (1.6 + k * 1.05) * sc, z), new THREE.Quaternion(), new THREE.Vector3(ks, ks, ks)));
    }
  }
  const trunkMesh = new THREE.InstancedMesh(new THREE.CylinderGeometry(0.14, 0.2, 1.2, 6), new THREE.MeshStandardMaterial({ color: "#3b2a1e", flatShading: true }), trunks.length);
  trunks.forEach((t2, i) => trunkMesh.setMatrixAt(i, t2));
  trunkMesh.castShadow = true;
  const foliage = new THREE.MeshStandardMaterial({ color: "#1f4a2c", flatShading: true, roughness: 0.9 });
  const leafMesh = new THREE.InstancedMesh(new THREE.ConeGeometry(1.15, 1.9, 7), foliage, leaves.length);
  leaves.forEach((t2, i) => leafMesh.setMatrixAt(i, t2));
  leafMesh.castShadow = true;
  group.add(trunkMesh, leafMesh);
  // bushes along the walls
  for (let x = -16; x <= 16; x += 2.6) s.add("#24502f", new THREE.IcosahedronGeometry(0.55, 0), x, 0.35, 12.9, x, {});
  for (let z = -10; z <= 10; z += 2.8) if (Math.abs(z + 0.5) > 2.5) s.add("#24502f", new THREE.IcosahedronGeometry(0.55, 0), 18.9, 0.35, z, z, {});

  // lamp posts along the path, each with a warm pool at night
  for (const [x, z] of [[21, 1.4], [25.5, -2.4], [30, 1.4], [32.4, 8], [32.4, -6]]) {
    s.cyl("#1c1c20", 0.06, 0.08, 3.2, 6, x, 0, z);
    s.box("#fff1d0", 0.32, 0.22, 0.32, x, 3.15, z, 0, { glow: true, shadow: false });
    const pool = floorPool(x, z, 5, "#ffcf8a", 0.5);
    group.add(pool);
    night.push(pool);
  }

  // the sign on the lawn
  const signMat = new THREE.MeshBasicMaterial({ map: signTexture(), toneMapped: false });
  const sign = new THREE.Group();
  const slab = new THREE.Mesh(new THREE.BoxGeometry(5.4, 1.45, 0.3), new THREE.MeshStandardMaterial({ color: "#14120e" }));
  slab.castShadow = true;
  slab.position.y = 0.95;
  const face = new THREE.Mesh(new THREE.PlaneGeometry(5.3, 1.32), signMat);
  face.position.set(0, 0.95, 0.152);
  const plinth = new THREE.Mesh(new THREE.BoxGeometry(5.8, 0.24, 0.6), new THREE.MeshStandardMaterial({ color: "#4a453e" }));
  plinth.position.y = 0.12;
  sign.add(slab, face, plinth);
  sign.position.set(24.5, 0, 4.4);
  sign.rotation.y = 0.55;
  group.add(sign);

  // ---------------- warm light at night: lamps over each room, and their pools on the floor
  const rooms: [number, number, number][] = [
    [3.2, -7.2, 5.5], [12.5, -7.2, 5.5], [-6, -7, 4.5], [-14.5, -7, 4], [-13.5, 6.5, 4.5], [-3.5, 7, 5], [7, 6.5, 4.2], [15, 3.6, 3],
  ];
  for (const [x, z, rad] of rooms) {
    const pool = floorPool(x, z, rad * 2.1, "#ffb86b", 0.33);
    group.add(pool);
    night.push(pool);
    const light = new THREE.PointLight("#ffb46b", 40, rad * 2.8, 1.2);
    light.position.set(x, 2.6, z);
    group.add(light);
    nightLights.push(light);
  }
  for (const [x, z] of [[-12, -0.5], [0, -0.5], [12, -0.5]]) {
    const pool = floorPool(x, z, 4, "#ffcf9a", 0.25);
    group.add(pool);
    night.push(pool);
  }

  s.finish(group, glowMats);
  return { group, grid, monitors, deskGlow, board, walls, night, nightLights, windows, ground, foliage, glowMats };
}

function floorPool(x: number, z: number, size: number, color: string, opacity: number): THREE.Mesh {
  const m = new THREE.Mesh(new THREE.PlaneGeometry(size, size), new THREE.MeshBasicMaterial({
    map: lightPool(), color, transparent: true, opacity, blending: THREE.AdditiveBlending, depthWrite: false,
  }));
  m.rotation.x = -Math.PI / 2;
  m.position.set(x, 0.02, z);
  m.renderOrder = 1;
  return m;
}

// ---------------------------------------------------------------- furniture pieces

/** rot: the way the person sitting faces, as in plan.ts (0 = towards -z). */
function chair(s: Batch, x: number, z: number, rot: number, plain = false) {
  const bx = Math.sin(rot), bz = Math.cos(rot);  // towards the back of the chair
  const col = plain ? "#3b3f4a" : C.chair;
  s.cyl(C.metal, 0.04, 0.04, 0.42, 6, x, 0, z);
  if (!plain) s.cyl(C.metal, 0.26, 0.26, 0.04, 5, x, 0, z);
  s.box(col, 0.5, 0.08, 0.48, x, 0.42, z, rot);
  s.box(col, 0.48, 0.55, 0.07, x + bx * 0.24, 0.5, z + bz * 0.24, rot);
}

function plant(s: Batch, x: number, z: number, h: number, blk: (x: number, z: number, w: number, d: number) => void) {
  s.cyl(C.pot, 0.2, 0.16, 0.4, 8, x, 0, z);
  s.add(C.plant, new THREE.IcosahedronGeometry(0.36 * h, 0), x, 0.55 + 0.3 * h, z, x * 3, {});
  s.add(C.plant2, new THREE.IcosahedronGeometry(0.28 * h, 0), x + 0.1, 0.85 + 0.5 * h, z - 0.05, z * 2, {});
  blk(x, z, 0.5, 0.5);
}

function rug(s: Batch, x: number, z: number, w: number, d: number, color: string) {
  s.box(color, w, 0.015, d, x, 0.008, z, 0, { shadow: false });
  s.box("#e3d6c1", w - 0.5, 0.017, 0.06, x, 0.008, z - d / 2 + 0.3, 0, { shadow: false });
  s.box("#e3d6c1", w - 0.5, 0.017, 0.06, x, 0.008, z + d / 2 - 0.3, 0, { shadow: false });
}

function sofa(s: Batch, x: number, z: number, rot: number, len: number, color: string, blk: (x: number, z: number, w: number, d: number) => void) {
  // rot 0: the seat faces -z and the back is on the +z side
  const bx = Math.sin(rot), bz = Math.cos(rot);
  const ax = Math.cos(rot), az = -Math.sin(rot);
  s.box(color, len, 0.42, 0.9, x, 0, z, rot);
  s.box(color, len, 0.48, 0.22, x + bx * 0.36, 0.4, z + bz * 0.36, rot);
  for (const e of [-1, 1]) s.box(color, 0.2, 0.62, 0.9, x + ax * e * (len / 2 - 0.1), 0, z + az * e * (len / 2 - 0.1), rot);
  for (let k = 0; k < Math.round(len / 1.1); k++) {
    const off = -len / 2 + 0.55 + k * 1.1;
    s.box(C.cushion, 0.4, 0.36, 0.1, x + ax * off + bx * 0.22, 0.48, z + az * off + bz * 0.22, rot, { shadow: false });
  }
  blk(x, z, Math.abs(ax) * len + Math.abs(bx) * 0.9, Math.abs(az) * len + Math.abs(bz) * 0.9);
}

function shelf(s: Batch, x: number, z: number, w: number, rot: number, blk: (x: number, z: number, w: number, d: number) => void) {
  const ax = Math.cos(rot), az = -Math.sin(rot);
  s.box(C.wood, w, 1.9, 0.36, x, 0, z, rot);
  let k = 0;
  for (let y = 0.25; y < 1.8; y += 0.45) {
    for (let a = -w / 2 + 0.15; a < w / 2 - 0.15; a += 0.13) {
      const c = C.book[(k++ * 7 + Math.floor(y * 10)) % C.book.length];
      const hh = 0.26 + ((k * 13) % 7) * 0.015;
      s.box(c, 0.1, hh, 0.26, x + ax * a + Math.sin(rot) * 0.06, y, z + az * a + Math.cos(rot) * 0.06, rot, { shadow: false });
    }
  }
  blk(x, z, Math.abs(ax) * w + Math.abs(az) * 0.4, Math.abs(az) * w + Math.abs(ax) * 0.4);
}

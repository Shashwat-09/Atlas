/**
 * The 3D office: renderer, camera, people walking between rooms, labels over their heads.
 * React hands it the cast (office/cast.ts) and gets back clicks; it owns everything per frame.
 *
 * Quality: "high" has shadows and room lamps; "low" (the phone, or a slow machine, found out in
 * the first seconds) has neither, a lower pixel ratio and 30 frames a second. It stops drawing
 * while the page is hidden or scrolled away, and with reduced motion nobody walks: they are simply
 * where they belong, and a frame is drawn only when something changed.
 */
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import type { Actor, Place } from "../cast";
import { buildOffice, screenTextures, type Building, type Screen, type Theme } from "./build";
import {
  ATLAS_SPOT, BOARD_SEATS, DESKS, DOOR_OUT, GAME_SPOTS, KITCHEN_SPOTS, LOUNGE_SPOTS, room, type RoomId, type Spot,
} from "./plan";
import { ATLAS_LOOK, hash, lookFor, makeBody, pose, type Body, type Pose } from "./people";

export type Quality = "high" | "low";
export type View = RoomId | "overview";
/** The furthest a label moves up to stay clear of others, in label heights. */
const MAX_LIFT = 2.5;

const ATLAS_ID = "__atlas";
const WALK_SPEED = 1.8;
const STAND_SPOTS: Spot[] = [0, 1, 2, 3, 4, 5].map((i) => ({
  key: `stand-${i}`, room: "workspace" as RoomId, x: 16.6 - (i % 2) * 0.9, z: -9.6 + Math.floor(i / 2) * 1.2, face: -Math.PI / 2 + Math.PI, pose: "stand" as const,
}));

interface Person {
  id: string;
  actor: Actor | null;
  body: Body;
  scale: number;
  x: number; z: number; rot: number;
  path: [number, number][];
  spot: Spot | null;
  arrived: boolean;
  leaving: boolean;
  gone: boolean;
  phase: number;
  tag: HTMLDivElement;
  tagText: string;
  /** The label's size, measured once after it changes. */
  tagSize: [number, number] | null;
  bubble: HTMLDivElement | null;
}

const SCREEN_COLOR: Partial<Record<Screen, string>> = {
  code: "#8b9cff", term: "#3ddc84", read: "#e6e9f5", web: "#9cc2ff", team: "#c77dff", list: "#f2e6c2", plug: "#c77dff",
  think: "#8b9cff", wait: "#ff9f0a", done: "#30d158", idle: "#5c6199",
};

export interface EngineOpts {
  quality: Quality;
  theme: Theme;
  reduced: boolean;
  onPick: (id: string) => void;
  /** Told when the engine lowers its own quality because frames were slow. */
  onSlow?: () => void;
}

export class Engine {
  private renderer: THREE.WebGLRenderer;
  private scene = new THREE.Scene();
  private camera = new THREE.PerspectiveCamera(32, 1, 0.1, 400);
  private controls: OrbitControls;
  private b: Building;
  private screens = screenTextures();
  private hemi = new THREE.HemisphereLight("#ffffff", "#444444", 1);
  private sun = new THREE.DirectionalLight("#ffffff", 1);
  private people = new Map<string, Person>();
  private deskOf = new Map<string, number>();
  private taken = new Map<string, string>();   // spot key -> person id
  private ring: THREE.Mesh;
  private hoverRing: THREE.Mesh;
  private raycaster = new THREE.Raycaster();
  private clock = new THREE.Clock();
  private raf = 0;
  private visible = true;
  private onScreenNow = true;
  private firstCast = true;
  private selected: string | null = null;
  private hovered: string | null = null;
  private view: View = "overview";
  private follow: string | null = null;
  private flight: { p0: THREE.Vector3; t0: THREE.Vector3; p1: THREE.Vector3; t1: THREE.Vector3; at: number; dur: number; start: number } | null = null;
  private userMoved = false;
  private slowFrames: number[] = [];
  private lastFrame = 0;
  private io: IntersectionObserver;
  private ro: ResizeObserver;
  private disposed = false;
  private size = { w: 1, h: 1 };
  private hiddenWalls = new Set<THREE.Object3D>();
  private time = 0;
  /** Nothing drawn yet: the first view is set, not flown to (the Lite switch and reloads land in place). */
  private drawn = false;

  constructor(private host: HTMLElement, private tags: HTMLElement, private opts: EngineOpts) {
    this.renderer = new THREE.WebGLRenderer({ antialias: opts.quality === "high", powerPreference: "high-performance", alpha: false });
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    host.appendChild(this.renderer.domElement);
    this.renderer.domElement.className = "of3-canvas";

    this.b = buildOffice();
    this.scene.add(this.b.group, this.hemi, this.sun, this.sun.target);
    this.sun.position.set(-24, 40, 18);
    this.sun.target.position.set(0, 0, 0);
    this.sun.shadow.mapSize.set(2048, 2048);
    const sc = this.sun.shadow.camera;
    sc.left = -30; sc.right = 30; sc.top = 24; sc.bottom = -24; sc.near = 5; sc.far = 110;
    this.sun.shadow.bias = -0.0006;
    this.sun.shadow.normalBias = 0.03;

    const ringGeo = new THREE.RingGeometry(0.42, 0.56, 32);
    ringGeo.rotateX(-Math.PI / 2);
    this.ring = new THREE.Mesh(ringGeo, new THREE.MeshBasicMaterial({ color: "#8b9cff", transparent: true, opacity: 0.95, depthWrite: false }));
    this.hoverRing = new THREE.Mesh(ringGeo, new THREE.MeshBasicMaterial({ color: "#ffffff", transparent: true, opacity: 0.45, depthWrite: false }));
    this.ring.visible = this.hoverRing.visible = false;
    this.ring.renderOrder = this.hoverRing.renderOrder = 2;
    this.scene.add(this.ring, this.hoverRing);

    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = !opts.reduced;
    this.controls.dampingFactor = 0.08;
    this.controls.screenSpacePanning = false;
    this.controls.minDistance = 4;
    this.controls.maxDistance = 120;
    this.controls.maxPolarAngle = 1.32;
    this.controls.minPolarAngle = 0.2;
    this.controls.addEventListener("start", () => {
      this.flight = null;
      this.userMoved = true;
    });
    this.controls.addEventListener("change", () => this.wake());

    // For checking the scene by hand in a plain browser: office.html?debug3d
    if (location.search.includes("debug3d")) (window as unknown as { codify3d: Engine }).codify3d = this;
    this.addAtlas();
    this.applyQuality();
    this.applyTheme();
    this.resize();
    this.placeCamera(this.preset("overview"), true);

    this.ro = new ResizeObserver(() => this.resize());
    this.ro.observe(host);
    this.io = new IntersectionObserver((es) => {
      this.onScreenNow = es.some((e) => e.isIntersecting);
      this.wake();
    });
    this.io.observe(host);
    document.addEventListener("visibilitychange", this.onVisibility);
    const el = this.renderer.domElement;
    el.addEventListener("pointerdown", this.onDown);
    el.addEventListener("pointerup", this.onUp);
    el.addEventListener("pointermove", this.onMove);
    el.addEventListener("pointerleave", this.onLeave);
    this.wake();
  }

  // ------------------------------------------------------------ inputs from React

  setCast(actors: Actor[]) {
    const ids = new Set(actors.map((a) => a.id));
    for (const [id, p] of this.people) {
      if (id === ATLAS_ID) continue;
      if (!ids.has(id) && !p.leaving) this.leave(p);
    }
    // Desks are kept per session while it is on the floor, so it comes back to the same one.
    for (const id of this.deskOf.keys()) if (!ids.has(id)) this.deskOf.delete(id);
    for (const a of actors) if (a.kind === "main") this.giveDesk(a);
    for (const a of actors) if (a.kind === "helper") this.giveDesk(a);

    for (const a of actors) {
      let p = this.people.get(a.id);
      // Already here when the office opened: straight to their place. Later arrivals walk in.
      const instant = !p && (this.firstCast || this.opts.reduced);
      if (!p) {
        if (a.place === "out") continue;  // already gone home when we looked
        p = this.addPerson(a, instant);
      }
      const before = p.actor;
      p.actor = a;
      if (p.leaving && a.place !== "out") {
        p.leaving = p.gone = false;
        p.body.root.visible = true;
      }
      if (!before || before.place !== a.place) this.send(p, a.place, instant);
      this.updateTag(p);
    }
    this.firstCast = false;
    this.wake();
  }

  setSelected(id: string | null) {
    this.selected = id;
    for (const p of this.people.values()) this.updateTag(p);
    this.wake();
  }

  setTheme(t: Theme) {
    this.opts.theme = t;
    this.applyTheme();
    this.wake();
  }

  setReduced(r: boolean) {
    this.opts.reduced = r;
    this.controls.enableDamping = !r;
    this.wake();
  }

  setQuality(q: Quality) {
    if (q === this.opts.quality) return;
    this.opts.quality = q;
    this.applyQuality();
    this.applyTheme();
    this.resize();
  }

  /** Big line and small line on the boardroom screen. */
  setBoard(big: string, small: string) {
    this.b.board.draw(big, small);
    this.wake();
  }

  /** Fly to a room, or the whole building. Leaves walk-in. */
  show(view: View) {
    this.view = view;
    this.follow = null;
    this.userMoved = false;
    this.restoreWalls();
    this.setFov(32);
    this.controls.minDistance = 4;
    this.controls.maxDistance = 120;
    this.controls.maxPolarAngle = 1.32;
    this.placeCamera(this.preset(view), this.opts.reduced || !this.drawn);
  }

  /** Walk in: the camera follows one person, from behind. */
  walk(id: string) {
    const p = this.people.get(id) ?? this.people.get(ATLAS_ID)!;
    this.follow = p.id;
    this.setFov(50);
    this.controls.minDistance = 1.6;
    this.controls.maxDistance = 10;
    this.controls.maxPolarAngle = 1.5;
    const target = this.headOf(p, 1.25);
    const back = new THREE.Vector3(-Math.sin(p.rot) * 2.5, 1.9, -Math.cos(p.rot) * 2.5);
    this.placeCamera({ pos: target.clone().add(back), target }, this.opts.reduced || !this.drawn);
  }

  get followed(): string | null {
    return this.follow === ATLAS_ID ? "atlas" : this.follow;
  }

  dispose() {
    this.disposed = true;
    cancelAnimationFrame(this.raf);
    this.ro.disconnect();
    this.io.disconnect();
    document.removeEventListener("visibilitychange", this.onVisibility);
    this.controls.dispose();
    this.renderer.dispose();
    this.scene.traverse((o) => {
      if (o instanceof THREE.Mesh) {
        o.geometry.dispose();
        const m = o.material;
        (Array.isArray(m) ? m : [m]).forEach((x) => x.dispose());
      }
    });
    this.renderer.domElement.remove();
    this.tags.replaceChildren();
  }

  // ------------------------------------------------------------ people

  private addAtlas() {
    const body = makeBody(ATLAS_LOOK, true);
    const p: Person = {
      id: ATLAS_ID, actor: null, body, scale: 1.04, x: ATLAS_SPOT.x, z: ATLAS_SPOT.z, rot: ATLAS_SPOT.face + Math.PI, path: [],
      spot: ATLAS_SPOT, arrived: true, leaving: false, gone: false, phase: 0, tag: this.makeTag(ATLAS_ID), tagText: "", tagSize: null, bubble: null,
    };
    body.root.scale.setScalar(p.scale);
    body.hit.userData.id = ATLAS_ID;
    this.scene.add(body.root);
    this.people.set(ATLAS_ID, p);
    p.tag.className = "of3-tag atlas";
    p.tag.innerHTML = "<b>Atlas</b>";
  }

  private addPerson(a: Actor, instant: boolean): Person {
    const helper = a.kind === "helper";
    const body = makeBody(lookFor(a.id));
    const scale = helper ? 0.74 : 1;
    body.root.scale.setScalar(scale);
    body.hit.userData.id = a.id;
    const start = instant ? null : DOOR_OUT;
    const p: Person = {
      id: a.id, actor: null, body, scale, x: start?.x ?? 0, z: start?.z ?? 0, rot: -Math.PI / 2, path: [], spot: null, arrived: false,
      leaving: false, gone: false, phase: (hash(a.id) % 1000) / 100, tag: this.makeTag(a.id), tagText: "", tagSize: null, bubble: null,
    };
    this.scene.add(body.root);
    this.people.set(a.id, p);
    return p;
  }

  private makeTag(id: string): HTMLDivElement {
    const el = document.createElement("div");
    el.className = "of3-tag";
    el.addEventListener("click", () => this.opts.onPick(id === ATLAS_ID ? "atlas" : id));
    this.tags.appendChild(el);
    return el;
  }

  private updateTag(p: Person) {
    const a = p.actor;
    if (!a) {
      p.tag.classList.toggle("on", this.selected === "atlas" && p.id === ATLAS_ID);
      p.tagSize = null;
      return;
    }
    const cls = `of3-tag st-${a.state} ${a.kind} ${this.selected === a.id ? "on" : ""}`;
    if (p.tag.className !== cls) {
      p.tag.className = cls;
      p.tagSize = null;
    }
    const text = `${a.name}|${a.ask ?? ""}|${a.state}`;
    if (text === p.tagText) return;
    p.tagText = text;
    p.tagSize = null;
    p.tag.replaceChildren();
    if (a.state === "waiting") {
      const bubble = document.createElement("span");
      bubble.className = "of3-ask";
      const mark = document.createElement("i");
      mark.textContent = "!";
      bubble.append(mark);
      if (a.ask) {
        const t = document.createElement("span");
        t.textContent = a.ask.length > 64 ? `${a.ask.slice(0, 62)}…` : a.ask;
        bubble.append(t);
      }
      p.tag.append(bubble);
    }
    const name = document.createElement("b");
    name.textContent = a.name;
    p.tag.append(name);
  }

  private giveDesk(a: Actor) {
    if (this.deskOf.has(a.id)) return;
    const used = new Set(this.deskOf.values());
    const free = DESKS.map((_, i) => i).filter((i) => !used.has(i));
    if (!free.length) return;
    let pick = free[0];
    if (a.kind === "helper" && a.parent && this.deskOf.has(a.parent)) {
      const home = DESKS[this.deskOf.get(a.parent)!];
      pick = free.reduce((best, i) => (dist(DESKS[i], home) < dist(DESKS[best], home) ? i : best), free[0]);
    }
    this.deskOf.set(a.id, pick);
  }

  private spotFor(p: Person, place: Place): Spot | null {
    const free = (list: Spot[]) => list.filter((s) => !this.taken.has(s.key) || this.taken.get(s.key) === p.id);
    const pickFrom = (list: Spot[]) => {
      const f = free(list);
      return f.length ? f[hash(p.id) % f.length] : null;
    };
    switch (place) {
      case "desk": {
        const i = this.deskOf.get(p.id);
        return i !== undefined ? DESKS[i] : pickFrom(STAND_SPOTS);
      }
      case "boardroom": return pickFrom(BOARD_SEATS) ?? pickFrom(STAND_SPOTS);
      case "lounge": return pickFrom(LOUNGE_SPOTS) ?? pickFrom(GAME_SPOTS) ?? pickFrom(KITCHEN_SPOTS);
      case "kitchen": return pickFrom(KITCHEN_SPOTS) ?? pickFrom(LOUNGE_SPOTS) ?? pickFrom(GAME_SPOTS);
      case "games": return pickFrom(GAME_SPOTS) ?? pickFrom(LOUNGE_SPOTS) ?? pickFrom(KITCHEN_SPOTS);
      default: return null;
    }
  }

  private send(p: Person, place: Place, instant = false) {
    if (p.spot && this.taken.get(p.spot.key) === p.id) this.taken.delete(p.spot.key);
    p.arrived = false;
    if (place === "out") {
      p.spot = null;
      p.leaving = true;
      this.route(p, DOOR_OUT.x, DOOR_OUT.z, instant);
      return;
    }
    const spot = this.spotFor(p, place);
    p.spot = spot;
    if (!spot) return;
    if (place !== "desk" || !spot.key.startsWith("desk")) this.taken.set(spot.key, p.id);
    this.route(p, spot.x, spot.z, instant || this.opts.reduced);
  }

  private route(p: Person, x: number, z: number, instant: boolean) {
    if (instant) {
      p.x = x;
      p.z = z;
      p.path = [];
      this.arrive(p);
      return;
    }
    p.path = this.b.grid.path(p.x, p.z, x, z);
  }

  private arrive(p: Person) {
    p.arrived = true;
    if (p.leaving) {
      p.gone = true;
      p.body.root.visible = false;
      p.tag.style.display = "none";
      if (!p.actor || p.actor.place === "out") {
        // Gone for good once the session is off the floor.
        if (!p.actor) this.forget(p);
      }
      return;
    }
    if (p.spot) p.rot = p.spot.face + Math.PI;
  }

  private leave(p: Person) {
    p.actor = null;
    this.deskOf.delete(p.id);
    if (this.opts.reduced) return this.forget(p);
    this.send(p, "out");
  }

  private forget(p: Person) {
    if (p.spot && this.taken.get(p.spot.key) === p.id) this.taken.delete(p.spot.key);
    this.scene.remove(p.body.root);
    p.tag.remove();
    this.people.delete(p.id);
    if (this.follow === p.id) this.show(this.view);
  }

  private poseOf(p: Person): Pose {
    if (!p.arrived) return "walk";
    if (p.id === ATLAS_ID) return "host";
    const a = p.actor;
    const s = p.spot;
    if (!a || !s) return "stand";
    if (s.key.startsWith("desk")) {
      if (a.state === "quiet") return "doze";
      if (a.state === "working") return "type";
      return "sit";
    }
    if (s.room === "boardroom" && a.state === "waiting") return s.pose === "sit" ? "wait" : "stand";
    if (s.pose === "type") return "type";
    return s.pose;
  }

  private step(dt: number) {
    const still = this.opts.reduced;
    let waiting: Person | null = null;
    for (const p of this.people.values()) {
      if (p.gone) continue;
      if (p.path.length) {
        const [tx, tz] = p.path[0];
        const dx = tx - p.x, dz = tz - p.z;
        const d = Math.hypot(dx, dz);
        const stepLen = WALK_SPEED * (p.scale < 1 ? 0.9 : 1) * dt;
        if (d <= stepLen) {
          p.x = tx;
          p.z = tz;
          p.path.shift();
          if (!p.path.length) this.arrive(p);
        } else {
          p.x += (dx / d) * stepLen;
          p.z += (dz / d) * stepLen;
          p.rot = turn(p.rot, Math.atan2(dx, dz), dt * 10);
        }
      }
      if (p.actor?.state === "waiting" && p.arrived && p.spot?.room === "boardroom") waiting ??= p;
    }
    // Atlas turns to whoever is waiting in the boardroom.
    const atlas = this.people.get(ATLAS_ID)!;
    const face = waiting ? Math.atan2(waiting.x - atlas.x, waiting.z - atlas.z) : ATLAS_SPOT.face + Math.PI;
    atlas.rot = still ? face : turn(atlas.rot, face, dt * 3);

    for (const p of this.people.values()) {
      if (p.gone) continue;
      const pz = this.poseOf(p);
      const seat = p.spot?.seat ?? 0.5;
      pose(p.body, pz, this.time, p.phase, seat, still && pz !== "walk");
      p.body.root.position.set(p.x, 0, p.z);
      p.body.root.rotation.y = p.rot;
    }

    // monitors: what each desk's person is doing, when they are at it
    const atDesk = new Map<number, Person>();
    for (const p of this.people.values()) {
      if (p.actor && p.arrived && p.spot?.key.startsWith("desk")) {
        const i = this.deskOf.get(p.id);
        if (i !== undefined) atDesk.set(i, p);
      }
    }
    const night = this.opts.theme === "night";
    const assigned = new Set(this.deskOf.values());
    DESKS.forEach((_, i) => {
      const p = atDesk.get(i);
      const a = p?.actor;
      let scr: Screen = "off";
      if (a) scr = a.state === "quiet" ? "off" : a.screen === "find" ? "read" : (a.screen as Screen);
      else if (assigned.has(i)) scr = "idle";
      const m = this.b.monitors[i];
      const tex = this.screens[scr];
      if (m.map !== tex) {
        m.map = tex;
        m.needsUpdate = true;
      }
      const blink = scr === "wait" && !still ? 0.75 + 0.25 * Math.sin(this.time * 5) : 1;
      m.color.setScalar(blink);
      const glow = this.b.deskGlow[i];
      const lit = night && !!a && scr !== "off" && scr !== "idle";
      glow.visible = lit;
      if (lit) (glow.material as THREE.MeshBasicMaterial).color.set(SCREEN_COLOR[scr] ?? "#8b9cff");
    });
    if (!still) {
      this.screens.code.offset.y = (this.time * 0.08) % 1;
      this.screens.term.offset.y = (this.time * 0.12) % 1;
    }

    // selection rings
    const sel = this.selected === "atlas" ? atlas : this.selected ? this.people.get(this.selected) : null;
    this.ring.visible = !!sel && !sel.gone;
    if (sel) this.ring.position.set(sel.x, 0.03, sel.z);
    const hov = this.hovered ? this.people.get(this.hovered === "atlas" ? ATLAS_ID : this.hovered) : null;
    this.hoverRing.visible = !!hov && hov !== sel && !hov.gone;
    if (hov) this.hoverRing.position.set(hov.x, 0.025, hov.z);
  }

  private moving(): boolean {
    for (const p of this.people.values()) if (p.path.length) return true;
    return !!this.flight;
  }

  // ------------------------------------------------------------ camera

  private preset(view: View): { pos: THREE.Vector3; target: THREE.Vector3 } {
    // On a tall, narrow canvas (the phone) the building is seen more from above, so its depth fills the
    // height, and its far ends may be cropped a little: people stay readable instead of a few pixels high.
    const narrow = this.size.w / Math.max(1, this.size.h) < 1;
    const az = 0.5, pol = narrow ? 0.58 : 0.84;
    let box: THREE.Box3;
    if (view === "overview") box = new THREE.Box3(new THREE.Vector3(-18.5, 0, -12.5), new THREE.Vector3(19.5, 2.3, 12.5));
    else {
      const r = room(view);
      box = new THREE.Box3(new THREE.Vector3(r.x0, 0, r.z0), new THREE.Vector3(r.x1, 2.3, r.z1));
    }
    const target = box.getCenter(new THREE.Vector3());
    target.y = 0;
    const dir = new THREE.Vector3(Math.sin(pol) * Math.sin(az), Math.cos(pol), Math.sin(pol) * Math.cos(az));
    // Find the distance at which the box just fits, by projecting its corners.
    const cam = this.camera.clone();
    cam.fov = 32;
    cam.aspect = this.size.w / Math.max(1, this.size.h);
    cam.updateProjectionMatrix();
    const corners: THREE.Vector3[] = [];
    for (const x of [box.min.x, box.max.x]) for (const y of [box.min.y, box.max.y]) for (const z of [box.min.z, box.max.z]) corners.push(new THREE.Vector3(x, y, z));
    const margin = view === "overview" ? 1.0 : 0.9;
    const marginX = narrow && view === "overview" ? 1.16 : margin;
    let lo = 3, hi = 260;
    for (let k = 0; k < 24; k++) {
      const d = (lo + hi) / 2;
      cam.position.copy(target).addScaledVector(dir, d);
      cam.lookAt(target);
      cam.updateMatrixWorld();
      const fits = corners.every((c) => {
        const v = c.clone().project(cam);
        return Math.abs(v.x) <= marginX && Math.abs(v.y) <= margin && v.z < 1;
      });
      if (fits) hi = d;
      else lo = d;
    }
    return { pos: target.clone().addScaledVector(dir, hi), target };
  }

  private placeCamera(to: { pos: THREE.Vector3; target: THREE.Vector3 }, instant: boolean) {
    if (instant) {
      this.flight = null;
      this.camera.position.copy(to.pos);
      this.controls.target.copy(to.target);
      this.controls.update();
    } else {
      this.flight = { p0: this.camera.position.clone(), t0: this.controls.target.clone(), p1: to.pos, t1: to.target, at: 0, dur: 1.1, start: performance.now() };
    }
    this.wake();
  }

  private setFov(f: number) {
    if (this.camera.fov === f) return;
    this.camera.fov = f;
    this.camera.updateProjectionMatrix();
  }

  private headOf(p: Person, y: number): THREE.Vector3 {
    return new THREE.Vector3(p.x, y * p.scale + p.body.body.position.y, p.z);
  }

  private moveCamera() {
    if (this.flight) {
      const f = this.flight;
      // By the clock, not by frames: a slow or throttled page still lands on time.
      f.at = Math.min(1, (performance.now() - f.start) / 1000 / f.dur);
      const e = f.at < 0.5 ? 4 * f.at ** 3 : 1 - (-2 * f.at + 2) ** 3 / 2;
      this.camera.position.lerpVectors(f.p0, f.p1, e);
      this.controls.target.lerpVectors(f.t0, f.t1, e);
      if (f.at >= 1) this.flight = null;
    }
    if (this.follow) {
      const p = this.people.get(this.follow);
      if (!p || p.gone) {
        this.show("overview");
      } else if (!this.flight) {
        const t = this.headOf(p, 1.25);
        const delta = t.clone().sub(this.controls.target);
        this.camera.position.add(delta);
        this.controls.target.copy(t);
      }
      this.seeThroughWalls();
    } else {
      // Keep the view on the grounds.
      const t = this.controls.target;
      t.x = clamp(t.x, -26, 34);
      t.z = clamp(t.z, -20, 22);
      t.y = clamp(t.y, 0, 3);
    }
    this.controls.update();
  }

  /** In walk-in, the walls between the camera and the person go see-through. */
  private seeThroughWalls() {
    const from = this.camera.position;
    const to = this.controls.target;
    const dir = to.clone().sub(from);
    const len = dir.length();
    this.raycaster.set(from, dir.normalize());
    this.raycaster.far = len;
    const hits = new Set(this.raycaster.intersectObjects(this.b.walls, false).map((h) => h.object));
    for (const w of this.b.walls) {
      // Also the ones right by the camera.
      const near = w.position.distanceTo(from) < 1.2;
      const hide = hits.has(w) || near;
      if (hide && w.visible) { w.visible = false; this.hiddenWalls.add(w); }
      if (!hide && !w.visible && this.hiddenWalls.has(w)) { w.visible = true; this.hiddenWalls.delete(w); }
    }
  }

  private restoreWalls() {
    for (const w of this.hiddenWalls) w.visible = true;
    this.hiddenWalls.clear();
  }

  // ------------------------------------------------------------ look

  private applyQuality() {
    const high = this.opts.quality === "high";
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, high ? 2 : 1.25));
    this.renderer.shadowMap.enabled = high;
    this.sun.castShadow = high;
    this.renderer.shadowMap.needsUpdate = true;
    this.scene.traverse((o) => {
      if (o instanceof THREE.Mesh) o.material && ((Array.isArray(o.material) ? o.material : [o.material]).forEach((m) => (m.needsUpdate = true)));
    });
  }

  private applyTheme() {
    const night = this.opts.theme === "night";
    const high = this.opts.quality === "high";
    const bg = night ? "#0b0e16" : "#cfdbe3";
    this.scene.background = new THREE.Color(bg);
    this.scene.fog = new THREE.Fog(bg, night ? 70 : 90, night ? 170 : 220);
    // Night: dark grounds, warm rooms. Without the room lamps (low quality) the warm fill does it all.
    this.hemi.color.set(night ? "#b8a48c" : "#ffffff");
    this.hemi.groundColor.set(night ? "#3a2a1c" : "#8d7f6a");
    this.hemi.intensity = night ? (high ? 1.6 : 2.6) : 1.6;
    this.sun.color.set(night ? "#9db2ff" : "#fff1dc");
    this.sun.intensity = night ? 0.55 : 2.4;
    this.sun.position.set(night ? -24 : 26, 40, night ? 18 : 22);
    this.renderer.toneMappingExposure = night ? 1.3 : 1.0;
    for (const o of this.b.night) o.visible = night;
    for (const l of this.b.nightLights) l.visible = night && high;
    this.b.windows.color.set(night ? "#1d2846" : "#a9cbe6");
    this.b.windows.emissive.set(night ? "#0c1430" : "#5d7d96");
    this.b.ground.color.set(night ? "#1b281d" : "#7fa26a");
    this.b.foliage.color.set(night ? "#1d4529" : "#3f7a45");
    for (const m of this.b.glowMats) m.emissiveIntensity = night ? 1.2 : 0.35;
  }

  private resize() {
    const r = this.host.getBoundingClientRect();
    const w = Math.max(1, Math.round(r.width)), h = Math.max(1, Math.round(r.height));
    if (w === this.size.w && h === this.size.h) return;
    this.size = { w, h };
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    if (!this.follow && !this.userMoved) this.placeCamera(this.preset(this.view), true);
    this.wake();
  }

  // ------------------------------------------------------------ loop

  private onVisibility = () => {
    this.visible = !document.hidden;
    if (this.visible) {
      this.clock.getDelta();  // paused, not fast-forwarded
      this.wake();
    }
  };

  private wake() {
    if (!this.raf && !this.disposed) this.raf = requestAnimationFrame(this.frame);
  }

  private frame = (now: number) => {
    this.raf = 0;
    if (this.disposed || !this.visible || !this.onScreenNow) return;
    const low = this.opts.quality === "low";
    // Low quality draws 30 frames a second unless the camera is moving.
    if (low && now - this.lastFrame < 30 && !this.flight && !this.follow) {
      this.raf = requestAnimationFrame(this.frame);
      return;
    }
    const dt = Math.min(0.1, this.clock.getDelta());
    if (this.lastFrame) this.watchSpeed(now - this.lastFrame);
    this.lastFrame = now;
    this.time += dt;
    this.step(dt);
    this.moveCamera();
    this.renderer.render(this.scene, this.camera);
    this.drawn = true;
    this.placeTags();
    // With reduced motion, draw again only while something still moves (the camera's damping off).
    if (!this.opts.reduced || this.moving() || this.follow) this.raf = requestAnimationFrame(this.frame);
  };

  /** The first few seconds tell whether this machine keeps up; if not, drop to low quality once. */
  private watchSpeed(ms: number) {
    if (this.opts.quality !== "high" || this.slowFrames.length >= 150 || this.opts.reduced) return;
    // A gap this long is the browser holding back frames (a background tab), not a slow machine.
    if (ms > 250 || document.hidden) return;
    this.slowFrames.push(ms);
    if (this.slowFrames.length === 150) {
      const sorted = [...this.slowFrames].sort((a, b) => a - b);
      if (sorted[75] > 26) {
        this.setQuality("low");
        this.opts.onSlow?.();
      }
    }
  }

  private v = new THREE.Vector3();
  /**
   * Labels over heads. They must not cover each other: the most important (picked, needs you, Atlas,
   * then the nearest) is placed first, and the others move up out of its way. A plain name that would
   * have to move far is left out; it is still in the Team list, and shows again when you zoom in. A label
   * that had to move keeps a thin line down to its person, so it's clear who is asking; it never moves
   * more than MAX_LIFT label heights (then it overlaps rather than floating off into the sky).
   */
  private placeTags() {
    const { w, h } = this.size;
    const shown: { p: Person; x: number; y: number; z: number; rank: number }[] = [];
    for (const p of this.people.values()) {
      const a = p.actor;
      const show = !p.gone && (p.id === ATLAS_ID || (a && (a.kind === "main" || a.state === "waiting" || this.selected === a.id)));
      if (show) {
        p.body.head.getWorldPosition(this.v);
        this.v.y += 0.62 * p.scale;
        this.v.project(this.camera);
        if (this.v.z <= 1 && Math.abs(this.v.x) <= 1.1 && Math.abs(this.v.y) <= 1.1) {
          const rank = (this.selected && (a?.id === this.selected || (p.id === ATLAS_ID && this.selected === "atlas")) ? 0
            : a?.state === "waiting" ? 1 : p.id === ATLAS_ID ? 2 : 3) * 10 + this.v.z;
          shown.push({ p, x: ((this.v.x + 1) / 2) * w, y: ((1 - this.v.y) / 2) * h, z: this.v.z, rank });
          continue;
        }
      }
      if (p.tag.style.display !== "none") p.tag.style.display = "none";
    }
    shown.sort((m, n) => m.rank - n.rank);
    const placed: [number, number, number, number][] = [];
    for (const s of shown) {
      const { p } = s;
      if (p.tag.style.display === "none") p.tag.style.display = "";
      if (!p.tagSize) p.tagSize = [p.tag.offsetWidth, p.tag.offsetHeight];
      const [tw, th] = p.tagSize;
      const x0 = s.x - tw / 2, x1 = s.x + tw / 2;
      let y = s.y;
      for (let k = 0; k < 12; k++) {
        const hit = placed.find(([a0, b0, a1, b1]) => x0 < a1 && x1 > a0 && y - th < b1 && y > b0);
        if (!hit) break;
        y = hit[1] - 3;
      }
      const important = s.rank < 30;
      if (!important && s.y - y > th * 1.6) {
        p.tag.style.display = "none";
        continue;
      }
      if (s.y - y > MAX_LIFT * th) {
        // Too far from its person. Atlas's own name gives way (it's always in the boardroom); a request
        // or the picked person stays, overlapping rather than floating off.
        if (s.rank >= 20) {
          p.tag.style.display = "none";
          continue;
        }
        y = s.y - MAX_LIFT * th;
      }
      const lift = s.y - y;
      p.tag.classList.toggle("lifted", lift > 6);
      if (lift > 6) p.tag.style.setProperty("--lift", `${lift.toFixed(0)}px`);
      placed.push([x0, y - th, x1, y]);
      p.tag.style.transform = `translate3d(${s.x.toFixed(1)}px, ${y.toFixed(1)}px, 0) translate(-50%, -100%)`;
      p.tag.style.zIndex = String(1000 - Math.round(s.rank * 10));
    }
  }

  // ------------------------------------------------------------ pointer

  private down: { x: number; y: number } | null = null;
  private onDown = (e: PointerEvent) => { this.down = { x: e.clientX, y: e.clientY }; };
  private onUp = (e: PointerEvent) => {
    const d = this.down;
    this.down = null;
    if (!d || Math.hypot(e.clientX - d.x, e.clientY - d.y) > 6) return;
    const id = this.pickAt(e);
    if (id) this.opts.onPick(id);
  };
  private onMove = (e: PointerEvent) => {
    if (e.pointerType !== "mouse" || e.buttons) return;
    const id = this.pickAt(e);
    if (id !== this.hovered) {
      this.hovered = id;
      this.renderer.domElement.style.cursor = id ? "pointer" : "";
      this.wake();
    }
  };
  private onLeave = () => {
    if (this.hovered) {
      this.hovered = null;
      this.wake();
    }
  };

  private pickAt(e: PointerEvent): string | null {
    const r = this.renderer.domElement.getBoundingClientRect();
    const ndc = new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
    this.raycaster.setFromCamera(ndc, this.camera);
    this.raycaster.far = Infinity;
    const hits = [...this.people.values()].filter((p) => !p.gone && (p.actor || p.id === ATLAS_ID)).map((p) => p.body.hit);
    const hit = this.raycaster.intersectObjects(hits, false)[0];
    const id = hit?.object.userData.id as string | undefined;
    return id ? (id === ATLAS_ID ? "atlas" : id) : null;
  }
}

function dist(a: { x: number; z: number }, b: { x: number; z: number }) {
  return Math.hypot(a.x - b.x, a.z - b.z);
}
function clamp(v: number, lo: number, hi: number) {
  return Math.max(lo, Math.min(hi, v));
}
function turn(from: number, to: number, k: number): number {
  let d = to - from;
  while (d > Math.PI) d -= Math.PI * 2;
  while (d < -Math.PI) d += Math.PI * 2;
  return from + d * Math.min(1, k);
}

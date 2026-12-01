/**
 * Low-poly people, built from boxes in code. Each session gets its own look from its id, so the
 * same agent always looks the same, in the scene and as the coloured dot in the lists.
 */
import * as THREE from "three";
import { ATLAS_RING, type Look } from "./look";

export { ATLAS_LOOK, hash, lookFor } from "./look";

const geo = new Map<string, THREE.BoxGeometry>();
function box(w: number, h: number, d: number): THREE.BoxGeometry {
  const k = `${w}:${h}:${d}`;
  let g = geo.get(k);
  if (!g) geo.set(k, (g = new THREE.BoxGeometry(w, h, d)));
  return g;
}
const mats = new Map<string, THREE.MeshStandardMaterial>();
export function mat(color: string): THREE.MeshStandardMaterial {
  let m = mats.get(color);
  if (!m) mats.set(color, (m = new THREE.MeshStandardMaterial({ color, roughness: 0.85, metalness: 0, flatShading: true })));
  return m;
}

function part(g: THREE.BufferGeometry, m: THREE.Material, x: number, y: number, z: number, parent: THREE.Object3D): THREE.Mesh {
  const mesh = new THREE.Mesh(g, m);
  mesh.position.set(x, y, z);
  mesh.castShadow = true;
  parent.add(mesh);
  return mesh;
}

export interface Body {
  root: THREE.Group;
  body: THREE.Group;
  hips: THREE.Group;
  torso: THREE.Group;
  head: THREE.Group;
  legL: THREE.Group; legR: THREE.Group;
  armL: THREE.Group; armR: THREE.Group;
  /** An invisible box a little bigger than the person, for clicks. */
  hit: THREE.Mesh;
  ring?: THREE.Mesh;
}

const HIP = 0.78;
const hitMat = new THREE.MeshBasicMaterial({ visible: false });

export function makeBody(look: Look, atlas = false): Body {
  const root = new THREE.Group();
  const body = new THREE.Group();
  root.add(body);
  const hips = new THREE.Group();
  hips.position.y = HIP;
  body.add(hips);

  const leg = (x: number) => {
    const g = new THREE.Group();
    g.position.set(x, 0, 0);
    part(box(0.17, 0.72, 0.19), mat(look.pants), 0, -0.36, 0, g);
    part(box(0.18, 0.08, 0.27), mat("#1c1c22"), 0, -0.74, 0.04, g);
    hips.add(g);
    return g;
  };
  const legL = leg(-0.11), legR = leg(0.11);

  const torso = new THREE.Group();
  hips.add(torso);
  part(box(0.46, 0.54, 0.27), mat(look.shirt), 0, 0.27, 0, torso);
  if (atlas) part(box(0.2, 0.3, 0.02), mat("#e8ebff"), 0, 0.33, 0.14, torso);  // a shirt under the jacket

  const arm = (x: number) => {
    const g = new THREE.Group();
    g.position.set(x, 0.5, 0);
    part(box(0.13, 0.5, 0.15), mat(look.shirt), 0, -0.23, 0, g);
    part(box(0.12, 0.11, 0.13), mat(look.skin), 0, -0.52, 0, g);
    torso.add(g);
    return g;
  };
  const armL = arm(-0.3), armR = arm(0.3);

  const head = new THREE.Group();
  head.position.y = 0.56;
  torso.add(head);
  part(box(0.1, 0.07, 0.1), mat(look.skin), 0, 0.02, 0, head);
  part(box(0.33, 0.34, 0.31), mat(look.skin), 0, 0.22, 0, head);
  const eye = mat("#15141a");
  part(box(0.05, 0.06, 0.02), eye, -0.075, 0.23, 0.16, head);
  part(box(0.05, 0.06, 0.02), eye, 0.075, 0.23, 0.16, head);
  const hair = mat(look.hair);
  part(box(0.35, 0.09, 0.33), hair, 0, 0.41, -0.005, head);
  switch (look.style) {
    case 1:  // long
      part(box(0.35, 0.42, 0.08), hair, 0, 0.2, -0.15, head);
      part(box(0.05, 0.3, 0.26), hair, -0.17, 0.25, -0.02, head);
      part(box(0.05, 0.3, 0.26), hair, 0.17, 0.25, -0.02, head);
      break;
    case 2:  // bun
      part(box(0.16, 0.14, 0.16), hair, 0, 0.5, -0.08, head);
      part(box(0.35, 0.2, 0.06), hair, 0, 0.31, -0.15, head);
      break;
    case 3:  // fringe
      part(box(0.35, 0.08, 0.06), hair, 0, 0.36, 0.14, head);
      part(box(0.35, 0.22, 0.06), hair, 0, 0.3, -0.15, head);
      break;
    default:
      part(box(0.35, 0.2, 0.06), hair, 0, 0.32, -0.15, head);
  }

  let ring: THREE.Mesh | undefined;
  if (atlas) {
    ring = new THREE.Mesh(new THREE.TorusGeometry(0.2, 0.025, 6, 24),
      new THREE.MeshBasicMaterial({ color: ATLAS_RING }));
    ring.rotation.x = Math.PI / 2;
    ring.position.y = 0.66;
    head.add(ring);
  }

  const hit = new THREE.Mesh(box(0.8, 1.9, 0.8), hitMat);
  hit.position.y = 0.95;
  root.add(hit);
  return { root, body, hips, torso, head, legL, legR, armL, armR, hit, ring };
}

export type Pose = "stand" | "walk" | "sit" | "type" | "doze" | "wait" | "coffee" | "play" | "host";

/** Puts a body in a pose at time t (seconds). still: no idle movement (reduced motion). */
export function pose(b: Body, p: Pose, t: number, phase: number, seat: number, still: boolean) {
  const tt = still ? 0 : t + phase;
  const sit = p === "sit" || p === "type" || p === "doze" || p === "wait";
  b.body.position.y = sit ? seat - HIP + 0.02 : 0;
  b.torso.rotation.set(0, 0, 0);
  b.head.rotation.set(0, 0, 0);
  b.armL.rotation.set(0, 0, 0);
  b.armR.rotation.set(0, 0, 0);
  b.legL.rotation.set(0, 0, 0);
  b.legR.rotation.set(0, 0, 0);
  b.torso.position.y = 0;
  if (sit) {
    b.legL.rotation.x = b.legR.rotation.x = -1.42;
    b.legL.rotation.z = 0.05;
    b.legR.rotation.z = -0.05;
  }
  switch (p) {
    case "walk": {
      const s = Math.sin(tt * 9);
      b.legL.rotation.x = s * 0.6;
      b.legR.rotation.x = -s * 0.6;
      b.armL.rotation.x = -s * 0.5;
      b.armR.rotation.x = s * 0.5;
      b.body.position.y = Math.abs(Math.cos(tt * 9)) * 0.04;
      break;
    }
    case "type": {
      b.armL.rotation.x = -1.25 + Math.sin(tt * 13) * 0.07;
      b.armR.rotation.x = -1.25 + Math.sin(tt * 13 + 2) * 0.07;
      b.armL.rotation.z = 0.12;
      b.armR.rotation.z = -0.12;
      b.torso.rotation.x = 0.08;
      b.head.rotation.x = -0.06 + Math.sin(tt * 1.3) * 0.03;
      b.head.rotation.y = Math.sin(tt * 0.4) * 0.12;
      break;
    }
    case "doze":
      b.armL.rotation.x = b.armR.rotation.x = -1.05;
      b.torso.rotation.x = 0.28;
      b.head.rotation.x = 0.5 + Math.sin(tt * 0.9) * 0.04;
      break;
    case "wait": {
      // A hand goes up every few seconds: "I have a question".
      const wave = Math.max(0, Math.sin(tt * 0.9));
      b.armR.rotation.x = -0.3 - wave * 2.5;
      b.armR.rotation.z = -wave * 0.25 + Math.sin(tt * 7) * 0.12 * wave;
      b.armL.rotation.x = -0.9;
      b.head.rotation.y = Math.sin(tt * 0.5) * 0.2;
      break;
    }
    case "sit":
      b.armL.rotation.x = b.armR.rotation.x = -0.55;
      b.head.rotation.y = Math.sin(tt * 0.35) * 0.35;
      b.torso.rotation.x = -0.06;
      break;
    case "coffee": {
      const sip = Math.max(0, Math.sin(tt * 0.6) * 1.6 - 0.6);
      b.armR.rotation.x = -0.9 - Math.min(1, sip) * 1.1;
      b.armR.rotation.z = 0.25;
      b.head.rotation.x = -Math.min(1, sip) * 0.15;
      b.torso.position.y = Math.sin(tt * 1.6) * 0.008;
      break;
    }
    case "play":
      b.torso.rotation.x = 0.3;
      b.armL.rotation.x = -1.1 + Math.sin(tt * 2.2) * 0.12;
      b.armR.rotation.x = -1.1 - Math.sin(tt * 2.2) * 0.12;
      b.head.rotation.x = -0.25;
      break;
    case "host":
      b.armL.rotation.z = 0.12;
      b.armR.rotation.x = -0.4 + Math.sin(tt * 0.8) * 0.25;
      b.armR.rotation.z = -0.2;
      b.head.rotation.y = Math.sin(tt * 0.3) * 0.4;
      b.torso.position.y = Math.sin(tt * 1.6) * 0.008;
      break;
    default:
      b.torso.position.y = Math.sin(tt * 1.6) * 0.008;
      b.armL.rotation.z = 0.06;
      b.armR.rotation.z = -0.06;
  }
  if (b.ring && !still) b.ring.position.y = 0.66 + Math.sin(t * 2) * 0.03;
}

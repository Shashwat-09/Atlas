/**
 * The Office's pixel art, drawn in code. Nothing here comes from a tileset: people are small
 * character matrices over a palette, furniture is painted with rectangles. Everything is baked
 * once to a small canvas at one canvas pixel per art pixel, and scaled up by whole numbers.
 */

/** The palette. Themes only swap the room's own colours (see ROOM). */
export const C = {
  ink: "#2b2136", cream: "#fff4e0", paper: "#f3e6cd",
  steel0: "#3a394b", steel1: "#57566b", steel2: "#8d8fa3", steel3: "#c9ccd9",
  wood0: "#5f3a2c", wood1: "#8c573a", wood2: "#b97a4d", wood3: "#d79a64", wood4: "#ebb981",
  leaf0: "#2f6b4c", leaf1: "#4d9960", leaf2: "#86c47a", clay: "#c5643f", clay0: "#96452f",
  peri: "#8b9cff", peri0: "#5a66b8", amber: "#ff9f0a", green: "#30d158", red: "#e2574c",
  screen: "#14141f", sky: "#8fd0f0", gold: "#f2c14e",
} as const;

export interface RoomColors {
  floor: [string, string, string]; wall: string; wallLow: string; trim: string; cap: string; shade: string;
  rug: [string, string, string]; rug2: [string, string, string];
}
export const ROOM: Record<"light" | "dark", RoomColors> = {
  light: {
    floor: ["#dcb083", "#d4a576", "#c08f61"], wall: "#f1e4cc", wallLow: "#d9c3a0", trim: "#8a6248", cap: "#6f4c3b",
    shade: "rgba(70,38,40,0.22)", rug: ["#7680c4", "#8d98da", "#5f68a8"], rug2: ["#c98a72", "#dba288", "#a9705c"],
  },
  dark: {
    floor: ["#6d5147", "#664b42", "#553d37"], wall: "#4d4866", wallLow: "#3d3953", trim: "#2c2840", cap: "#211e30",
    shade: "rgba(16,10,30,0.34)", rug: ["#4a5090", "#565da4", "#3b4079"], rug2: ["#7d5350", "#8c605a", "#654343"],
  },
};

/** Each agent's colour: [main, shade, light]. Shape and label say it too; colour is never alone. */
const ACCENT: Record<string, [string, string, string]> = {
  claude: ["#d9744f", "#a8512f", "#f0a07c"],
  codex: ["#2f9f86", "#1f7265", "#6fcbb0"],
  antigravity: ["#4a86dc", "#335fa8", "#8db7f2"],
  gemini: ["#a568c9", "#774896", "#cd9ee6"],
  cursor: ["#6d7488", "#4b5164", "#a3aabd"],
};
export const accent = (agent: string): [string, string, string] => ACCENT[agent] ?? ["#c19a3a", "#8d6e24", "#e6c873"];

// ------------------------------------------------------------------ painting helpers

export class Pen {
  constructor(readonly g: CanvasRenderingContext2D) {}
  r(x: number, y: number, w: number, h: number, c: string) {
    this.g.fillStyle = c;
    this.g.fillRect(x, y, w, h);
  }
  /** A box with an outline and cut corners, the house style for furniture. */
  box(x: number, y: number, w: number, h: number, fill: string, line: string = C.ink) {
    this.r(x + 1, y, w - 2, h, line);
    this.r(x, y + 1, w, h - 2, line);
    this.r(x + 1, y + 1, w - 2, h - 2, fill);
  }
  ell(cx: number, cy: number, rx: number, ry: number, c: string) {
    this.g.fillStyle = c;
    for (let y = -ry; y < ry; y++) {
      const half = Math.round(rx * Math.sqrt(1 - ((y + 0.5) / ry) ** 2));
      if (half > 0) this.g.fillRect(cx - half, cy + y, half * 2, 1);
    }
  }
  rows(rows: readonly string[], x: number, y: number, pal: Record<string, string>, mirror = false) {
    for (let j = 0; j < rows.length; j++) {
      const row = rows[j];
      for (let i = 0; i < row.length; i++) {
        const c = pal[row[i]];
        if (!c) continue;
        this.g.fillStyle = c;
        this.g.fillRect(x + (mirror ? row.length - 1 - i : i), y + j, 1, 1);
      }
    }
  }
}

export type Sprite = HTMLCanvasElement;
export function bake(w: number, h: number, paint: (p: Pen) => void): Sprite {
  const cv = document.createElement("canvas");
  cv.width = w;
  cv.height = h;
  paint(new Pen(cv.getContext("2d")!));
  return cv;
}
const cache = new Map<string, Sprite>();
function once(key: string, w: number, h: number, paint: (p: Pen) => void): Sprite {
  let s = cache.get(key);
  if (!s) cache.set(key, (s = bake(w, h, paint)));
  return s;
}

// ------------------------------------------------------------------ people

export type Dir = "down" | "up" | "left" | "right";
export type Pose = "stand" | "walk" | "sit" | "type";

export const PERSON_W = 16;
export const PERSON_H = 21;

const HEAD_F = [
  ".....OOOOOO.....",
  "....OssssssO....",
  "...OssssssssO...",
  "...OssssssssO...",
  "...OssssssssO...",
  "...OsEssssEsO...",
  "...OsessssesO...",
  "...OkssssssKO...",
  "....OssmmssO....",
  ".....OOOOOO.....",
];
const HEAD_B = HEAD_F.map((r) => r.replace(/[eEkKm]/g, "s"));
const HEAD_S = [
  ".....OOOOOO.....",
  "....OssssssO....",
  "...OssssssssO...",
  "...OssssssssO...",
  "...OssssssssO...",
  "...OdssssEssO...",
  "...OdssssessO...",
  "...OssssskssO...",
  "....OsssssmO....",
  ".....OOOOOO.....",
];
const BODY_F = [
  "...OtttwwtttO...",
  "..OtOttttttOtO..",
  "..OtOttttttOtO..",
  "..OsOTTTTTTOsO..",
  "...OOppppppOO...",
  "....OppPPppO....",
];
const LEGS_F = [
  ["....OppOOppO....", "....ObbOObbO....", ".....OO..OO....."],
  ["....OppOOppO....", "....OOO.ObbO....", ".........OO....."],
  ["....OppOOppO....", "....ObbO.OOO....", ".....OO........."],
];
const BODY_S = [
  "....OttttttO....",
  "....OttTTttO....",
  "....OttTTttO....",
  "....OttssttO....",
  "....OppppppO....",
  "....OppppPpO....",
];
const LEGS_S = [
  [".....OppppO.....", ".....ObbbbO.....", "......OOOO......"],
  ["...OppOOOppO....", "...ObbO.ObbO....", "....OO...OO....."],
];
const BODY_TYPE = [
  ["...OttttttttO...", "..OttttttttttO..", ".OttOttttttOttO.", ".OOOOTTTTTTOOOO.", "....OTTTTTTO...."],
  ["...OttttttttO...", "..OttttttttttO..", "..OtOttttttOttO.", "..OOOTTTTTTOOOO.", "....OTTTTTTO...."],
];

/** Hair (and hats): rows from the sprite's top, for front, back and right side. */
const HAIR: { f: string[]; b: string[]; s: string[] }[] = [
  { // a short crop
    f: ["", ".....OOOOOO.....", "....OhhhhhhO....", "...OhhHHhhhhO...", "...OhhhhhhhhO...", "...Ohh.hh..hO...", "...Oh......hO..."],
    b: ["", ".....OOOOOO.....", "....OhhhhhhO....", "...OhhHHhhhhO...", "...OhhhhhhhhO...", "...OhhhhhhhhO...", "...OhhhhhhhhO...",
      "...OhhhhhhhhO...", "...OghhhhhhgO...", "....OggggggO...."],
    s: ["", ".....OOOOOO.....", "....OhhhhhhO....", "...OhhHHhhhhO...", "...OhhhhhhhhO...", "...Ohhhhh.h.O...", "...Ohhhh....O...",
      "...Ohh......O...", "...Og.......O..."],
  },
  { // shoulder length
    f: ["", "....OOOOOOOO....", "...OhhhhhhhhO...", "..OhhHHhhhhhhO..", "..OhhhhhhhhhhO..", "..Ohhhhh..hhhO..", "..Ohh......hhO..",
      "..Ohh......hhO..", "..Ohh......hhO..", "..OhhO....OhhO..", "..OghO....OhgO..", "..OggO....OggO..", "...OO......OO..."],
    b: ["", "....OOOOOOOO....", "...OhhhhhhhhO...", "..OhhHHhhhhhhO..", "..OhhhhhhhhhhO..", "..OhhhhhhhhhhO..", "..OhhhhhhhhhhO..",
      "..OhhhhhhhhhhO..", "..OhhhhhhhhhhO..", "..OhhhhhhhhhhO..", "..OghhghhghhgO..", "..OgghgghgghgO..", "...OOggggggOO...", ".....OOOOOO....."],
    s: ["", "....OOOOOOO.....", "...OhhhhhhhO....", "..OhhHHhhhhhO...", "..OhhhhhhhhhO...", "..Ohhhhhhh.hO...", "..Ohhhhh....O...",
      "..Ohhhh.........", "..Ohhhh.........", "..OhhhhO........", "..OghhO.........", "..OggO..........", "...OO..........."],
  },
  { // curls
    f: ["....OOO.OOOO....", "..OOhhhOhhhhOO..", ".OhhHhhhhHhhhhO.", ".OhhhhhhhhhhhhO.", ".OhhhhhHhhhhhhO.", ".OhhhhhhhhhhhhO.", "..Ohhh.hh.hhhO..",
      "..OgO......OgO..", "...O........O..."],
    b: ["....OOO.OOOO....", "..OOhhhOhhhhOO..", ".OhhHhhhhHhhhhO.", ".OhhhhhhhhhhhhO.", ".OhhhhhHhhhhhhO.", ".OhhhhhhhhhhhhO.", ".OhhhhhhhhhHhhO.",
      ".OhhHhhhhhhhhhO.", "..OghhhhhhhggO..", "...OggghhgggO...", "....OOOOOOOO...."],
    s: ["....OOO.OOOO....", "..OOhhhOhhhhO...", ".OhhHhhhhHhhhO..", ".OhhhhhhhhhhhO..", ".OhhhhhHhhhhhO..", ".Ohhhhhhhh.hhO..", ".Ohhhhhh.....O..",
      ".OghhhO.........", "..OggO..........", "...OO..........."],
  },
  { // a bun
    f: ["......OOOO......", ".....OhHhhO.....", "....OOhhhhOO....", "...OhhHHhhhhO...", "...OhhhhhhhhO...", "...Ohhh..hhhO...", "...Oh......hO...",
      "...Og......gO..."],
    b: ["......OOOO......", ".....OhHhhO.....", "....OOggggOO....", "...OhhHHhhhhO...", "...OhhhhhhhhO...", "...OhhhhhhhhO...", "...OhhhhhhhhO...",
      "...OhhhhhhhhO...", "...OghhhhhhgO...", "....OggssggO...."],
    s: ["....OOO.........", "...OhHhOOOO.....", "...OhhhhhhhO....", "...OhhHHhhhhO...", "...OhhhhhhhhO...", "...Ohhhhh.hhO...", "...Ohhhh....O...",
      "...Ohh......O...", "...Og.......O..."],
  },
  { // a woolly hat
    f: [".......OO.......", "......OuuO......", "....OOccccOO....", "...OccCccCccO...", "...OccCccCccO...", "...OuuuuuuuuO...", "...Oh.h..h.hO..."],
    b: [".......OO.......", "......OuuO......", "....OOccccOO....", "...OccCccCccO...", "...OccCccCccO...", "...OuuuuuuuuO...", "...OhhhhhhhhO...",
      "...OhhhhhhhhO...", "...OghhhhhhgO...", "....OggggggO...."],
    s: [".......OO.......", "......OuuO......", "....OOccccOO....", "...OccCccCccO...", "...OccCccCccO...", "...OuuuuuuuuO...", "...Ohhhh..h.O...",
      "...Ohh......O...", "...Og.......O..."],
  },
  { // swept to one side
    f: ["", "....OOOOOOO.....", "...OhhhhHHhO....", "..OhhhhhhhhhO...", "..OhhhhhhhhhO...", "...Ohhhhhh.hO...", "...Ohhh....hO...", "...Oh.......O..."],
    b: ["", "....OOOOOOO.....", "...OhhhhHHhO....", "..OhhhhhhhhhO...", "..OhhhhhhhhhO...", "...OhhhhhhhhO...", "...OhhhhhhhhO...",
      "...OghhhhhhgO...", "...OgghhhhggO...", "....OssssssO...."],
    s: ["", "....OOOOOOOO....", "...OhhhhHHhhO...", "...OhhhhhhhhhO..", "...OhhhhhhhhhO..", "...Ohhhhhh.hO...", "...Ohhhh....O...", "...Ohg......O..."],
  },
];

const SKIN: [string, string][] = [["#f7d6b5", "#e0b08c"], ["#eab98d", "#cc9468"], ["#cb9063", "#a86f47"], ["#9c6743", "#7c4d31"], ["#6f4733", "#553425"]];
const HAIRS: [string, string, string][] = [
  ["#3a2f3f", "#5a4b60", "#2b2136"], ["#5b3a2b", "#7d543c", "#432a20"], ["#a3613a", "#c98552", "#7d4528"],
  ["#dfae58", "#f3cf86", "#b8863c"], ["#84869a", "#aaaec0", "#63657a"], ["#b4493c", "#d67059", "#87342c"],
];
const PANTS: [string, string][] = [["#46506e", "#363e58"], ["#5d4b45", "#463732"], ["#3c4a4a", "#2d3938"], ["#6a6480", "#504b64"]];
const HATS: [string, string, string][] = [["#e0b04a", "#b98730", "#fff4e0"], ["#5e9a6e", "#437552", "#e9dcc0"], ["#b85c7a", "#8d4159", "#f1cbd6"]];

/** Who someone is, for good: derived from the session id alone. */
export interface Look {
  skin: number; hair: number; style: number; pants: number; hat: number; extra: "" | "glasses" | "phones"; shirt: number;
}

export function hash(s: string): number {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619);
  h ^= h >>> 15;
  h = Math.imul(h, 2246822519);
  h ^= h >>> 13;
  return h >>> 0;
}
export function lookFor(id: string): Look {
  const n = (salt: string, m: number) => hash(`${salt}:${id}`) % m;
  return { skin: n("skin", SKIN.length), hair: n("hair", HAIRS.length), style: n("style", HAIR.length), pants: n("pants", PANTS.length),
    hat: n("hat", HATS.length), extra: (["", "", "glasses", "phones"] as const)[n("extra", 4)], shirt: n("shirt", 3) };
}

export const personKey = (look: Look, agent: string, dir: Dir, pose: Pose, frame: number) =>
  `p:${look.skin}${look.hair}${look.style}${look.pants}${look.hat}${look.shirt}${look.extra}:${agent}:${dir}:${pose}:${frame % 4}`;

export function person(look: Look, agent: string, dir: Dir, pose: Pose, frame: number): Sprite {
  return once(personKey(look, agent, dir, pose, frame), PERSON_W, PERSON_H, (p) => {
    const [a, aShade, aLight] = accent(agent);
    const skin = SKIN[look.skin], hair = HAIRS[look.hair], pants = PANTS[look.pants], hat = HATS[look.hat];
    const eye = look.skin > 2 ? "#fff4e0" : C.ink;
    const blush = look.skin > 2 ? skin[1] : "#f0a58c";
    const pal: Record<string, string> = {
      O: C.ink, s: skin[0], d: skin[1], m: skin[1], k: blush, K: blush, E: eye, e: C.ink,
      h: hair[0], H: hair[1], g: hair[2], c: hat[0], C: hat[1], u: hat[2],
      t: a, T: aShade, v: aLight, w: look.shirt === 1 ? aLight : C.cream, p: pants[0], P: pants[1], b: "#4a3540",
    };
    const side = dir === "left" || dir === "right";
    const mirror = dir === "left";
    const view = side ? "s" : dir === "up" ? "b" : "f";
    // A walking step lifts the whole body one pixel on the passing frame.
    const y = pose === "walk" && frame % 2 === 1 ? 1 : 0;
    if (pose === "type") {
      p.rows(BODY_TYPE[frame % 2], 0, 12, pal);
    } else {
      const body = side ? BODY_S : view === "b" ? BODY_F.map((r) => r.replace(/w/g, "t")) : BODY_F;
      // One shirt in three has a stripe, so two people with the same agent don't look alike.
      p.rows(body.map((r, i) => (look.shirt === 2 && i === 2 ? r.replace(/t/g, "v") : r)), 0, 12 + y, pal, mirror);
      if (pose === "sit") p.rows(side ? LEGS_S[0].slice(1) : LEGS_F[0].slice(1), 0, 18, pal, mirror);
      else if (side) p.rows(LEGS_S[pose === "walk" && frame % 2 === 0 ? 1 : 0], 0, 18, pal, mirror);
      else p.rows(LEGS_F[pose === "walk" ? [1, 0, 2, 0][frame % 4] : 0], 0, 18, pal, mirror);
    }
    p.rows(side ? HEAD_S : view === "b" ? HEAD_B : HEAD_F, 0, 2 + y, pal, mirror);
    p.rows(HAIR[look.style][view], 0, y, pal, mirror);
    const set = (x: number, yy: number, c: string, w = 1, h = 1) => p.r(mirror ? PERSON_W - x - w : x, yy + y, w, h, c);
    const lens = "#d3e9f7", rim = "#35506e";
    if (look.extra === "glasses" && view === "s") {
      set(5, 8, rim, 3);
      set(8, 7, lens, 1, 2);
      set(10, 7, lens, 1, 2);
    } else if (look.extra === "glasses" && view === "f") {
      for (const x of [4, 9]) {
        set(x, 7, lens, 1, 2);
        set(x + 2, 7, lens, 1, 2);
      }
      set(7, 8, rim, 2);
    } else if (look.extra === "phones" && look.style !== 4 && look.style !== 2) {
      if (view === "s") {
        set(6, 6, C.steel0, 3, 5);
        set(7, 7, aLight, 1, 3);
        set(7, 1, C.steel0, 1, 5);
      } else {
        set(2, 6, C.steel0, 2, 5);
        set(12, 6, C.steel0, 2, 5);
        set(2, 7, aLight, 1, 3);
        set(13, 7, aLight, 1, 3);
        set(4, 1, C.steel0, 8, 1);
        set(3, 2, C.steel0, 1, 4);
        set(12, 2, C.steel0, 1, 4);
      }
    }
  });
}

/** A helper: the same person with three rows and two columns left out. */
export function small(s: Sprite, key: string): Sprite {
  return once(`small:${key}`, PERSON_W - 2, PERSON_H - 3, (p) => {
    let y = 0;
    for (let j = 0; j < PERSON_H; j++) {
      if (j === 4 || j === 14 || j === 17) continue;
      p.g.drawImage(s, 0, j, 7, 1, 0, y, 7, 1);
      p.g.drawImage(s, 9, j, 7, 1, 7, y, 7, 1);
      y++;
    }
  });
}

/** Everything opaque turned one colour: the outline of who is selected. */
export function silhouette(s: Sprite, color: string, key: string): Sprite {
  return once(`sil:${key}:${color}`, s.width, s.height, (p) => {
    p.g.drawImage(s, 0, 0);
    p.g.globalCompositeOperation = "source-in";
    p.r(0, 0, s.width, s.height, color);
  });
}

// ------------------------------------------------------------------ Atlas

export type BuddyMood = "idle" | "alert" | "happy" | "asleep" | "offline" | "blink";
export const BUDDY_W = 30;
export const BUDDY_H = 32;
/** Atlas: the notch's two eyes on a small black body. look: -1 left, 0 ahead, 1 right. */
export function buddy(mood: BuddyMood, look: -1 | 0 | 1): Sprite {
  return once(`buddy:${mood}:${look}`, BUDDY_W, BUDDY_H, (p) => {
    const body = "#191a2e", low = "#10101d", shine = "#34365a";
    const shape = (inset: number, c: string) => {
      for (const [x, y, w] of [[8, 0, 14], [5, 1, 20], [3, 2, 24], [2, 4, 26], [1, 6, 28], [0, 9, 30]]) {
        const left = Math.max(x, 0) + inset;
        p.r(left, y + inset, w - inset * 2, 32 - y - inset, c);
      }
    };
    shape(0, C.ink);
    shape(1, mood === "alert" ? "#b37420" : mood === "happy" ? "#2c9a52" : "#707edb");
    shape(2, body);
    p.r(2, 22, 26, 10, low);
    p.r(2, 21, 26, 1, "#15162a");
    p.r(9, 3, 9, 1, shine);
    p.r(6, 4, 4, 1, shine);
    p.r(4, 6, 1, 5, shine);
    const c = mood === "alert" ? C.amber : mood === "happy" ? C.green : mood === "offline" || mood === "asleep" ? "#8a8ba3" : C.peri;
    for (const x0 of [8, 18]) {
      const x = x0 + look * 2;
      if (mood === "blink" || mood === "asleep") p.r(x, 14, 4, 1, c);
      else if (mood === "offline") p.r(x, 12, 4, 3, c);
      else if (mood === "happy") {
        p.r(x, 10, 4, 1, c);
        p.r(x - 1, 11, 2, 2, c);
        p.r(x + 3, 11, 2, 2, c);
      } else {
        const h = mood === "alert" ? 5 : 7;
        p.r(x, 10, 4, h, c);
        p.r(x + 1, 9, 2, h + 2, c);
        p.r(x + 1, 10, 1, 2, "#eef0ff");
      }
    }
  });
}

/** The round desk, in two parts: Atlas stands in the ring, in front of one and behind the other. */
export const RING_W = 64;
export const RING_H = 44;
export function ringDesk(part: "back" | "front"): Sprite {
  return once(`ring:${part}`, RING_W, RING_H, (p) => {
    const g = p.g;
    // the drum: outline, side, planks, a strip of light
    p.ell(32, 26, 32, 18, C.ink);
    p.r(0, 18, 64, 8, C.ink);
    p.ell(32, 25, 31, 17, C.wood1);
    p.r(1, 18, 62, 7, C.wood1);
    for (let x = 4; x < 62; x += 7) {
      const low = 25 + Math.round(17 * Math.sqrt(Math.max(0, 1 - ((x - 31.5) / 31) ** 2)));
      p.r(x, 20, 1, low - 20, C.wood0);
    }
    for (let x = 2; x < 62; x++) {
      const edge = 18 + Math.round(17 * Math.sqrt(Math.max(0, 1 - ((x - 31.5) / 31) ** 2)));
      p.r(x, edge + 4, 1, 1, C.peri);
    }
    // the top, and the hole Atlas stands in
    p.ell(32, 18, 32, 18, C.ink);
    p.ell(32, 18, 31, 17, C.wood4);
    p.ell(32, 19, 30, 16, C.wood3);
    p.ell(32, 17, 18, 9, C.wood1);
    p.ell(32, 18, 17, 8, "#3a2430");
    if (part === "back") return;
    g.globalCompositeOperation = "destination-out";
    g.fillStyle = "#000";
    g.fillRect(0, 0, 64, 18);
    p.ell(32, 18, 17, 8, "#000");
    g.globalCompositeOperation = "source-over";
    // things on it: a tray of mail, a notepad, a mug
    p.r(47, 21, 11, 6, C.ink);
    p.r(48, 22, 9, 4, C.steel2);
    p.r(49, 19, 8, 5, C.ink);
    p.r(50, 20, 6, 3, C.cream);
    p.r(52, 21, 2, 1, C.red);
    p.r(8, 19, 6, 6, C.ink);
    p.r(9, 20, 4, 4, C.peri);
    p.r(9, 20, 4, 1, C.wood0);
    p.r(14, 21, 1, 2, C.ink);
    p.r(27, 28, 10, 5, C.wood1);
    p.r(27, 28, 10, 4, C.cream);
    p.r(29, 29, 6, 1, C.steel2);
    p.r(29, 31, 4, 1, C.steel2);
  });
}

// ------------------------------------------------------------------ desks and chairs

export const DESK_W = 46;
export const DESK_H = 27;
/** A workstation's desk. Its surface starts at y=0; the front hangs below. */
export function desk(agent: string | null, seed: number): Sprite {
  const v = seed % 4;
  return once(`desk:${agent}:${v}`, DESK_W, DESK_H, (p) => {
    const [a, aShade] = agent ? accent(agent) : [C.steel2, C.steel1];
    for (const x of [2, 39]) {
      p.r(x, 20, 5, 7, C.ink);
      p.r(x + 1, 20, 3, 6, C.wood0);
    }
    p.box(0, 0, 46, 22, C.wood3);
    p.r(1, 1, 44, 1, C.wood4);
    p.r(1, 13, 44, 2, C.wood2);
    p.r(1, 15, 44, 6, C.wood1);
    p.r(1, 15, 44, 1, C.wood0);
    for (const x of [4, 33]) {
      p.r(x, 17, 9, 3, C.wood0);
      p.r(x + 1, 17, 7, 2, C.wood2);
      p.r(x + 4, 18, 1, 1, C.gold);
    }
    if (agent) {
      p.r(15, 17, 16, 3, aShade);
      p.r(16, 17, 14, 2, a);
    }
    // a mat and a keyboard
    p.r(12, 4, 22, 9, agent ? aShade : C.wood2);
    p.r(13, 4, 20, 8, agent ? a : C.wood2);
    p.r(15, 6, 16, 5, C.ink);
    p.r(16, 6, 14, 4, C.steel3);
    p.r(16, 8, 14, 1, C.steel2);
    if (v === 0) { // a mug
      p.r(4, 5, 6, 6, C.ink);
      p.r(5, 6, 4, 4, C.cream);
      p.r(5, 6, 4, 1, C.wood0);
      p.r(10, 7, 1, 2, C.ink);
    } else if (v === 1) { // paper
      p.r(4, 4, 7, 8, C.wood2);
      p.r(3, 3, 7, 8, C.cream);
      p.r(4, 5, 5, 1, C.steel2);
      p.r(4, 7, 4, 1, C.steel2);
    } else if (v === 2) { // a small plant
      p.r(4, 7, 6, 5, C.ink);
      p.r(5, 8, 4, 3, C.clay);
      p.r(3, 3, 3, 4, C.leaf1);
      p.r(8, 2, 3, 5, C.leaf1);
      p.r(5, 1, 4, 6, C.leaf2);
    } else { // books
      p.r(3, 5, 8, 6, C.ink);
      p.r(4, 6, 6, 1, C.red);
      p.r(4, 7, 6, 1, C.cream);
      p.r(4, 8, 6, 2, C.peri0);
    }
    if (v % 2 === 0) { // a sticky note
      p.r(36, 5, 6, 6, C.gold);
      p.r(36, 5, 6, 2, "#fbdc83");
      p.r(37, 8, 4, 1, C.wood1);
    } else { // a photo
      p.r(36, 4, 7, 7, C.ink);
      p.r(37, 5, 5, 5, C.sky);
      p.r(37, 8, 5, 2, C.leaf1);
      p.r(39, 6, 2, 3, C.clay);
    }
  });
}

export const MON_W = 30;
export const MON_H = 23;
/** The monitor's case; its glass is 26 x 16 at (2,2), painted by `screen`. */
export function monitor(on: boolean): Sprite {
  return once(`mon:${on}`, MON_W, MON_H, (p) => {
    p.r(13, 19, 4, 2, C.steel0);
    p.r(9, 20, 12, 3, C.ink);
    p.r(10, 20, 10, 2, C.steel1);
    p.box(0, 0, 30, 20, C.steel1);
    p.r(1, 1, 28, 1, C.steel2);
    p.r(2, 2, 26, 16, on ? C.screen : "#23222f");
    if (!on) {
      p.r(4, 4, 5, 1, "#34334a");
      p.r(4, 5, 2, 1, "#34334a");
    }
    p.r(14, 18, 2, 1, on ? C.green : C.steel0);
  });
}

export function chair(agent: string | null, back: boolean): Sprite {
  return once(`chair:${agent}:${back}`, 18, 17, (p) => {
    const [a, aShade, aLight] = agent ? accent(agent) : [C.steel2, C.steel1, C.steel3];
    p.r(3, 14, 12, 2, C.ink);
    p.r(8, 11, 2, 5, C.steel0);
    p.r(2, 15, 2, 2, C.ink);
    p.r(14, 15, 2, 2, C.ink);
    if (back) { // seen from behind, in front of whoever sits in it
      p.box(2, 2, 14, 11, a);
      p.r(3, 3, 12, 2, aLight);
      p.r(3, 10, 12, 2, aShade);
      p.r(5, 7, 8, 1, aShade);
    } else {
      p.box(2, 0, 14, 13, aShade);
      p.r(3, 1, 12, 8, a);
      p.r(3, 1, 12, 1, aLight);
      p.box(1, 8, 16, 5, a);
      p.r(2, 9, 14, 1, aLight);
    }
  });
}

// ------------------------------------------------------------------ what a screen shows

export type Activity = "code" | "read" | "term" | "web" | "team" | "list" | "plug" | "think" | "wait" | "done" | "idle" | "off";

/** Paints the glass (26 x 16). `f` is a slow frame counter; it stays 0 under reduced motion. */
export function screen(p: Pen, x: number, y: number, what: Activity, agent: string, f: number, seed: number) {
  const [a, , aLight] = accent(agent);
  const n = (i: number, m: number) => hash(`${seed}:${i}`) % m;
  switch (what) {
    case "code": {
      const scroll = Math.floor(f / 14);
      const typed = f === 0 ? 14 : f % 14;
      const put = (x0: number, yy: number, w: number, c: string) => {
        const ww = Math.min(w, 24 - x0);
        if (ww > 0) p.r(x + x0, yy, ww, 1, c);
      };
      p.r(x, y, 26, 2, "#26263a");
      p.r(x + 1, y, 6, 2, a);
      for (let i = 0; i < 6; i++) {
        const line = scroll + i;
        const yy = y + 4 + i * 2;
        const ind = 2 + n(line, 3) * 2, w1 = 3 + n(line + 50, 5), w2 = 3 + n(line + 90, 7);
        const max = i === 5 ? typed * 2 : 99;
        put(ind, yy, Math.min(w1, max), [aLight, "#c792ea", "#82aaff"][n(line + 7, 3)]);
        if (max > w1) put(ind + w1 + 1, yy, Math.min(w2, max - w1), ["#8fd19e", "#d8dbe8", "#f2c14e"][n(line + 3, 3)]);
        if (i === 5 && f % 2 === 0) p.r(x + Math.min(23, ind + Math.min(max, w1 + w2 + 1) + 1), yy - 1, 1, 2, "#ffffff");
      }
      break;
    }
    case "read": {
      p.r(x, y, 26, 16, "#f4ead6");
      const at = Math.floor(f / 3) % 6;
      for (let i = 0; i < 6; i++) {
        if (i === at) p.r(x + 2, y + 1 + i * 2, 22, 3, "#ffd98a");
        p.r(x + 3, y + 2 + i * 2, 12 + n(i, 8), 1, i === at ? C.ink : "#9a8f86");
      }
      p.r(x + 25, y + 1 + at * 2, 1, 4, a);
      break;
    }
    case "term": {
      const k = f === 0 ? 20 : f % 24;
      p.r(x + 2, y + 2, 2, 2, C.green);
      p.r(x + 6, y + 2, Math.min(k * 2, 13), 1, "#e6f5e8");
      const shown = Math.max(0, Math.min(4, Math.floor((k - 6) / 3)));
      for (let i = 0; i < shown; i++) p.r(x + 2, y + 5 + i * 2, 6 + n(i + Math.floor(f / 24) * 5, 14), 1, i === 2 ? C.gold : "#8f9ab0");
      if (k >= 7) p.r(x + 2, y + 13, 2, 2, C.green);
      if (f % 2 === 0) p.r(k < 7 ? x + 6 + Math.min(k * 2, 13) : x + 6, k < 7 ? y + 1 : y + 13, 2, 2, C.green);
      break;
    }
    case "web":
      p.r(x, y, 26, 16, "#eef3fb");
      p.r(x, y, 26, 4, "#b9c5dd");
      p.r(x + 1, y + 1, 1, 1, C.red);
      p.r(x + 3, y + 1, 1, 1, C.gold);
      p.r(x + 6, y + 1, 17, 2, "#ffffff");
      p.r(x, y + 4, 2 + ((f * 3) % 25), 1, a);
      p.r(x + 2, y + 7, 9, 7, ["#86c47a", "#8fd0f0", "#f0a07c"][Math.floor(f / 18) % 3]);
      p.r(x + 4, y + 10, 5, 4, "#5f8fbf");
      for (let i = 0; i < 4; i++) p.r(x + 13, y + 7 + i * 2, 6 + n(i, 5), 1, "#7e8aa6");
      break;
    case "team":
      for (let i = 0; i < 3; i++) {
        const up = (Math.floor(f / 3) + i) % 3 === 0 ? 1 : 0;
        p.r(x + 4 + i * 7, y + 4 - up, 4, 4, i === 1 ? aLight : C.peri);
        p.r(x + 3 + i * 7, y + 9 - up, 6, 4, i === 1 ? a : C.peri0);
      }
      break;
    case "list":
      for (let i = 0; i < 3; i++) {
        p.r(x + 3, y + 3 + i * 4, 3, 3, i < Math.floor(f / 8) % 4 ? C.green : "#4a4a63");
        p.r(x + 8, y + 4 + i * 4, 9 + n(i, 7), 1, "#d8dbe8");
      }
      break;
    case "plug":
      p.r(x + 4, y + 5, 6, 6, aLight);
      p.r(x + 16, y + 5, 6, 6, C.peri);
      for (let i = 0; i < 3; i++) p.r(x + 11 + i * 2, y + 7, 1, 2, i < Math.floor(f / 2) % 4 ? "#ffffff" : "#4a4a63");
      break;
    case "think":
      for (let i = 0; i < 3; i++) p.r(x + 6 + i * 6, y + 7, 2, 2, Math.floor(f / 3) % 3 === i ? "#ffffff" : "#5d5d7d");
      break;
    case "wait":
      p.r(x, y, 26, 16, Math.floor(f / 4) % 2 ? "#6b450a" : "#4a2f08");
      p.r(x + 12, y + 3, 2, 6, C.amber);
      p.r(x + 12, y + 11, 2, 2, C.amber);
      break;
    case "done":
      p.r(x, y, 26, 16, "#12301f");
      for (const [i, j] of [[8, 8], [9, 9], [10, 10], [11, 9], [12, 8], [13, 7], [14, 6], [15, 5], [16, 4]]) p.r(x + i, y + j, 2, 2, C.green);
      break;
    case "idle":
      p.r(x + 2, y + 2, 2, 2, "#6d6d8c");
      if (f % 8 < 4) p.r(x + 6, y + 2, 2, 2, "#6d6d8c");
      break;
    case "off":
      break;
  }
}

// ------------------------------------------------------------------ bubbles and mail

export type Bubble = "ask" | "done" | "quiet" | "team";
export function bubble(kind: Bubble, f: number): Sprite {
  const k = kind === "team" ? Math.floor(f / 3) % 3 : kind === "quiet" ? Math.floor(f / 5) % 2 : 0;
  return once(`bub:${kind}:${k}`, 13, 14, (p) => {
    if (kind === "quiet") { // drifting z's, without a bubble
      const z = (x: number, y: number, s: number, c: string) => {
        for (let i = 0; i < s; i++) {
          p.r(x + i, y, 1, 1, c);
          p.r(x + s - 1 - i, y + i, 1, 1, c);
          p.r(x + i, y + s - 1, 1, 1, c);
        }
      };
      z(2, 9 - k, 4, C.ink);
      z(1, 8 - k, 4, "#f3f0ff");
      z(7, 2 + k, 5, C.ink);
      z(6, 1 + k, 5, "#f3f0ff");
      return;
    }
    const fill = kind === "ask" ? C.amber : kind === "done" ? C.green : C.cream;
    p.r(1, 0, 11, 11, C.ink);
    p.r(0, 1, 13, 9, C.ink);
    p.r(1, 1, 11, 9, fill);
    p.r(5, 10, 3, 2, C.ink);
    p.r(6, 12, 1, 1, C.ink);
    p.r(6, 10, 1, 1, fill);
    if (kind === "ask") {
      p.r(1, 1, 11, 1, "#ffc65c");
      p.r(5, 2, 3, 5, C.ink);
      p.r(5, 8, 3, 2, C.ink);
    } else if (kind === "done") {
      for (const [x, y] of [[3, 5], [4, 6], [5, 7], [6, 6], [7, 5], [8, 4], [9, 3]]) p.r(x, y, 1, 2, C.ink);
    } else {
      for (let i = 0; i < 3; i++) p.r(3 + i * 3, 5 - (k === i ? 1 : 0), 2, 2, C.ink);
    }
  });
}

export type MailKind = "ask" | "done" | "start" | "note";
export function envelope(kind: MailKind): Sprite {
  return once(`env:${kind}`, 13, 10, (p) => {
    const seal = kind === "ask" ? C.amber : kind === "done" ? C.green : kind === "note" ? C.red : C.peri;
    p.box(0, 0, 13, 10, C.cream);
    for (let i = 0; i < 5; i++) {
      p.r(1 + i, 1 + i, 1, 1, C.steel2);
      p.r(11 - i, 1 + i, 1, 1, C.steel2);
    }
    p.r(1, 8, 11, 1, C.paper);
    p.r(5, 4, 3, 3, seal);
  });
}

// ------------------------------------------------------------------ the rest of the room

export const FURNITURE = {
  sofa: () => once("sofa", 58, 30, (p) => {
    const a = "#5f8f86", b = "#4a736c", c = "#7fb0a4";
    p.r(3, 27, 4, 3, C.ink);
    p.r(51, 27, 4, 3, C.ink);
    p.box(3, 0, 52, 20, a);
    p.r(4, 1, 50, 2, c);
    p.r(20, 4, 1, 10, b);
    p.r(37, 4, 1, 10, b);
    p.box(8, 13, 42, 15, a);
    p.r(9, 14, 40, 3, c);
    p.r(9, 22, 40, 5, b);
    p.r(22, 14, 1, 8, b);
    p.r(35, 14, 1, 8, b);
    for (const x of [0, 49]) {
      p.box(x, 7, 9, 21, a);
      p.r(x + 1, 8, 7, 2, c);
    }
    p.box(10, 6, 9, 9, C.gold);
    p.r(11, 7, 7, 1, "#fbdc83");
  }),
  table: () => once("table", 36, 18, (p) => {
    p.r(4, 11, 3, 7, C.ink);
    p.r(29, 11, 3, 7, C.ink);
    p.box(0, 0, 36, 14, C.wood3);
    p.r(1, 1, 34, 1, C.wood4);
    p.r(1, 10, 34, 3, C.wood1);
    p.r(6, 3, 9, 6, C.ink);
    p.r(7, 4, 7, 4, C.peri);
    p.r(8, 5, 4, 1, C.cream);
    p.r(23, 3, 6, 5, C.ink);
    p.r(24, 4, 4, 3, C.cream);
    p.r(24, 4, 4, 1, C.wood0);
  }),
  plant: () => once("plant", 22, 32, (p) => {
    p.box(1, 8, 8, 9, C.leaf0);
    p.box(13, 7, 8, 10, C.leaf0);
    p.box(3, 3, 8, 11, C.leaf1);
    p.box(11, 2, 8, 11, C.leaf1);
    p.box(7, 0, 8, 13, C.leaf2);
    p.r(10, 2, 1, 9, C.leaf1);
    p.r(6, 5, 1, 7, C.leaf0);
    p.r(15, 4, 1, 7, C.leaf0);
    p.r(9, 13, 4, 7, C.leaf0);
    p.box(6, 22, 10, 10, C.clay);
    p.r(7, 24, 2, 7, "#e08a63");
    p.r(13, 24, 2, 7, C.clay0);
    p.box(5, 18, 12, 6, C.clay);
    p.r(6, 19, 10, 1, "#e08a63");
  }),
  fern: () => once("fern", 18, 23, (p) => {
    p.rows([
      "......OOO.........",
      "..OO.OLlO..OOO....",
      ".OLlOOlLO.OLllO...",
      ".OllLOlLOOLlLO....",
      "..OllLLlOLlLO.OO..",
      ".OOOllLLLlLOOOLlO.",
      "OLlLOOlLlLOOLllLO.",
      "OllllLOLLOLllLOO..",
      ".OOOllLLLLlLOO....",
      "...OOOlLLlOO......",
      ".....OOLLOO.......",
      "......OLLO........",
    ], 0, 0, { O: C.ink, L: C.leaf1, l: C.leaf2 });
    p.box(4, 12, 10, 11, "#e9dcc0");
    p.r(5, 13, 8, 1, "#ffffff");
    p.r(5, 16, 8, 2, C.peri);
  }),
  shelf: () => once("shelf", 38, 46, (p) => {
    p.box(0, 0, 38, 46, C.wood1);
    p.r(1, 1, 36, 2, C.wood2);
    const books = [C.red, C.peri, C.gold, C.leaf1, C.cream, C.clay, C.steel2, C.peri0];
    for (let s = 0; s < 3; s++) {
      const y = 4 + s * 13;
      p.r(3, y, 32, 11, C.wood0);
      let x = 4;
      for (let i = 0; x < (s === 1 ? 23 : 31); i++) {
        const w = 2 + (hash(`${s}b${i}`) % 3), h = 7 + (hash(`${s}h${i}`) % 3);
        p.r(x, y + 11 - h, w, h, books[hash(`${s}c${i}`) % 8]);
        p.r(x, y + 12 - h, w, 1, "rgba(255,255,255,.35)");
        x += w + (i % 4 === 3 ? 2 : 0);
      }
      if (s === 1) {
        p.r(28, y + 6, 6, 5, C.clay);
        p.r(28, y + 1, 5, 5, C.leaf2);
        p.r(27, y + 2, 2, 3, C.leaf1);
      }
      p.r(2, y + 11, 34, 2, C.wood2);
    }
    p.r(2, 43, 34, 2, C.wood0);
  }),
  /** The coffee counter: machine, jar, mugs. */
  counter: () => once("counter", 48, 40, (p) => {
    p.box(0, 18, 48, 22, C.wood2);
    p.r(1, 19, 46, 5, C.cream);
    p.r(1, 24, 46, 2, C.steel2);
    p.r(1, 26, 46, 13, C.wood1);
    for (const x of [3, 18, 33]) {
      p.r(x, 28, 12, 9, C.wood0);
      p.r(x, 28, 11, 8, C.wood2);
      p.r(x + 1, 29, 9, 6, C.wood3);
      p.r(x + 5, 31, 2, 2, C.wood0);
    }
    p.box(4, 0, 18, 22, C.steel1);
    p.r(5, 1, 16, 3, C.steel2);
    p.r(7, 6, 12, 4, C.ink);
    p.r(8, 7, 3, 2, C.green);
    p.r(13, 7, 1, 2, C.red);
    p.r(15, 7, 1, 2, C.gold);
    p.r(7, 12, 12, 8, C.ink);
    p.r(11, 12, 4, 2, C.steel3);
    p.r(10, 16, 6, 4, C.cream);
    p.box(26, 10, 7, 11, "#dbe7ef");
    p.r(27, 13, 5, 7, C.wood1);
    p.r(26, 9, 7, 2, C.red);
    for (const [x, c] of [[36, C.peri], [41, C.clay]] as const) {
      p.r(x, 14, 4, 6, C.ink);
      p.r(x, 15, 4, 5, c);
      p.r(x, 15, 1, 4, "rgba(255,255,255,.4)");
    }
  }),
  cooler: () => once("cooler", 14, 34, (p) => {
    p.box(2, 0, 10, 13, C.sky);
    p.r(4, 2, 2, 9, "#d9f1fb");
    p.box(1, 11, 12, 23, "#e8ecf2");
    p.r(2, 12, 2, 20, "#ffffff");
    p.r(4, 16, 6, 5, C.steel2);
    p.r(5, 17, 1, 2, C.red);
    p.r(8, 17, 1, 2, C.peri0);
    p.r(2, 30, 10, 3, C.steel3);
  }),
  lamp: (lit: boolean) => once(`lamp:${lit}`, 14, 40, (p) => {
    p.r(6, 12, 2, 25, C.ink);
    p.r(2, 36, 10, 3, C.ink);
    p.r(3, 36, 8, 1, C.steel1);
    for (const [x, y, w, h] of [[3, 0, 8, 4], [2, 3, 10, 5], [1, 6, 12, 5], [0, 9, 14, 3]]) p.r(x, y, w, h, C.ink);
    const c = lit ? "#ffe2a0" : "#e6d3ac";
    p.r(4, 1, 6, 3, c);
    p.r(3, 4, 8, 3, c);
    p.r(2, 7, 10, 3, c);
    p.r(1, 10, 12, 1, lit ? "#ffcf70" : "#d1b988");
  }),
  door: (open: boolean) => once(`door:${open}`, 32, 46, (p) => {
    p.r(0, 0, 32, 46, C.ink);
    p.r(1, 1, 30, 45, C.wood0);
    p.r(2, 2, 28, 44, C.wood2);
    p.r(4, 4, 24, 42, C.ink);
    if (open) {
      p.r(5, 5, 22, 41, "#3b3450");
      p.r(5, 34, 22, 12, "#5a4f6e");
      p.r(9, 8, 14, 12, "#4a4263");
      p.r(5, 5, 4, 41, C.wood3);
      p.r(8, 5, 1, 41, C.wood0);
      return;
    }
    p.r(5, 5, 22, 41, C.wood3);
    p.r(5, 5, 22, 1, C.wood4);
    p.r(8, 9, 16, 12, C.wood1);
    p.r(9, 10, 14, 10, C.sky);
    p.r(10, 11, 4, 4, "#d9f1fb");
    p.r(8, 26, 16, 15, C.wood2);
    p.r(9, 27, 14, 13, C.wood3);
    p.r(23, 23, 2, 3, C.gold);
  }),
  mat: () => once("mat", 30, 10, (p) => {
    p.box(0, 0, 30, 10, "#7d6a5c", "#5a4a42");
    for (let x = 3; x < 27; x += 3) p.r(x, 2, 1, 6, "#94806f");
  }),
  pingpong: () => once("pingpong", 50, 34, (p) => {
    for (const x of [4, 42]) {
      p.r(x, 22, 4, 12, C.ink);
      p.r(x + 1, 22, 2, 11, C.steel1);
    }
    p.box(0, 2, 50, 24, "#2f7f86");
    p.r(1, 3, 48, 1, "#58aab0");
    p.r(1, 22, 48, 3, "#215b63");
    p.r(2, 4, 46, 1, C.cream);
    p.r(2, 20, 46, 1, C.cream);
    p.r(2, 4, 1, 17, C.cream);
    p.r(47, 4, 1, 17, C.cream);
    p.r(2, 12, 46, 1, "#a9d5d3");
    p.r(24, 0, 2, 25, C.ink);
    p.r(24, 1, 1, 22, C.cream);
    p.ell(11, 9, 3, 3, C.red);
    p.r(13, 11, 3, 2, C.wood2);
    p.ell(39, 16, 3, 3, C.peri0);
    p.r(34, 17, 3, 2, C.wood2);
    p.r(31, 8, 2, 2, "#ffffff");
  }),
  beanbag: () => once("beanbag", 22, 18, (p) => {
    p.ell(11, 11, 11, 7, C.ink);
    p.ell(11, 7, 8, 7, C.ink);
    p.ell(11, 11, 10, 6, "#c98a3c");
    p.ell(11, 7, 7, 6, "#e0a650");
    p.ell(11, 10, 6, 3, "#b87a30");
    p.r(8, 2, 5, 1, "#f3c57c");
  }),
  /** Framed pictures for the wall: a hill, a wave, a sun. */
  picture: (v: number) => once(`pic:${v}`, 18, 15, (p) => {
    p.r(0, 0, 18, 15, C.ink);
    p.r(1, 1, 16, 13, C.wood2);
    p.r(3, 3, 12, 9, v ? "#f6d9a8" : "#bfe3ee");
    if (v) {
      p.ell(9, 8, 4, 3, C.red);
      p.r(3, 9, 12, 3, C.peri0);
      p.r(5, 10, 8, 1, C.peri);
    } else {
      p.r(3, 8, 12, 4, C.leaf1);
      p.r(5, 6, 5, 3, C.leaf1);
      p.r(6, 5, 3, 1, C.leaf2);
      p.r(12, 4, 2, 2, C.gold);
    }
  }),
};

export type Daypart = "dawn" | "day" | "dusk" | "night";
export function daypart(hour: number): Daypart {
  return hour < 6 || hour >= 20 ? "night" : hour < 8 ? "dawn" : hour < 17 ? "day" : "dusk";
}

// top, middle, horizon, far hills, near hills
const SKIES: Record<Daypart, [string, string, string, string, string]> = {
  dawn: ["#8fa8dc", "#e9b6b0", "#ffd9a6", "#7f84a8", "#57699a"],
  day: ["#6fbdec", "#9ad6f4", "#cdeefa", "#86c08f", "#5a9e74"],
  dusk: ["#4b4f92", "#c2708f", "#ffb26b", "#5d4a7c", "#45396a"],
  night: ["#161a3d", "#1f2650", "#2b3468", "#1b2046", "#12162f"],
};
export function windowPane(w: number, part: Daypart): Sprite {
  return once(`win:${w}:${part}`, w, 30, (p) => {
    const [top, mid, low, far, near] = SKIES[part];
    p.r(0, 0, w, 28, C.ink);
    p.r(1, 1, w - 2, 26, C.wood4);
    p.r(2, 2, w - 4, 24, C.wood1);
    const x = 3, iw = w - 6;
    p.r(x, 3, iw, 8, top);
    p.r(x, 11, iw, 5, mid);
    p.r(x, 16, iw, 9, low);
    if (part === "night") {
      for (let i = 0; i < w / 4; i++) p.r(x + (hash(`s${i}${w}`) % iw), 4 + (hash(`t${i}`) % 11), 1, 1, "#dfe4ff");
      p.r(x + iw - 9, 5, 4, 4, "#f6efcf");
      p.r(x + iw - 9, 5, 2, 2, top);
    } else {
      const sun = part === "dusk" ? "#ffdf9e" : "#fff3c4", sy = part === "day" ? 5 : 13;
      p.r(x + iw - 10, sy, 5, 5, sun);
      p.r(x + iw - 11, sy + 1, 7, 3, sun);
      p.r(x + 3, 7, 8, 2, "rgba(255,255,255,.75)");
      p.r(x + 5, 6, 4, 1, "rgba(255,255,255,.75)");
    }
    for (let i = 0; i < iw; i++) {
      const a = Math.round(5 + 2 * Math.sin(i / 5)), b = Math.round(3 + 1.5 * Math.sin(i / 3 + 2));
      p.r(x + i, 25 - a, 1, a, far);
      p.r(x + i, 25 - b, 1, b, near);
    }
    if (part === "night") for (let i = 2; i < iw - 2; i += 4) if (hash(`w${i}`) % 2) p.r(x + i, 23, 1, 1, C.gold);
    const panes = Math.max(1, Math.round(iw / 18));
    for (let i = 1; i < panes; i++) p.r(x + Math.round((iw * i) / panes) - 1, 3, 2, 22, C.wood4);
    p.r(x, 13, iw, 1, C.wood4);
    p.r(0, 26, w, 4, C.ink);
    p.r(1, 26, w - 2, 3, C.cream);
    p.r(1, 28, w - 2, 1, C.wood4);
  });
}

// ------------------------------------------------------------------ the whiteboard

const FONT: Record<string, string> = {
  A: "010101111101101", D: "110101101101110", E: "111100110100111", G: "011100101101011", I: "111010010010111", K: "101101110101101",
  N: "110101101101101", O: "010101101101010", Q: "010101101111011", R: "110101110101101", S: "011100010001110", T: "111010010010010",
  U: "101101101101111", W: "101101101111101",
  0: "111101101101111", 1: "010110010010111", 2: "111001111100111", 3: "111001011001111", 4: "101101111001001", 5: "111100111001111",
  6: "111100111101111", 7: "111001010010010", 8: "111101111101111", 9: "111101111001111",
};
function pixelText(p: Pen, s: string, x: number, y: number, c: string) {
  for (const ch of s) {
    const g = FONT[ch];
    if (g) for (let i = 0; i < 15; i++) if (g[i] === "1") p.r(x + (i % 3), y + Math.floor(i / 3), 1, 1, c);
    x += 4;
  }
}

export interface Counts { working: number; asking: number; done: number; quiet: number }
export const BOARD_W = 62;
export function whiteboard(n: Counts): Sprite {
  return once(`board:${n.working}:${n.asking}:${n.done}:${n.quiet}`, BOARD_W, 39, (p) => {
    p.r(0, 0, 62, 36, C.ink);
    p.r(1, 1, 60, 34, C.steel3);
    p.r(3, 3, 56, 30, "#fbfaf4");
    p.r(3, 3, 56, 1, "#e3e4e8");
    const rows: [string, number, string, string][] = [
      ["WORKING", n.working, "#4554c9", C.peri], ["ASKING", n.asking, "#a84b00", C.amber],
      ["DONE", n.done, "#1f7a35", C.green], ["QUIET", n.quiet, "#6b6878", C.steel2],
    ];
    rows.forEach(([label, v, ink, dot], i) => {
      const y = 5 + i * 7;
      p.r(6, y + 1, 3, 3, dot);
      pixelText(p, label, 12, y, ink);
      pixelText(p, String(Math.min(99, v)), v > 9 ? 49 : 53, y, ink);
    });
    p.r(8, 35, 46, 2, C.steel1);
    p.r(8, 37, 46, 1, C.ink);
    p.r(12, 34, 6, 1, C.red);
    p.r(20, 34, 6, 1, C.peri0);
  });
}

export function clock(h: number, m: number): Sprite {
  return once(`clock:${h % 12}:${m}`, 15, 15, (p) => {
    p.ell(7, 7, 7, 7, C.ink);
    p.ell(7, 7, 6, 6, C.cream);
    for (const [x, y] of [[6, 2], [6, 11], [2, 7], [11, 7]]) p.r(x, y, 1, 1, C.steel2);
    const hand = (turn: number, len: number, c: string) => {
      const a = turn * Math.PI * 2 - Math.PI / 2;
      for (let i = 0; i <= len; i++) p.r(Math.round(6.5 + Math.cos(a) * i), Math.round(6.5 + Math.sin(a) * i), 1, 1, c);
    };
    hand(((h % 12) + m / 60) / 12, 3, C.ink);
    hand(m / 60, 4, C.red);
  });
}

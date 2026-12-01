/**
 * How each person looks, from their id: the same agent always wears the same colours, in the
 * building and as its dot in the lists. No three.js here, so the lists can use it cheaply.
 */

export interface Look { skin: string; hair: string; shirt: string; pants: string; style: number }

const SKIN = ["#f2c9a6", "#e2ad84", "#c98f63", "#a96f48", "#8b5735", "#6c4026"];
const HAIR = ["#1a1310", "#2d1e14", "#4a3020", "#6e4428", "#b9843f", "#d8cdbd", "#38373f"];
const SHIRT = ["#e4572e", "#3a86ff", "#2bb38a", "#d99a1e", "#9b5de5", "#ef476f", "#00a6a6", "#e07a5f", "#4361ee", "#5f9e3f", "#f3722c", "#b06ae8"];
const PANTS = ["#2b2d42", "#3d405b", "#22333b", "#4a4e69", "#5c4033", "#1f2421"];

export function hash(s: string): number {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

export function lookFor(id: string): Look {
  const h = hash(id);
  return {
    skin: SKIN[h % SKIN.length], hair: HAIR[(h >>> 4) % HAIR.length], shirt: SHIRT[(h >>> 9) % SHIRT.length],
    pants: PANTS[(h >>> 14) % PANTS.length], style: (h >>> 19) % 4,
  };
}

/** Atlas, the host: a navy jacket, and a soft ring over its head in Atlas's colour. */
export const ATLAS_LOOK: Look = { skin: "#c98f63", hair: "#1a1310", shirt: "#26305e", pants: "#1b2140", style: 0 };
export const ATLAS_RING = "#8b9cff";

/**
 * When resting the pointer on the notch opens it: the same rule as the Tauri shell's (src-tauri/src/hover.rs), for
 * the browser preview, where there is no shell. Passing over the island, clicking near it or dragging something past
 * it never opens it. It opens once the pointer has stayed still on the island (within the hover box) for the rest
 * time, with no mouse button since the rest began, no fullscreen app, and not within 600 ms of the panel closing.
 * Only a pointer that moved onto the island starts a rest: the island growing under a pointer that stayed put, or
 * keys typed with the pointer on it, open nothing until the pointer moves again.
 *
 * Kept free of imports and of TypeScript-only runtime syntax, so the core's tests can run it in Node as it is.
 */

/** The panel doesn't open from a rest this soon after it closed. */
export const REOPEN_GAP_MS = 600;
export const DEFAULT_DELAY_MS = 450;
export const MIN_DELAY_MS = 150;
export const MAX_DELAY_MS = 2000;
/** Windows' own hover box (SPI_GETMOUSEHOVERWIDTH / HEIGHT). */
export const DEFAULT_BOX = 4;

export type OpenMode = "rest" | "click";

/** A rest time from the setting, kept within bounds (a broken value gets the default). */
export function clampDelay(ms: unknown): number {
  const n = typeof ms === "number" ? ms : typeof ms === "string" && ms.trim() ? Number(ms) : NaN;
  if (!Number.isFinite(n)) return DEFAULT_DELAY_MS;
  return Math.min(MAX_DELAY_MS, Math.max(MIN_DELAY_MS, Math.round(n)));
}

/** The setting as a mode: anything but "click" means rest. */
export const openMode = (v: unknown): OpenMode => (v === "click" ? "click" : "rest");

export type HoverSample = {
  at: number;
  x: number;
  y: number;
  /** Inside the island's hit rectangle. */
  inside: boolean;
  /** A mouse button is down, or was pressed since the last sample. */
  button: boolean;
  movingWindow?: boolean;
  fullscreen?: boolean;
  /** Keyboard (or wheel) input since the last sample while the pointer stayed put. */
  typing?: boolean;
};

/**
 * Over a fullscreen app (a video, a game, slides) the idle island hides, and whatever else shows lets the mouse
 * through to the app, except what needs the owner: an approval, a confirmation, a file being dropped on it.
 */
const OWNER_MODES = new Set(["permission", "confirm", "drop"]);
export const takesMouseOverFullscreen = (mode: string): boolean => OWNER_MODES.has(mode);

export type HitRect = { x: number; y: number; w: number; h: number };

/** How far past the island's own box the mouse is still taken: 4 px at rest, 6 px around a bigger view. */
export const REST_PAD = 4;
export const OPEN_PAD = 6;

/**
 * The part of the window that takes the mouse, from the top of the screen down. At rest it is just the pill plus
 * 4 px, so the top edge of the screen (browser tabs, title bars) stays the apps' own. Nothing at all while the
 * island hides over a fullscreen app.
 */
export function hitRectFor(box: { left: number; width: number; bottom: number }, compact: boolean, hidden: boolean): HitRect {
  if (hidden || box.width <= 0) return { x: 0, y: 0, w: 0, h: 0 };
  const pad = compact ? REST_PAD : OPEN_PAD;
  return { x: box.left - pad, y: 0, w: box.width + pad * 2, h: box.bottom + pad };
}

/** Edges count as inside; an empty rectangle (hidden over a fullscreen app) holds nothing. */
export function inRect(r: HitRect, x: number, y: number): boolean {
  return r.w > 0 && r.h > 0 && x >= r.x && x <= r.x + r.w && y >= r.y && y <= r.y + r.h;
}

export class RestRule {
  mode: OpenMode = "rest";
  delayMs = DEFAULT_DELAY_MS;
  boxW: number;
  boxH: number;
  /** Where and when the current rest began. */
  anchor: { x: number; y: number; at: number } | null = null;
  /** A rest may open the panel. Off once it has, and after the panel closes, until the pointer moves again. */
  armed = true;
  closedAt: number | null = null;
  /** The last sample's pointer and whether it was inside, to tell the island growing under a still pointer from
   *  the pointer moving onto it. */
  last: { x: number; y: number; inside: boolean } | null = null;

  constructor(boxW = DEFAULT_BOX, boxH = DEFAULT_BOX) {
    this.boxW = boxW > 0 ? boxW : DEFAULT_BOX;
    this.boxH = boxH > 0 ? boxH : DEFAULT_BOX;
  }

  /** The panel closed: no opening from a rest for REOPEN_GAP_MS, nor before the pointer moves. */
  panelClosed(at: number) {
    this.closedAt = at;
    this.armed = false;
    this.anchor = null;
  }

  /** True once, when this sample completes a rest on the island. */
  step(s: HoverSample): boolean {
    const last = this.last;
    this.last = { x: s.x, y: s.y, inside: s.inside };
    if (!s.inside) {
      this.anchor = null;
      this.armed = true;
      return false;
    }
    if ((last && !last.inside && last.x === s.x && last.y === s.y) || s.typing) {
      // The island grew or slid under a pointer that didn't move, or keys are being typed with the pointer on it:
      // the owner isn't pointing at it. Nothing opens until the pointer moves again.
      this.armed = false;
      this.anchor = null;
      return false;
    }
    if (s.button || s.movingWindow || s.fullscreen) {
      // A click, a drag, a window being moved: the rest starts over once it ends.
      this.anchor = null;
      return false;
    }
    const a = this.anchor;
    let since: number;
    if (a && Math.abs(s.x - a.x) * 2 <= this.boxW && Math.abs(s.y - a.y) * 2 <= this.boxH) since = a.at;
    else {
      // It moved (or the rest is just starting): a new rest begins here.
      if (a) this.armed = true;
      this.anchor = { x: s.x, y: s.y, at: s.at };
      since = s.at;
    }
    const rested = s.at - since >= this.delayMs;
    const settled = this.closedAt === null || s.at - this.closedAt >= REOPEN_GAP_MS;
    if (this.mode === "rest" && this.armed && rested && settled) {
      this.armed = false;
      return true;
    }
    return false;
  }
}

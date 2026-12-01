/**
 * The laptop screen, live: the phone side of core/buddy/screenshare.py's WebSocket (/api/screen/stream).
 *
 * Pictures arrive as binary messages (a 9-byte header: uint32 seq, uint16 width, uint16 height,
 * uint8 format; then the JPEG or WebP). Each one is acked once it is drawn, and the laptop paces
 * itself on those acks, so a slow phone gets fewer, lighter pictures instead of a growing backlog.
 * Everything else is JSON (see the core module's docstring).
 */

export interface MonitorInfo {
  index: number; left: number; top: number; width: number; height: number; primary: boolean; label: string;
}

export type StreamStatus = "connecting" | "live" | "paused" | "ended";

export interface StreamState {
  status: StreamStatus;
  /** Why it ended, in words for the person (empty while it runs). */
  message: string;
  /** Ended by something a retry can fix (network), not by the laptop or a bad key. */
  canRetry: boolean;
  monitors: MonitorInfo[];
  monitor: number;
  allowInput: boolean;
  locked: boolean;
  fps: number;
  frameW: number;
  frameH: number;
}

export interface InputResult { ok: boolean; error?: string }

/** What a stream URL is built from: the core's own key here; the phone gateway may use a cookie. */
export type UrlMaker = () => string;

const PING_MS = 4000;
const INPUT_TIMEOUT_MS = 6000;
const RETRIES = 4;

export const initialStreamState: StreamState = {
  status: "connecting", message: "", canRetry: false, monitors: [], monitor: 0, allowInput: false, locked: false,
  fps: 0, frameW: 0, frameH: 0,
};

type Drawable = ImageBitmap | HTMLImageElement;

async function decode(bytes: ArrayBuffer, format: number): Promise<Drawable> {
  const blob = new Blob([bytes], { type: format === 1 ? "image/webp" : "image/jpeg" });
  if (typeof createImageBitmap === "function") {
    try {
      return await createImageBitmap(blob);
    } catch {
      // Older WebKit: fall through to an <img>.
    }
  }
  const url = URL.createObjectURL(blob);
  try {
    const img = new Image();
    img.src = url;
    await img.decode();
    return img;
  } finally {
    URL.revokeObjectURL(url);
  }
}

export class ScreenStream {
  state: StreamState = initialStreamState;
  private ws: WebSocket | null = null;
  private ping = 0;
  private nextId = 1;
  private pending = new Map<string, { resolve: (r: InputResult) => void; timer: number }>();
  private retries = 0;
  private wanted = false;
  private width = 720;
  private drawing = false;
  private queued: ArrayBuffer | null = null;

  constructor(
    private url: UrlMaker,
    private draw: (img: Drawable, w: number, h: number) => void,
    private changed: (s: StreamState) => void,
  ) {}

  private set(patch: Partial<StreamState>) {
    this.state = { ...this.state, ...patch };
    this.changed(this.state);
  }

  start() {
    this.wanted = true;
    if (this.ws) return;
    this.set({ status: "connecting", message: "", canRetry: false });
    let ws: WebSocket;
    try {
      ws = new WebSocket(this.url());
    } catch {
      this.set({ status: "ended", message: "Couldn't reach the laptop.", canRetry: true });
      return;
    }
    ws.binaryType = "arraybuffer";
    this.ws = ws;
    ws.onmessage = (m) => {
      if (typeof m.data === "string") this.onText(m.data);
      else this.onPicture(m.data as ArrayBuffer);
    };
    ws.onclose = (e) => this.onClose(ws, e.code);
    ws.onerror = () => ws.close();
    this.ping = window.setInterval(() => this.json({ type: "ping" }), PING_MS);
  }

  /** Stop viewing: the laptop's notch indicator goes away. */
  stop(status: StreamStatus = "ended", message = "") {
    this.wanted = status === "paused";
    const ws = this.ws;
    this.ws = null;
    clearInterval(this.ping);
    if (ws && ws.readyState <= WebSocket.OPEN) ws.close(1000);
    this.failPending("The screen view closed.");
    this.set({ status, message, canRetry: status !== "ended" || !!message });
  }

  /** Pause while the phone app is in the background (the view comes back on its own). */
  pause() {
    if (this.ws) this.stop("paused");
  }

  resume() {
    if (this.wanted && !this.ws) {
      this.retries = 0;
      this.start();
    }
  }

  setMonitor(index: number) {
    this.json({ type: "monitor", index });
  }

  /** Wider pictures while zoomed in, so text stays sharp; the usual 720 px otherwise. */
  setWidth(width: number) {
    if (width === this.width) return;
    this.width = width;
    this.json({ type: "config", width });
  }

  input(msg: Record<string, unknown>): Promise<InputResult> {
    const id = String(this.nextId++);
    return new Promise((resolve) => {
      if (!this.json({ type: "input", id, ...msg })) {
        resolve({ ok: false, error: "Not connected to the laptop." });
        return;
      }
      const timer = window.setTimeout(() => {
        this.pending.delete(id);
        resolve({ ok: false, error: "The laptop didn't answer." });
      }, INPUT_TIMEOUT_MS);
      this.pending.set(id, { resolve, timer });
    });
  }

  private json(data: Record<string, unknown>): boolean {
    if (this.ws?.readyState !== WebSocket.OPEN) return false;
    this.ws.send(JSON.stringify(data));
    return true;
  }

  private onText(raw: string) {
    let m: any;
    try {
      m = JSON.parse(raw);
    } catch {
      return;
    }
    switch (m.type) {
      case "hello":
        this.retries = 0;
        this.set({ status: "live", monitors: m.monitors ?? [], monitor: m.monitor ?? 0, allowInput: !!m.allow_input,
          locked: !!m.locked, fps: m.fps ?? 0 });
        if (this.width !== 720) this.json({ type: "config", width: this.width });
        break;
      case "layout":
        this.set({ monitors: m.monitors ?? this.state.monitors, monitor: m.monitor ?? 0 });
        break;
      case "state":
        this.set({ allowInput: !!m.allow_input, locked: !!m.locked, fps: m.fps ?? this.state.fps });
        break;
      case "input.result": {
        const p = this.pending.get(String(m.id));
        if (p) {
          this.pending.delete(String(m.id));
          clearTimeout(p.timer);
          p.resolve({ ok: !!m.ok, error: m.error });
        }
        break;
      }
    }
  }

  private onPicture(buf: ArrayBuffer) {
    // One picture is decoded at a time; if two arrive meanwhile only the newest is drawn (and acked,
    // which also settles the skipped one on the laptop).
    if (this.drawing) {
      this.queued = buf;
      return;
    }
    this.drawing = true;
    void this.show(buf);
  }

  private async show(buf: ArrayBuffer) {
    try {
      if (buf.byteLength > 9) {
        const v = new DataView(buf);
        const seq = v.getUint32(0);
        const w = v.getUint16(4);
        const h = v.getUint16(6);
        const img = await decode(buf.slice(9), v.getUint8(8));
        if (this.ws) {
          this.draw(img, w, h);
          if (w !== this.state.frameW || h !== this.state.frameH) this.set({ frameW: w, frameH: h });
          this.json({ type: "ack", seq });
        }
        if ("close" in img) img.close();
      }
    } catch {
      // A broken picture: skip it. The next one replaces it anyway.
    }
    const next = this.queued;
    this.queued = null;
    if (next && this.ws) void this.show(next);
    else this.drawing = false;
  }

  private onClose(ws: WebSocket, code: number) {
    if (this.ws !== ws) return; // we closed it ourselves
    this.ws = null;
    clearInterval(this.ping);
    this.failPending("The connection to the laptop dropped.");
    const why: Record<number, string> = {
      4000: "Stopped on the laptop.",
      4401: "This phone isn't signed in any more. Close this and sign in again.",
      4409: "Too many phones are viewing the screen right now.",
    };
    if (why[code]) {
      this.wanted = false;
      this.set({ status: "ended", message: why[code], canRetry: code !== 4401 });
      return;
    }
    if (this.wanted && document.visibilityState === "visible" && this.retries < RETRIES) {
      this.retries += 1;
      this.set({ status: "connecting" });
      window.setTimeout(() => { if (this.wanted && !this.ws) this.start(); }, 600 * this.retries);
      return;
    }
    if (document.visibilityState !== "visible") {
      this.set({ status: "paused" });
      return;
    }
    this.wanted = false;
    this.set({ status: "ended", message: "Lost the connection to the laptop.", canRetry: true });
  }

  private failPending(error: string) {
    for (const p of this.pending.values()) {
      clearTimeout(p.timer);
      p.resolve({ ok: false, error });
    }
    this.pending.clear();
  }
}

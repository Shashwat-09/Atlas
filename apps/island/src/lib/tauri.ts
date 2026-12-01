/** Thin wrappers so the same UI also runs in a plain browser (for development and the phone). */

export const inTauri = typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

export async function invoke<T = unknown>(cmd: string, args?: Record<string, unknown>): Promise<T | null> {
  if (!inTauri) return null;
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<T>(cmd, args);
}

export async function listen<T>(event: string, cb: (payload: T) => void): Promise<() => void> {
  if (!inTauri) return () => {};
  const { listen } = await import("@tauri-apps/api/event");
  return listen<T>(event, (e) => cb(e.payload));
}

export type DropEvent = { type: "enter" | "over" | "drop" | "leave"; paths?: string[] };

/** Files dragged onto the notch window (Tauri only). */
export async function onFileDrop(cb: (e: DropEvent) => void): Promise<() => void> {
  if (!inTauri) return () => {};
  const { getCurrentWebview } = await import("@tauri-apps/api/webview");
  return getCurrentWebview().onDragDropEvent((e) => cb(e.payload as DropEvent));
}

/** The core's port: BUDDY_PORT through the Tauri shell (47600 unless set), or ?port= in a plain browser.
 *  corePortNow() is the value once corePort() has answered (the WebSocket URL waits for it). */
let knownPort = 47600;
export async function corePort(): Promise<number> {
  if (inTauri) {
    try {
      knownPort = (await invoke<number>("core_port")) ?? knownPort;
    } catch {
      /* an older shell without the command: the default port */
    }
  } else {
    const p = Number(new URLSearchParams(location.search).get("port"));
    if (p > 0) knownPort = p;
  }
  return knownPort;
}
export const corePortNow = () => knownPort;

/** Token: from the Tauri shell, or ?token= when previewing the notch in a browser. */
export async function getToken(): Promise<string | null> {
  if (inTauri) {
    try {
      return await invoke<string>("get_token");
    } catch {
      return null;
    }
  }
  return new URLSearchParams(location.search).get("token");
}

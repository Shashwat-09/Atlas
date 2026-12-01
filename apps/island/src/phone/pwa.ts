/**
 * The phone app as an installed web app: the service worker, notifications, and talking to the
 * phone gateway (cookie sign-in; no key in any link).
 */

export type SessionState = { state: "none" | "pending" | "approved"; password_set: boolean; device?: string; push?: boolean };

export const isIOS = /iPhone|iPad|iPod/.test(navigator.userAgent)
  || (navigator.userAgent.includes("Macintosh") && navigator.maxTouchPoints > 1);

/** Opened from the home screen (iOS and Android), not in a browser tab. */
export const standalone = window.matchMedia?.("(display-mode: standalone)").matches
  || (navigator as Navigator & { standalone?: boolean }).standalone === true;

export async function getSession(): Promise<SessionState> {
  const r = await fetch("/api/session", { credentials: "same-origin", cache: "no-store" });
  if (!r.ok) throw new Error(`Atlas answered ${r.status}`);
  return r.json();
}

/** POST JSON to the gateway; returns the body and the status. */
export async function post<T = any>(path: string, body: unknown = {}): Promise<{ status: number; data: T }> {
  const r = await fetch(path, {
    method: "POST", credentials: "same-origin", cache: "no-store",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  let data: any = {};
  try { data = await r.json(); } catch { /* not JSON */ }
  return { status: r.status, data };
}

export function registerServiceWorker() {
  if (!("serviceWorker" in navigator) || !window.isSecureContext) return;
  navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => { /* works without it */ });
}

// ------------------------------------------------------------ notifications

export type PushState = "on" | "off" | "blocked" | "unsupported" | "home-screen-first";

export function pushSupport(): PushState | null {
  if (isIOS && !standalone) return "home-screen-first";
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) return "unsupported";
  if (Notification.permission === "denied") return "blocked";
  return null;
}

function keyBytes(b64: string): Uint8Array<ArrayBuffer> {
  const s = atob(b64.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (b64.length % 4)) % 4));
  const out = new Uint8Array(new ArrayBuffer(s.length));
  for (let i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
  return out;
}

/** Must run from a tap: iOS only asks for permission inside a user gesture. */
export async function turnOnPush(): Promise<{ ok: boolean; message?: string }> {
  const blocked = pushSupport();
  if (blocked) return { ok: false, message: pushMessage(blocked) };
  const permission = await Notification.requestPermission();
  if (permission !== "granted") return { ok: false, message: pushMessage("blocked") };
  const reg = await navigator.serviceWorker.ready;
  const r = await fetch("/api/push/key", { credentials: "same-origin", cache: "no-store" });
  if (!r.ok) return { ok: false, message: "Atlas didn't answer. Try again." };
  const { key } = await r.json();
  let sub = await reg.pushManager.getSubscription();
  if (sub) {
    // A subscription made with another key (Atlas's data was reset) can't be used.
    const old = sub.options.applicationServerKey;
    const same = old && btoa(String.fromCharCode(...new Uint8Array(old))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "") === key;
    if (!same) {
      await sub.unsubscribe();
      sub = null;
    }
  }
  sub ??= await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(key) });
  const res = await post("/api/push/subscribe", { subscription: sub.toJSON() });
  return res.status === 200 ? { ok: true } : { ok: false, message: res.data?.error ?? "That didn't work. Try again." };
}

export async function turnOffPush(): Promise<void> {
  let endpoint: string | undefined;
  try {
    const reg = await navigator.serviceWorker.ready;
    const sub = await reg.pushManager.getSubscription();
    endpoint = sub?.endpoint;
    await sub?.unsubscribe();
  } catch { /* forget it on the laptop all the same */ }
  await post("/api/push/unsubscribe", endpoint ? { endpoint } : {});
}

export function pushMessage(s: PushState): string {
  return {
    on: "On",
    off: "Off",
    blocked: "Notifications are off for Atlas. Turn them on in your phone's Settings.",
    unsupported: "This browser can't show Atlas's notifications.",
    "home-screen-first": "Add Atlas to your Home Screen first: tap Share, then Add to Home Screen. Open Atlas from there.",
  }[s];
}

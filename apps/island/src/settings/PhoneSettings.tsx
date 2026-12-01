/** Settings > Phone: one fixed link for the phone that works on any network, with nothing to install.
 *
 * The link is Tailscale Funnel to Atlas's phone gateway (never to Atlas's own port). A phone needs
 * the phone password set here, then your OK in the notch, once. Approved phones are listed below
 * with Sign out. The QR code holds only the plain link: no key. */
import { useEffect, useState } from "react";
import { timeAgo, useCore, type CoreClient } from "../lib/core";
import { Group, Pill, Row } from "./controls";

interface Device { id: number; name: string; ip: string | null; created_at: number; last_seen: number }

export interface LinkInfo {
  on: boolean;
  installed: boolean;
  signed_in: boolean;
  name: string | null;
  url: string | null;
  gateway: boolean;
  funnel: boolean;
  core_shared: boolean;
  password_set: boolean;
  /** Digits of the saved passcode when it is a short PIN (for the note), else 0. */
  short_pin?: number;
  qr_svg: string | null;
  enable: boolean;
  steps: string[];
  devices: Device[];
  /** Seconds left of the pause on new sign-ins after many wrong passwords, and of the opening
   * made here with Let a Phone Sign In. Missing from an older core. */
  signin?: { paused_for: number; open_for: number; leaked?: boolean };
}

function minutes(seconds: number): string {
  const m = Math.max(1, Math.ceil(seconds / 60));
  if (m >= 120) return `${Math.ceil(m / 60)} hours`; // the pause after a day's misses lasts up to a day
  return m === 1 ? "1 minute" : `${m} minutes`;
}

// Same rule as the core (phone_auth.password_problem): a PIN of 4+ digits, or a password of 8+ characters.
const PIN_MIN = 4;
const PASSWORD_MIN = 8;
const SHORT_PIN = 8;
const RULE = `Use a PIN of at least ${PIN_MIN} digits, or a password of at least ${PASSWORD_MIN} characters.`;

const isPin = (pw: string) => /^[0-9]+$/.test(pw);

/** Digits of a PIN short enough to warn about, else 0. */
function shortPin(pw: string): number {
  return isPin(pw) && pw.length >= PIN_MIN && pw.length < SHORT_PIN ? pw.length : 0;
}

function ShortPinNote({ digits }: { digits: number }) {
  if (!digits) return null;
  return (
    <span className="small muted" role="note">
      A {digits}-digit passcode is easy to guess. New phones still need your OK on the laptop.
    </span>
  );
}

function PasswordFields({ value, again, onValue, onAgain, label }: {
  value: string; again: string; onValue: (v: string) => void; onAgain: (v: string) => void; label: string;
}) {
  return (
    <>
      <div className="row wrap pw-fields">
        <input className="field" type="password" autoComplete="new-password" placeholder={label} aria-label={label}
          value={value} onChange={(e) => onValue(e.target.value)} />
        <input className="field" type="password" autoComplete="new-password" placeholder="Type it again" aria-label="Type the passcode again"
          value={again} onChange={(e) => onAgain(e.target.value)} />
      </div>
      <ShortPinNote digits={shortPin(value)} />
    </>
  );
}

function passwordProblem(pw: string, again: string): string {
  if (isPin(pw) ? pw.length < PIN_MIN : pw.length < PASSWORD_MIN) return RULE;
  if (pw !== again) return "The two passcodes don't match.";
  return "";
}

export function PhoneSettings({ core }: { core: CoreClient }) {
  const [link, setLink] = useState<LinkInfo | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<"" | "check" | "on" | "off" | "password">("");
  const [output, setOutput] = useState("");
  const [pw, setPw] = useState("");
  const [again, setAgain] = useState("");
  const [changing, setChanging] = useState(false);
  const [showQr, setShowQr] = useState(false);
  const [copied, setCopied] = useState(false);

  const check = async () => {
    setBusy("check");
    try {
      setLink(await core.request<LinkInfo>("phone.status"));
      setError("");
    } catch (e) {
      setError((e as Error).message || "Atlas didn't answer");
    }
    setBusy("");
  };

  // Checking runs 'tailscale status' (a second or so): once when this page opens or Atlas connects.
  const connected = useCore(core, (s) => s.connected);
  useEffect(() => { if (connected) check(); }, [core, connected]);
  // A phone allowed or signed out elsewhere (the notch, the phone itself) shows here at once.
  useEffect(() => core.onEvent((e) => {
    if (e.type === "phone.devices") setLink((l) => (l ? { ...l, devices: e.payload.devices } : l));
    if (e.type === "phone.signin") setLink((l) => (l ? { ...l, signin: e.payload.signin } : l));
  }), [core]);

  const turnOn = async () => {
    const needPassword = !link?.password_set;
    if (needPassword) {
      const problem = passwordProblem(pw, again);
      if (problem) return setOutput(problem);
    }
    setBusy("on");
    setOutput("");
    try {
      const r = await core.request<{ ok: boolean; output: string; enable?: boolean; link: LinkInfo }>(
        "phone.link.on", needPassword ? { password: pw } : {});
      setLink(r.link);
      if (r.link.password_set) { setPw(""); setAgain(""); }
      setOutput(r.ok ? "" : r.output || "Tailscale didn't say anything.");
    } catch (e) {
      setOutput((e as Error).message || "Atlas didn't answer");
    }
    setBusy("");
  };

  const turnOff = async () => {
    setBusy("off");
    try {
      const r = await core.request<{ ok: boolean; output: string; link: LinkInfo }>("phone.link.off");
      setLink(r.link);
      setOutput(r.ok ? "" : r.output);
    } catch (e) {
      setOutput((e as Error).message || "Atlas didn't answer");
    }
    setBusy("");
  };

  const savePassword = async () => {
    const problem = passwordProblem(pw, again);
    if (problem) return setOutput(problem);
    setBusy("password");
    try {
      const r = await core.request<{ ok: boolean; error?: string; link?: LinkInfo }>("phone.password", { password: pw });
      if (r.ok) {
        setPw(""); setAgain(""); setChanging(false); setOutput("");
        if (r.link) setLink(r.link);
      } else setOutput(r.error ?? "That didn't work.");
    } catch (e) {
      setOutput((e as Error).message || "Atlas didn't answer");
    }
    setBusy("");
  };

  const openSignin = async () => {
    try {
      const r = await core.request<{ ok: boolean; signin: { paused_for: number; open_for: number } }>("phone.signin.open");
      setLink((l) => (l ? { ...l, signin: r.signin } : l));
    } catch (e) {
      setOutput((e as Error).message || "Atlas didn't answer");
    }
  };

  const revoke = async (id?: number) => {
    await core.request(id === undefined ? "phone.device.revoke_all" : "phone.device.revoke", id === undefined ? {} : { id }).catch(() => {});
  };

  const copy = async () => {
    if (!link?.url) return;
    try {
      await navigator.clipboard.writeText(link.url);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch { /* the link is on screen to select */ }
  };

  if (!link) {
    return (
      <Group title="Phone link" anchor="phone.link">
        <p className={`small note ${error ? "s-text-bad" : ""}`} role={error ? "alert" : "status"}>{error || "Checking Tailscale…"}</p>
      </Group>
    );
  }

  return (
    <>
      <Group title="Phone link" anchor="phone.link" badge={<Pill tone={link.on ? "ok" : "neutral"}>{link.on ? "On" : "Off"}</Pill>}
        footer={link.on
          ? "iPhone: open the link in Safari, then Share › Add to Home Screen. Android: open it in Chrome, then ⋮ › Install app."
          : "Works on mobile data and any Wi-Fi. Your phone needs only the link and your phone password."}>
        {link.on ? (
          <>
            <div className="row srow two-controls" data-anchor="phone.url">
              <span className="srow-text">
                <span className="srow-label">Your phone can reach Atlas from any network</span>
                <span className="small muted selectable">{link.url}</span>
              </span>
              <span className="srow-controls">
                <button className="btn" onClick={copy}>{copied ? "Copied" : "Copy link"}</button>
                {link.qr_svg && (
                  <button className="btn" onClick={() => setShowQr((v) => !v)} aria-expanded={showQr}>{showQr ? "Hide QR code" : "Show QR code"}</button>
                )}
              </span>
            </div>
            {showQr && link.qr_svg && (
              <div className="pair">
                <div className="qr" dangerouslySetInnerHTML={{ __html: link.qr_svg }} role="img" aria-label={`QR code for ${link.url}`} />
                <div className="small">
                  <p>Point your phone's camera at it to open the link.</p>
                  <p className="muted">It holds only the link. Signing in still needs your phone password and your OK here.</p>
                </div>
              </div>
            )}
            <Row label="Turn off the phone link" detail="Anyone can open the link, but only with your phone password and your OK in the notch">
              <button className="btn" disabled={!!busy} onClick={turnOff}>{busy === "off" ? "Turning off…" : "Turn off"}</button>
            </Row>
          </>
        ) : (
          <>
            <ol className="steps small">{link.steps.map((s, i) => <li key={i}>{s}</li>)}</ol>
            {!link.password_set && <PasswordFields value={pw} again={again} onValue={setPw} onAgain={setAgain} label="New phone password" />}
            <div className="row wrap">
              <button className="btn" disabled={!!busy} onClick={check}>{busy === "check" ? "Checking…" : "Check again"}</button>
              <span className="spacer" />
              <button className="btn btn-primary" disabled={!!busy || !link.installed} onClick={turnOn}
                title={link.installed ? "Runs 'tailscale funnel' for Atlas's phone gateway" : "Install Tailscale on this laptop first"}>
                {busy === "on" ? "Turning on…" : "Turn on the phone link"}
              </button>
            </div>
          </>
        )}
        {link.core_shared && (
          <p className="small s-text-waiting" role="status">
            Atlas's own port is still shared on your Tailscale network (the old phone link). {link.on ? "Turn the phone link off and on again" : "Turning on the phone link"} replaces it.
          </p>
        )}
        {link.enable && !link.on && (
          <Row label="Tailscale needs your permission once, on its website">
            <button className="btn" onClick={() => core.request("phone.enable").catch(() => {})}>Allow on Tailscale</button>
          </Row>
        )}
        {output && <pre className="cmd-out" role="status">{output}</pre>}
      </Group>

      {link.password_set && (
        <Group title="Phone password" anchor="phone.password" footer="Changing it doesn't sign out phones that are already allowed.">
          {changing ? (
            <>
              <PasswordFields value={pw} again={again} onValue={setPw} onAgain={setAgain} label="New phone password" />
              <div className="row">
                <span className="spacer" />
                <button className="btn" onClick={() => { setChanging(false); setPw(""); setAgain(""); setOutput(""); }}>Cancel</button>
                <button className="btn btn-primary" disabled={!!busy} onClick={savePassword}>{busy === "password" ? "Saving…" : "Save password"}</button>
              </div>
            </>
          ) : (
            <>
              <Row label="Passcode" detail="A phone signs in with it once, then you allow it in the notch">
                <button className="btn" onClick={() => setChanging(true)}>Change password</button>
              </Row>
              <ShortPinNote digits={link.short_pin ?? 0} />
            </>
          )}
        </Group>
      )}

      <Group title="Phones" anchor="phone.devices" footer={link.devices.length ? "A phone you sign out has to sign in and be allowed again." : undefined}>
        {!!link.signin?.paused_for && (
          <div className="row srow">
            <span className="small s-text-waiting srow-text" role="status">
              {link.signin.leaked
                ? "A sign-in with your phone PIN wasn't allowed here, so new sign-ins are paused until you let one in. If it wasn't you, change the PIN. Phones already allowed keep working."
                : `Someone tried many wrong passwords, so new sign-ins are paused for ${minutes(link.signin.paused_for)}. Phones already allowed keep working.`}
            </span>
            <span className="srow-controls"><button className="btn" onClick={openSignin}>Let a phone sign in</button></span>
          </div>
        )}
        {!link.signin?.paused_for && !!link.signin?.open_for && (
          <p className="small muted" role="status">
            Sign-in is open for {minutes(link.signin.open_for)}. Sign in on your phone now, then press Allow in the notch.
          </p>
        )}
        {link.devices.length === 0 ? (
          <p className="small muted note">No phones yet. After you sign in on your phone, press Allow on the card in the notch.</p>
        ) : (
          <>
            {link.devices.map((d) => (
              <Row key={d.id} label={d.name}
                detail={`Used ${timeAgo(d.last_seen) === "now" ? "just now" : `${timeAgo(d.last_seen)} ago`}${d.ip ? ` · from ${d.ip}` : ""}`}>
                <button className="btn" onClick={() => revoke(d.id)} aria-label={`Sign out ${d.name}`}>Sign out</button>
              </Row>
            ))}
            {link.devices.length > 1 && (
              <div className="row">
                <span className="spacer" />
                <button className="btn btn-danger" onClick={() => revoke()}>Sign out all phones</button>
              </div>
            )}
          </>
        )}
      </Group>
    </>
  );
}

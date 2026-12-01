/**
 * Before the phone app: sign in with the phone password, then wait for the OK on the laptop.
 * Once this phone is approved it stays signed in (a cookie for 180 days, renewed with use).
 * HIG managing-accounts.md: say which sign-in this is; text-fields.md: a secure field with a label.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Eyes } from "../island/Eyes";
import { CoreClient } from "../lib/core";
import { ChatStore } from "../lib/chat";
import { forgetClosed } from "../office/Office";
import { Phone, TABS, type PTab } from "./Phone";
import { getSession, isIOS, post, standalone } from "./pwa";

type Stage = "loading" | "login" | "waiting" | "app" | "unreachable";

/** Whether this phone's passcode is a PIN (digits only): the field then opens the number pad. Remembered here
 * after a sign-in; the laptop never says, so nobody learns from the page what kind of passcode it is. */
const PIN_KEY = "atlas.pin";
function rememberedPin(): boolean {
  try {
    return localStorage.getItem(PIN_KEY) === "1";
  } catch {
    return false;
  }
}

function startTab(): PTab {
  const t = new URLSearchParams(location.search).get("tab") as PTab | null;
  if (t && TABS.includes(t)) {
    history.replaceState(null, "", "/");
    return t;
  }
  return "buddy";
}

export function Gate() {
  const [stage, setStage] = useState<Stage>("loading");
  const [passwordSet, setPasswordSet] = useState(true);
  const [note, setNote] = useState("");
  const [session, setSession] = useState(0); // a new CoreClient for every sign-in

  const check = useCallback(async () => {
    try {
      const s = await getSession();
      setPasswordSet(s.password_set);
      setStage(s.state === "approved" ? "app" : s.state === "pending" ? "waiting" : "login");
      return s.state;
    } catch {
      setStage((cur) => (cur === "app" ? cur : "unreachable"));
      return null;
    }
  }, []);

  useEffect(() => { check(); }, [check]);

  const signedOut = useCallback((why: string) => {
    setNote(why);
    setStage("login");
    setSession((n) => n + 1);
  }, []);

  if (stage === "loading") return <div className="gate" aria-busy="true"><Eyes mood="thinking" size={1.6} /></div>;
  if (stage === "unreachable") {
    return (
      <div className="gate">
        <Eyes mood="offline" size={1.6} />
        <h1>Can't reach your laptop</h1>
        <p className="gate-sub">Check that the laptop is on, awake and online, and that Atlas is running.</p>
        <button className="btn primary gate-btn" onClick={() => { setStage("loading"); check(); }}>Try again</button>
      </div>
    );
  }
  if (stage === "waiting") {
    return <Waiting onDone={(ok) => (ok ? setStage("app") : signedOut("Your laptop didn't allow this phone, or nobody answered in time. Sign in again, then press Allow on the laptop."))}
      onCancel={() => signedOut("")} />;
  }
  if (stage === "login") {
    return <Login passwordSet={passwordSet} note={note} onPending={() => { setNote(""); setStage("waiting"); }}
      onApproved={() => setStage("app")} onRecheck={check} />;
  }
  return <SignedIn key={session} onSignedOut={signedOut} />;
}

function SignedIn({ onSignedOut }: { onSignedOut: (why: string) => void }) {
  const out = useRef(onSignedOut);
  out.current = onSignedOut;
  const core = useMemo(() => {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const c = new CoreClient(async () => {
      // Before each (re)connect: still signed in? A revoked phone goes back to the sign-in screen.
      try {
        const s = await getSession();
        if (s.state !== "approved") {
          c.stop();
          out.current("This phone was signed out. Sign in again.");
          return null;
        }
      } catch {
        return null; // offline: try again later
      }
      // Whether the app is on screen goes with the connection, so a reconnect in the background
      // doesn't hold back notifications.
      return `${proto}://${location.host}/api/ws?visible=${document.visibilityState === "visible" ? 1 : 0}`;
    });
    return c;
  }, []);
  // The Atlas tab's chats, kept for as long as this sign-in (a new client and store for the next one).
  const store = useMemo(() => new ChatStore(core), [core]);
  const [tab] = useState(startTab);
  useEffect(() => {
    const unforget = forgetClosed(core);
    core.connect();
    return () => {
      unforget();
      core.stop();
    };
  }, [core]);
  // Resolves to an error to show, or "" once signed out. Offline, the phone stays signed in and says so.
  const signOut = async (): Promise<string> => {
    try {
      const r = await post("/api/logout");
      if (r.status !== 200) return "Atlas couldn't sign this phone out. Try again.";
    } catch {
      return "Can't reach your laptop, so this phone is still signed in. Try again when it's online.";
    }
    core.stop();
    out.current("Signed out.");
    return "";
  };
  return <Phone core={core} store={store} initialTab={tab} onSignOut={signOut} />;
}

function Login({ passwordSet, note, onPending, onApproved, onRecheck }: {
  passwordSet: boolean; note: string; onPending: () => void; onApproved: () => void; onRecheck: () => void;
}) {
  const [password, setPassword] = useState("");
  const [pin, setPin] = useState(rememberedPin);
  const field = useRef<HTMLInputElement>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const notInstalled = isIOS && !standalone;

  const submit = async () => {
    if (!password || busy) return;
    setBusy(true);
    setError("");
    try {
      const r = await post<{ state?: string; error?: string }>("/api/login", { password });
      if (r.status === 200) {
        try { localStorage.setItem(PIN_KEY, /^\d+$/.test(password) ? "1" : "0"); } catch { /* asked again next time */ }
      }
      if (r.status === 200 && r.data.state === "approved") onApproved();
      else if (r.status === 200) onPending();
      else setError(r.data.error ?? "That didn't work. Try again.");
    } catch {
      setError("Can't reach your laptop. Check that it's on and online.");
    }
    setBusy(false);
  };

  return (
    <main className="gate">
      <Eyes mood="idle" size={1.6} />
      <h1>Atlas</h1>
      {notInstalled && (
        <div className="gate-tip" role="note">
          <strong>Add Atlas to your Home Screen first</strong>
          <span>Tap Share, then Add to Home Screen. Open Atlas from there and sign in there: it then stays signed in.</span>
        </div>
      )}
      {!passwordSet ? (
        <>
          <p className="gate-sub">Set a phone password on your laptop first: Settings, then Phone.</p>
          <button className="btn primary gate-btn" onClick={onRecheck}>Check again</button>
        </>
      ) : (
        <form className="gate-form" onSubmit={(e) => { e.preventDefault(); submit(); }}>
          {note && <p className="gate-note" role="status">{note}</p>}
          <label htmlFor="pw">{pin ? "Phone PIN" : "Phone password"}</label>
          <input id="pw" ref={field} type="password" autoComplete="current-password" autoCapitalize="off" autoCorrect="off"
            inputMode={pin ? "numeric" : "text"} pattern={pin ? "[0-9]*" : undefined}
            spellCheck={false} enterKeyHint="go" value={password} onChange={(e) => setPassword(e.target.value)}
            aria-describedby={error ? "pw-err" : "pw-hint"} aria-invalid={!!error} autoFocus />
          {error ? <p id="pw-err" className="gate-err" role="alert">{error}</p>
            : <p id="pw-hint" className="gate-hint">The {pin ? "PIN" : "password"} you chose on your laptop, in Settings, Phone.</p>}
          <button type="button" className="gate-switch" onClick={() => { setPin(!pin); field.current?.focus(); }}>
            {pin ? "Use a password instead" : "Use the number pad (PIN)"}
          </button>
          <button className="btn primary gate-btn" type="submit" disabled={!password || busy}>
            {busy ? "Checking…" : "Sign in"}
          </button>
        </form>
      )}
    </main>
  );
}

function Waiting({ onDone, onCancel }: { onDone: (ok: boolean) => void; onCancel: () => void }) {
  const done = useRef(onDone);
  done.current = onDone;
  useEffect(() => {
    let stop = false;
    const tick = async () => {
      while (!stop) {
        try {
          const s = await getSession();
          if (s.state === "approved") return done.current(true);
          if (s.state === "none") return done.current(false);
        } catch { /* keep waiting through a network blip */ }
        await new Promise((r) => setTimeout(r, 1500));
      }
    };
    tick();
    return () => { stop = true; };
  }, []);
  return (
    <main className="gate" aria-live="polite">
      <Eyes mood="thinking" size={1.6} />
      <h1>Waiting for OK on your laptop</h1>
      <p className="gate-sub">Press <strong>Allow</strong> on the card in Atlas's notch. It waits 2 minutes.</p>
      <p className="gate-hint">You do this once for each phone.</p>
      <button className="btn gate-btn" onClick={async () => { await post("/api/logout").catch(() => {}); onCancel(); }}>Cancel</button>
    </main>
  );
}

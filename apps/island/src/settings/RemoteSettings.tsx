/** Remote control: see and control this laptop from a phone or any computer, from anywhere. */
import { useEffect, useState } from "react";
import { useCore, type CoreClient, type RemoteState } from "../lib/core";
import { Group, Pill, Row } from "./controls";

const STATE_TEXT: Record<string, string> = {
  running: "Ready",
  stopped: "Installed but not running",
  missing: "Not set up yet",
};

export function RemoteSettings({ core }: { core: CoreClient }) {
  const remote = useCore(core, (s) => s.remote);
  const connected = useCore(core, (s) => s.connected);
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);

  // Recheck while this page is open: the host gets installed in Chrome, outside Atlas.
  useEffect(() => {
    if (!connected) return;
    const check = () => core.request<RemoteState>("remote.status").catch(() => null);
    check();
    const t = setInterval(check, remote.ready ? 30000 : 5000);
    return () => clearInterval(t);
  }, [core, connected, remote.ready]);

  const state = remote.chrome_remote_desktop ?? "missing";
  const sleepAC = remote.sleep_plugged_in_minutes;
  const sleepDC = remote.sleep_battery_minutes;

  return (
    <>
      <Group title="Chrome Remote Desktop" anchor="remote.crd"
        badge={<Pill tone={state === "running" ? "ok" : state === "stopped" ? "warn" : "neutral"}>{STATE_TEXT[state] ?? state}</Pill>}
        footer="Free, from Google. Atlas never sees your PIN; you choose it on Google's page.">
        {state !== "running" && (
          <div className="row srow">
            <ol className="small steps">
              <li>Click <strong>Set up</strong>. Chrome opens Google's page.</li>
              <li>Sign in with your Google account.</li>
              <li>Under <em>Set up remote access</em>, click <strong>Turn on</strong>, download the host, and allow the install when Windows asks.</li>
              <li>Name this laptop and choose a PIN of at least 6 digits.</li>
            </ol>
          </div>
        )}
        <div className="row srow" data-anchor="remote.setup">
          <span className="srow-text">
            <span className="srow-label">This laptop</span>
            <span className="small muted" role="status">{msg || (state === "running" ? "Reachable from anywhere" : "Follow the steps above")}</span>
          </span>
          <span className="spacer" />
          <button className={`btn ${state === "running" ? "" : "btn-primary"}`} disabled={busy || !connected} onClick={async () => {
            setBusy(true);
            const r = await core.request<{ message?: string }>("remote.setup").catch(() => ({ message: "Atlas isn't connected." }));
            setMsg(r.message ?? "");
            setBusy(false);
          }}>{state === "running" ? "Open the page" : "Set up"}</button>
        </div>
      </Group>

      <Group title="From your phone or another computer" anchor="remote.from">
        <div className="row srow">
          <span className="small prose">
            Open the Chrome Remote Desktop app, or <strong>remotedesktop.google.com/access</strong> in a browser,
            with the same Google account. Tap this laptop and type its PIN. It works from anywhere, not only at home.
            Atlas's phone app has a <strong>Control my laptop</strong> button too.
          </span>
        </div>
      </Group>

      <Group title="Keep it reachable" anchor="remote.sleep"
        footer="A sleeping laptop can't be reached. Closing the lid can also put it to sleep; see Windows power settings.">
        <Row label="Plugged in" anchor="remote.sleep-ac">
          <span className={`small ${sleepAC === 0 ? "s-text-done" : "muted"}`}>
            {sleepAC == null ? "Unknown" : sleepAC === 0 ? "Never sleeps" : `Sleeps after ${sleepAC} min`}
          </span>
        </Row>
        <Row label="On battery" anchor="remote.sleep-dc">
          <span className="small muted">
            {sleepDC == null ? "Unknown" : sleepDC === 0 ? "Never sleeps" : `Sleeps after ${sleepDC} min`}
          </span>
        </Row>
      </Group>

      {remote.anydesk && (
        <Group title="Also on this laptop">
          <div className="row srow">
            <span className="small muted">AnyDesk is installed too, if you prefer it. Atlas uses Chrome Remote Desktop.</span>
          </div>
        </Group>
      )}
    </>
  );
}

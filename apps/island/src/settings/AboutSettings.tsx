/** Settings > About: the version, where Atlas keeps its data, and the CODIFY LABS. wordmark (the only orange in
 *  Settings: #ec6636 for its full stop). */
import "@fontsource/archivo-black/400.css";
import { Copy } from "lucide-react";
import { useEffect, useState } from "react";
import { useCore, type CoreClient } from "../lib/core";
import { Group, Row } from "./controls";

type Info = { version?: string; data_dir?: string; log?: string; error?: string };

function CopyButton({ text, label }: { text: string; label: string }) {
  const [done, setDone] = useState(false);
  return (
    <button className="btn" aria-label={label} onClick={async () => {
      try {
        await navigator.clipboard.writeText(text);
        setDone(true);
        setTimeout(() => setDone(false), 1500);
      } catch { /* the path is on screen to select */ }
    }}>
      {done ? "Copied" : <><Copy size={14} aria-hidden /> Copy</>}
    </button>
  );
}

export function AboutPage({ core }: { core: CoreClient }) {
  const { connected, version } = useCore(core, (s) => ({ connected: s.connected, version: (s as any).version as string | undefined }));
  const [info, setInfo] = useState<Info | null>(null);
  useEffect(() => {
    if (!connected) return;
    core.request<Info>("app.info").then(setInfo).catch((e: Error) => setInfo({ error: e.message }));
  }, [core, connected]);
  const v = info?.version ?? version;
  return (
    <>
      <div className="about-hero" data-anchor="about.hero">
        <span className="brand-mark large" aria-hidden><span /><span /></span>
        <div>
          <h2 className="about-name">Atlas</h2>
          <p className="small muted">Your assistant on this laptop{v ? ` · version ${v}` : ""}</p>
        </div>
      </div>
      <Group title="This copy" anchor="about.copy">
        <Row label="Version" anchor="about.version">
          <span className="small muted mono selectable">{v ?? (connected ? "…" : "Not connected")}</span>
        </Row>
        <Row vertical label="Data folder" detail="Settings, history, notes and the log" anchor="about.data">
          {info?.data_dir ? (
            <span className="path-line">
              <code className="path selectable">{info.data_dir}</code>
              <CopyButton text={info.data_dir} label="Copy the data folder's path" />
            </span>
          ) : (
            <span className={`small ${info?.error ? "s-text-bad" : "muted"}`} role="status">
              {info?.error ?? (connected ? "Checking…" : "Shown when Atlas is connected")}
            </span>
          )}
        </Row>
      </Group>
      <footer className="about-brand" data-anchor="about.brand">
        <span className="cl-wordmark" role="img" aria-label="CODIFY LABS.">
          <span aria-hidden>CODIFY LABS</span><i aria-hidden />
        </span>
      </footer>
    </>
  );
}

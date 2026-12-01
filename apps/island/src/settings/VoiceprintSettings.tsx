/**
 * Settings > Voice > Only my voice. Records a few short phrases through Atlas's own microphone (the core does
 * the recording, see core/buddy/voice/speaker.py), saves their voiceprint, and turns the wake-word check on.
 */
import { Mic, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useCore, type CoreClient } from "../lib/core";
import { Group, Row, saveSetting, SettingSwitch } from "./controls";

/** What to say, one at a time: everyday commands, with "Atlas" in them, as the wake word is said. */
export const PHRASES = [
  "Hey Atlas, open YouTube and play some music.",
  "Atlas, aaj ka weather kaisa hai?",
  "Hey Atlas, remind me to call Mom at eight.",
  "Atlas, Spotify kholo aur gaana bajao.",
  "Hey Atlas, what's on my calendar tomorrow?",
  "Atlas, awaaz thodi kam karo.",
];
const SECONDS = 4;

interface Status {
  enrolled: boolean; phrases: number; created_at: number | null; recorded: number; needed: number; most: number;
  model: boolean; on: boolean; downloading?: boolean;
}
interface Job { running: boolean; done_mb: number; total_mb: number; error: string | null }
type Reply = Partial<Status> & { ok?: boolean; error?: string; status?: Status; downloading?: boolean; job?: Job };

export function VoiceprintSettings({ core }: { core: CoreClient }) {
  const on = useCore(core, (s) => !!s.settings["voice.only_my_voice"]);
  const connected = useCore(core, (s) => s.connected);
  const [status, setStatus] = useState<Status | null>(null);
  const [setting, setSetting] = useState(false); // recording a new voiceprint
  const [busy, setBusy] = useState<"" | "preparing" | "recording" | "saving">("");
  const [message, setMessage] = useState<{ text: string; bad?: boolean } | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);

  const ask = (type: string, payload: Record<string, unknown> = {}) =>
    core.request<Reply>(type, payload).catch((e: Error) => ({ error: e.message } as Reply));

  const [job, setJob] = useState<Job | null>(null);
  const modelDone = useRef(false); // the "done" event can come before the answer to voiceprint.prepare

  useEffect(() => {
    if (!connected) return;
    ask("voiceprint.status").then((r) => {
      if (r.error) return;
      setStatus(r as Status);
      if ((r as Status).downloading) setBusy("preparing"); // a download started earlier is still going
    });
  }, [connected]);

  // The voice model downloads in the background (answered at once, so a slow line never hits the 120 s
  // limit on an answer): these events say how far it got, and when it is done.
  useEffect(() => core.onEvent((e) => {
    if (e.type !== "voiceprint.model") return;
    const p = e.payload as { job?: Job; status?: Status; done?: boolean; error?: string };
    if (p.job) setJob(p.job);
    if (p.status) setStatus(p.status);
    if (p.done) {
      modelDone.current = true;
      setBusy((b) => (b === "preparing" ? "" : b));
      if (p.error) setMessage({ text: p.error, bad: true });
    }
  }), [core]);

  const enrolled = !!status?.enrolled;
  const recorded = status?.recorded ?? 0;
  const needed = status?.needed ?? 5;
  const most = Math.min(status?.most ?? PHRASES.length, PHRASES.length);

  const start = async () => {
    setMessage(null);
    const r = await ask("voiceprint.reset");
    if (!r.error) setStatus(r as Status);
    setSetting(true);
    if (r.error || (r as Status).model) return;
    // The voice model comes first, while this says so: a phrase said during the download would not be heard.
    setBusy("preparing");
    modelDone.current = false;
    const p = await ask("voiceprint.prepare");
    if (p.job) setJob(p.job);
    if (p.status) setStatus(p.status);
    // Still downloading: the "voiceprint.model" event that says it's done ends "preparing".
    if (!p.downloading || p.status?.model || modelDone.current) setBusy("");
    if (p.error) { setBusy(""); setMessage({ text: p.error, bad: true }); }
  };

  const record = async () => {
    setBusy("recording");
    setMessage(null);
    modelDone.current = false;
    const r = await ask("voiceprint.record", { seconds: SECONDS });
    if (r.job) setJob(r.job);
    if (r.status) setStatus(r.status);
    setBusy(r.downloading && !modelDone.current ? "preparing" : "");
    setMessage(r.error ? { text: r.error, bad: true } : { text: "Got it." });
  };

  const save = async () => {
    setBusy("saving");
    const r = await ask("voiceprint.save");
    setBusy("");
    if (r.status) setStatus(r.status);
    if (r.error) {
      setMessage({ text: r.error, bad: true });
      return;
    }
    setSetting(false);
    setMessage({ text: "Voiceprint saved. Turn on “Only my voice” to use it." });
  };

  const cancel = async () => {
    const r = await ask("voiceprint.reset");
    if (!r.error) setStatus(r as Status);
    setSetting(false);
    setMessage(null);
  };

  const remove = async () => {
    setConfirmDelete(false);
    const r = await ask("voiceprint.delete");
    if (!r.error) setStatus(r as Status);
    setMessage(r.error ? { text: r.error, bad: true } : { text: "Voiceprint deleted." });
  };

  const phrase = PHRASES[Math.min(recorded, PHRASES.length - 1)];
  const modelReady = !!status?.model;
  return (
    <Group title="Only my voice" anchor="voiceprint.group"
      footer="Your voiceprint stays on this laptop. The listen shortcut and push to talk work for anyone.">
      <SettingSwitch label="Only my voice can wake Atlas" detail={enrolled ? "Other voices saying “Hey Atlas” are ignored" : "Set up your voiceprint first"}
        anchor="voiceprint.on" k="voice.only_my_voice"
        on={on && enrolled} disabled={!enrolled} onChange={(v) => saveSetting(core, "voice.only_my_voice", v)} />
      {!setting && (
        <div className="row srow" data-anchor="voiceprint.record">
          <span className="srow-text">
            <span className="srow-label">Voiceprint</span>
            <span className="small muted">
              {status === null ? "…" : enrolled
                ? `Saved${status.created_at ? ` ${new Date(status.created_at * 1000).toLocaleDateString()}` : ""}, from ${status.phrases} phrases`
                : "Not set up. Record it where you usually use Atlas, in your normal voice"}
            </span>
          </span>
          <span className="spacer" />
          {enrolled && !confirmDelete && (
            <button className="btn btn-quiet" aria-label="Delete voiceprint" onClick={() => setConfirmDelete(true)}>
              <Trash2 size={14} aria-hidden /> Delete
            </button>
          )}
          {enrolled && confirmDelete && (
            <>
              <button className="btn" autoFocus onClick={() => setConfirmDelete(false)}>Keep</button>
              <button className="btn btn-danger" onClick={remove}>Delete voiceprint</button>
            </>
          )}
          {!confirmDelete && (
            <button className="btn" disabled={!connected || status === null} onClick={start}>
              {enrolled ? "Record again" : "Set up"}
            </button>
          )}
        </div>
      )}
      {setting && (
        <>
          <Row vertical detail={`Phrase ${Math.min(recorded + 1, most)} of ${most}. Press Record, then say it the way you talk to Atlas.`}>
            <span className="phrase" aria-live="polite">“{phrase}”</span>
          </Row>
          <div className="row">
            <span className="small muted" aria-live="polite">
              {busy === "preparing"
                ? (job?.running && job.done_mb > 0
                  ? `Getting the voice model: ${Math.round(job.done_mb)} of ${Math.round(job.total_mb)} MB…`
                  : "Getting the voice model (about 28 MB)…")
                : `${recorded} recorded${recorded < needed ? `, ${needed - recorded} more needed` : ""}`}
            </span>
            <span className="spacer" />
            <button className="btn btn-quiet" disabled={!!busy} onClick={cancel}>Cancel</button>
            {recorded >= needed && (
              <button className="btn" disabled={!!busy} onClick={save}>{busy === "saving" ? "Saving…" : "Save voiceprint"}</button>
            )}
            {recorded < most && (
              <button className={`btn ${recorded < needed ? "btn-primary" : ""}`} disabled={!!busy || !connected || !modelReady}
                onClick={record}>
                <Mic size={14} aria-hidden /> {busy === "recording" ? `Listening for ${SECONDS} s…` : "Record"}
              </button>
            )}
          </div>
        </>
      )}
      {message && (
        <div className="row">
          <span className={`small ${message.bad ? "s-text-bad" : "muted"}`} role={message.bad ? "alert" : "status"}>{message.text}</span>
        </div>
      )}
    </Group>
  );
}

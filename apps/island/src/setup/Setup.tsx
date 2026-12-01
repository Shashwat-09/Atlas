/**
 * "Setting up Atlas": the first run of an installed copy (install.rs does the work and sends
 * "setup" events with a snapshot; this page only shows it). One job: get Atlas ready, and say
 * plainly what is happening, how far along it is, and what to do if it stops.
 *
 * In a plain browser, ?demo=running|failed|done shows a sample (for design checks).
 */
import { AlertCircle, CheckCircle2, Circle, Loader2 } from "lucide-react";
import { useEffect, useState } from "react";
import { Eyes, type Mood } from "../island/Eyes";
import { inTauri, invoke, listen } from "../lib/tauri";

type StepState = "pending" | "active" | "done" | "failed";
type Snapshot = {
  phase: "idle" | "running" | "done" | "failed";
  steps: { id: string; label: string; state: StepState }[];
  overall: number;
  detail: string;
  error: string | null;
  gpu: boolean;
  log: string;
  /** About how much setup downloads (install.rs download_gb), and the free space on that drive. */
  download_gb: number;
  free_gb: number | null;
};

/** What starts Atlas listening: the wake phrase the core ships with (core/buddy/config.py voice.wake_phrases). */
const WAKE_PHRASE = "Hey Atlas";

function sizeLine(s: Snapshot): string {
  const free = s.free_gb != null ? ` You have ${s.free_gb >= 10 ? Math.round(s.free_gb) : s.free_gb.toFixed(1)} GB free.` : "";
  return `This happens once and downloads about ${Math.round(s.download_gb || (s.gpu ? 5 : 2))} GB.${free}`;
}

const LABELS: [string, string][] = [
  ["python", "Python"],
  ["engine", "Atlas's engine"],
  ["models", "Voice and speech models"],
  ["start", "Starting Atlas"],
];

function demo(kind: string | null): Snapshot | null {
  if (!kind) return null;
  const states: Record<string, StepState[]> = {
    running: ["done", "done", "active", "pending"],
    failed: ["done", "done", "failed", "pending"],
    done: ["done", "done", "done", "done"],
  };
  const s = states[kind] ?? states.running;
  return {
    phase: kind === "failed" ? "failed" : kind === "done" ? "done" : "running",
    steps: LABELS.map(([id, label], i) => ({ id, label, state: s[i] })),
    overall: kind === "done" ? 1 : 0.71,
    detail: kind === "done" ? "Atlas is ready" : kind === "failed" ? "" : "Speech model: 412 of 1,620 MB",
    error: kind === "failed"
      ? "Atlas couldn't download its voice and speech models. Check the internet connection and try again.\nthe speech model didn't download: connection reset"
      : null,
    gpu: true,
    log: "C:\\Users\\you\\AppData\\Local\\AtlasData\\runtime\\setup.log",
    download_gb: 5,
    free_gb: 212.4,
  };
}

const EMPTY: Snapshot = {
  phase: "idle",
  steps: LABELS.map(([id, label]) => ({ id, label, state: "pending" })),
  overall: 0,
  detail: "",
  error: null,
  gpu: false,
  log: "",
  download_gb: 0,
  free_gb: null,
};

function StepIcon({ state }: { state: StepState }) {
  if (state === "done") return <CheckCircle2 size={18} className="su-ic su-ic-done" aria-hidden />;
  if (state === "active") return <Loader2 size={18} className="su-ic su-ic-active su-spin" aria-hidden />;
  if (state === "failed") return <AlertCircle size={18} className="su-ic su-ic-failed" aria-hidden />;
  return <Circle size={18} className="su-ic su-ic-pending" aria-hidden />;
}

const STATE_WORDS: Record<StepState, string> = { pending: "waiting", active: "in progress", done: "done", failed: "stopped" };

export function Setup() {
  const sample = inTauri ? null : demo(new URLSearchParams(location.search).get("demo"));
  const [snap, setSnap] = useState<Snapshot>(sample ?? EMPTY);

  useEffect(() => {
    if (!inTauri) return;
    let stop = () => {};
    listen<Snapshot>("setup", setSnap).then((u) => { stop = u; });
    invoke<Snapshot>("setup_status").then((s) => {
      if (!s) return;
      setSnap(s);
      if (s.phase === "idle") invoke("setup_start").catch(() => {});
    });
    return () => stop();
  }, []);

  const { phase } = snap;
  const mood: Mood = phase === "failed" ? "alert" : phase === "done" ? "happy" : "thinking";
  const pct = Math.round(snap.overall * 100);
  const [errHead, ...errRest] = (snap.error ?? "").split("\n");
  const knowsGpu = snap.steps[0].state !== "pending";

  return (
    <main className="su-window">
      <header className="su-head">
        <div className="su-eyes"><Eyes mood={mood} size={2.4} decorative /></div>
        <h1 className="su-title">{phase === "done" ? "Atlas is ready" : "Setting up Atlas"}</h1>
        <p className="su-sub">
          {phase === "done"
            ? `Atlas lives at the top of your screen. To talk to it, say “${WAKE_PHRASE}” (its wake phrase for now) or press Ctrl+Alt+Space.`
            : sizeLine(snap)}
        </p>
      </header>

      <ol className="su-steps" aria-label="Setup steps">
        {snap.steps.map((s) => (
          <li key={s.id} className={`su-step su-step-${s.state}`}>
            <StepIcon state={s.state} />
            <span className="su-step-label">{s.label}</span>
            <span className="visually-hidden">, {STATE_WORDS[s.state]}</span>
          </li>
        ))}
      </ol>

      {(phase === "running" || phase === "idle") && (
        <div className="su-progress">
          <div className="su-track" role="progressbar" aria-label="Setup progress" aria-valuemin={0} aria-valuemax={100}
            aria-valuenow={pct} aria-valuetext={snap.detail ? `${pct} percent, ${snap.detail}` : `${pct} percent`}>
            <span className="su-fill" style={{ width: `${Math.max(pct, phase === "running" ? 2 : 0)}%` }} />
          </div>
          <p className="su-detail" aria-live="polite">{snap.detail || (phase === "running" ? "Getting ready" : "\u00a0")}</p>
        </div>
      )}

      {phase === "failed" && (
        <div className="su-error" role="alert">
          <p className="su-error-head">{errHead}</p>
          {errRest.length > 0 && <p className="su-error-more">{errRest.join(" ")}</p>}
          {snap.log && <p className="su-error-more">Details are in {snap.log}</p>}
        </div>
      )}

      <footer className="su-foot">
        <p className="su-note">
          {knowsGpu
            ? snap.gpu
              ? "NVIDIA graphics found: speech runs on the graphics card."
              : "No NVIDIA graphics found: speech runs on the processor."
            : ""}
        </p>
        {phase === "failed" && (
          <button className="su-btn su-btn-primary" onClick={() => invoke("setup_start").catch(() => {})}>Try Again</button>
        )}
        {phase === "done" && (
          <button className="su-btn su-btn-primary" autoFocus onClick={() => invoke("setup_close").catch(() => {})}>Done</button>
        )}
      </footer>
    </main>
  );
}

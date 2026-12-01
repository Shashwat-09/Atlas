/** Settings > Voice: how Atlas sounds (natural voice or Windows, which voice, speed) and talking over it. */
import { useCore, type CoreClient } from "../lib/core";
import { Group, Row, SettingSwitch, useSettings } from "./controls";

/** Atlas speaks with a woman's voice: the women's voices come first, Alpha (Indian) at the top. */
const WOMEN: [string, string][] = [
  ["hf_alpha", "Alpha (Indian) · recommended"], ["hf_beta", "Beta (Indian)"],
  ["af_heart", "Heart (US)"], ["af_bella", "Bella (US)"], ["af_nicole", "Nicole (US, soft)"], ["af_sarah", "Sarah (US)"],
  ["af_aoede", "Aoede (US)"], ["af_kore", "Kore (US)"], ["af_jessica", "Jessica (US)"], ["af_nova", "Nova (US)"],
  ["af_river", "River (US)"], ["af_sky", "Sky (US)"], ["af_alloy", "Alloy (US)"],
  ["bf_emma", "Emma (UK)"], ["bf_isabella", "Isabella (UK)"], ["bf_alice", "Alice (UK)"], ["bf_lily", "Lily (UK)"],
];
const MEN_EN: [string, string][] = [
  ["am_michael", "Michael (US)"], ["am_fenrir", "Fenrir (US)"], ["am_puck", "Puck (US)"], ["bm_george", "George (UK)"],
];
const MEN_HI: [string, string][] = [["hm_omega", "Omega (Indian)"], ["hm_psi", "Psi (Indian)"]];
const DEFAULT_VOICE = "hf_alpha";

function VoiceSelect({ value, onChange, label, men }: {
  value: string; onChange: (v: string) => void; label: string; men: [string, string][];
}) {
  return (
    <select className="select" value={value} onChange={(e) => onChange(e.target.value)} aria-label={label}>
      <optgroup label="Women">
        {WOMEN.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
      </optgroup>
      <optgroup label="Men">
        {men.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
      </optgroup>
    </select>
  );
}
const SPEEDS: [number, string][] = [[0.8, "Slower"], [0.9, "A little slower"], [1, "Normal"], [1.1, "A little faster"], [1.25, "Faster"]];

export function VoiceOutput({ core }: { core: CoreClient }) {
  const { models, job } = useCore(core, (s) => ({ models: s.models, job: s.ttsJob }));
  const { settings, set } = useSettings(core);
  const natural = (settings["voice.tts_engine"] ?? "natural") !== "windows";
  const ready = !!models.tts;
  const downloading = !!(job?.running || models.tts_downloading);
  // Plays only when the button is pressed, in the voice picked next to it.
  const play = (lang: "en" | "hi", voice?: string) => core.request("voice.preview", voice ? { lang, voice } : { lang }).catch(() => {});
  const english = settings["voice.tts_voice"] ?? DEFAULT_VOICE;
  const hindi = settings["voice.tts_hindi_voice"] ?? DEFAULT_VOICE;
  const speed = Number(settings["voice.tts_speed"] ?? 1);
  return (
    <Group title="Atlas's voice" anchor="voice.output"
      footer={natural && ready
        ? "The natural voice runs on this laptop. Alpha, an Indian voice, is the clearest in English and Hinglish."
        : "Without the natural voice, a Windows voice speaks (Heera when installed)."}>
      <Row label="Voice" anchor="voice.engine-tts"
        detail={natural && !ready ? "The natural voice isn't downloaded yet, so Windows speaks for now" : "Natural sounds like a person; Windows is the old voice"}>
        <select className="select" value={natural ? "natural" : "windows"} onChange={(e) => set("voice.tts_engine", e.target.value)}
          aria-label="Voice">
          <option value="natural">Natural</option>
          <option value="windows">Windows</option>
        </select>
      </Row>
      {natural && !ready && (
        <Row label={downloading
          ? `Downloading the natural voice… ${Math.round(job?.done_mb ?? 0)} of ${Math.round(job?.total_mb ?? 330)} MB`
          : "Download the natural voice"} detail={downloading ? undefined : "About 330 MB, once"}
          error={!downloading && job?.error ? `Didn't download: ${job.error}` : undefined} anchor="voice.tts-download">
          <button className="btn" disabled={downloading} onClick={() => core.request("models.download_tts").catch(() => {})}>
            {downloading ? "Downloading…" : "Download"}
          </button>
        </Row>
      )}
      {natural && (
        <>
          <Row label="English voice" anchor="voice.english" className="two-controls">
            <VoiceSelect value={english} onChange={(v) => set("voice.tts_voice", v)} label="English voice" men={MEN_EN} />
            <button className="btn" onClick={() => play("en", english)} aria-label="Play a sample of the English voice">Play</button>
          </Row>
          <Row label="Hindi voice" detail="For answers in Hindi or Hinglish" anchor="voice.hindi" className="two-controls">
            <VoiceSelect value={hindi} onChange={(v) => set("voice.tts_hindi_voice", v)} label="Hindi and Hinglish voice"
              men={MEN_HI} />
            <button className="btn" onClick={() => play("hi", hindi)} aria-label="Play a sample of the Hindi and Hinglish voice">
              Play
            </button>
          </Row>
        </>
      )}
      <Row label="Speed" anchor="voice.speed">
        <select className="select" value={String(SPEEDS.reduce((a, b) => (Math.abs(b[0] - speed) < Math.abs(a[0] - speed) ? b : a))[0])}
          onChange={(e) => set("voice.tts_speed", Number(e.target.value))} aria-label="Speaking speed">
          {SPEEDS.map(([v, name]) => <option key={v} value={String(v)}>{name}</option>)}
        </select>
        {!natural && <button className="btn" onClick={() => play("en")} aria-label="Play a sample of the Windows voice">Play</button>}
      </Row>
      <SettingSwitch label="Stop when I talk over Atlas" detail="Talk while Atlas speaks: it stops and listens, no “Hey Atlas” needed"
        anchor="voice.barge" k="voice.barge_in" on={settings["voice.barge_in"] !== false} onChange={(v) => set("voice.barge_in", v)} />
    </Group>
  );
}

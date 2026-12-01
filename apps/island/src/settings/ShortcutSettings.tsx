/** Settings > Shortcuts: the listen shortcut, and Atlas's other keys shown as key caps. */
import { useState } from "react";
import { useCore, type CoreClient } from "../lib/core";
import { invoke, inTauri } from "../lib/tauri";
import { APP_ONLY_NOTE, Group, Row, saveSetting } from "./controls";

export const DEFAULT_LISTEN_SHORTCUT = "Ctrl+Alt+Space";

const CHOICES: { accel: string; note?: string }[] = [
  { accel: "Ctrl+Alt+Space" },
  { accel: "Ctrl+Shift+Space", note: "This replaces the command bar shortcut." },
  { accel: "Alt+Space", note: "This replaces the window menu key in other apps." },
  { accel: "Ctrl+Alt+L" },
];

/** "Ctrl+Alt+B" as key caps. */
export function Keys({ accel }: { accel: string }) {
  return (
    <span className="keys" aria-label={accel}>
      {accel.split("+").map((k, i) => <kbd key={i}>{k}</kbd>)}
    </span>
  );
}

export function ShortcutSettings({ core }: { core: CoreClient }) {
  const current: string = useCore(core, (s) => s.settings["voice.listen_shortcut"]) ?? DEFAULT_LISTEN_SHORTCUT;
  const [error, setError] = useState("");
  const choices = CHOICES.some((c) => c.accel === current) ? CHOICES : [...CHOICES, { accel: current }];
  const note = choices.find((c) => c.accel === current)?.note;

  const choose = async (accel: string) => {
    // Swap the key first: if Windows refuses it (another app holds it), keep the old one.
    try {
      await invoke("set_listen_shortcut", { accel });
    } catch (e) {
      setError(String(e));
      return;
    }
    setError(await saveSetting(core, "voice.listen_shortcut", accel));
  };

  const others: [string, string][] = [
    ...(current === "Ctrl+Shift+Space" ? [] : [["Ask by typing (command bar)", "Ctrl+Shift+Space"] as [string, string]]),
    ["Hold to talk", "Ctrl+Alt+B"],
    ["Hold to dictate into any app", "Ctrl+Alt+D"],
    ["Turn the microphone on or off", "Ctrl+Alt+M"],
    ["Open Atlas Chat", "Ctrl+Alt+C"],
  ];

  return (
    <>
      <Group title="Listen" anchor="shortcuts.listen">
        <Row label="Listen shortcut" detail={inTauri ? "Press to talk to Atlas, press again to send" : APP_ONLY_NOTE}
          anchor="shortcuts.listen-key" error={error || undefined}>
          <select className="select" value={current} disabled={!inTauri} onChange={(e) => choose(e.target.value)} aria-label="Listen shortcut">
            {choices.map((c) => <option key={c.accel} value={c.accel}>{c.accel}</option>)}
          </select>
        </Row>
        {note && !error && <p className="small muted note">{note}</p>}
      </Group>
      <Group title="Other keys" anchor="shortcuts.others">
        {others.map(([what, accel]) => (
          <Row key={accel} label={what}><Keys accel={accel} /></Row>
        ))}
      </Group>
    </>
  );
}

/** Clipboard settings: how long unstarred clips are kept. Shown in the Settings window. */
import { useCore, type CoreClient } from "../lib/core";
import { Group, Row, SaveError, saveSetting } from "./controls";

/** Keep times offered to the user, in minutes. The core default is 60. */
export const CLIP_KEEP_OPTIONS = [
  { minutes: 15, label: "15 min", phrase: "15 minutes" },
  { minutes: 60, label: "1 hour", phrase: "an hour" },
  { minutes: 60 * 24, label: "1 day", phrase: "a day" },
  { minutes: 60 * 24 * 7, label: "1 week", phrase: "a week" },
];

export const DEFAULT_CLIP_KEEP_MINUTES = 60;

/** "an hour", "a day"… for the hint at the top of the clipboard list. */
export function clipKeepPhrase(minutes: unknown): string {
  const m = Number(minutes) || DEFAULT_CLIP_KEEP_MINUTES;
  const known = CLIP_KEEP_OPTIONS.find((o) => o.minutes === m);
  if (known) return known.phrase;
  return m < 60 ? `${m} minutes` : `${Math.round(m / 60)} hours`;
}

export function ClipboardSettings({ core }: { core: CoreClient }) {
  const settings = useCore(core, (s) => s.settings);
  const value = Number(settings["clipboard.keep_minutes"]) || DEFAULT_CLIP_KEEP_MINUTES;
  // A value set some other way (not one of the four) still shows, rather than a blank menu.
  const options = CLIP_KEEP_OPTIONS.some((o) => o.minutes === value)
    ? CLIP_KEEP_OPTIONS
    : [...CLIP_KEEP_OPTIONS, { minutes: value, label: clipKeepPhrase(value), phrase: clipKeepPhrase(value) }];

  return (
    <Group title="Clipboard history" anchor="clipboard.history"
      footer="Copied text and images show in the notch's Clipboard tab. Passwords copied from password managers are skipped.">
      <Row label="Keep unstarred clips for" detail="Starred clips stay until you delete them" anchor="clipboard.keep">
        <select className="select" value={value} aria-label="Keep unstarred clips for"
          onChange={(e) => saveSetting(core, "clipboard.keep_minutes", Number(e.target.value))}>
          {options.map((o) => <option key={o.minutes} value={o.minutes}>{o.label}</option>)}
        </select>
      </Row>
      <SaveError k="clipboard.keep_minutes" />
    </Group>
  );
}

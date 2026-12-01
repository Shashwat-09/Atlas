/** Settings > Phone > Your screen on the phone (core/buddy/screenshare.py).
 * Viewing needs a signed-in phone (the phone gateway's session). Tapping, scrolling and typing from the
 * phone is a separate switch, off by default, that only the laptop can turn on (the core refuses it from a
 * phone session: api.LAPTOP_ONLY_SETTINGS). */
import { useCore, type CoreClient } from "../lib/core";
import { Group, Row, saveSetting, SettingSwitch } from "./controls";

export function ScreenShareSettings({ core }: { core: CoreClient }) {
  const allow = useCore(core, (s) => !!s.settings["screen.allow_input"]);
  const viewers = useCore(core, (s) => s.screen?.viewers ?? 0);
  return (
    <Group title="Your screen on the phone" anchor="phone.screen"
      footer="A signed-in phone can always watch; the notch says so the whole time. Taps never work while the laptop is locked.">
      <SettingSwitch label="Allow tapping and scrolling from the phone" anchor="phone.tapping" k="screen.allow_input"
        detail="Taps click, a long press right-clicks, and the phone can type and press keys"
        on={allow} onChange={(v) => saveSetting(core, "screen.allow_input", v)} />
      {viewers > 0 && (
        <Row label={viewers === 1 ? "A phone is viewing your screen now" : `${viewers} phones are viewing your screen now`}>
          <button className="btn" onClick={() => core.send("screen.stop")}>Stop</button>
        </Row>
      )}
    </Group>
  );
}

/** Small controls shared by the Settings pages: rows, groups, switches, and saving a setting with its error shown. */
import { Bot } from "lucide-react";
import { useSyncExternalStore, type ReactNode } from "react";
import { useCore, type CoreClient } from "../lib/core";
import { inTauri } from "../lib/tauri";

// ------------------------------------------------------------------ saving

/** The last error the core gave for each setting key ("" once a save works). Shared by every page. */
const saveErrors = new Map<string, string>();
const saveSubs = new Set<() => void>();
const subscribeErrors = (fn: () => void) => {
  saveSubs.add(fn);
  return () => { saveSubs.delete(fn); };
};

/** Saves a setting and waits for the core's answer. Resolves to "" when saved, else the reason it wasn't. */
export async function saveSetting(core: CoreClient, key: string, value: unknown): Promise<string> {
  let error = "";
  try {
    const r = await core.request<{ error?: string }>("settings.set", { key, value });
    error = r?.error ?? "";
  } catch (e) {
    error = (e as Error).message || "Atlas didn't answer";
  }
  if ((saveErrors.get(key) ?? "") !== error) {
    saveErrors.set(key, error);
    saveSubs.forEach((f) => f());
  }
  return error;
}

export function useSaveError(key: string | undefined): string {
  return useSyncExternalStore(subscribeErrors, () => (key ? saveErrors.get(key) ?? "" : ""));
}

/** The settings, and `set`, which saves through the core and remembers any error for that key. */
export const useSettings = (core: CoreClient) => {
  const settings = useCore(core, (s) => s.settings);
  const set = (key: string, value: unknown) => saveSetting(core, key, value);
  return { settings, set };
};

/** The core's answer when a setting couldn't be saved, under its row. */
export function SaveError({ k }: { k?: string }) {
  const error = useSaveError(k);
  if (!error) return null;
  return <p className="row-error small" role="alert">Not saved: {error}</p>;
}

// ------------------------------------------------------------------ rows and groups

/** One row of a group: label and optional detail on the left, the control on the right. `vertical` puts the
 *  control under the label at full width (text fields); `anchor` lets search scroll to it. */
export function Row({ label, detail, children, anchor, vertical, error, className }: {
  label?: ReactNode; detail?: ReactNode; children?: ReactNode; anchor?: string; vertical?: boolean; error?: string;
  className?: string;
}) {
  return (
    <div className={`row srow ${vertical ? "vertical" : ""} ${className ?? ""}`} data-anchor={anchor}>
      {(label || detail) && (
        <span className="srow-text">
          {label && <span className="srow-label">{label}</span>}
          {detail && <span className="small muted srow-detail">{detail}</span>}
        </span>
      )}
      {children && <span className="srow-controls">{children}</span>}
      {error && <p className="row-error small" role="alert">{error}</p>}
    </div>
  );
}

export function Toggle({ on, onChange, label, disabled }: { on: boolean; onChange: (v: boolean) => void; label: string; disabled?: boolean }) {
  return (
    <button type="button" role="switch" aria-checked={on} aria-label={label} disabled={disabled} className={`switch ${on ? "on" : ""}`}
      onClick={() => onChange(!on)}>
      <span className="knob" />
    </button>
  );
}

/** A switch row. `k` is the setting key, so a save the core refuses says why under the row. */
export function SettingSwitch({ label, detail, on, onChange, disabled, anchor, k }: {
  label: string; detail?: ReactNode; on: boolean; onChange: (v: boolean) => void; disabled?: boolean; anchor?: string; k?: string;
}) {
  const error = useSaveError(k);
  return (
    <Row label={label} detail={detail} anchor={anchor} error={error ? `Not saved: ${error}` : undefined}>
      <Toggle on={on} onChange={onChange} label={label} disabled={disabled} />
    </Row>
  );
}

export function ConnectRow({ name, detail, on, onToggle, disabled, anchor }: {
  name: string; detail: string; on: boolean; onToggle: (v: boolean) => void; disabled?: boolean; anchor?: string;
}) {
  return (
    <div className="row srow connect" data-anchor={anchor}>
      <Bot size={16} className="muted" aria-hidden />
      <span className="srow-text">
        <span className="srow-label">{name}</span>
        <span className="small muted srow-detail">{detail}</span>
      </span>
      <span className="srow-controls">
        <Toggle on={on} label={`Connect ${name}`} onChange={onToggle} disabled={disabled} />
      </span>
    </div>
  );
}

/** A titled group of rows: the grouped-list look of system settings. `badge` sits at the right of the title. */
export function Group({ title, footer, children, label, anchor, badge }: {
  title?: string; footer?: ReactNode; children: ReactNode; label?: string; anchor?: string; badge?: ReactNode;
}) {
  return (
    <section className="group" aria-label={label ?? title} data-anchor={anchor}>
      {(title || badge) && (
        <div className="group-head">
          {title && <h2 className="section-title">{title}</h2>}
          {badge}
        </div>
      )}
      <div className="inset">{children}</div>
      {footer && <p className="group-footer small muted">{footer}</p>}
    </section>
  );
}

/** A small status pill: Ready, Not set up, Signed in. */
export function Pill({ tone = "neutral", children }: { tone?: "ok" | "warn" | "bad" | "neutral" | "accent"; children: ReactNode }) {
  return <span className={`pill pill-${tone}`} role="status">{children}</span>;
}

/** For controls that need the Atlas app (Windows startup, shortcuts, Quit): disabled in a plain browser. */
export const appOnly = !inTauri;
export const APP_ONLY_NOTE = "Only in the Atlas app";

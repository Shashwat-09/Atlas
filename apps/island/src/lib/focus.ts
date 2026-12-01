import { invoke } from "./tauri";

/**
 * The notch window refuses keyboard focus so it never steals it; its text fields ask for it
 * while they're in use. Ordinary windows (the Office) and the phone must not: there the call
 * would pull the keyboard over to the notch.
 */
const inNotch = () => document.body.classList.contains("island-body");

export function setFocusable(focusable: boolean) {
  if (inNotch()) invoke("set_focusable", { focusable });
}

export function focusProps(onFocusChange?: (f: boolean) => void) {
  return {
    onFocus: () => {
      setFocusable(true);
      onFocusChange?.(true);
    },
    onBlur: () => {
      setFocusable(false);
      onFocusChange?.(false);
    },
  };
}

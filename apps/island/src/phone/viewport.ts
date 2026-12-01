/**
 * The keyboard and the visible screen. phone.html asks for interactive-widget=resizes-content (Chrome 108+ and
 * the TWA then shrink the layout for the keyboard); iOS Safari and installed iOS apps only shrink the visual
 * viewport, so its height and offset go into --vvh / --vvtop and the app is sized from those (100dvh before).
 *
 * "Typing" is a text field focused while the keyboard is up (the visible height dropped well below the tallest
 * seen in this orientation). The tab bar hides then, so the composer sits right on the keyboard.
 */
import { useEffect, useState } from "react";

const EDITABLE = "textarea, input:not([type=checkbox]):not([type=radio]):not([type=button]):not([type=submit]), [contenteditable=true]";

function editableFocused(): boolean {
  const el = document.activeElement;
  return !!el && el instanceof HTMLElement && el.matches(EDITABLE);
}

export function useViewport(): { typing: boolean } {
  const [typing, setTyping] = useState(false);
  useEffect(() => {
    const vv = window.visualViewport;
    const root = document.documentElement;
    // The tallest visible height per orientation: the keyboard is "up" when the view is well under it.
    const tallest: Record<string, number> = {};
    let frame = 0;
    const measure = () => {
      frame = 0;
      const h = vv ? vv.height : window.innerHeight;
      const top = vv ? vv.offsetTop : 0;
      const key = window.innerWidth > window.innerHeight ? "wide" : "tall";
      // innerHeight shrinks too where the keyboard resizes the layout, so the larger of both is the full height.
      tallest[key] = Math.max(tallest[key] ?? 0, h, editableFocused() ? 0 : window.innerHeight);
      root.style.setProperty("--vvh", `${Math.round(h)}px`);
      root.style.setProperty("--vvtop", `${Math.round(top)}px`);
      const keyboard = tallest[key] - h > 120;
      setTyping(editableFocused() && (keyboard || !vv));
      // iOS pans the whole page to show the field; the app is already sized to what is visible.
      if (top === 0 && window.scrollY !== 0 && keyboard) window.scrollTo(0, 0);
    };
    const later = () => {
      if (!frame) frame = requestAnimationFrame(measure);
    };
    measure();
    vv?.addEventListener("resize", later);
    vv?.addEventListener("scroll", later);
    window.addEventListener("resize", later);
    window.addEventListener("orientationchange", later);
    // Focus moves before the keyboard animates; measure again once it has settled.
    const onFocus = () => {
      later();
      window.setTimeout(later, 300);
    };
    document.addEventListener("focusin", onFocus);
    document.addEventListener("focusout", onFocus);
    return () => {
      if (frame) cancelAnimationFrame(frame);
      vv?.removeEventListener("resize", later);
      vv?.removeEventListener("scroll", later);
      window.removeEventListener("resize", later);
      window.removeEventListener("orientationchange", later);
      document.removeEventListener("focusin", onFocus);
      document.removeEventListener("focusout", onFocus);
    };
  }, []);
  return { typing };
}

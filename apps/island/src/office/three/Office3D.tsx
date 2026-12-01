/**
 * The 3D building in React. Loaded on demand (three.js is large), so the phone's list and the
 * notch never pay for it. Like the pixel office, it only shows: everything in it can also be
 * reached from the lists beside it, so the canvas is hidden from screen readers.
 */
import { useEffect, useRef, useState } from "react";
import type { Actor } from "../cast";
import { Engine, type Quality, type View } from "./engine";

function useMedia(query: string): boolean {
  const [on, setOn] = useState(() => matchMedia(query).matches);
  useEffect(() => {
    const m = matchMedia(query);
    const f = () => setOn(m.matches);
    f();
    m.addEventListener("change", f);
    return () => m.removeEventListener("change", f);
  }, [query]);
  return on;
}

/** Phones and small, slow machines start in low quality; the engine also drops to it if frames are slow. */
export function startQuality(touch: boolean): Quality {
  if (touch) return "low";
  const coarse = matchMedia("(pointer: coarse)").matches && Math.min(screen.width, screen.height) < 820;
  const cores = navigator.hardwareConcurrency ?? 8;
  return coarse || cores <= 4 ? "low" : "high";
}

export default function Office3D({ cast, selected, onPick, view, walk, viewKey, board, touch, onFail }: {
  cast: Actor[];
  selected: string | null;
  onPick: (id: string) => void;
  view: View;
  /** Who the camera follows in Walk in; null for the overview or a room. */
  walk: string | null;
  /** Changes on every tab press, so pressing the same tab again flies back. */
  viewKey: number;
  board: { big: string; small: string };
  touch: boolean;
  /** No WebGL here: the caller shows the pixel office instead. */
  onFail: () => void;
}) {
  const host = useRef<HTMLDivElement>(null);
  const tags = useRef<HTMLDivElement>(null);
  const engine = useRef<Engine | null>(null);
  const dark = useMedia("(prefers-color-scheme: dark)");
  const reduced = useMedia("(prefers-reduced-motion: reduce)");
  const pick = useRef(onPick);
  pick.current = onPick;

  useEffect(() => {
    let e: Engine;
    try {
      e = new Engine(host.current!, tags.current!, {
        quality: startQuality(touch), theme: dark ? "night" : "day", reduced, onPick: (id) => pick.current(id),
      });
    } catch {
      onFail();
      return;
    }
    engine.current = e;
    return () => {
      engine.current = null;
      e.dispose();
    };
    // The engine is made once; later changes go through the effects below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => { engine.current?.setCast(cast); }, [cast]);
  useEffect(() => { engine.current?.setSelected(selected); }, [selected]);
  useEffect(() => { engine.current?.setTheme(dark ? "night" : "day"); }, [dark]);
  useEffect(() => { engine.current?.setReduced(reduced); }, [reduced]);
  useEffect(() => { engine.current?.setBoard(board.big, board.small); }, [board.big, board.small]);
  useEffect(() => {
    const e = engine.current;
    if (!e) return;
    if (walk) e.walk(walk === "atlas" ? "__atlas" : walk);
    else e.show(view);
  }, [view, walk, viewKey]);

  return (
    <div className="of3" aria-hidden>
      <div ref={host} className="of3-host" />
      <div ref={tags} className="of3-tags" />
    </div>
  );
}

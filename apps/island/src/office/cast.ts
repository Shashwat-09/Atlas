/**
 * Who is in the CODIFY LABS. building and where they go, from the real session states:
 * working at a desk, needs you in the boardroom, free in the lounge, coffee bar or game room,
 * done out of the door. The activity feed uses the same rules, so what it says matches what you see.
 */
import type { Helper } from "../lib/core";
import { deskName, helperName, nowLine, onScreen, stepOf, type Desk, type DeskState, type Floor } from "./desks";
import { hash } from "./three/look";

export type Place = "desk" | "boardroom" | "lounge" | "kitchen" | "games" | "out";

export interface Actor {
  id: string;
  kind: "main" | "helper";
  /** The session a helper works for. */
  parent?: string;
  name: string;
  agent: string;
  state: DeskState;
  place: Place;
  /** What the monitor shows while at a desk. */
  screen: ReturnType<typeof onScreen> | ReturnType<typeof stepOf>;
  /** The question, for the bubble over a person who needs you. */
  ask?: string;
  /** Changes whenever the session sends something; picks which free-time room. */
  beat: number;
}

const FREE: Place[] = ["lounge", "kitchen", "games"];

/** Where a free person goes. Tied to their last real event, so it changes only when something happened. */
export function freePlace(id: string, lastEventAt: number): Place {
  return FREE[hash(`${id}:${Math.floor(lastEventAt)}`) % FREE.length];
}

export function placeFor(state: DeskState, id: string, lastEventAt: number): Place {
  switch (state) {
    case "working": case "helping": case "quiet": return "desk";
    case "waiting": return "boardroom";
    case "done": return "out";
    default: return freePlace(id, lastEventAt);
  }
}

export const PLACE_WORDS: Record<Place, string> = {
  desk: "their desk", boardroom: "the boardroom", lounge: "the lounge", kitchen: "the coffee bar", games: "the game room", out: "home",
};

function helperActor(d: Desk, h: Helper): Actor {
  const state: DeskState = h.status === "waiting" ? "waiting" : h.status === "done" ? "done" : "working";
  const ask = d.asks.find((p) => p.agent_id === h.id);
  return {
    id: `${d.a.id}/${h.id}`, kind: "helper", parent: d.a.id, name: helperName(h), agent: d.a.agent, state,
    place: state === "waiting" ? "boardroom" : state === "done" ? "out" : "desk",
    screen: state === "working" ? stepOf(h.tool) : state === "waiting" ? "wait" : "done",
    ask: ask?.summary ?? (state === "waiting" ? "Needs you" : undefined), beat: h.last_event_at,
  };
}

/** Everyone on the floor, in seating order, then their helpers. */
export function castOf(floor: Floor): Actor[] {
  const out: Actor[] = [];
  for (const d of floor.desks) {
    out.push({
      id: d.a.id, kind: "main", name: deskName(d), agent: d.a.agent, state: d.state,
      place: placeFor(d.state, d.a.id, d.a.last_event_at), screen: onScreen(d),
      ask: d.state === "waiting" ? nowLine(d) : undefined, beat: d.a.last_event_at,
    });
  }
  for (const d of floor.desks) for (const h of d.helpers) out.push(helperActor(d, h));
  return out;
}

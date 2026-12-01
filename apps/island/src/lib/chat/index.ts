/** Chat parts shared by the desktop chat window (src/chat) and the phone's Atlas tab. */
import { useRef, useSyncExternalStore } from "react";
import type { ChatState, ChatStore } from "./store";

export { Markdown, parseBlocks, plainText, renderInline, type MarkdownProps } from "./markdown";
export {
  ChatStore, NEW_KEY, clockTime, dayGroup, fromStored, groupConvs, joinPartial, RESEARCH_PHASES, shortWhen, stepWords,
  tierLabel, type ChatMsg, type ChatState, type ConvItem, type DayGroup, type MsgStatus, type ResearchInfo,
  type ResearchJob, type ResearchPhase, type Thread as ThreadData,
} from "./store";
export { ConfirmInline, ResearchCard, SourceList, Thread, type ThreadActions, type ThreadProps } from "./Thread";
export { Composer, EXAMPLES, type ComposerHandle, type ComposerProps } from "./Composer";
export { EmptyState } from "./EmptyState";

/** Subscribe to a slice of the chat store (re-renders only when the slice changes by identity). */
export function useChat<T>(store: ChatStore, select: (s: ChatState) => T): T {
  const cache = useRef<{ state: ChatState; value: T } | null>(null);
  const get = () => {
    const s = store.get();
    if (cache.current && cache.current.state === s) return cache.current.value;
    const value = select(s);
    if (cache.current && Object.is(cache.current.value, value)) {
      cache.current = { state: s, value: cache.current.value };
      return cache.current.value;
    }
    cache.current = { state: s, value };
    return value;
  };
  return useSyncExternalStore(store.subscribe, get);
}

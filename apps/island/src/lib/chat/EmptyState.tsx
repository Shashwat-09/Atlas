/** An empty conversation: large eyes, "What can I do for you?" and example requests as chips (generative-ai.md:
 * offer examples so people know what they can ask). */
import { Eyes, type Mood } from "../../island/Eyes";
import { EXAMPLES } from "./Composer";
import "../../styles/chat-thread.css";

export function EmptyState({ onPick, mood = "idle", examples = EXAMPLES, title = "What can I do for you?" }: {
  onPick: (text: string) => void; mood?: Mood; examples?: string[]; title?: string;
}) {
  return (
    <div className="chat-empty">
      <div className="chat-empty-eyes"><Eyes mood={mood} size={3} decorative /></div>
      <h1 className="chat-empty-title">{title}</h1>
      <ul className="chat-chips" aria-label="Examples">
        {examples.map((x) => (
          <li key={x}><button type="button" className="chat-chip" onClick={() => onPick(x)}>{x}</button></li>
        ))}
      </ul>
    </div>
  );
}

/** Every Settings page, in its sidebar group, and every row search can find: page › group › row, with the anchor
 *  (data-anchor in the page) that search scrolls to and highlights. A row hidden in some states (a button shown
 *  only while signed out, say) falls back to its group's anchor, then to the page. */
import {
  AppWindow, BookOpen, Brain, Clipboard, Fingerprint, History, Info, Keyboard, Link2, type LucideIcon, Mic,
  MonitorSmartphone, PanelTop, Settings, ShieldCheck, Smartphone,
} from "lucide-react";
import type { ComponentType } from "react";
import type { CoreClient } from "../lib/core";
import { AboutPage } from "./AboutSettings";
import { AppsPage } from "./AppsSettings";
import { BrainPage } from "./BrainSettings";
import { HistoryPage } from "./History";
import { RemoteSettings } from "./RemoteSettings";
import {
  ClipboardPage, ConnectionsPage, GeneralPage, MemoryPage, NotchPage, PhonePage, PrivacyPage, ShortcutsPage, VoicePage,
  VoiceprintPage,
} from "./sections";

export type PageId =
  | "brain" | "voice" | "voiceprint" | "apps" | "memory" | "clipboard" | "phone" | "remote" | "general" | "notch"
  | "privacy" | "connections" | "shortcuts" | "about" | "history";

export interface PageDef {
  id: PageId;
  label: string;
  /** One line under the title. */
  subtitle: string;
  icon: LucideIcon;
  Page: ComponentType<{ core: CoreClient }>;
}

export const GROUPS: { title: string; pages: PageDef[] }[] = [
  {
    title: "Assistant",
    pages: [
      { id: "brain", label: "Brain", icon: Brain, Page: BrainPage, subtitle: "Who answers your requests, and the backups when they can't." },
      { id: "voice", label: "Voice", icon: Mic, Page: VoicePage, subtitle: "How Atlas wakes, listens and speaks." },
      { id: "voiceprint", label: "Only my voice", icon: Fingerprint, Page: VoiceprintPage, subtitle: "Let only your voice wake Atlas." },
    ],
  },
  {
    title: "Everyday",
    pages: [
      { id: "apps", label: "Apps and sites", icon: AppWindow, Page: AppsPage, subtitle: "Your own names for apps and sites, like “my editor”." },
      { id: "memory", label: "Memory and routines", icon: BookOpen, Page: MemoryPage, subtitle: "What Atlas remembers, and commands it runs together." },
      { id: "clipboard", label: "Clipboard", icon: Clipboard, Page: ClipboardPage, subtitle: "How long copied things stay in the notch." },
    ],
  },
  {
    title: "Devices",
    pages: [
      { id: "phone", label: "Phone", icon: Smartphone, Page: PhonePage, subtitle: "Use Atlas from your phone, on any network." },
      { id: "remote", label: "Remote control", icon: MonitorSmartphone, Page: RemoteSettings, subtitle: "See and control this laptop from anywhere." },
    ],
  },
  {
    title: "Atlas",
    pages: [
      { id: "general", label: "General", icon: Settings, Page: GeneralPage, subtitle: "Status, chimes and starting with Windows." },
      { id: "notch", label: "Notch", icon: PanelTop, Page: NotchPage, subtitle: "How the notch opens and what it shows while you work." },
      { id: "privacy", label: "Privacy", icon: ShieldCheck, Page: PrivacyPage, subtitle: "What Atlas may do without asking you first." },
      { id: "connections", label: "Connections", icon: Link2, Page: ConnectionsPage, subtitle: "Coding agents that report to the notch." },
      { id: "shortcuts", label: "Shortcuts", icon: Keyboard, Page: ShortcutsPage, subtitle: "Keys for talking to Atlas." },
      { id: "about", label: "About", icon: Info, Page: AboutPage, subtitle: "Version and where Atlas keeps its data." },
    ],
  },
  {
    title: "Activity",
    pages: [
      { id: "history", label: "History", icon: History, Page: HistoryPage, subtitle: "What you asked, what Atlas did, and what it got wrong." },
    ],
  },
];

export const PAGES: PageDef[] = GROUPS.flatMap((g) => g.pages);
export const pageById = (id: string) => PAGES.find((p) => p.id === id);

/** Old page ids and deep links from before the regroup, to where they live now: [page, anchor]. */
export const MOVED: Record<string, [PageId, string]> = {
  "free-ai": ["brain", "brain.backups"],
  backups: ["brain", "brain.backups"],
  claude: ["brain", "brain.claude"],
  aliases: ["apps", "apps.names"],
};

export interface SearchRow {
  page: PageId;
  group: string;
  label: string;
  anchor: string;
  /** The group's anchor, used when the row itself isn't on screen in this state. */
  groupAnchor?: string;
  /** Other words people might search for. */
  words?: string;
}

// [page, group, group anchor, [[row label, anchor, extra words], ...]]
type Spec = [PageId, string, string, [string, string, string?][]];

const SPEC: Spec[] = [
  ["brain", "Who answers", "brain.who", [
    ["Normal requests", "brain.normal", "brain chat questions search research chatgpt antigravity"],
    ["Code", "brain.code", "coding programming"],
  ]],
  ["brain", "ChatGPT", "brain.chatgpt", [
    ["ChatGPT status and sign-in", "brain.chatgpt-status", "codex openai sign in restart limit"],
    ["ChatGPT model", "brain.chatgpt-model", "gpt"],
    ["ChatGPT thinking", "brain.chatgpt-thinking", "effort reasoning"],
  ]],
  ["brain", "Antigravity", "brain.antigravity", [
    ["Antigravity status", "brain.antigravity-status", "gemini restart"],
    ["Antigravity model", "brain.antigravity-model", "gemini"],
    ["Antigravity thinking", "brain.antigravity-thinking", "effort"],
  ]],
  ["brain", "Claude", "brain.claude", [
    ["Use Claude", "brain.claude-use", "anthropic claude code plan"],
    ["Claude only when I name it", "brain.claude-named", "ask claude"],
  ]],
  ["brain", "Backups", "brain.backups", [
    ["Backups (free AI)", "brain.backups", "free ai groq gemini openrouter api key order"],
    ["Add a backup", "brain.add-backup", "free ai key"],
  ]],
  ["brain", "Offline AI", "brain.offline", [
    ["Offline AI (Ollama)", "brain.ollama", "ollama local no internet gpu"],
    ["Use the offline AI", "brain.offline-use", "ollama"],
  ]],
  ["brain", "Building", "brain.building", [
    ["Coding agent", "brain.agent", "build features projects"],
    ["New projects folder", "brain.projects", "folder directory"],
  ]],
  ["voice", "Wake word", "voice.wake", [["Also wake on just “Atlas”", "voice.single", "hey atlas wake word"]]],
  ["voice", "Listening and speaking", "voice.listening", [
    ["Read answers aloud", "voice.speak", "speak replies"],
    ["Keep listening after an answer", "voice.followup", "follow up"],
    ["Translate speech to English", "voice.translate", "hindi"],
  ]],
  ["voice", "Atlas's voice", "voice.output", [
    ["Voice (natural or Windows)", "voice.engine-tts", "tts text to speech"],
    ["English voice", "voice.english", "tts alpha sample"],
    ["Hindi voice", "voice.hindi", "hinglish tts"],
    ["Speaking speed", "voice.speed", "rate faster slower"],
    ["Stop when I talk over Atlas", "voice.barge", "barge in interrupt"],
  ]],
  ["voice", "Speech to text", "voice.stt", [
    ["Speech to text engine", "voice.engine", "stt groq whisper"],
    ["On-laptop speech model", "voice.model", "whisper best fast"],
    ["Language", "voice.language", "hinglish hindi"],
    ["Names to know", "voice.names", "contacts spelling"],
  ]],
  ["voiceprint", "Only my voice", "voiceprint.group", [
    ["Only my voice can wake Atlas", "voiceprint.on", "speaker voiceprint"],
    ["Voiceprint", "voiceprint.record", "record set up delete"],
  ]],
  ["apps", "Your names", "apps.names", [
    ["Names for apps and sites", "apps.names", "alias aliases open app website shortcut name"],
    ["Add a name", "apps.add", "alias"],
  ]],
  ["apps", "Try a name", "apps.try", [["Test what “open …” opens", "apps.try-field", "test resolve"]]],
  ["memory", "Things Atlas remembers", "memory.facts", [["Things Atlas remembers", "memory.facts", "facts forget memory"]]],
  ["memory", "Suggestions", "memory.suggest-group", [["Suggest things to remember", "memory.suggest", "memory"]]],
  ["memory", "Routines", "memory.routines", [
    ["Routines", "memory.routines", "schedule work mode"],
    ["New routine", "memory.add-routine", "add routine"],
  ]],
  ["clipboard", "Clipboard history", "clipboard.history", [["Keep unstarred clips for", "clipboard.keep", "clips copy paste"]]],
  ["phone", "Phone link", "phone.link", [["Phone link", "phone.link", "tailscale funnel qr url android iphone"]]],
  ["phone", "Phone password", "phone.password", [["Phone password", "phone.password", "passcode pin"]]],
  ["phone", "Phones", "phone.devices", [["Signed-in phones", "phone.devices", "sign out devices"]]],
  ["phone", "Your screen on the phone", "phone.screen", [["Allow tapping and scrolling from the phone", "phone.tapping", "screen share control"]]],
  ["remote", "Chrome Remote Desktop", "remote.crd", [["Chrome Remote Desktop", "remote.setup", "crd remote access pin"]]],
  ["remote", "Keep it reachable", "remote.sleep", [
    ["Sleep when plugged in", "remote.sleep-ac", "power"],
    ["Sleep on battery", "remote.sleep-dc", "power"],
  ]],
  ["general", "Status", "general.status", [
    ["Atlas status", "general.atlas", "running connected"],
    ["Voice status", "general.voice", "microphone mic"],
  ]],
  ["general", "App", "general.app", [
    ["Chimes", "general.chimes", "sounds"],
    ["Start Atlas when Windows starts", "general.autostart", "startup autostart login"],
    ["Quit Atlas", "general.quit", "exit close"],
  ]],
  ["notch", "Opening", "notch.opening", [
    ["Open the notch", "notch.open", "hover rest click"],
    ["Rest time", "notch.delay", "hover delay"],
  ]],
  ["notch", "While you work", "notch.live", [["Live activity and agent dots", "notch.dots", "red dots music timers"]]],
  ["privacy", "Pictures", "privacy.vision", [["Private vision", "privacy.private-vision", "camera screen images"]]],
  ["privacy", "Permissions", "privacy.permissions", [["Ask before typing and key presses", "privacy.typing", "confirm approve"]]],
  ["privacy", "Agent approvals", "privacy.approvals", [["Wait for an approval", "privacy.wait", "timeout"]]],
  ["connections", "Coding agents", "connections.agents", [
    ["Claude Code", "connections.claude", "hooks"],
    ["Codex", "connections.codex", "hooks"],
    ["Antigravity", "connections.antigravity", "hooks"],
    ["Ask before Antigravity runs a command", "connections.agy-approvals", "approvals terminal"],
  ]],
  ["connections", "Extras for Claude Code", "connections.extras", [
    ["Atlas tools in Claude Code", "connections.mcp", "mcp"],
    ["Plan usage", "connections.statusline", "status line limits"],
  ]],
  ["shortcuts", "Listen", "shortcuts.listen", [["Listen shortcut", "shortcuts.listen-key", "hotkey keyboard"]]],
  ["shortcuts", "Other keys", "shortcuts.others", [["Other shortcuts", "shortcuts.others", "push to talk dictate mute"]]],
  ["about", "This copy", "about.copy", [
    ["Version", "about.version", "update"],
    ["Data folder", "about.data", "files log database"],
  ]],
  ["history", "History", "history.view", [["Conversations, actions and corrections", "history.view", "log clear"]]],
];

export const SEARCH_ROWS: SearchRow[] = SPEC.flatMap(([page, group, groupAnchor, rows]) =>
  rows.map(([label, anchor, words]) => ({ page, group, label, anchor, groupAnchor, words })));

const norm = (s: string) => s.toLowerCase().normalize("NFKD").replace(/[“”"'’]/g, "").replace(/\s+/g, " ").trim();

/** Rows matching every word typed, best first: label matches before group, page or extra words. */
export function searchRows(q: string, limit = 12): SearchRow[] {
  const words = norm(q).split(" ").filter(Boolean);
  if (!words.length) return [];
  const scored: [number, SearchRow][] = [];
  for (const r of SEARCH_ROWS) {
    const label = norm(r.label);
    const page = norm(pageById(r.page)?.label ?? "");
    const hay = `${label} ${norm(r.group)} ${page} ${norm(r.words ?? "")}`;
    if (!words.every((w) => hay.includes(w))) continue;
    const score = words.reduce((n, w) => n + (label.startsWith(w) ? 4 : label.includes(w) ? 3 : page.includes(w) ? 2 : 1), 0);
    scored.push([score, r]);
  }
  return scored.sort((a, b) => b[0] - a[0]).slice(0, limit).map(([, r]) => r);
}

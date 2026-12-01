# Atlas UI design: chat window, Settings, phone (Dec 2026)

Written with Apple's Human Interface Guidelines as the reference (apple-design skill), translated to Tauri 2 + React
on Windows. The owner's taste rules everything: **solid surfaces, no Liquid Glass or blur anywhere**, the black notch,
periwinkle for Atlas, CODIFY LABS orange `#ec6636` only for the brand mark.

## The idea

Atlas is one person's JARVIS: it hears, acts on the laptop, researches and remembers. Its face is the notch: a black
pill with two periwinkle eyes. **The signature is the eyes.** They appear wherever Atlas speaks (the chat window's
answers, the phone header, Settings' sidebar mark) and they do the same things everywhere: rest, scan while thinking,
glance when something needs you. Everything else stays quiet and system-like, so the eyes carry the personality.
Familiar components carry navigation and controls (sidebar, tab bar, text field, segmented control); identity lives in
the eyes, the accent and a few moments (`branding.md`).

## Tokens

Desktop windows (chat, Settings) follow the system light/dark appearance (`dark-mode.md`), like Windows' own settings.
The phone app is dark only, like the notch and the Android shell (all black). That is a deliberate brand choice: the
phone is Atlas's remote control, and a black, eye-led screen reads as Atlas at a glance.

| Role | Dark | Light | Notes |
|---|---|---|---|
| Window background | `#1c1c1e` | `#f5f5f7` | content area |
| Sidebar | `#161618` | `#ebebee` | |
| Surface (groups, composer, cards) | `#2c2c2e` | `#ffffff` | hairline ring `rgba(255,255,255,.09)` / `rgba(0,0,0,.1)` |
| Surface 2 (hover, selected row) | `#3a3a3c` | `#e5e5ea` | selection is a neutral raised fill, not an accent slab |
| Text | `#ffffff` | `#1d1d1f` | |
| Secondary text | `rgba(255,255,255,.62)` 6.2:1 on #2c2c2e | `rgba(0,0,0,.62)` 6.4:1 on #fff | |
| Accent (Atlas) | `#8b9cff` 6.0:1 on #2c2c2e | `#4554c9` 6.6:1 on #fff | eyes, primary buttons, the user's bubble, selected nav icon and text |
| Text on accent | `#0b0d1a` 7.6:1 | `#ffffff` 6.6:1 | |
| Status | ok `#30d158` / warn `#ff9f0a` / bad `#ff6961` | `#1f7a35` / `#a84b00` / `#c4001a` | status only |
| Agent dots (notch) | `#ff453a` on `#000` | (notch is always black) | the owner asked for red |
| Brand | `#ec6636` | `#ec6636` | the CODIFY LABS. dot in About only |

Phone (dark only): background `#000`, surface `#141416`, surface 2 `#1c1c1e`, raised `#2c2c2e`, tab bar `#0e0e10`
(opaque), text `#fff`, secondary `rgba(255,255,255,.64)`, accent `#8b9cff`.

Type: Segoe UI Variable (Windows' system face) for everything; Display cut for titles; Cascadia for code.
Desktop body 13 px (Settings rows), chat reading text 14 px / 1.55, titles 20-22 px semibold. Phone body 17 px
(`-apple-system-body` on iOS, 16-17 px elsewhere). Nothing under 11 px.

Motion: one moment, the eyes. Everything else is a 120-180 ms fade or slide; reduced motion turns it off.

## Chat window ("Atlas", 1000x720, min 560x480)

```
regular width (>= 760 px)
+----------------+--------------------------------------------+
| (eyes) Atlas + |  Best phones under 30000          ...      |
| [ Search    ]  |--------------------------------------------|
| Today          |                       [ user, accent  ]    |
|  Best phones.. |  (eyes) answer text in markdown, tables,   |
|  Play Kesariya |         lists, code; [1] [2] citations     |
| Yesterday      |         Sources  1 site  2 site            |
|  ...           |         ChatGPT · 12:41  Copy  Read  Retry |
|                |  +-- Research: electric scooters --------+ |
|                |  | Planning > Searching > Reading > Writing| |
|                |  +----------------------------------------+ |
|                |--------------------------------------------|
|                | [ Ask Atlas...                 ] Research (mic) (send) |
+----------------+--------------------------------------------+
compact width (< 760 px): the sidebar collapses behind a button in the title row.
```

- **Sidebar**: New chat (pencil, Ctrl+N), search (Ctrl+F) over titles and text, conversations grouped Today /
  Yesterday / Previous 7 days / Older, each with title, time and a small research badge. Right-click: Rename, Delete.
  At most two levels (`sidebars.md`), nothing critical at the bottom.
- **Thread**: the user's messages right-aligned on an accent bubble; Atlas's answers left-aligned as plain text beside
  small eyes (no bubble: long answers read like a document). Markdown rendered safely (no raw HTML). Links open only
  through the core (`source.open`). A line under each answer: the brain that answered (ChatGPT, Antigravity, On this
  laptop, Claude: `generative-ai.md › Transparency`), the time, then Copy, Read aloud, Retry (`› Outputs`).
- **While Atlas works**: the eyes scan, and a specific step line says what is happening ("Searching the web for best
  phones under 30000", "Opening Spotify"), not "Thinking..." (`generative-ai.md › Outputs`). Text streams in. Stop
  replaces Send.
- **Research**: a card in the thread: topic, the four phases with the current one highlighted and its detail, time
  so far, Stop. When done it becomes the report (summary first) with numbered sources and "Open file".
- **Empty state**: large eyes, "What can I do for you?", and four example requests as chips (`› Inputs`: offer
  examples): "Research the best laptops under 80,000", "Open Spotify and play Kesariya", "What's on today?",
  "Summarise the PDF in my Downloads".
- **Composer**: an auto-growing field (Enter sends, Shift+Enter new line), a Research toggle, a mic (push to talk),
  Send. Approval cards (`confirm.request`) for chat requests show inline above the composer too.
- **Opens from**: the notch panel header (chat icon), "Continue in chat" on a notch answer, Ctrl+Alt+C, the tray
  menu, and voice ("open chat", "chat kholo"). Esc does not close it; it is a normal window (`windows.md`).

## Settings (920x680, min 720x480)

- **Sidebar**: the eyes mark, "Atlas", status (green Running / amber Connecting). A search field that finds any
  setting (page › group › row) and scrolls to it. Groups with short headers:
  - Assistant: Brain (who answers, ChatGPT, Antigravity, Claude only when named, backups), Voice, Only my voice
  - Everyday: Apps and sites (spoken names → apps or sites, with Test), Memory and routines, Clipboard
  - Devices: Phone, Remote control
  - Atlas: General, Notch (open on rest / only on click, rest delay, agent dots), Privacy, Connections, Shortcuts, About
  - Activity: History
- **Selection**: neutral raised fill with the icon and label in accent. Icons are one monochrome line set, accent
  when selected (no rainbow squares).
- **Pages**: title + one-line subtitle; groups with 13 px semibold titles; rows at least 44 px: label, optional
  detail, trailing control; long help behind "Learn more", footers at most two lines; content column centred, max
  680 px. Sentence case for every button. Saving shows errors inline and never wipes what was typed.
- **About**: version, data folder, and the CODIFY LABS. wordmark with the orange dot: the only orange in Settings.

## Phone (dark only)

- Tab bar (opaque, always visible except while typing): **Atlas** (chat), **Agents**, **Notes**, **Clipboard**,
  **Laptop**. Single-word labels, filled icons (`tab-bars.md`).
- **Atlas tab**: the same thread as the desktop chat (shared components), history loaded from the laptop, streaming
  text, research cards, sources with 44 px rows, a conversation switcher sheet, an auto-growing composer with mic,
  messages that show Sending / Not sent · Retry when offline.
- Keyboard and safe areas: `interactive-widget=resizes-content`, `100dvh` with a visual-viewport fallback, safe-area
  padding on all sides, the tab bar hidden while the keyboard is up.
- In-app notices (timers, agents done) as a banner, since push is off while the app is open. Approvals use the same
  card as the notch (questions and plans included).
- Header: small eyes (they scan while Atlas works), the tab title, and Stop while Atlas works.

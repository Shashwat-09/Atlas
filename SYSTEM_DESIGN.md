# Atlas — System Design

_Atlas was called Buddy until 1 Dec 2026; code identifiers (the `buddy` package, `BUDDY_*` variables, settings keys) keep the old name._

**Status:** M1–M5 built on 20 Nov 2026 (see [README.md](README.md) for what works and how to run it). M6 (Agents Office) built on 24 Nov 2026. **Date checked:** 20 Nov 2026.

## As built: where the build differs from this design

| Area | Design said | Built | Why |
|---|---|---|---|
| Clipboard listener | Rust shell | Python core (`core/buddy/clipboard.py`) | Keeps the shell thin and lets the core skip password-manager copies in one place |
| Local auth token | Windows Credential Manager | File in `%LOCALAPPDATA%\AtlasDev\token` (`%LOCALAPPDATA%\Buddy` before the rename) | The Rust shell reads it without a keyring crate; API keys are still in Credential Manager |
| Wake word | Trained livekit-wakeword model, sherpa-onnx fallback | sherpa-onnx open-vocabulary spotting | Works with no training; 8/8 on synthetic tests. Training a custom model stays an upgrade |
| Offline speech-to-text | Moonshine | faster-whisper `small` on the RTX 4060 (~0.2 s per command), CPU fallback (~2.7 s) | Multilingual; with the GPU it is faster than the cloud option |
| Text-to-speech | Kokoro | Windows built-in voices (SAPI) | No download; Kokoro remains an upgrade |
| Font | Inter | Segoe UI Variable (Windows system face) | The Apple design skill: system type for controls and navigation |
| Chrome extension pairing | Not specified | Extension asks; you approve in the notch; then it receives the key | The key never passes through the clipboard (which Atlas records) |
| Claude tier | Agent SDK | Agent SDK with `setting_sources=[]` | Stops your own Claude Code hooks from looping back into Atlas |
| AI brains | Free AI first, Claude for heavy requests | Local rules, then by kind of request (`router/kinds.py`): normal requests to the owner's ChatGPT through `codex app-server` (`router/chatgpt.py`), code to their Antigravity through ACP (`router/antigravity.py`); each falls back to the other, then the free AI; Claude only when named | The owner's own plans answer best; ChatGPT's first words come in about 1.2 s and its web search finds what Atlas's own search can't |
| Antigravity | Status first, approvals after a spike | Live status through `~/.gemini/config/hooks.json` (Google now documents it); notch approvals for `run_command` are opt-in | Antigravity has no "permission requested" event, so gating means asking about every command |
| Suggested additions (section 3) | Listed only | Built: A1–A9, A10 routines, A15 memory, A16 calendar (Atlas's own events with heads-ups the evening before, 1 hour and 15 minutes before, and clash warnings; no outside calendar sync), A17 Atlas as an MCP server for Claude Code. Not built: A11 two-way clipboard sync, A12 file shelf, A13 plan meter, A14 notification mirror, A18 voice lock | Chosen by value for the time available |

**Target machine:** Windows 11 Home laptop (no physical notch, so the "notch" is a black pill drawn at the top centre of the screen).
**Intended builder:** a coding model working from this document, milestone by milestone (section 11).

Free-tier limits and vendor policies change often. Anything marked **(verify)** should be re-checked on the vendor's own page at build time.

---

## 1. What Atlas is

Atlas is an always-on personal assistant that lives in a Dynamic-Island-style notch at the top of the laptop screen.

- You say **"Hey Atlas, …"** and it acts on the laptop: opens and closes apps, drives Chrome, searches, answers questions.
- Simple requests go to **free AI APIs**. Hard requests go to **Claude through your Max plan**.
- It can **see** (webcam or screen) when you ask "what is this?".
- Hovering the notch opens a panel with **clipboard history, notes, to-dos and live AI-agent status**.
- When Claude Code, Codex or Antigravity needs a permission, the notch **pops open with Allow / Deny**.
- The same features are reachable from your **phone**, including full remote control of the laptop screen.

---

## 2. Your ideas, as a feature list

| ID | Feature | What it does | Milestone |
|----|---------|--------------|-----------|
| F1 | Wake word | "Hey Atlas" (and "Atlas") wakes it, fully offline detection | M2 |
| F2 | Voice commands | Speech → text → intent → action on the laptop | M2 |
| F3 | App control | Open / close / focus any installed app | M2 |
| F4 | Browser control | Open site, close a site's tab, new tab, search, switch tab (Chrome) | M2 |
| F5 | Free-AI brain | Free API models handle everyday commands and questions | M2 |
| F6 | Claude brain | Heavy tasks go to Claude via your logged-in Max plan | M3 |
| F7 | Speech to text | Accurate, multilingual, can translate speech to English | M2 |
| F8 | Vision | "What is this / what's in my hand" (webcam), "what's on my screen" (screenshot) | M3 |
| F9 | Notch UI | Black pill at top centre; hover to expand; minimal Apple-style design | M1 |
| F10 | Agent approvals | Permission requests from Claude Code / Codex / Antigravity pop up in the notch with Allow / Deny | M4 |
| F11 | Clipboard manager | History of everything copied; hover, click to re-copy or paste | M1 |
| F12 | Notes and to-dos | Quick capture by typing or voice | M1 |
| F13 | Phone access | Talk to Atlas, approve agents, see clipboard and to-dos from the phone | M5 |
| F14 | Phone remote desktop | See and control the laptop screen from the phone | M5 |
| F15 | Agents Office | Visual office showing which agent is doing what | M6 |

---

## 3. Suggested additions

Ranked by value for effort. "Core" items are cheap because the plumbing already exists for your own features.

**Worth adding to the core plan**

| ID | Addition | Why |
|----|----------|-----|
| A1 | Push-to-talk hotkey + typed command bar | Wake words fail in noisy rooms and meetings; a hotkey and a Spotlight-style text box always work |
| A2 | Follow-up window | After Atlas answers, it keeps listening ~8 s so you can reply without saying "Hey Atlas" again |
| A3 | Confirmation rules | Risky actions (delete, send, shell commands, purchases) always ask in the notch first |
| A4 | Agent status + "done" alerts | The hooks used for approvals also report working / waiting / finished; show a dot per session and chime when a long task ends |
| A5 | Mic mute + privacy indicator | One hotkey to stop listening; notch shows when the mic or camera is live |
| A6 | Action log | Every action Atlas takes is recorded and viewable, so you can see what it did and why |
| A7 | Now-playing and media controls | Free on Windows via system media sessions; very "Dynamic Island" |
| A8 | Timers, reminders, alarms | "Hey Atlas, remind me in 20 minutes" is the most-used assistant feature |

**Good second wave**

| ID | Addition | Why |
|----|----------|-----|
| A9 | Dictation anywhere | Hold a key, speak, text is typed into whatever app is focused |
| A10 | Routines | "Hey Atlas, work mode" opens a saved set of apps, tabs and volume |
| A11 | Clipboard ↔ phone sync | Copy on laptop, paste on phone and the reverse |
| A12 | File shelf | Drag a file onto the notch to park it or send it to the phone |
| A13 | Claude plan-limit meter | Small bar showing how much of the Max window is used |
| A14 | Notification mirror | Windows toasts shown in the notch; covers apps that have no hook API |
| A15 | Memory | Atlas remembers preferences ("my editor is Cursor", "my work browser profile is the second one") in a local file |
| A16 | Calendar peek | Next meeting and a heads-up 5 minutes before |
| A17 | Atlas as an MCP server | Claude Code can call Atlas's own tools (clipboard, notes, open app) |
| A18 | Voice lock | Only respond to your voice (speaker verification) |

---

## 4. Architecture

One background service does all the work. The notch and the phone are both thin clients of it.

```
                    ┌──────────────────────────────────────────────┐
  Microphone ─────► │                 BUDDY CORE                   │
  Webcam / screen ─►│        (local service on 127.0.0.1)          │
                    │                                              │
                    │  Voice pipeline   wake → VAD → STT → TTS     │
                    │  AI router        local rules → free → Claude│
                    │  Tool layer       apps, browser, system, UI  │
                    │  Agent bridge     hook endpoint + approvals  │
                    │  Stores           clipboard, notes, log (DB) │
                    │  Event bus + API  WebSocket + HTTP           │
                    └───────┬───────────────┬──────────────┬───────┘
                            │ WebSocket     │ HTTP hooks   │ WebSocket (Tailscale only)
                    ┌───────▼──────┐ ┌──────▼───────┐ ┌────▼─────────────┐
                    │ Notch UI     │ │ Claude Code  │ │ Phone PWA        │
                    │ (Tauri app)  │ │ Codex        │ │ + RustDesk for   │
                    │              │ │ Antigravity  │ │ full screen      │
                    └──────────────┘ └──────────────┘ └──────────────────┘
                            ▲
                    ┌───────┴──────┐
                    │ Chrome       │
                    │ extension    │  (tab control)
                    └──────────────┘
```

**Principles**

1. **One core, many clients.** The notch, the phone and the Chrome extension all speak the same event API. No feature logic lives in a client.
2. **Local first.** Wake word, clipboard, notes and simple commands work with no internet.
3. **Cheapest brain that can do the job.** Rules, then free models, then Claude.
4. **Everything swappable.** Each model sits behind an interface (`WakeWord`, `STT`, `LLM`, `Vision`, `TTS`) because free tiers disappear without notice.
5. **Ask before harm.** Tools carry a risk level; risky ones need a tap in the notch.

---

## 5. Tech stack

| Layer | Choice | Reason |
|-------|--------|--------|
| Notch shell | **Tauri 2** (Rust) + **React + TypeScript** + Tailwind + Motion | Uses the WebView2 already in Windows 11, so it idles at tens of MB; supports transparent, frameless, always-on-top windows; web UI makes Apple-grade animation practical |
| Core service | **Python 3.12**, FastAPI, asyncio, run with `uv` | Best library support for audio, ML models, Windows automation and the Claude Agent SDK |
| Storage | SQLite (one file) | Clipboard, notes, to-dos, history, action log |
| Secrets | Windows Credential Manager (`keyring`) | API keys never sit in plain files |
| Browser control | Small Chrome extension (Manifest V3) connected to the core by WebSocket | Chrome blocks remote-debugging on the default profile, so an extension is the reliable way to control your real, logged-in browser |
| Phone | PWA served by the core, reached over **Tailscale** | No app-store work, no open ports |
| Full remote screen | **RustDesk** over Tailscale | Windows 11 Home cannot host Remote Desktop (RDP needs Pro); RustDesk is open source with iOS and Android clients |

Alternative considered: Electron + Node for everything (what Islet and CodePeek use). It is one language fewer, but it costs 150–250 MB of RAM for an app that runs all day, and Python has the stronger voice ecosystem. Stay with Tauri + Python unless the Rust layer becomes a blocker.

---

## 6. Components

### 6.1 Notch shell (Tauri)

- One frameless, transparent, always-on-top window anchored to the top centre of the primary display. It must **not take keyboard focus** when it appears (no-activate window style), except when you click into a text field.
- Transparent regions are click-through; only the visible pill and panel capture the mouse.
- Hover intent: expand after ~120 ms of hover, collapse ~300 ms after the pointer leaves.
- Rust side owns: window placement, global hotkeys, clipboard listener, tray icon, autostart, launching and supervising the Python core.
- React side owns: all rendering, driven only by events from the core.

### 6.2 Core service and API

- Binds to `127.0.0.1` only. A random token is created on first run and stored in Credential Manager; every client must send it.
- **WebSocket `/ws`**: bidirectional event stream. Every message is `{ "type": "...", "id": "...", "ts": 0, "payload": {} }`.
- **HTTP `/hooks/<agent>`**: receives hook calls from coding agents (6.7).
- **HTTP `/api/*`**: simple request/response for the phone and extension.

Main event types:

| Direction | Types |
|-----------|-------|
| Core → clients | `voice.state` (idle / listening / thinking / speaking), `voice.partial`, `assistant.reply`, `action.started`, `action.done`, `confirm.request`, `agent.session`, `agent.permission`, `clipboard.added`, `notes.changed`, `notify` |
| Clients → core | `command.text`, `voice.push_to_talk`, `confirm.answer`, `agent.permission.answer`, `clipboard.use`, `notes.upsert`, `settings.set` |

### 6.3 Voice pipeline

```
mic (16 kHz) → wake word → VAD (end of speech) → STT → router → tools / answer → TTS
```

| Stage | Primary | Fallback | Notes |
|-------|---------|----------|-------|
| Wake word | Custom **"hey buddy"** model trained with **livekit-wakeword** (ONNX, runs in the openWakeWord runtime) | **sherpa-onnx** keyword spotting, which needs no training, just the typed phrase | Ship the sherpa version first, swap in the trained model later |
| VAD | Silero VAD | — | Ends the recording ~700 ms after you stop talking |
| STT (online) | **Groq `whisper-large-v3-turbo`** | Groq `whisper-large-v3` when translation to English is wanted (turbo cannot translate) | Free plan: 20 requests/min, 2,000/day, 7,200 audio-seconds/hour **(verify)**. Covers ~99 languages, so mixed-language speech works |
| STT (offline) | **Moonshine Voice** (MIT, streaming, built for CPUs) | `faster-whisper` small / turbo | Moonshine is English-first; use faster-whisper offline if you speak other languages |
| TTS | **Kokoro** (local, ONNX) | Windows built-in voices | Replies are short; long answers go to the notch as text instead of being read aloud |

Design rules:

- **The single word is on by default since the rename to Atlas.** "Buddy" alone was risky (a common word in speech and videos), so it was off. "Atlas" is rarer, but the spotter hears it as "at last" or "at less" for many voices and listens for those too (voice/wake.py SOUNDS_LIKE); the transcript check then lets "at last" through only at the start of a sentence with a command after it. Measurements: HANDOFF, "Rename to Atlas".
- Audio never leaves the laptop until the wake word (or hotkey) fires.
- Latency target for a simple command: **under 1.5 s** from end of speech to action.
- While Atlas is speaking, mute wake detection or apply echo cancellation so it does not trigger itself.

### 6.4 AI router

Every request falls through tiers until one can handle it.

| Tier | Brain | Handles | Cost |
|------|-------|---------|------|
| 0 | Local rules (pattern + fuzzy match on app and site names) | "open YouTube", "close Chrome", "new tab", "volume 40", "mute" | Free, instant, offline |
| 1 | Free LLM with tool calling | Anything phrased loosely, short questions, multi-step simple tasks | Free |
| 2 | Free vision model | Image questions | Free |
| 3 | **Claude via Max plan** | Research, writing, coding, long reasoning, anything Tier 1 hands up | Counts against your Max limits |

**Escalation to Tier 3** happens when: you say "ask Claude" or "think hard"; the Tier 1 model calls its `escalate_to_claude` tool; a heuristic flags the request (coding, research, long writing, more than ~3 steps); or every free provider is rate-limited.

**Free providers, checked Nov 2026**

| Provider | Role in Atlas | Free allowance | Catch |
|----------|---------------|----------------|-------|
| **Groq** | Tier 1 primary (`openai/gpt-oss-120b`, `qwen/qwen3.8-27b`) and STT | 30 req/min, 1,000 req/day, 8,000 tokens/min, 200,000 tokens/day per model | 8K tokens/min is tight: keep the system prompt and tool list small |
| **Google Gemini API** | Tier 2 vision primary, Tier 1 fallback (Flash and Flash-Lite models) | Free on Flash models; limits are per project and only shown in AI Studio | **Free-tier content is used to improve Google's products and may be human-reviewed.** Do not send sensitive screens or camera frames |
| **OpenRouter `:free` models** | Last-resort fallback | 20 req/min, 50 req/day (1,000/day after a one-time $10 credit purchase) | Model list rotates monthly |
| Cloudflare Workers AI | Optional extra fallback | 10,000 "Neurons"/day | Newer models need billing |
| NVIDIA NIM | Optional extra fallback | Free for prototyping, about 40 req/min | Trial terms, not a standing tier |
| Ollama (local) | Offline fallback if the laptop can run a small model | Unlimited | Depends on your RAM / GPU |

No longer free, ignore old tutorials: **GitHub Models** (retired 30 Jul 2026), **Cerebras** (trial credits only, card required). **Mistral**'s free API status is disputed between sources; skip it.

All three main providers expose an OpenAI-compatible chat endpoint, so the core needs **one client class with a swappable base URL**, plus a per-provider rate-limit tracker that fails over on HTTP 429.

**Claude tier: how to use the Max plan correctly**

- Use the **Claude Agent SDK** (Python), which runs your installed, logged-in **Claude Code**. Anthropic's help centre (updated 7 Oct 2026) states that the Agent SDK and `claude -p`, when signed in with your plan, draw from your subscription limits.
- Atlas must **never read, copy or store Claude's login token**, and must not present a "Sign in with Claude" screen of its own. Anthropic's terms forbid third-party apps from doing that; running the unmodified Claude Code under its own login is what is permitted. This design is for **your personal use**; it could not be distributed to others in this form.
- Atlas's tools are passed to Claude as custom SDK tools, so Claude can open apps or read the clipboard too. Claude's own permission prompts are routed to the notch through the SDK's `canUseTool` callback, reusing the approval card from 6.7.
- Max also includes **monthly API credits** usable with an API key from a linked Claude Console organisation **(verify amount in billing settings)**. This is an optional second path for low-latency direct calls, for example Claude vision when Gemini's privacy terms are a concern.
- Anthropic paused a billing change to this area in June 2026. Treat the arrangement as stable but revocable, and keep the Claude tier behind the same `LLM` interface as the others.

### 6.5 Tool layer (what Atlas can do)

Each tool has a name, a JSON schema, and a **risk level**.

| Group | Tools | Risk |
|-------|-------|------|
| Apps | `open_app`, `close_app`, `focus_app`, `list_running` | Safe (`close_app` asks if the app has unsaved work) |
| Browser (via extension) | `open_url`, `new_tab`, `close_tab(match)`, `switch_tab(match)`, `web_search`, `get_page_text` | Safe |
| System | `set_volume`, `mute`, `set_brightness`, `media_key`, `lock_screen`, `screenshot`, `toggle_wifi/bluetooth` | Safe |
| Windows | `minimize`, `maximize`, `snap`, `switch_window` | Safe |
| Input | `type_text`, `press_keys` | Confirm |
| Files | `find_file`, `open_file` — safe; `move`, `delete` | Confirm |
| Shell | `run_command` | Confirm, always |
| Atlas data | `add_note`, `add_todo`, `set_timer`, `clipboard_get`, `clipboard_set` | Safe |
| Senses | `capture_camera`, `capture_screen` | Safe, with visible indicator |
| Generic UI | `ui_click`, `ui_read` through Windows UI Automation | Confirm; Tier 3 only |

- App names resolve against the Start-menu app list plus user aliases ("my editor" → Cursor).
- "Close YouTube" means "close the tabs whose URL matches youtube.com", not "kill Chrome". The router decides app versus tab using the extension's live tab list.
- Closing an app sends a normal close request first; force-kill only after you confirm.
- Anything marked Confirm raises a `confirm.request` card in the notch (and on the phone). No answer in 30 s means **no**.

### 6.6 Vision

- "What is this / what's in my hand" → one webcam frame. "What's on my screen / explain this error" → screenshot of the active window.
- The router picks the source from the wording; ambiguous requests default to the webcam for "this / in my hand" and the screen for "here / on screen".
- Primary model: a Gemini Flash model on the free tier. Fallbacks: Claude (through the plan or API credits), or a local vision model through Ollama.
- A camera indicator shows in the notch while a frame is captured. Frames are held in memory and discarded after the answer unless you say "save this".
- A setting **"private vision"** routes all images to Claude or local only, never to a free tier.

### 6.7 Agent bridge (approvals in the notch)

This is a solved pattern: the open-source Windows apps **Islet**, **Code Island**, **CodePeek** and **Coucou** all do it with agent hooks. Atlas uses the same mechanism.

**Flow**

```
agent needs permission → hook POSTs to Atlas core → notch expands with a card
      → you tap Allow / Deny (notch or phone) → core answers the hook → agent continues
```

**Claude Code** (covers the CLI, IDE extensions and the desktop app's Code tab **(verify the last one in a spike)**)

- Register hooks in `~/.claude/settings.json` (back the file up first; merge, never overwrite).
- `PermissionRequest` fires the moment Claude is about to ask. Use an HTTP hook pointing at the core:

```json
{
  "hooks": {
    "PermissionRequest": [
      { "hooks": [ { "type": "http", "url": "http://127.0.0.1:47600/hooks/claude", "timeout": 120 } ] }
    ]
  }
}
```

- The core replies with the decision:

```json
{ "hookSpecificOutput": { "hookEventName": "PermissionRequest",
    "decision": { "behavior": "allow" } } }
```

  Use `"behavior": "deny"` with a `message` to refuse. "Always allow" returns the rule from the request's `permission_suggestions` inside `updatedPermissions`.
- If you do not answer before the hold time ends, the core returns no decision and Claude Code shows its normal prompt. Nothing is ever auto-approved. Make the hold time a setting (default 60 s).
- A hook's "allow" cannot override a deny rule in your Claude settings, which is the right safety behaviour.
- Status hooks (`SessionStart`, `UserPromptSubmit`, `PreToolUse`, `PostToolUse`, `SubagentStart`, `SubagentStop`, `Stop`, `SessionEnd`) feed live session state. The same stream powers Agents Office in M6.

**Codex**: has a `PermissionRequest` hook (added April 2026) configured in `~/.codex/hooks.json`. Same request/response idea; Codex asks you to trust new hooks once. Note that Codex runs the hook *before* showing its own prompt, so the terminal waits while the notch card is open.

**Antigravity**: has hooks in `~/.gemini/config/hooks.json` (`PreToolUse`, `PostToolUse`, `PreInvocation`, `PostInvocation`, `Stop`), with `PreToolUse` able to answer allow / deny / ask. There is no dedicated permission event, and the payload format differs (camelCase, no event name). This comes from third-party write-ups and the SDK repository, so **verify against Google's docs**. Plan: status only in M4, approvals after a spike.

**Apps with no hook API** (ChatGPT desktop, Claude chat app, others): mirror their Windows notifications in the notch (A14). You can see them and click to jump to the app, but cannot answer from the notch.

Each agent gets a small **adapter** that converts its payload into one internal shape: `{ agent, session_id, cwd, tool, summary, detail, request_id }`.

### 6.8 Clipboard manager

- Rust listens for Windows clipboard changes and sends each new item to the core.
- Types: text, link, image, file list, colour code. Images stored as files with thumbnails.
- Panel: newest first, search box, pin, delete, click to copy, Shift-click to paste into the previously focused app.
- Keeps the last 500 items or 30 days; pinned items never expire.
- **Skips anything a password manager marks as private** (Windows provides clipboard formats for this), and never sends clipboard content to any AI unless you ask.

### 6.9 Notes and to-dos

- Local SQLite. Notes are plain Markdown; to-dos have text, done flag, optional due time.
- Capture by typing in the notch, by voice ("Hey Atlas, note that…", "add to-do…"), or from the phone.
- Due to-dos and timers raise a notch notification.
- Optional later: two-way sync with Todoist through its API.

### 6.10 Phone access

**Part A — Atlas on the phone (PWA)**

- The core serves a small web app. The phone reaches it over **Tailscale**, a private encrypted network between your own devices. Nothing is exposed to the public internet and no router ports are opened. Tailscale has a free personal plan **(verify current device limit)** and can issue an HTTPS certificate for the laptop, which the PWA needs for microphone access and push notifications.
- Screens: talk or type to Atlas, pending approvals (Allow / Deny), agent sessions, clipboard, notes and to-dos, quick actions (lock, volume, sleep).
- First connection is paired by scanning a QR code shown in the notch.
- Approvals from the phone should require the phone's biometric unlock.

**Part B — full screen control**

- Do not build a remote desktop. Install **RustDesk** on the laptop and the phone, enable direct-IP access, and connect over the Tailscale address. Atlas only adds a "Start remote session" button and shows when a session is active.
- If you later want lower latency (video, games), **Sunshine + Moonlight** over Tailscale is the upgrade.
- The laptop must be awake to be reached. Add a "stay awake while plugged in" setting.

---

## 7. UI design spec

No skill named "Apple design" is installed in this environment, so this section sets the rules directly from Apple's Human Interface Guidelines and the Dynamic Island's behaviour. If you have a specific Apple-design skill, load it when building M1 and let it override the details here.

**Shape and placement**

- Idle: black pill, about 170 × 30 px, flush with the top edge, bottom corners rounded 14 px, top centre of the primary display.
- Expanded: about 420 px wide, height fits content up to 520 px, corner radius 28 px, continuous (squircle) corners.
- A notch at the top centre of a Windows screen covers the middle of browser tab bars. Provide: auto-hide to a 4 px sliver, a horizontal offset setting, and automatic hiding when an app is fullscreen.

**States**

| State | Looks like |
|-------|-----------|
| Idle | Plain pill; small dots on the right for active agent sessions |
| Listening | Pill widens; live waveform |
| Thinking | Soft shimmer |
| Answer | Expands to show text; collapses after a few seconds or on click-away |
| Needs approval | Auto-expands, orange accent, tool name, exact command or diff, Allow / Deny / Always |
| Confirm action | Same card style, for Atlas's own risky actions |
| Hover panel | Tabs: Now · Clipboard · Notes · Agents |
| Notification | Brief widen with icon and one line |

**Visual rules**

- Pure black surface (`#000`), white text at 100 / 60 / 40 % opacity for primary / secondary / tertiary.
- One accent colour (`#0A84FF`). Status colours only for status: orange `#FF9F0A` needs you, green `#30D158` done, red `#FF453A` error.
- Font: **Inter** (bundled). Apple's SF Pro licence does not allow use on Windows.
- 8 px spacing grid; icons from one set (Lucide or Phosphor), 1.5 px stroke.
- Motion: spring animations only (roughly stiffness 300, damping 30). The container morphs first, content fades in ~80 ms later. Respect the Windows "reduce animations" setting.
- No borders, no drop shadows on the pill, no gradients, no more than one accent on screen.
- Dark only for v1.

---

## 8. Data model (SQLite)

| Table | Key columns |
|-------|-------------|
| `clipboard_items` | id, kind, text, file_path, source_app, pinned, created_at |
| `notes` | id, body_md, created_at, updated_at |
| `todos` | id, text, done, due_at, created_at |
| `timers` | id, label, fires_at, done |
| `events` | id, title, start_at, end_at, notes, sent (heads-ups given, bit flags), created_at. Added by migration 1 (`PRAGMA user_version`) |
| `conversations` | id, started_at, tier_used |
| `messages` | id, conversation_id, role, content, created_at |
| `actions_log` | id, tool, args_json, risk, result, initiated_by, created_at |
| `agent_sessions` | id, agent, cwd, status, last_event_at |
| `agent_permissions` | id, session_id, tool, detail, decision, decided_from, created_at |
| `settings` | key, value_json |
| `aliases` | phrase, target |

---

## 9. Security and privacy

- Core listens on localhost only and is never published. A token is required on every connection.
- The phone reaches only the phone gateway (`core/buddy/gateway.py`, 127.0.0.1:47610), published by Tailscale Funnel as one fixed https link. The gateway needs a session cookie (phone password, then a one-time OK in the notch), checks Origin and Host, limits wrong passwords, and accepts a fixed list of messages.
- API keys live in Windows Credential Manager.
- Microphone audio is processed locally until the wake word fires. A mute hotkey stops capture completely.
- Camera and screen are captured only on request, with a visible indicator.
- Free AI tiers may train on what you send. Atlas tags each request as normal or sensitive; sensitive ones (clipboard content, screenshots when "private vision" is on) go only to Claude or local models.
- Text that Atlas reads from web pages, the clipboard or the screen is treated as data, never as instructions to follow.
- Risky tools need confirmation; unanswered means no. Agent approvals are never automatic.
- Hook config files are backed up before every edit and restored cleanly on uninstall.

---

## 10. Repository layout

```
personal-assistant/
  SYSTEM_DESIGN.md
  apps/
    island/              Tauri 2 shell + React UI
      src-tauri/         Rust: window, hotkeys, clipboard listener, tray
      src/               React: states, panels, cards
    phone/               PWA (shares UI components with island)
    chrome-extension/    MV3 extension for tab control
  core/                  Python service
    buddy/
      api/               WebSocket + HTTP routes
      voice/             wakeword, vad, stt, tts (one interface each)
      router/            tier logic, provider clients, rate limits
      tools/             one module per tool group, with risk levels
      vision/
      agents/            hook endpoint + adapters (claude, codex, antigravity)
      stores/            sqlite access
      security/          token, keyring, confirmation
    tests/
  scripts/               install-hooks, uninstall-hooks, train-wakeword
```

---

## 11. Build milestones

Each milestone is usable on its own. Build in this order.

| # | Milestone | Contains | Done when |
|---|-----------|----------|-----------|
| M1 | Notch and local tools | Tauri shell, core skeleton, event API, clipboard, notes and to-dos, typed command bar, settings | Hovering the notch shows clipboard history and notes; no AI needed |
| M2 | Voice and PC control | Wake word, VAD, STT, Tier 0 rules, Tier 1 free LLM with fallback, app / browser / system tools, Chrome extension, TTS, push-to-talk, confirmations, action log | "Hey Atlas, open YouTube", "close YouTube", "search for X in a new tab" work in under ~1.5 s |
| M3 | Claude and vision | Claude tier through the Agent SDK, escalation rules, webcam and screen vision, private-vision setting | "Hey Atlas, ask Claude to…" returns an answer in the notch; "what's in my hand?" works |
| M4 | Agent approvals | Hook installer, Claude Code and Codex adapters, approval card, session status dots, done alerts, Antigravity status | A Claude Code permission prompt can be allowed from the notch while the terminal is hidden |
| M5 | Phone | PWA, Tailscale setup, QR pairing, approvals and clipboard on phone, RustDesk launch | You approve an agent and control the screen from your phone on mobile data |
| M6 | Agents Office | Visual office driven by the M4 event stream | Built 24 Nov 2026 |

---

## 12. Risks and open questions

**Risks**

| Risk | Mitigation |
|------|-----------|
| A free tier shrinks or disappears (three did in 2026) | Provider interface + fallback chain + local option |
| Anthropic changes how plans cover Agent SDK use | Claude sits behind the same interface; API-credit path as backup |
| Wake word false triggers or misses | "Hey Atlas" primary, transcript check, hotkey always available |
| Notch hides browser tabs | Auto-hide, offset, fullscreen detection |
| Antigravity hook details unconfirmed | Status-only first; approvals after a spike |
| Always-on app drains battery | Wake word runs on CPU at low cost; pause listening on battery saver |

**Setup, confirmed by the owner on 20 Nov 2026**

1. **Laptop:** no dedicated GPU. Cloud speech to text is primary; offline models are a small-CPU fallback only.
2. **Language:** mostly English with some mixing, so Whisper stays the speech model.
3. **Phone:** either platform. A PWA works on both; on iPhone, push notifications need the PWA added to the home screen.
4. **Browser:** Chrome.

---

## 13. Prior art worth reading before building

| Project | Why look |
|---------|----------|
| Islet (`goprocker/Islet`) | Windows notch with Claude Code / Codex approvals, clipboard, music; shows the hook installer pattern |
| Coucou (`Louis-CFM/coucou`) | Tauri 2 on Windows, plus phone approvals |
| Code Island (`Iroha-P/Code-Island`) | Windows auto-retract notch behaviour |
| CodePeek (`codepeek-labs/codepeek`) | Permission cards with per-tool rendering |
| Pixel Agents (`pixel-agents-hq/pixel-agents`), Claude Office (`paulrobello/claude-office`) | References for M6 Agents Office; both are driven by the same hooks as M4 |

**Sources**

- Claude Agent SDK with a Claude plan: https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan
- Claude Code credential rules: https://code.claude.com/docs/en/legal-and-compliance
- Claude Code hooks reference: https://code.claude.com/docs/en/hooks
- Codex PermissionRequest hook: https://github.com/openai/codex/issues/15311
- Antigravity hooks (third-party): https://agenticcontrolplane.com/blog/antigravity-hooks-reference
- Free LLM tiers: https://ficelle.ai/free-tiers/ , https://diflowrin.com/free-llm-apis-november-2026/ , https://openrouter.ai/docs/api_reference/limits
- Groq speech to text: https://console.groq.com/docs/speech-to-text
- Moonshine Voice: https://github.com/moonshine-ai/moonshine
- livekit-wakeword: https://livekit.com/blog/livekit-wakeword
- sherpa-onnx keyword spotting: https://k2-fsa.github.io/sherpa/onnx/kws/index.html
- RustDesk over Tailscale: https://tailscale.com/blog/tailscale-rustdesk-remote-desktop-access

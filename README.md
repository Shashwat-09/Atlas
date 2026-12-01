# Atlas

_Atlas was called Buddy. What you see and hear says Atlas now; names inside the code keep "buddy" so nothing set up before breaks: the Python package `buddy`, the `BUDDY_*` environment variables, settings keys (`voice.single_word_buddy` now means the single word "Atlas"), port 47600, cookie and header names, the `buddy-island.exe` dev build and the Android package `in.buddy.app`._

A personal assistant that lives in a notch at the top of your Windows laptop. Say **"Hey Atlas"** and tell it what to do; hover the notch for your clipboard, notes and AI agents; approve Claude Code and Codex permission requests without opening their windows; use it all from your phone.

The design is in [SYSTEM_DESIGN.md](SYSTEM_DESIGN.md). This file is how to run it.

---

## What works today

Everything below is built. The second column says how it was checked, because some of it couldn't be tried for real overnight (no one was speaking into the microphone, and Chrome, the phone and Tailscale weren't set up).

| Feature | How it was checked |
|---|---|
| "Hey Atlas" (or just "Atlas") wake word, recorded until you stop, transcribed, acted on | Synthetic clips (5 Windows voices incl. the Indian Heera and Ravi, 6 Kokoro voices) through the real spotter and leveller: near the laptop about as many caught as "Hey Atlas" was; quiet speech from across the room is caught less often than "Atlas" was (see HANDOFF, "Rename to Atlas"). A second check drops triggers whose transcript doesn't start with "Atlas" (or "at last" followed by a command). **Not yet tried with your real voice and microphone** |
| Speech to text | Offline on the RTX 4060: about 0.2 s per command. Groq used instead when you add a key |
| Typed commands (**Ctrl+Shift+Space**) | Tested |
| Push-to-talk (hold **Ctrl+Alt+B**) and dictation into any app (hold **Ctrl+Alt+D**) | Built; shortcut wiring tested, **not yet tried with a real microphone** |
| Open / close / switch apps, volume, brightness, media keys, lock, screenshots, windows | Tested (opened and closed Notepad, etc.) |
| Open websites, search Google / YouTube / Amazon / GitHub | Tested |
| Close, switch and read Chrome tabs | Tested against a simulated extension; **the real extension still needs installing** (below) |
| Notes, to-dos, timers, reminders, memory ("remember that…"), routines ("work mode") | Tested |
| Clipboard history (text, links, colours, images, files) with Undo | Tested; password-manager copies are skipped |
| File shelf (drag a file onto the notch) | Shelf and phone download tested; **dragging onto the real notch not yet tried** |
| Now playing in the notch | Built; checked only with nothing playing |
| Chimes (agent needs you / finished / timer) | Built; not heard yet |
| Claude for hard requests (your Max plan, via your signed-in Claude Code) | Tested |
| Free AI models: 13 free providers (Groq, Gemini, Mistral, NVIDIA, OpenRouter and more) with automatic fallback | Tested against a simulated provider; needs your free keys (below) |
| Vision: "what's in my hand?" / "what's on my screen?" | Claude path tested with a generated image; **webcam not switched on during testing** |
| Claude Code approvals from the notch, mouse or **Ctrl+Alt+Y / N** | Tested with a real Claude Code run |
| Codex approvals | Tested through the exact relay Codex runs |
| Antigravity live status; opt-in approvals for its terminal commands | Built from Google's hook docs; unit-tested, not yet run inside Antigravity |
| Atlas's tools inside Claude Code (clipboard history, to-dos, "ask me in the notch") | Tested with a real Claude Code run |
| Your Claude plan usage (5-hour and weekly) in the notch | Wrapper tested with sample data; real numbers appear after you turn it on and Claude Code replies |
| Phone app (talk, approve, notes, clipboard both ways, shelf, laptop controls) | Tested in a phone-sized browser on this laptop, including voice upload; **needs Tailscale to reach it from your phone** |
| Full screen control from anywhere (phone or any computer) | Through Chrome Remote Desktop (below); needs a one-time setup on the laptop |
| Agents Office: a window (and a phone view) with one desk per agent session, its helpers beside it, and approvals answered at the desk | Tested with real Claude Code runs on a separate test core: live steps, named helpers, an approval from the Office page, and the real window opened from the notch. Codex and Antigravity desks, and the phone view (in a phone-sized browser), tested with simulated sessions |

---

## Run it

Everything below is already installed on this laptop (uv, Node, Rust, the Visual Studio C++ tools).

**First time only**

```powershell
cd C:\Shashwat\Projects\personal-assistant\core
uv sync --extra gpu --group dev
uv run python -m buddy.models
```

```powershell
cd C:\Shashwat\Projects\personal-assistant\apps\island
npm install
npm run build
```

(`npm run build` makes the phone app that the core serves; run it again after changing the UI.)

**Every day: start the notch** (it starts the core for you)

```powershell
cd C:\Shashwat\Projects\personal-assistant\apps\island; npx tauri dev
```

Or install the built app once and launch **Atlas** from the Start menu. The installer is `apps\island\src-tauri\target\release\bundle\nsis\Atlas_0.1.0_x64-setup.exe` (the per-user Atlas installer is built by `installer\build-installer.ps1`; see HANDOFF). The installed app still uses the core in this folder, so keep the folder where it is. In the notch, open Settings and turn on **Start Atlas when Windows starts**.

**Run only the core** (no notch), for example to debug:

```powershell
cd C:\Shashwat\Projects\personal-assistant\core; uv run python -m buddy
```

---

## Set up the optional pieces

### Free AI (faster everyday answers, vision, fast speech-to-text)

Free AI services answer everyday requests so they don't use your Claude plan. Hover the notch, click the gear, and under **Free AI** choose **Add a free AI**: **Get a key** opens the sign-up page, then paste the key and Save. Atlas checks the key with a tiny request and picks a free model that service really offers. Add more than one: Atlas tries them in the order shown (use the arrows) and moves on when one is busy or down. Keys go into Windows Credential Manager, never into a file.

The services come from the [awesome-freellm-apis](https://github.com/open-free-llm-api/awesome-freellm-apis) list, checked against each provider's own docs on 23 November 2026:

| Service | Notes |
|---|---|
| Groq | Start here: fastest, no card. Also gives fast online speech-to-text |
| Google Gemini | No card. Also used for vision ("what's in my hand?") |
| Mistral | Free Experiment plan; needs a phone number |
| NVIDIA NIM | Many open models, about 40 a minute |
| OpenRouter, Kilo Code | Free models only (Atlas never picks a paid one) |
| Z.ai (GLM), Cohere, Cloudflare Workers AI (needs your account ID), Ollama Cloud, Agnes AI, Gonka Broker, LLM7.io | Smaller free tiers |

Left out on purpose: Chutes, Cerebras and xAI (need payment), OpenCode Zen (free models only inside OpenCode), Glhf (shut down), ModelScope and SiliconFlow (need Chinese real-name verification), Aion Labs (different API), Cline (CLI only).

Without keys Atlas still works: its own rules handle common commands instantly, speech is transcribed on the laptop's graphics card, and everything else goes to Claude.

Gemini's free tier may use what you send to improve Google's products. Turn on **Private vision** in Settings to send camera and screen images only to Claude.

### Claude Code and Codex approvals

Notch → **Agents** tab → turn on **Claude Code** (and **Codex**). Atlas backs up `~/.claude/settings.json` (and `~/.codex/hooks.json`) first, then adds its hooks next to yours. Restart any agent session that's already open. Codex asks you once to trust the new hooks.

When an agent asks for permission, the notch opens with **Allow**, **Don't allow**, **Always allow** (Claude Code only) or **Answer in terminal** (leave it to the agent's own prompt). Ctrl+Alt+Y and Ctrl+Alt+N answer from the keyboard. If you don't answer within a minute (changeable in Settings), the agent shows its own prompt as usual. Atlas never approves anything by itself.

**Antigravity** has a switch there too. It shows live status. Antigravity has no "permission requested" event, so **Ask me before Antigravity runs a command** is a separate switch: when on, every terminal command it wants to run waits for you in the notch.

**Plan usage** shows how much of your Max plan's 5-hour and weekly limits you've used, with reset times. It wraps Claude Code's status line: your status line keeps looking the same, and turning the switch off puts the original back.

**Atlas tools in Claude Code** adds Atlas as an MCP server to Claude Code (for every project). Claude can then read your clipboard history, add notes and to-dos, set timers, show you a message in the notch, or ask you a yes/no question there while you're away from the terminal. To add it by hand instead:

```powershell
claude mcp add --scope user buddy -- C:\Shashwat\Projects\personal-assistant\core\.venv\Scripts\python.exe C:\Shashwat\Projects\personal-assistant\core\buddy\mcp_server.py
```

To remove the hooks, turn the switches off, or:

```powershell
cd C:\Shashwat\Projects\personal-assistant\core; uv run python -m buddy.agents.installer uninstall claude
```

(Use `codex` or `antigravity` in place of `claude` for the others.)

### Agents Office

Notch → **Agents** tab → **Open Office** opens a window with one desk for every agent session. On the phone: **Agents** → **Office**. It uses the same hooks as above, so there's nothing else to set up.

- The **character** shows the state: reading its screen (working), standing with amber eyes (needs you), green eyes (done), slumped (quiet: it stopped sending events). Its outline shows the agent: Claude Code has rounded corners, Codex is a dome, Antigravity is a wing.
- The **screen** shows the current step ("Edit CartSummary.tsx", "Run: npm test").
- **Helpers** (Claude Code's subagents) sit with the session that started them, each with its task and current step.
- A **request** opens at the desk of whoever asked. Allow, Don't allow, Always allow, a note, and Claude's questions all work there, the same as in the notch. Answering in one place closes it everywhere. **Show next request** jumps between them.
- Desks keep their place while you watch. A session with nothing going on for 10 minutes moves to **Away** at the bottom, where you can remove it.

### Chrome extension (close, switch and read tabs)

1. Open `chrome://extensions` and turn on **Developer mode**.
2. Click **Load unpacked** and choose `C:\Shashwat\Projects\personal-assistant\apps\chrome-extension`.
3. The notch asks **Connect Atlas's Chrome extension?** Click **Allow**.

### Phone

1. Install **Tailscale** on the laptop and your phone and sign in to both with the same account (free for personal use). This makes a private, encrypted network between your own devices; nothing is opened to the internet.
2. On the laptop, give the phone a private HTTPS link to Atlas:

   ```powershell
   tailscale serve --bg 47600
   ```

3. Notch → Settings → **Phone** → **Show QR code**, and scan it with the phone's camera. Add the page to your home screen.

The QR code contains Atlas's key; don't share it. To revoke every paired device, delete `%LOCALAPPDATA%\AtlasDev\token` and restart Atlas.

**Seeing and controlling the laptop screen from anywhere:** Atlas uses **Chrome Remote Desktop** (free, works on Windows 11 Home, and reachable from anywhere, not only your home Wi-Fi). Set it up once: open Settings, go to **Remote control**, and click **Set up** (or say "Hey Atlas, set up remote control"). Chrome opens Google's page. Sign in, click **Turn on** under *Set up remote access*, allow the install when Windows asks, then name the laptop and choose a PIN. Atlas never sees the PIN. To connect, open the Chrome Remote Desktop app or remotedesktop.google.com/access on any phone or computer signed in to the same Google account, then tap the laptop and type the PIN. The phone app's **Laptop** tab has a **Control my laptop** button. The laptop must be awake: keep it plugged in with sleep set to Never (Settings shows the current sleep settings). AnyDesk, already installed, is a fallback.

### GPU speech-to-text

Already set up on this laptop: speech is transcribed on the RTX 4060 in about 0.2 seconds. If you ever recreate the environment, include the NVIDIA libraries again (about 1.3 GB):

```powershell
cd C:\Shashwat\Projects\personal-assistant\core; uv sync --extra gpu --group dev
```

Without them Atlas falls back to the CPU (about 3 seconds per command).

---

## Things to say

- "Hey Atlas, open YouTube" · "close YouTube" · "open Chrome and search for cats"
- "open a new tab" · "switch to WhatsApp" · "close this tab"
- "open Spotify and play Kabira" · "search Tum Hi Ho in Spotify" · "play my liked songs on Spotify"
- "set volume to 30" · "mute" · "next song" · "lock the screen"
- "remind me in 20 minutes to stretch" · "add a to-do buy milk" · "note that the wifi password is on the fridge"
- "what's in my hand?" · "what's on my screen?" · "explain this error"
- "ask Claude to write an email to my landlord about the leaking tap"
- "remember that my editor is Cursor" · "forget about my editor"
- "work mode" (runs the routine; edit routines in Settings)

Everyday actions (typing, key presses, searching, remembering) run without asking. Risky ones (running commands, moving or deleting files, pasting, force-quitting, typing in a terminal, code editor or File Explorer, and typing after Atlas read a web page, file or your screen) show an **Allow** card first. Settings → Privacy and AI → **Ask before typing and key presses** brings the cards back. Deleted files go to the Recycle Bin.

## Shortcuts

| Keys | Does |
|---|---|
| Ctrl+Shift+Space | Open the notch with the command box ready |
| Hold Ctrl+Alt+B | Talk without the wake word |
| Hold Ctrl+Alt+D | Dictate: what you say is typed into the app you're in |
| Ctrl+Alt+M | Mute or unmute the microphone |
| Ctrl+Alt+Y / Ctrl+Alt+N | Allow / don't allow the card in the notch (only while one is showing) |

---

## Where things are

| Path | What |
|---|---|
| `core/` | Python service: voice, AI router, tools, clipboard, agent bridge, API on `127.0.0.1:47600` |
| `apps/island/` | Notch, Settings and Agents Office windows (Tauri + React) and the phone web app |
| `apps/chrome-extension/` | Chrome extension |
| `%LOCALAPPDATA%\AtlasDev\` | Your data: database, clipboard images, log (`buddy.log`), local key. Before the rename it was `%LOCALAPPDATA%\Atlas\`: the first start after it copies that folder here and leaves the old one as a backup |
| `.claude/skills/apple-design/` | The Apple design skill the UI was built with |

## Tests

```powershell
cd C:\Shashwat\Projects\personal-assistant\core; uv run --group dev pytest
```

```powershell
cd C:\Shashwat\Projects\personal-assistant\apps\island; npm run typecheck
```

## Troubleshooting

- **The notch says Atlas is offline (grey eyes):** the core isn't running. Check `%LOCALAPPDATA%\AtlasDev\buddy.log`.
- **"Hey Atlas" doesn't respond:** check the microphone isn't muted (Ctrl+Alt+M) and that Windows allows desktop apps to use the microphone (Settings → Privacy → Microphone). A short rising chime means Atlas heard the wake word; you can pause after it, Atlas waits up to 6 seconds for your command. Every heard phrase is written to `%LOCALAPPDATA%\AtlasDev\buddy.log` as a `heard (...)` line, and wake words as `wake word: HEY_ATLAS` (or `ATLAS`).
- **Check the voice loop without speaking:** `cd core; uv run python tests/voice_loop_check.py` plays synthesized phrases (with pauses and noise) through the real pipeline.
- **The notch covers browser tabs:** it hides itself over fullscreen apps; otherwise use the tray icon's **Show or hide the notch**.

# Atlas — handover for the next session (1 Dec 2026, about 12:30)

The owner is switching Claude accounts. This file is the full context needed to carry on without the old
conversation. Read this first, then `HANDOFF.md` (the long running log, newest sections at the end) and
`SYSTEM_DESIGN.md`.

---

## 1. What Atlas is

- A Windows voice assistant for the owner's laptop. It was called **Buddy** until 1 Dec 2026, now **Atlas**
  (wake word "Hey Atlas" / "Atlas"). Brand: **CODIFY LABS.** (orange dot, `#ec6636`).
- **Core:** Python 3.12 + FastAPI in `core\` (package is still named `buddy`), run with `uv run`.
  Listens on `127.0.0.1:47600`. Never publish this port.
- **Phone gateway:** `core\buddy\gateway.py` on `127.0.0.1:47610`. It is the only thing published, through Tailscale Funnel.
- **Notch app:** Tauri 2 + React in `apps\island`. The exe is `apps\island\src-tauri\target\release\buddy-island.exe`; it starts the core as its child.
- **Phone:**
  - **Link:** one fixed URL, `https://laptop-nnroaie1.tail05f645.ts.net`. It uses a passcode, plus the owner's one-time OK on the laptop for each new phone.
  - **iPhone:** the web app (PWA).
  - **Android:** an APK (`apps\android`, package `in.buddy.app`, label "Atlas"). The signing key is in `%USERPROFILE%\.buddy-android`.
- **Installer:** `.buddy-requests\installer\Atlas Setup 1.0.0.exe` (33 MB, per-user NSIS, unsigned), with a `README.txt` beside it.
  - The first run downloads Python, the libraries and the big models (about 3–5 GB).
  - The installed copy keeps its data in `%LOCALAPPDATA%\AtlasData` and installs to `%LOCALAPPDATA%\Atlas`.

### Main features (all on master)
- **Voice:**
  - sherpa-onnx wake word with an AGC Leveller, Silero VAD.
  - faster-whisper large-v3-turbo on the GPU with a Hinglish prompt and the owner's names.
  - Barge-in (talk over it), live words in the notch, "only my voice" voiceprint (CAM++).
  - Kokoro TTS female voice `hf_alpha`.
- **Brain routing (master today):**
  - Local rules go first: apps, volume, time, Spotify, YouTube, power, routines.
  - Then **Antigravity** (`agy` ACP session, Google AI Pro plan, Atlas's tools through `core\buddy\brain_mcp.py`).
  - Then the free AI providers.
  - **Claude only when the owner names it.**
- **Tools:** see and click the screen, check its own actions, web answers, read PDF and Word, routines on a schedule, shutdown/restart/sleep, YouTube that plays, Spotify desktop control through UI Automation.
- **Agents Office:** "CODIFY LABS." in 3D (three.js). It shows Claude/Codex/Antigravity agent sessions through hooks.
- **Self-building:** `core\buddy\agents\builder.py` lets Atlas add features to itself or create projects in a worktree, with cards before anything runs.
- **Phone extras:** live laptop screen on the phone (`screenshare.py`, mounted only in the gateway), Web Push.

---

## 2. What the owner wants (preferences — keep to these)

- **Brains (latest decision, 1 Dec):**
  - Normal tasks (chat, questions, search, research) go to the owner's **ChatGPT** through the Codex CLI, which is signed in with ChatGPT.
  - **Code** goes to **Antigravity**.
  - **Claude only when they say "use Claude"** (or name Claude).
  - Simple commands stay local and instant.
- **No offline Ollama model.** Their D: drive is broken. Ollama is set (user env `OLLAMA_MODELS=D:\Ollama\Models`) to a drive that doesn't exist, so the offline brain stays inert. Don't download a model unless asked.
- **No Liquid Glass.** They disliked it. A solid black notch is being merged (see section 4).
- **Everyday actions:** typing, keys, opening, searching and remembering run without cards. Risky actions ask.
- **Apps:** act inside the app the owner named (Spotify means the Spotify app, not Google).
- **Never claim success that wasn't verified.** Report with numbers.
- **Workflow:**
  - Plan and design until told to build; once told to build, work autonomously.
  - Use the Apple design skill (`apple-design`) for UI work.
- **Explanations:** plain, simple language, no jargon (the owner mixes English and Hindi). Short spoken replies from Atlas, with Hinglish when asked in Hinglish.
- **Safety rules the owner set:**
  - Never print Atlas's token or any key.
  - Never put the phone passcode in code, logs, chat or files. It is stored only as a scrypt hash in `<data>\phone_password`. The owner knows it. To set it again, use `phoneset.py` (section 6) with the passcode in an env var.
  - Never publish port 47600.
  - Don't play sounds or over-test the speakers. Mute first and restore the exact volume after.
  - Don't click around the owner's desktop without need.
  - Never use or share the owner's email or private data.

Memory files for Claude live on this machine (not per account) in
`C:\Users\Admin\.claude\projects\C--Shashwat-Projects-personal-assistant\memory\` (`MEMORY.md` is the index).
They were updated with the brain split and "no Liquid Glass".

---

## 3. State right now

### Git (`C:\Shashwat\Projects\personal-assistant`, branch `master`, nothing pushed)
| Commit | What |
|---|---|
| `c3c3f85` | Antigravity: when the chosen model is gone, use one it has at the chosen level (agy now only offers `gemini-4-hydrogen-*`) |
| `f237983` | Review fixes after the rename: wake spellings, phone input, sign-in, builds, routines |
| `4f438cf` | Atlas 1.0.0 installer build |
| `beb984f` | Rename Buddy to Atlas |
| `f8b7b34` | Phone sign-in: small opening, daily cap, card with Deny text |

Tests on master: core `uv run pytest -q` gives 3570+ passed, 1 skipped. `npx tsc --noEmit -p .` and `npm run build` pass.

### Running live (started about 09:44 on 1 Dec from master `c3c3f85`)
- `buddy-island.exe` (rebuilt today), its core on 47600, the gateway on 47610.
- Wake word `HEY ATLAS` / `ATLAS`; voice `hf_alpha`.
- Data folder `%LOCALAPPDATA%\AtlasDev`. It was moved from `%LOCALAPPDATA%\Buddy` on first start; the old folder is kept as a backup with a `MOVED TO ATLAS.txt` note. The log is `AtlasDev\buddy.log`.
- **Phone link is ON.** `tailscale funnel` sends 443 to 47610, and the core is no longer shared on the tailnet.
  - The phone passcode is set: a 4-digit PIN, so Settings shows a short-PIN note.
  - One device was approved at 11:18: "Windows computer, Chrome".
  - The public link was checked: the sign-in page loads, `/download/atlas.apk` serves the APK, `/api/screen/status` needs sign-in, and the core's endpoints give 404.
- The live log shows the internet check flapping ("internet looks down" / "is back") every few minutes. Fixed on the brains branch (section 4).
- The live log shows Groq STT is unavailable (no key) and is tried twice per utterance. The Spotify branch addresses the logging.
- System volume read 16%, not muted (12:2x). The volume has changed unexpectedly before (80%, then 32%); it's unknown what changes it.

### Installer
- `.buddy-requests\installer\Atlas Setup 1.0.0.exe`, SHA-256 `B52CD3994D190A2A6A776284F67CC1A4A45D62D2CF776CDBF0F0EA59ED782866`. Built from `c3c3f85`; the README beside it has the hash.
- Tested silently in a scratch folder: install, `--setup-dry-run`, uninstall.
- **It does not include the unmerged work in section 4.** Rebuild it after merging.

---

## 4. UNFINISHED: the last request (in progress when the account switched)

The owner asked for four things:
1. ChatGPT for normal tasks (chat, search, research), Antigravity for code, Claude when named.
2. No offline model download.
3. Remove Liquid Glass.
4. Fix "searching a song in Spotify and all not working".

The workflow running this was **stopped** after the builders. Nothing is merged yet. Three branches exist, each in a worktree under `.claude\worktrees\`. The full builder reports are in `.buddy-requests\tools\builder-reports-2026-12-01.txt`.

### Branch A — `worktree-wf_f9f895f3-526-1` (commit `d4c6bf9`), DONE and tested
"Brains by kind: ChatGPT for normal requests, Antigravity for code".

- **What it adds:**
  - `core\buddy\router\chatgpt.py`: one long-lived `codex app-server` (JSON-RPC over stdio) with a warm, **ephemeral** thread, streaming `assistant.partial`.
  - `core\buddy\router\kinds.py`: a local code-vs-normal classifier.
  - Changes in `router.py` and `llm.py`, and `apps\island\src\settings\BrainSettings.tsx`.
  - `tests\test_chatgpt_brain.py` (97 tests) with a fake app-server, `tests\fake_codex.py`.
- **Routing:**
  - Normal: ChatGPT, then Antigravity, then free AI.
  - Code: Antigravity, then ChatGPT, then free AI.
  - New settings `brain.normal` and `brain.code` replace `brain.everyday`.
  - The self-builder uses the code brain.
- **Safety:**
  - Read-only sandbox, Codex's shell tool off, approvals declined and logged (`chatgpt_permission declined`).
  - Only `-c` overrides: the owner's `~/.codex/config.toml`, `auth.json` and `hooks.json` are never written.
  - Hooks, plugins and the owner's own MCP servers are off for these sessions, so nothing shows up in the Agents Office (checked).
  - Atlas's tools come through the shared `brain_mcp.py` bridge (same risk rules, cards and phone limits). Web search marks the thread untrusted.
- **Account facts:**
  - The owner's ChatGPT account is on the **Free plan**. About 3% of a 30-day limit was used by the ~30 test prompts.
  - `gpt-5.6-sol` (in the owner's Codex config) is **refused** for this account. Only `gpt-5.6-terra` and `gpt-5.6-luna` are offered, so "Automatic" picks **luna** at low effort.
  - When the limit is reached, Antigravity answers until it resets.
- **Measured latency (typed, real Codex):**
  - Plain questions: first words median 1.24 s.
  - Searches: 6–8 s.
  - Research: 7 s.
  - A tool call through the bridge: 5.8 s.
  - A code request went to Antigravity: 4.3 s.
- **Search:** Atlas's own search failed that day (DuckDuckGo gave 202, Wikipedia 403), so ChatGPT uses its own web search and doesn't get `web_answer`. "search X" still opens Google as a local rule.
- **Internet check:** fixed. Five addresses are tried at once; it only counts as down after 3 failed checks in a row.
- **Ollama:** never in the provider list without a model. Settings calls it optional.
- **Settings > Brain:** "Who answers" choices, ChatGPT status, Restart / Sign in (runs `codex login` in a terminal, laptop only), model, effort, latency and limit.
- **Left:**
  - Voice use of ChatGPT is untried.
  - There's no `codex exec` fallback for very old Codex.
  - ChatGPT's search sources aren't shown in the notch.

### Branch B — `worktree-wf_f9f895f3-526-3` (commit `2c0ada8`), DONE and tested
"Notch: drop Liquid Glass for a solid black notch; solid phone tab bar".

- **What it changes:**
  - The notch is solid `#000` in light and dark, with a 1 px coloured key line for its state (periwinkle when listening or speaking, amber when it needs you, green when done).
  - Solid greys inside (`#141416`, `#222225`). No blur, sheen or shimmer.
  - The eyes still scan right-to-left.
  - The phone tab bar is solid.
  - The office "Follow" chip is solid. The 3D office is untouched.
- **Checks:**
  - Contrast was checked (all at least 4.5:1).
  - New `core\tests\test_solid_look.py`.
  - Before/after screenshots were in the old scratchpad (`...\scratchpad\noglass\`), which may be gone.
- **Left:**
  - Not seen in the real Tauri window yet: needs a rebuild.
  - Accent colour is still periwinkle. Making `#ec6636` the accent is the owner's call.

### Branch C — `worktree-wf_f9f895f3-526-2` (commit `01ed4dc`, **WIP**), song requests — PARTLY DONE
The builder was stopped mid-way. I committed its work as WIP; all 3675 core tests pass with it.

**Root cause, from the live log at 11:28 on 1 Dec:** "Hey Atlas, open Spotify" worked, but every follow-up was thrown away as "not speech":
- Whisper echoed the prompt's last example, "Kitne baje hain?", several times.
- Whisper looped "Heer in the. Heer song. Heer song. Heer song. Hee" (the owner asked for the song **Heer**).
- "Yeah, I saw one. Babira." was probably **Kabira**.
- The avg_logprob gibberish filter then dropped the whole utterance.
- Also: one "not speech" line was logged 14 times for one utterance.

**What the WIP changes:**
- **`voice\stt.py`:**
  - `collapse()` turns a loop into one copy of the words.
  - A low-confidence first reading is read again instead of dropped (`LOW_LOGPROB = -1.4`).
  - `bears_out` accepts a second reading that sounds alike (names' sound keys).
  - One log line per reading.
- **`router\context.py`:** right after Spotify or YouTube opens, "Heer song", "Kabira chalao" or just a known song or singer name plays it there (`_named_here`).
- **`tools\spotify.py`:**
  - Result rows now carry title plus singers.
  - Scoring prefers the song over the singer's card and avoids remix/slowed versions unless asked.
  - Commas are stripped from queries.
  - It waits for the right title to reach Windows' media session before saying what's playing.
- **Also:** `names.py`, `hinglish.py`, `rules.py`; tests in `tests\test_song_requests.py` (new), `test_spotify_and_basics.py`, `test_voice_gate.py`, `test_ordinary_talk.py`.

**Not done on C:**
- Synthetic-audio before/after measurements (Kokoro / SAPI clips with music-like noise through the real STT path).
- The real Spotify end-to-end check: at most a few runs, **mute first, restore the exact volume, confirm the track through the media session, pause after**.
- Checks for YouTube "play X" and the Groq double attempt.
- A HANDOFF note.

### What to do next (in order)
1. **Finish branch C.**
   - Work in `.claude\worktrees\wf_f9f895f3-526-2`. Set `BUDDY_MODELS_DIR=C:\Shashwat\Projects\personal-assistant\core\models`, because the worktree has no models.
   - Run the audio measurements and the muted real Spotify check, then add the HANDOFF note.
2. **Merge into master** with `--no-ff` in the order **A, then C, then B**, and run all checks after each merge:
   - `cd core; uv run pytest -q`
   - In `apps\island`: `npx tsc --noEmit -p .` and `npm run build`
   - `HANDOFF.md` has mixed CRLF/LF endings: keep every section and don't convert endings. Check with `git diff --ignore-cr-at-eol --stat`.
3. **Review**, ideally independent reviewers with different lenses:
   - **Brains and security:** Codex can't write files or run commands without a card; web-search prompt injection; phone restrictions.
   - **Voice:** "at last" talk mustn't wake it; noise must still be rejected; no phantom requests.
   - **UI:** screenshots of every notch state, Settings and the phone in light and dark.

   Then fix what reproduces.
4. **Rebuild and restart the live app** (section 6).
5. **Typed silent checks:**
   - A normal question goes to ChatGPT.
   - A code question goes to Antigravity.
   - "use Claude …" goes to Claude.
   - A Spotify follow-up phrase works.
   - The notch looks solid.
6. **Rebuild the installer** (section 6), test it silently, and update the SHA-256 in its `README.txt`.
7. Delete the merged branches and worktrees.
   - The empty folder `.claude\worktrees\wf_73248c1b-4eb-2` is held by some process; delete it when free.
   - `.claude\worktrees\agents-office` (branch `spotify-and-basics`) is an older worktree; check before removing.

---

## 5. Open issues and owner to-dos

**Owner to-dos:**
- Install the phone app: Android from the link, or iPhone through Safari, Share, Add to Home Screen. Sign in and press Allow on the laptop.
- Record the voiceprint in Settings.
- Back up `%USERPROFILE%\.buddy-android`, the APK signing key.
- Optionally listen to `.buddy-requests\voice-samples\*.wav` to pick a different female voice.

**Wake word:**
- Near the laptop it works as well as "Buddy" did (96% on synthetic clips).
- Quiet speech from across the room is caught about half as often as Buddy was (52% vs 84%).
- "At least" and "look at this list" can play the chime, then the transcript check drops them (`FORM_THRESHOLD["AT LESS"]` in `voice\wake.py`).

**Phone sign-in:**
- If a right passcode is denied, or nobody answers within 2 minutes, sign-in pauses for everyone until the owner presses "Let a Phone Sign In".
- There is a daily cap of 40 misses.

**Known limits:**
- **Echo:** Bluetooth speakers can make Atlas interrupt itself (barge-in on echo).
- **Installer:** unsigned, so SmartScreen warns ("More info", then "Run anyway"). The NSIS 2 GB limit makes a fully offline installer impossible.
- **Tests:** `core\tests\voice_loop_check.py` hangs at its third case. It did so before the rename too.

**Self-builder:** the checks it runs execute as the owner (not a sandbox); the card says so.

**Kept as internal names (don't rename):**
- The `buddy` package, `BUDDY_*` env vars, settings keys and ports.
- `__Host-buddy` cookie, `X-Buddy-Token`, the Credential Manager "Buddy" entry.
- `buddy-island.exe`, `buddy.db`, `buddy.log`.

---

## 6. How to do things (exact steps that work on this laptop)

**Machine:**
- RTX 4060 8 GB. Rust is in `%USERPROFILE%\.cargo\bin` (add it to PATH). uv and Node are installed.
- The shell's writes into AppData may be redirected by a sandbox: start GUI apps with `explorer.exe <exe>`, and keep helper files in the repo's git-ignored `.buddy-requests\`.

**Rebuild and restart the notch and core:**
```powershell
$p = Get-Process buddy-island -ErrorAction SilentlyContinue; if ($p) { taskkill /PID $p.Id /T /F }
Set-Location C:\Shashwat\Projects\personal-assistant\apps\island
$env:PATH = "$env:USERPROFILE\.cargo\bin;$env:PATH"; npm run tauri build -- --no-bundle
explorer.exe "C:\Shashwat\Projects\personal-assistant\apps\island\src-tauri\target\release\buddy-island.exe"
Invoke-RestMethod http://127.0.0.1:47600/health   # {"ok":true,"app":"buddy","version":"1.0.0"}
```
- `taskkill /T` on the island stops its core too; that's what the app's own Quit does.
- The core runs from source, so a Python-only change needs just the restart, not the build.
- The phone link survives restarts (Funnel is Tailscale config).

**Build the installer** (uses its own Cargo target folder; doesn't touch the running exe):
```powershell
Set-Location C:\Shashwat\Projects\personal-assistant; $env:PATH = "$env:USERPROFILE\.cargo\bin;$env:PATH"
powershell -ExecutionPolicy Bypass -File apps\island\src-tauri\installer\build-installer.ps1 -OutDir C:\Shashwat\Projects\personal-assistant\.buddy-requests\installer
```
- Silent test: `"Atlas Setup 1.0.0.exe" /S /NS /D=<scratch>\app`.
- Then run `<scratch>\app\Atlas.exe --setup-dry-run` with `BUDDY_DATA_DIR` set to a scratch folder.
- Then run `uninstall.exe /S`.

**Typed, silent tests against the live core** (typed requests are never spoken). Helpers are in `.buddy-requests\tools\`; they read the core key from `%LOCALAPPDATA%\AtlasDev\token` and never print it.
- Ask Atlas something: `uv run --project core python .buddy-requests\tools\askatlas.py "what time is it" 30`
- Core messages: `uv run --project core python .buddy-requests\tools\phoneset.py brain.status`, or `phone.link.on`, `phone.link.off`.
- Set the phone passcode: `$env:ATLAS_PW='<passcode>'; uv run --project core python .buddy-requests\tools\phoneset.py password; Remove-Item Env:ATLAS_PW`
  - The rule is 4+ digits or 8+ characters.
  - Settings > Phone in the notch also has passcode + confirm fields.

**Test cores:** for live-like tests, start a core on a free port with `BUDDY_PORT=477xx`, `BUDDY_DATA_DIR=<temp>` and `BUDDY_NO_SOUND=1`. Never test on 47600/47610.

**Delegated agents:** when handing work to subagents or workflows, tell them plainly that the brief is the owner's real current request. Earlier agents refused work because they misread older messages in the transcript.

---

## 7. Timeline of this conversation (so nothing is lost)

1. Compared with github.com/bhavye-thakkar/monday and listed the missing features. The owner picked 12:
   - Natural Hindi voice, interrupt by talking, live words, only my voice.
   - See and click the screen, check its own actions, free web answers, PDF and Word.
   - Scheduled routines, shutdown/restart/sleep, YouTube really plays, offline brain.

   All built and merged.
2. Phone: one fixed link with no QR code, an iPhone web app, an Android APK, and the live PC screen on the phone. Done; the link is on.
3. Antigravity as the brain (the free APIs failed), and Atlas building itself and other projects. Done.
   - Later changed: ChatGPT for normal tasks, Antigravity for code (branch A).
4. Rename Buddy to Atlas. Done, including the wake word, data folder move and APK label. The owner kept the plan (no Flutter app).
5. UI:
   - Office redesigned as "CODIFY LABS." in 3D, after the owner's logo and an Instagram reel reference.
   - Notch eyes look right-to-left, and the notch shows more inside.
   - Thicker sound effects (about -14 LUFS) and the female voice `hf_alpha`.
   - Liquid Glass was added, then the owner disliked it, so it is being removed (branch B).
6. Overnight goal: "complete Atlas, add the phone passcode, make an installer to plug and play anywhere". Done:
   - Passcode set (hashed).
   - Installer 1.0.0 built and tested.
   - Reviews found 11 issues, including 2 serious ones; all fixed.
7. Morning:
   - The owner asked about the offline brain: D: is broken, so no model will be downloaded.
   - Then asked for the brain split, no Liquid Glass, and the Spotify fix (section 4, unfinished).
   - Then asked for this handover.

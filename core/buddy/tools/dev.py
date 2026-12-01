"""Atlas working on its own code: opens Claude Code in Atlas's repository with your request.

Claude Code opens in the Claude desktop app's Code tab when the app is installed, otherwise in
a terminal window you can watch and type into. Its permission
requests (edits, commands) come to the notch through Atlas's Claude Code hooks, so
nothing changes without your OK. Atlas itself is not restarted; Claude says when a
restart is needed.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time

from .. import config
from ..agents import launch
from ..agents.launch import _claude_cli, _ps_quote
from .registry import ToolError, tool

PROMPT = """You are working on Atlas's own source code: the voice assistant in this repository, which \
lives in a notch at the top of the user's Windows laptop. The user asked Atlas, by voice:

{request}

Start by reading README.md and SYSTEM_DESIGN.md (its As built section) for the layout: core/ is the Python \
service, apps/island is the notch (Tauri + React), apps/chrome-extension is the browser extension.

- If they asked for ideas, a review or what could be better: look through the relevant code and reply \
with a short, prioritised list (what, why, how big), then ask which ones to do. Don't change code yet.
- If they asked for a specific change: make it, keep it small, run the core tests \
(cd core; uv run pytest -q), and summarise what changed in plain words.
- Don't restart Atlas yourself. If the change needs a restart (core or notch), say so at the end.
- Don't commit unless the user asks."""


@tool("work_on_my_code",
      "Open Claude Code on Atlas's own source code with the user's request: to review Atlas and suggest "
      "improvements, fix a bug in Atlas, or change how Atlas works. Use whenever the user asks Atlas to look at, "
      "improve or change its own code. Pass the user's request in their words.",
      {"request": {"type": "string", "description": "What the user wants done to Atlas's code"}}, ["request"],
      summary_fn=lambda a: f"Open Claude Code on Atlas's own code to:\n{a.get('request', '')}",
      # Said by you, it runs at once. Asked for by an AI (which may have read a web page or the
      # screen), it shows a card with the full request first.
      model_risk="confirm")
def work_on_my_code(request: str) -> str:
    request = request.strip()
    if not request:
        raise ToolError("say what to look at or change")
    # The request goes in a file and never on the command line, so nothing in it can be read
    # as a command or a flag. The file is inside the repo, not AppData: Windows redirects
    # AppData writes from packaged apps (Atlas started from the Claude app, for example),
    # so the new terminal wouldn't see it.
    d = config.REPO_DIR / ".buddy-requests"
    d.mkdir(parents=True, exist_ok=True)
    prompt_file = d / f"request-{int(time.time())}.md"
    prompt_file.write_text(PROMPT.format(request=request), encoding="utf-8")
    repo = str(config.REPO_DIR)
    first = f"Read {prompt_file.relative_to(config.REPO_DIR).as_posix()} and do what it asks."
    if launch.desktop_available():
        # The Claude app's Code tab keeps the session in its list. It prefills the prompt and
        # waits for the user to confirm the folder and press Enter.
        msg = launch.new_desktop_code(repo, first)
        if "Claude app" in msg:
            return "Opened Claude Code on my code in the Claude app. Confirm the folder there and press Enter."
        return msg
    exe = _claude_cli()
    ps =f"& {_ps_quote(exe)} {_ps_quote(first)}"
    # A fresh, ordinary session: drop markers inherited from any Claude Code that started Atlas
    # (they turn off transcript saving and make it act as a child session).
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("CLAUDECODE", "CLAUDE_CODE_"))}
    wt = shutil.which("wt")
    if wt and ";" not in ps + repo:  # Windows Terminal treats ';' as its own command separator
        cmd = [wt, "-w", "new", "--title", "Atlas: own code", "-d", repo,
               "powershell", "-NoLogo", "-NoExit", "-Command", ps]
        subprocess.Popen(cmd, cwd=repo, env=env)
    else:
        subprocess.Popen(["powershell", "-NoLogo", "-NoExit", "-Command", ps], cwd=repo, env=env,
                         creationflags=subprocess.CREATE_NEW_CONSOLE)
    return "Opened Claude Code on my code in a new window. Its questions will show up here for your OK."


# ------------------------------------------------------------------ building itself and new projects (agents/builder.py)

_AGENT = {"type": "string", "enum": ["claude", "antigravity", "codex"],
          "description": "Only when the user named the coding agent to use"}


@tool("build_feature",
      "Add a feature to Atlas itself: a coding agent edits a separate copy of Atlas's code, Atlas asks before "
      "running its tests, then asks again before updating and restarting. Use for \"add a feature to yourself\", "
      "\"teach yourself to ...\". Pass the feature in the user's words.",
      {"request": {"type": "string", "description": "The feature, in the user's words"}, "agent": _AGENT},
      ["request"],
      summary_fn=lambda a: f"Build this into Atlas (a coding agent edits a separate copy; I'll ask before running its tests and before updating):\n{a.get('request', '')}",
      model_risk="confirm")
async def build_feature(request: str, agent: str | None = None) -> str:
    from ..agents import builder

    return await builder.start_self_build(request, agent if agent in builder.AGENTS else None)


@tool("new_project",
      "Start a new coding project: makes a folder in the projects folder, sets up git, and a coding agent builds "
      "a first version there. Use for \"create a new project called X that does Y\".",
      {"name": {"type": "string", "description": "The project's name"},
       "what": {"type": "string", "description": "What it should do, in the user's words"}, "agent": _AGENT},
      ["name"],
      summary_fn=lambda a: f"Start a new project called {a.get('name', '')}:\n{a.get('what', '')}",
      model_risk="confirm")
async def new_project(name: str, what: str = "", agent: str | None = None) -> str:
    from ..agents import builder

    return await builder.start_project(name, what, agent if agent in builder.AGENTS else None)

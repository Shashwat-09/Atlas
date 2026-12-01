"""Atlas building itself, and new projects, with a coding agent (Claude Code, Antigravity or Codex).

"Add a feature to yourself: X"
  1. A new git worktree of Atlas's own repository, on a branch of its own (atlas/<x>), in Atlas's
     data folder. The live copy is never touched while the agent works.
  2. The agent runs there, headless, with a brief. It may only edit files inside that folder: its
     commands are turned off (Antigravity with Atlas's own session settings, "request-review" and no
     allow-list, which headless mode turns into "denied"; Claude Code with its shell tools disallowed;
     Codex in its workspace sandbox, asking for anything not known safe), whatever the user's own
     settings allow. It runs in a job object, so it ends with the core, and Settings > Brain can stop it.
  3. Atlas commits what changed, with git pointed at the copy's git folder in the main repository (never
     found through the .git file in the copy, which the agent could rewrite) and with hooks and the like
     off; if the agent touched git's own files, nothing runs. Running the tests runs code the agent wrote,
     so a card asks first ("Run the checks?"), naming changed install and test set-up files and saying
     plainly that the checks run as the user (secret-looking variables left out and a data folder of
     their own, but no sandbox). The notch's packages are installed into the copy (npm ci), never linked
     to the live copy's node_modules.
  4. A card: "Atlas built X: N files changed, tests pass. Update and restart?" Allow merges the branch
     into the branch the main copy is on and restarts Atlas (the core stops once and the notch starts
     it again; when the notch's code changed, a detached helper waits for Atlas to stop, rebuilds the
     notch and starts it). Deny keeps the branch. Nothing is ever pushed.

"Create a new project called X that does Y"
  A folder X under the projects folder (asked on first use, then remembered), git init, and the agent
  starts there with the brief (edits only, as above). Atlas commits what it made.

Which agent: the one named in the request ("with Claude Code"), else Settings > Brain > Building, else
Antigravity, else Codex, else Claude Code (Claude only when nothing else is installed).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import config, confirm, db
from ..bus import bus

log = logging.getLogger("buddy.builder")

AGENTS = ("claude", "antigravity", "codex")
LABEL = {"claude": "Claude Code", "antigravity": "Antigravity", "codex": "Codex"}
AGENT_TIMEOUT = 60 * 60
CHECK_TIMEOUT = 25 * 60
CARD_TIMEOUT = 12 * 3600  # the owner may be away; the card waits
UI_DIR = Path("apps") / "island"

SELF_BRIEF = """You are adding to Atlas (code name Buddy), the voice assistant in this repository: a Windows \
laptop assistant with a notch at the top of the screen. The user asked for this, by voice:

{what}

You are in a separate git worktree on branch {branch}; the live Atlas is elsewhere and keeps running.
- First read HANDOFF.md (the last sections) and SYSTEM_DESIGN.md, then the code you will change.
- Make the change in this folder only. Keep it small and in the style of the code around it. Plain, short \
wording for anything the user sees; user-facing name is "Atlas".
- Add or update tests in core/tests (fakes only: no network, microphone, speakers or opening apps).
- You can't run commands or tests here: they are turned off for you. Edit files only. After you finish,
  Atlas commits your work and runs the core tests (and the notch type check and build if you changed
  apps/island), so read the code carefully and keep the tests right.
- Don't try to commit, push, restart Atlas, or call the live Atlas on port 47600.
- End with two short lines: what you changed, and anything the user must do."""

PROJECT_BRIEF = """This is a new project called {name}. The user asked for it by voice:

{what}

- Build a small first working version in this folder, with a README.md saying how to run it.
- Keep it simple; pick common, well-known tools. Add a few tests if the language makes that easy.
- You can't run commands here (they are turned off for you): edit files only. Atlas commits your work.
- End with two short lines: what you built and how to run it."""


@dataclass
class Job:
    id: str
    kind: str  # "self" or "project"
    what: str
    agent: str
    folder: Path
    branch: str = ""
    base: str = ""
    state: str = "starting"  # starting | working | checking | waiting | merged | kept | failed | done
    note: str = ""
    started: float = field(default_factory=time.time)
    task: asyncio.Task | None = None
    # Where git keeps this job's repository, outside anything the agent may write (see job_git), and how
    # the git files in its folder looked before the agent ran.
    gitdir: Path | None = None
    gitfile: bytes = b""
    gitsnap: dict[str, bytes] = field(default_factory=dict)


JOBS: dict[str, Job] = {}


# ------------------------------------------------------------------ which agent

def repo_dir() -> Path:
    return config.REPO_DIR


def agent_exe(agent: str) -> str | None:
    if agent == "claude":
        from .launch import _claude_cli

        with contextlib.suppress(Exception):
            exe = _claude_cli()
            if exe and Path(exe).is_file():
                return exe
        return shutil.which("claude")
    if agent == "antigravity":
        from ..router import antigravity

        return antigravity.exe_path()
    if agent == "codex":
        found = shutil.which("codex")
        local = os.environ.get("LOCALAPPDATA")
        if not found and local:
            p = Path(local) / "Programs" / "OpenAI" / "Codex" / "bin" / "codex.exe"
            found = str(p) if p.is_file() else None
        return found
    return None


def named_agent(text: str) -> str | None:
    t = text.lower()
    if re.search(r"\bclaude\b", t):
        return "claude"
    if re.search(r"\b(?:antigravity|anti gravity|agy|gemini)\b", t):
        return "antigravity"
    if re.search(r"\bcodex\b", t):
        return "codex"
    return None


def pick_agent(text: str = "") -> str | None:
    """The agent named in the request, else the one chosen in Settings, else the brain chosen for code
    (Settings > Brain: Antigravity by default, or ChatGPT, which builds with Codex), then the others."""
    from ..router import kinds

    named = named_agent(text)
    if named:
        return named if agent_exe(named) else None
    chosen = db.get_setting("build.agent")
    usual = ["codex", "antigravity", "claude"] if kinds.choice("code") == "chatgpt" else ["antigravity", "codex", "claude"]
    order = ([chosen] if chosen in AGENTS else []) + usual
    return next((a for a in order if agent_exe(a)), None)


# Antigravity, for a build: commands ask ("request-review"), and no allow-list of the user's applies.
# Headless (-p) can't ask, so it denies them. Session-only settings: the user's own are never changed.
AGY_BUILD_SETTINGS = {"toolPermission": "request-review", "permissions": {"allow": []}}
# Claude Code's tools that run commands. Disallowed tools win over any allow rule in the user's settings.
CLAUDE_NO_COMMANDS = "Bash,PowerShell,BashOutput,KillShell,KillBash"
# The flags each agent's command needs; an older version without them isn't used for building.
NEEDED_FLAGS = {"claude": ("--disallowedTools",), "antigravity": ("--settings", "--sandbox"),
                "codex": ("--sandbox", "--config")}


def agy_build_settings() -> Path:
    path = config.DATA_DIR / "builds" / "antigravity-build-settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(AGY_BUILD_SETTINGS), encoding="utf-8")
    return path


def agent_command(agent: str, exe: str, first: str) -> list[str]:
    """How each agent runs one task headless: it may edit files inside its folder, and run no commands,
    whatever the user's own settings for that agent allow (Atlas runs the checks itself, after a card)."""
    if agent == "claude":
        return [exe, "-p", first, "--permission-mode", "acceptEdits", "--disallowedTools", CLAUDE_NO_COMMANDS]
    if agent == "antigravity":
        return [exe, "-p", first, "--mode", "accept-edits", "--sandbox", "--settings", str(agy_build_settings())]
    return [exe, "exec", "--sandbox", "workspace-write", "-c", 'approval_policy="untrusted"',
            "-c", "sandbox_workspace_write.network_access=false", "--skip-git-repo-check", first]


_SAFE_CHECKED: dict[str, str] = {}


def agent_safe(agent: str, exe: str) -> str:
    """"" when this agent's version has the flags that keep it to edits; else why it can't build."""
    if agent in _SAFE_CHECKED:
        return _SAFE_CHECKED[agent]
    args = [exe, "exec", "--help"] if agent == "codex" else [exe, "--help"]
    try:
        out = subprocess.run(args, capture_output=True, text=True, timeout=30, encoding="utf-8", errors="replace",
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        text = (out.stdout or "") + (out.stderr or "")
    except (OSError, subprocess.SubprocessError) as e:
        return f"I couldn't check {LABEL[agent]}: {e}"
    missing = [f for f in NEEDED_FLAGS.get(agent, ()) if f not in text]
    why = (f"This version of {LABEL[agent]} can't be limited to editing files ({', '.join(missing)} missing), "
           "so I won't let it build. Update it, or pick another agent in Settings, Brain.") if missing else ""
    _SAFE_CHECKED[agent] = why
    return why


# Files that change how things are installed or how the tests start: shown on the checks card.
SETUP_NAMES = {"pyproject.toml", "uv.lock", "package.json", "package-lock.json", "conftest.py", "setup.py",
               "setup.cfg", "pytest.ini", "tox.ini", ".npmrc", "tsconfig.json", "requirements.txt",
               "sitecustomize.py", "usercustomize.py", "cargo.toml", "build.rs"}


def setup_files(files: list[str]) -> list[str]:
    out = []
    for f in files:
        name = f.replace("\\", "/").rsplit("/", 1)[-1].lower()
        if name in SETUP_NAMES or name.endswith(".pth") or re.match(r"(vite|vitest|postcss|tailwind)\.config\.", name):
            out.append(f)
    return out


def checks(folder: Path, ui_changed: bool) -> list[tuple[str, list[str], Path]]:
    """The checks a self-build must pass: the core tests, and the notch build when its code changed.
    The notch's packages are installed into the copy itself, never linked to the live copy's."""
    out = [("core tests", ["uv", "run", "--frozen", "pytest", "-q", "-p", "no:cacheprovider"], folder / "core")]
    if ui_changed:
        npx = shutil.which("npx") or "npx"
        npm = shutil.which("npm") or "npm"
        out += [("notch packages", [npm, "ci", "--no-audit", "--no-fund"], folder / UI_DIR),
                ("notch type check", [npx, "tsc", "--noEmit", "-p", "."], folder / UI_DIR),
                ("notch build", [npm, "run", "build"], folder / UI_DIR)]
    return out


# What the checks card says about running them. It is not a sandbox, and the card must not suggest one: the
# checks run as the user, so they can read Atlas's key (and with it control the live Atlas), its data, and
# anything else the account can reach. check_env only leaves secret-looking environment variables out.
CHECKS_RUN_AS_YOU = ("Checking runs its code and tests on this laptop as you: they can read and change anything "
                     "your account can, including Atlas's own key and data, your files and signed-in apps. "
                     "Settings that look like secrets are left out of their environment and they get a data "
                     "folder of their own, but that is not a sandbox: allow it only if you trust what changed.")

_SECRET = re.compile(r"TOKEN|SECRET|PASSWORD|PASSWD|API_?KEY|_KEY$|CREDENTIAL|AUTH|COOKIE|SESSION", re.I)


def check_env(data_dir: Path) -> dict[str, str]:
    """The checks' environment: the agent's, without anything that looks like a secret, and a data folder
    of their own (never Atlas's live one)."""
    env = {k: v for k, v in _agent_env().items() if not _SECRET.search(k)}
    data_dir.mkdir(parents=True, exist_ok=True)
    env["BUDDY_DATA_DIR"] = str(data_dir)
    return env


# ------------------------------------------------------------------ keeping agents tied to the core

_JOB_HANDLE: Any = None


def contain(pid: int) -> None:
    """Put a process (and what it starts) in a job object that ends when the core ends."""
    global _JOB_HANDLE
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.OpenProcess.restype = wintypes.HANDLE
        if _JOB_HANDLE is None:
            job = k32.CreateJobObjectW(None, None)
            if not job:
                return

            class BASIC(ctypes.Structure):
                _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                            ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                            ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                            ("SchedulingClass", wintypes.DWORD)]

            class IO(ctypes.Structure):
                _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rb", "wb", "ob")]

            class EXT(ctypes.Structure):
                _fields_ = [("Basic", BASIC), ("Io", IO), ("ProcessMemoryLimit", ctypes.c_size_t),
                            ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                            ("PeakJobMemoryUsed", ctypes.c_size_t)]

            info = EXT()
            info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not k32.SetInformationJobObject(wintypes.HANDLE(job), 9, ctypes.byref(info), ctypes.sizeof(info)):
                k32.CloseHandle(wintypes.HANDLE(job))
                return
            _JOB_HANDLE = job  # kept open for the core's life; closing it (the core ending) ends the agents
        proc = k32.OpenProcess(0x0001 | 0x0100, False, pid)  # PROCESS_TERMINATE | PROCESS_SET_QUOTA
        if proc:
            k32.AssignProcessToJobObject(wintypes.HANDLE(_JOB_HANDLE), wintypes.HANDLE(proc))
            k32.CloseHandle(wintypes.HANDLE(proc))
    except Exception as e:  # never stop a build over this
        log.info("couldn't tie pid %s to the core: %s", pid, e)


# ------------------------------------------------------------------ running things

async def run(cmd: list[str], cwd: Path, timeout: float, log_path: Path | None = None,
              env: dict[str, str] | None = None) -> tuple[int, str]:
    """Run a program with no window; its output goes to log_path. Ended when the job is cancelled, and
    with the core (job object)."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    out_f = open(log_path, "ab") if log_path else None
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, cwd=str(cwd), stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT, env=env, creationflags=flags)
        contain(proc.pid)
        chunks: list[bytes] = []

        async def pump() -> None:
            assert proc.stdout is not None
            async for line in proc.stdout:
                chunks.append(line)
                if out_f:
                    out_f.write(line)
                    out_f.flush()
        try:
            await asyncio.wait_for(asyncio.gather(pump(), proc.wait()), timeout)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            with contextlib.suppress(Exception):
                _kill_tree(proc.pid)
            raise
        return proc.returncode or 0, b"".join(chunks).decode("utf-8", "replace")
    finally:
        if out_f:
            out_f.close()


def _kill_tree(pid: int) -> None:
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        os.kill(pid, 9)


async def git(*args: str, cwd: Path) -> tuple[int, str]:
    return await run(["git", *args], cwd, 120)


# Git settings that would run a program, turned off for every git command in an agent's folder. Together with
# an explicit GIT_DIR (job_git), nothing the agent wrote can make Atlas's own git commands run its code.
SAFE_GIT = ("-c", "core.fsmonitor=false", "-c", f"core.hooksPath={os.devnull}", "-c", "diff.external=",
            "-c", "core.sshCommand=", "-c", "core.pager=", "-c", "core.editor=")


async def job_git(job: Job, *args: str) -> tuple[int, str]:
    """git in a job's folder. Git never finds the repository through files the agent could have written (the
    worktree's .git file, a .git folder inside): GIT_DIR and GIT_WORK_TREE are given, and hooks, fsmonitor
    and external diff programs are off. Commits pass --no-verify."""
    if job.gitdir is None:
        raise RuntimeError("the copy's git folder isn't known")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env["GIT_DIR"] = str(job.gitdir)
    env["GIT_WORK_TREE"] = str(job.folder)
    return await run(["git", *SAFE_GIT, *args], job.folder, 120, env=env)


async def _worktree_gitdir(repo: Path, folder: Path) -> Path:
    """The admin folder `git worktree add` made for this copy (<repo>/.git/worktrees/<name>), read before the
    agent runs and checked to be in the main repository's own git folder."""
    text = (folder / ".git").read_text(encoding="utf-8", errors="replace").strip()
    m = re.match(r"gitdir:\s*(.+)$", text)
    if not m:
        raise RuntimeError("the copy's .git file isn't what git wrote")
    gitdir = Path(m.group(1).strip())
    if not gitdir.is_absolute():
        gitdir = folder / gitdir
    code, common = await git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=repo)
    if code or not common.strip():
        raise RuntimeError("couldn't find my own repository's git folder")
    if gitdir.resolve().parent != (Path(common.strip()) / "worktrees").resolve():
        raise RuntimeError("the copy's .git file points outside my own repository")
    return gitdir.resolve()


def _git_files(gitdir: Path) -> dict[str, bytes]:
    """Every file in a .git folder, by its path, with a hash of what it holds (no folder links followed)."""
    import hashlib

    out: dict[str, bytes] = {}
    for root, dirs, files in os.walk(gitdir, followlinks=False):
        for name in files:
            p = Path(root) / name
            try:
                out[str(p.relative_to(gitdir))] = hashlib.sha256(p.read_bytes()).digest()
            except OSError:
                out[str(p.relative_to(gitdir))] = b"?"
        for name in dirs:
            p = Path(root) / name
            if p.is_symlink() or os.path.isjunction(p):
                out[str(p.relative_to(gitdir))] = b"link"
    return out


def _nested_git(folder: Path, top: bool) -> str:
    """A .git (file or folder) anywhere in the folder other than the one git made at the top, or ""."""
    for root, dirs, files in os.walk(folder, followlinks=False):
        here = Path(root)
        for name in [*dirs, *files]:
            if name.lower() == ".git" and not (top and here == folder):
                return str((here / name).relative_to(folder))
        dirs[:] = [d for d in dirs if d.lower() != ".git"]
    return ""


def git_tampered(job: Job) -> str:
    """Why git mustn't run in this job's folder now: the agent changed the git files there, or "" when they
    are as git left them before the agent ran."""
    dotgit = job.folder / ".git"
    if job.kind == "self":
        try:
            same = dotgit.is_file() and not dotgit.is_symlink() and dotgit.read_bytes() == job.gitfile
        except OSError:
            same = False
        if not same:
            return "the copy's .git file was changed"
    else:
        if not dotgit.is_dir() or dotgit.is_symlink() or os.path.isjunction(dotgit):
            return "the project's .git folder was replaced"
        if _git_files(dotgit) != job.gitsnap:
            return "files in the project's .git folder were changed"
    nested = _nested_git(job.folder, top=True)
    if nested:
        return f"a git folder was added inside it ({nested})"
    return ""


def slug(text: str, limit: int = 32) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (s[:limit].rstrip("-") or "change")


def _agent_env() -> dict[str, str]:
    # A fresh, ordinary session: no markers from a Claude Code that may have started Atlas.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("CLAUDECODE", "CLAUDE_CODE_"))}
    env["BUDDY_MODELS_DIR"] = str(config.MODELS_DIR)
    env.pop("BUDDY_PORT", None)
    env.pop("BUDDY_DATA_DIR", None)
    return env


def _tail(text: str, n: int = 500) -> str:
    text = text.strip()
    return text if len(text) <= n else "…" + text[-n:]


async def _notify(title: str, body: str) -> None:
    await bus.emit("notify", {"kind": "message", "title": title, "body": body})


async def _state(job: Job, state: str, note: str = "") -> None:
    job.state, job.note = state, note or job.note
    await bus.emit("build.state", {"jobs": jobs()})


def jobs() -> list[dict[str, Any]]:
    return [{"id": j.id, "kind": j.kind, "what": j.what, "agent": LABEL.get(j.agent, j.agent), "folder": str(j.folder),
             "branch": j.branch, "state": j.state, "note": j.note, "started": j.started} for j in JOBS.values()]


# ------------------------------------------------------------------ building itself

async def start_self_build(what: str, agent: str | None = None) -> str:
    what = what.strip().rstrip(".")
    if not what:
        return "Say what to add, like: add a feature to yourself: a button to repeat the last answer."
    agent = agent or pick_agent(what)
    if agent is None:
        return "No coding agent is installed (Antigravity, Codex or Claude Code), so I can't build that."
    why = await asyncio.to_thread(agent_safe, agent, agent_exe(agent) or "")
    if why:
        return why
    if any(j.kind == "self" and j.state in ("starting", "working", "checking") for j in JOBS.values()):
        return "I'm already building something for myself. I'll take this one after it."
    jid = f"{time.strftime('%Y%m%d-%H%M%S')}-{slug(what, 24)}"
    job = Job(jid, "self", what, agent, config.DATA_DIR / "builds" / jid / "atlas", branch=f"atlas/{slug(what)}-{jid[:8]}")
    JOBS[jid] = job
    job.task = asyncio.create_task(_self_build(job), name=f"build-{jid}")
    return f"Okay, I'm building that into myself with {LABEL[agent]}. I'll show you when it's ready."


async def _self_build(job: Job) -> None:
    repo, folder = repo_dir(), job.folder
    logs = folder.parent
    try:
        logs.mkdir(parents=True, exist_ok=True)
        code, base = await git("rev-parse", "--abbrev-ref", "HEAD", cwd=repo)
        job.base = base.strip()
        if code or not job.base or job.base == "HEAD":
            raise RuntimeError("my own repository isn't on a branch")
        code, out = await git("worktree", "add", "-b", job.branch, str(folder), job.base, cwd=repo)
        if code:
            raise RuntimeError(f"couldn't make a separate copy: {_tail(out, 200)}")
        # Read before the agent runs: from here on, git only ever uses this folder, never the .git file.
        job.gitdir = await _worktree_gitdir(repo, folder)
        job.gitfile = (folder / ".git").read_bytes()
        brief = logs / "brief.md"
        brief.write_text(SELF_BRIEF.format(what=job.what, branch=job.branch), encoding="utf-8")
        await _state(job, "working")
        await _notify(f"Building: {job.what}", f"{LABEL[job.agent]} is working on it in a separate copy.")
        exe = agent_exe(job.agent)
        if exe is None:
            raise RuntimeError(f"{LABEL[job.agent]} isn't installed")
        code, out = await run(agent_command(job.agent, exe, f"Read {brief} and do what it asks."), folder,
                              AGENT_TIMEOUT, logs / "agent.log", env=_agent_env())
        summary = _tail(out, 600)
        # The agent may only write files, but git reads some of them (a .git file pointing at a git folder
        # of its making, with a config that runs a program): if it touched those, git doesn't run at all.
        why = git_tampered(job)
        if why:
            await _state(job, "failed", f"Stopped: {why}")
            await _notify(f"Stopped building: {job.what}",
                          f"{LABEL[job.agent]} changed git's own files ({why}), so I didn't commit or run anything. "
                          f"Look at the copy in {folder} before you use it, or delete it.")
            return
        # Atlas commits the work itself (the agent was told not to).
        await job_git(job, "add", "-A")
        code, status = await job_git(job, "status", "--porcelain")
        if not status.strip():
            await _state(job, "done", f"{LABEL[job.agent]} didn't change anything.")
            await _notify(f"Nothing built: {job.what}", f"{LABEL[job.agent]} didn't change any files.\n{summary}")
            await _drop_worktree(job, keep_branch=False)
            return
        await job_git(job, "-c", "user.name=Atlas", "-c", "user.email=atlas@localhost", "commit", "-q",
                      "--no-verify", "-m", f"Atlas: {job.what[:72]}\n\nBuilt by {LABEL[job.agent]} on request.")
        _, names = await job_git(job, "diff", "--no-ext-diff", "--no-textconv", "--name-only",
                                 f"{job.base}...{job.branch}")
        files = [n for n in names.splitlines() if n.strip()]
        _, stat = await job_git(job, "diff", "--no-ext-diff", "--no-textconv", "--stat", f"{job.base}...{job.branch}")
        ui_changed = any(f.replace("\\", "/").startswith("apps/island/") for f in files)
        n = len(files)
        # The tests and the build run code the agent wrote: nothing of it runs before you say so.
        await _state(job, "waiting", "Run the checks?")
        setup = setup_files(files)
        warn = (f"\n\nIt also changed how things are installed or how the tests start: {', '.join(setup)}. "
                "Look at these before you allow it.") if setup else ""
        detail = (f"{LABEL[job.agent]} changed {n} file{'s' if n != 1 else ''}:\n{_tail(stat, 900)}\n\n"
                  f"{CHECKS_RUN_AS_YOU} Nothing is merged yet.{warn}\n\nBranch {job.branch}.")
        choice = await confirm.ask(f"Run the checks for {job.what[:70]}?", detail, kind="build", timeout=CARD_TIMEOUT)
        if choice != "allow":
            await _state(job, "kept", f"Not checked; kept on branch {job.branch}")
            await _drop_worktree(job, keep_branch=True)
            await _notify("Kept without checking", f"Nothing of it ran. It's on branch {job.branch}.")
            return
        await _state(job, "checking")
        failed = ""
        for label, cmd, cwd in checks(folder, ui_changed):
            c, out = await run(cmd, cwd, CHECK_TIMEOUT, logs / "checks.log", env=check_env(logs / "check-data"))
            if c:
                failed = f"{label} failed:\n{_tail(out, 400)}"
                break
        if failed:
            await _state(job, "kept", "Checks failed")
            await _notify(f"Atlas couldn't finish: {job.what}",
                          f"{n} file{'s' if n != 1 else ''} changed, but {failed}\nKept on branch {job.branch}.")
            await _drop_worktree(job, keep_branch=True)
            return
        await _state(job, "waiting")
        detail = (f"{n} file{'s' if n != 1 else ''} changed, tests pass. Update and restart?\n\n{_tail(stat, 1200)}"
                  f"\n\n{LABEL[job.agent]} said: {summary}\n\nBranch {job.branch}. Nothing is pushed.")
        choice = await confirm.ask(f"Atlas built {job.what[:80]}", detail, kind="build", timeout=CARD_TIMEOUT)
        if choice != "allow":
            await _state(job, "kept", f"Kept on branch {job.branch}")
            await _drop_worktree(job, keep_branch=True)
            await _notify("Update not applied", f"Kept on branch {job.branch}.")
            return
        await _drop_worktree(job, keep_branch=True)
        msg = await merge(job)
        if msg:
            await _state(job, "kept", msg)
            await _notify("Update not applied", msg)
            return
        await _state(job, "merged", "Updated; restarting")
        await _notify("Atlas updated", f"{job.what}. Restarting now.")
        await restart(ui_changed)
    except asyncio.CancelledError:
        await _state(job, "failed", "Stopped")
        with contextlib.suppress(Exception):
            await _drop_worktree(job, keep_branch=True)
        raise
    except Exception as e:
        log.exception("self build failed")
        await _state(job, "failed", str(e))
        await _notify(f"Atlas couldn't build: {job.what}", str(e))
        with contextlib.suppress(Exception):
            await _drop_worktree(job, keep_branch=True)


async def _drop_worktree(job: Job, keep_branch: bool) -> None:
    repo = repo_dir()
    # Copies made by an older Atlas linked the main copy's packages: that link goes first, so removing
    # the copy can't reach into them. (The notch's packages are now installed into the copy.)
    junction = job.folder / UI_DIR / "node_modules"
    with contextlib.suppress(OSError):
        if os.path.isjunction(junction):
            os.rmdir(junction)  # removes the link only
        elif junction.is_symlink():
            junction.unlink()
    if os.path.isjunction(junction) or junction.is_symlink():
        log.warning("left the copy at %s: its packages link couldn't be removed", job.folder)
        return
    await git("worktree", "remove", "--force", str(job.folder), cwd=repo)
    if not keep_branch:
        await git("branch", "-D", job.branch, cwd=repo)


async def merge(job: Job) -> str:
    """Merge the branch into the main copy's branch. Returns why not, or "" when merged."""
    repo = repo_dir()
    _, head = await git("rev-parse", "--abbrev-ref", "HEAD", cwd=repo)
    if head.strip() != job.base:
        return f"My main copy moved to another branch, so I kept this on branch {job.branch}."
    _, dirty = await git("status", "--porcelain", "--untracked-files=no", cwd=repo)
    if dirty.strip():
        return f"My main copy has unsaved changes, so I didn't merge. It's on branch {job.branch}."
    code, out = await git("-c", "user.name=Atlas", "-c", "user.email=atlas@localhost", "merge", "--no-ff",
                          "--no-edit", job.branch, cwd=repo)
    if code:
        await git("merge", "--abort", cwd=repo)
        return f"It didn't merge cleanly, so I left it on branch {job.branch}."
    return ""


# ------------------------------------------------------------------ restarting

RESTART_SCRIPT = r"""$ErrorActionPreference = 'SilentlyContinue'
$core = {pid}
while (Get-Process -Id $core -ErrorAction SilentlyContinue) {{ Start-Sleep -Milliseconds 500 }}
Get-Process buddy-island, Atlas -ErrorAction SilentlyContinue | Where-Object {{ $_.Path -like '{ui}*' }} | Stop-Process -Force
Start-Sleep -Seconds 1
$env:PATH = "$env:USERPROFILE\.cargo\bin;$env:PATH"
Set-Location -LiteralPath '{ui}'
npm run tauri build -- --no-bundle *> '{log}'
Start-Process -FilePath '{exe}'
"""


def stop_core() -> None:
    """Stop this core once; the notch starts it again. A thread ends it for sure if shutdown hangs."""
    from ..api import STATE

    server = STATE.get("server")
    if server is not None:
        server.should_exit = True
    threading.Timer(8.0, lambda: os._exit(0)).start()


async def restart(ui_changed: bool) -> None:
    if ui_changed:
        ui = repo_dir() / UI_DIR
        exe = ui / "src-tauri" / "target" / "release" / "buddy-island.exe"
        script = config.DATA_DIR / "builds" / "restart-notch.ps1"
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text(RESTART_SCRIPT.format(pid=os.getpid(), ui=str(ui).replace("'", "''"),
                                                log=str(script.with_suffix(".log")).replace("'", "''"),
                                                exe=str(exe).replace("'", "''")), encoding="utf-8")
        flags = (getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                 | getattr(subprocess, "CREATE_NO_WINDOW", 0))
        subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                         creationflags=flags, close_fds=True)
    await asyncio.sleep(1.5)  # the reply and the notice reach the notch first
    stop_core()


# ------------------------------------------------------------------ new projects

def default_projects_dir() -> Path:
    """The folder Atlas's own repository sits in (C:\\Shashwat\\Projects), also when running from a worktree."""
    repo = repo_dir()
    parts = repo.parts
    for i in range(len(parts) - 1, 0, -1):
        if parts[i].lower() == "worktrees" and parts[i - 1].lower() == ".claude":
            return Path(*parts[:i - 1]).parent
    return repo.parent


async def projects_dir() -> Path | None:
    """Where new projects go: the saved folder, else asked once with a card (and remembered)."""
    saved = db.get_setting("build.projects_dir")
    if saved and Path(str(saved)).is_dir():
        return Path(str(saved))
    suggest = default_projects_dir()
    choice = await confirm.ask("Where should new projects go?",
                               f"Keep new projects in {suggest}?\n\nYou can change this in Settings, Brain.",
                               kind="build")
    if choice != "allow":
        return None
    db.set_setting("build.projects_dir", str(suggest))
    return suggest


async def start_project(name: str, what: str, agent: str | None = None) -> str:
    name = re.sub(r"\s+", " ", name.strip().strip("\"'.,")).strip()
    if not name:
        return "Say the project's name, like: create a new project called Expense Tracker that tracks my spending."
    agent = agent or pick_agent(f"{name} {what}")
    if agent is None:
        return "No coding agent is installed (Antigravity, Codex or Claude Code), so I can't start that."
    why = await asyncio.to_thread(agent_safe, agent, agent_exe(agent) or "")
    if why:
        return why
    root = await projects_dir()
    if root is None:
        return "Okay, I didn't make it. Choose a projects folder in Settings, Brain, then ask again."
    folder = root / slug(name, 48)
    if folder.exists() and any(folder.iterdir()):
        return f"There's already a folder called {folder.name} in {root}. Say another name."
    folder.mkdir(parents=True, exist_ok=True)
    code, out = await git("init", "-q", cwd=folder)
    if code:
        return f"I couldn't set up git there: {_tail(out, 120)}"
    brief = folder / "BRIEF.md"
    brief.write_text(PROJECT_BRIEF.format(name=name, what=what.strip() or name), encoding="utf-8")
    jid = f"{time.strftime('%Y%m%d-%H%M%S')}-{slug(name, 24)}"
    job = Job(jid, "project", f"{name}: {what}".strip(": "), agent, folder)
    # How git's own files look before the agent runs: if it changes them, Atlas runs no git there afterwards.
    job.gitdir = folder / ".git"
    job.gitsnap = _git_files(job.gitdir)
    JOBS[jid] = job
    job.task = asyncio.create_task(_project(job, brief), name=f"project-{jid}")
    return f"Made {folder.name} in {root}. {LABEL[agent]} is building it now; you can watch it in the Agents Office."


async def _project(job: Job, brief: Path) -> None:
    try:
        await _state(job, "working")
        exe = agent_exe(job.agent)
        if exe is None:
            raise RuntimeError(f"{LABEL[job.agent]} isn't installed")
        logs = config.DATA_DIR / "builds" / job.id
        logs.mkdir(parents=True, exist_ok=True)
        code, out = await run(agent_command(job.agent, exe, "Read BRIEF.md and do what it asks."), job.folder,
                              AGENT_TIMEOUT, logs / "agent.log", env=_agent_env())
        # The agent can't run git (commands are off for it): Atlas commits what it made, unless the agent
        # changed git's own files (a config there could make git run a program).
        why = git_tampered(job)
        if why:
            await _state(job, "failed", f"Stopped: {why}")
            await _notify(f"Project {job.folder.name}: not committed",
                          f"{LABEL[job.agent]} changed git's own files ({why}), so I didn't run git there. "
                          f"Look at {job.folder} before you use it.")
            return
        await job_git(job, "add", "-A")
        _, status = await job_git(job, "status", "--porcelain")
        if status.strip():
            await job_git(job, "-c", "user.name=Atlas", "-c", "user.email=atlas@localhost", "commit", "-q",
                          "--no-verify", "-m", f"{job.what[:72]}\n\nBuilt by {LABEL[job.agent]} on request.")
        await _state(job, "done" if code == 0 else "failed", _tail(out, 300))
        await _notify(f"Project {job.folder.name} {'is ready' if code == 0 else 'stopped'}",
                      f"{_tail(out, 400)}\n\nIn {job.folder}")
    except asyncio.CancelledError:
        await _state(job, "failed", "Stopped")
        raise
    except Exception as e:
        log.exception("new project failed")
        await _state(job, "failed", str(e))
        await _notify(f"Project {job.folder.name} didn't start", str(e))


def stop_all() -> int:
    """Stop every build and new project still running (Settings > Brain, or "stop building")."""
    n = 0
    for j in JOBS.values():
        if j.task and not j.task.done():
            j.task.cancel()
            n += 1
    return n

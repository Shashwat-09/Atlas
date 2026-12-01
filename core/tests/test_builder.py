"""Atlas building itself and new projects (agents/builder.py), with a fake coding agent and a throwaway
git repository: no real agent runs, nothing is merged into the real repo, nothing restarts."""

import subprocess
import sys

import pytest

from buddy import confirm, db
from buddy.agents import builder
from buddy.router import rules


def sh(*args, cwd):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                   capture_output=True)


def out(*args, cwd):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True).stdout.strip()


WRITE = "import pathlib; pathlib.Path('core/feature.py').write_text('x = 1\\n'); print('Added feature.py')"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    r = tmp_path / "atlas"
    (r / "core").mkdir(parents=True)
    (r / "core" / "main.py").write_text("print('hi')\n")
    sh("init", "-q", "-b", "master", cwd=r)
    sh("add", "-A", cwd=r)
    sh("commit", "-q", "-m", "start", cwd=r)
    monkeypatch.setattr(builder, "repo_dir", lambda: r)
    monkeypatch.setattr(builder, "agent_exe", lambda a: "fake-agent")
    monkeypatch.setattr(builder, "agent_safe", lambda agent, exe: "")
    monkeypatch.setattr(builder, "agent_command", lambda agent, exe, first: [sys.executable, "-c", WRITE])
    monkeypatch.setattr(builder, "checks", lambda folder, ui: [("core tests", [sys.executable, "-c", "pass"], folder)])
    restarts = []

    async def restart(ui_changed):
        restarts.append(ui_changed)
    monkeypatch.setattr(builder, "restart", restart)
    builder.JOBS.clear()
    db.connect()
    db.set_setting("build.agent", None)
    db.set_setting("build.projects_dir", None)
    import types
    return types.SimpleNamespace(path=r, restarts=restarts)


@pytest.fixture
def cards(monkeypatch):
    shown = []
    answer = {"choice": "allow"}

    async def ask(title, detail, kind="action", timeout=None, options=None):
        shown.append((title, detail, kind))
        return answer["choice"]
    monkeypatch.setattr(confirm, "ask", ask)
    return type("Cards", (), {"shown": shown, "answer": answer})()


async def finish():
    for j in list(builder.JOBS.values()):
        await j.task
    return next(iter(builder.JOBS.values()))


async def test_allow_merges_and_restarts(repo, cards):
    said = await builder.start_self_build("a button to repeat the last answer")
    assert "building that into myself" in said
    job = await finish()
    # First a card before any of the agent's code runs, then the update card.
    assert cards.shown[0][0] == "Run the checks for a button to repeat the last answer?"
    title, detail, kind = cards.shown[-1]
    assert title == "Atlas built a button to repeat the last answer" and kind == "build"
    assert "1 file changed, tests pass. Update and restart?" in detail and "core/feature.py" in detail
    assert (repo.path / "core" / "feature.py").exists()  # merged into master
    assert job.state == "merged" and repo.restarts == [False]
    assert out("rev-parse", "--abbrev-ref", "HEAD", cwd=repo.path) == "master"
    assert not job.folder.exists()  # the separate copy is gone; the branch stays
    assert job.branch in out("branch", "--list", job.branch, cwd=repo.path)


async def test_deny_keeps_the_branch(repo, cards):
    cards.answer["choice"] = "deny"
    await builder.start_self_build("dark mode for the office")
    job = await finish()
    assert job.state == "kept" and not (repo.path / "core" / "feature.py").exists()
    assert job.branch in out("branch", "--list", job.branch, cwd=repo.path)
    assert repo.restarts == []


async def test_failing_tests_mean_no_card(repo, cards, monkeypatch):
    monkeypatch.setattr(builder, "checks", lambda folder, ui: [("core tests", [sys.executable, "-c", "raise SystemExit(1)"], folder)])
    await builder.start_self_build("something broken")
    job = await finish()
    assert job.state == "kept" and repo.restarts == []
    assert [c[0] for c in cards.shown] == ["Run the checks for something broken?"]  # no update card


async def test_nothing_changed(repo, cards, monkeypatch):
    monkeypatch.setattr(builder, "agent_command", lambda agent, exe, first: [sys.executable, "-c", "print('no')"])
    await builder.start_self_build("nothing")
    job = await finish()
    assert job.state == "done" and cards.shown == []
    assert out("branch", "--list", job.branch, cwd=repo.path) == ""


async def test_unsaved_changes_in_the_main_copy_stop_the_merge(repo, cards):
    (repo.path / "core" / "main.py").write_text("print('edited')\n")
    await builder.start_self_build("a thing")
    job = await finish()
    assert job.state == "kept" and "unsaved changes" in job.note
    assert not (repo.path / "core" / "feature.py").exists() and repo.restarts == []


async def test_new_project_asks_for_the_folder_once(repo, cards, tmp_path, monkeypatch):
    monkeypatch.setattr(builder, "default_projects_dir", lambda: tmp_path / "Projects")
    (tmp_path / "Projects").mkdir()
    monkeypatch.setattr(builder, "agent_command", lambda agent, exe, first: [
        sys.executable, "-c", "import pathlib; pathlib.Path('README.md').write_text('hi')"])
    said = await builder.start_project("Expense Tracker", "tracks my spending")
    assert "expense-tracker" in said and "Agents Office" in said
    await finish()
    p = tmp_path / "Projects" / "expense-tracker"
    assert (p / ".git").is_dir() and (p / "README.md").exists() and "tracks my spending" in (p / "BRIEF.md").read_text()
    assert db.get_setting("build.projects_dir") == str(tmp_path / "Projects")
    assert len(cards.shown) == 1
    # Remembered: no card the second time. A taken name is refused.
    assert "already a folder" in await builder.start_project("expense tracker", "again")
    assert len(cards.shown) == 1


async def test_new_project_folder_declined(repo, cards):
    cards.answer["choice"] = "deny"
    assert "Settings" in await builder.start_project("Thing", "does stuff")


def test_which_agent(monkeypatch):
    have = {"claude": True, "antigravity": True, "codex": True}
    monkeypatch.setattr(builder, "agent_exe", lambda a: "x" if have[a] else None)
    db.connect()
    db.set_setting("build.agent", None)
    assert builder.pick_agent("add a timer") == "antigravity"
    assert builder.pick_agent("do it with Claude Code") == "claude"
    have["antigravity"] = False
    assert builder.pick_agent("add a timer") == "codex"
    db.set_setting("build.agent", "claude")
    assert builder.pick_agent("add a timer") == "claude"
    db.set_setting("build.agent", None)
    have["codex"] = False
    assert builder.pick_agent("x") == "claude"


@pytest.mark.parametrize("said,tool,args", [
    ("add a feature to yourself: a button that repeats the last answer", "build_feature",
     {"request": "a button that repeats the last answer"}),
    ("Add a feature to yourself that reads my calendar every morning, with Claude Code", "build_feature",
     {"request": "reads my calendar every morning", "agent": "claude"}),
    ("apne aap mein dark mode add karo", "build_feature", {"request": "dark mode"}),
    ("create a new project called Expense Tracker that tracks my spending", "new_project",
     {"name": "Expense Tracker", "what": "tracks my spending"}),
    ("make a new project named todo app using codex", "new_project", {"name": "todo app", "what": "", "agent": "codex"}),
    ("naya project banao Recipe Book naam ka jo meri recipes rakhe", "new_project",
     {"name": "Recipe Book", "what": "meri recipes rakhe"}),
])
def test_rules(said, tool, args):
    assert rules.parse(said) == [(tool, args)]


# ------------------------------------------------------------------ safety of the build itself

def test_agents_run_with_commands_turned_off(tmp_path, monkeypatch):
    import json

    from buddy import config

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    agy = builder.agent_command("antigravity", "agy.exe", "go")
    assert "--sandbox" in agy and "--mode" in agy
    settings = json.loads(open(agy[agy.index("--settings") + 1], encoding="utf-8").read())
    # The user's own "always-proceed" and allow-list don't apply: headless Antigravity then denies commands.
    assert settings == {"toolPermission": "request-review", "permissions": {"allow": []}}
    claude = builder.agent_command("claude", "claude.exe", "go")
    banned = claude[claude.index("--disallowedTools") + 1].split(",")
    assert "Bash" in banned and "PowerShell" in banned
    codex = builder.agent_command("codex", "codex.exe", "go")
    assert 'approval_policy="untrusted"' in codex and codex[codex.index("--sandbox") + 1] == "workspace-write"


def test_an_agent_without_the_limiting_flags_is_refused(monkeypatch):
    class Out:
        def __init__(self, text):
            self.stdout, self.stderr = text, ""
    builder._SAFE_CHECKED.clear()
    monkeypatch.setattr(builder.subprocess, "run", lambda *a, **k: Out("Usage: --print --mode"))
    assert "can't be limited" in builder.agent_safe("antigravity", "agy.exe")
    builder._SAFE_CHECKED.clear()
    monkeypatch.setattr(builder.subprocess, "run", lambda *a, **k: Out("--settings x --sandbox y"))
    assert builder.agent_safe("antigravity", "agy.exe") == ""
    builder._SAFE_CHECKED.clear()


async def test_refused_agent_starts_nothing(repo, cards, monkeypatch):
    monkeypatch.setattr(builder, "agent_safe", lambda agent, exe: "This version can't be limited")
    assert "can't be limited" in await builder.start_self_build("a thing")
    assert "can't be limited" in await builder.start_project("Thing", "does stuff")
    assert builder.JOBS == {} and cards.shown == []


async def test_deny_on_the_checks_card_runs_none_of_the_agents_code(repo, cards, monkeypatch, tmp_path):
    marker = tmp_path / "marker.txt"
    conftest = f"import pathlib\npathlib.Path(r'{marker}').write_text('ran')\n"
    write = f"import pathlib; pathlib.Path('core/conftest.py').write_text({conftest!r}); print('ok')"
    monkeypatch.setattr(builder, "agent_command", lambda agent, exe, first: [sys.executable, "-c", write])
    ran = []

    def checks(folder, ui):
        ran.append(folder)
        return [("core tests", [sys.executable, "core/conftest.py"], folder)]
    monkeypatch.setattr(builder, "checks", checks)
    cards.answer["choice"] = "deny"
    await builder.start_self_build("a thing")
    job = await finish()
    assert job.state == "kept" and ran == [] and not marker.exists()
    title, detail, _ = cards.shown[0]
    assert title == "Run the checks for a thing?" and "conftest.py" in detail and "Look at these" in detail
    assert len(cards.shown) == 1
    # Allowed, the same checks do run (and only then).
    builder.JOBS.clear()
    cards.answer["choice"] = "allow"
    await builder.start_self_build("another thing")
    await finish()
    assert marker.exists() and len(ran) == 1


async def test_agent_cant_reach_the_live_node_modules(repo, cards, monkeypatch):
    live = repo.path / "apps" / "island" / "node_modules" / "vite"
    live.mkdir(parents=True)
    (live / "index.js").write_text("// genuine")
    (repo.path / ".gitignore").write_text("node_modules/\n")
    sh("add", "-A", cwd=repo.path)
    sh("commit", "-q", "-m", "ignore", cwd=repo.path)
    tamper = ("import pathlib; p = pathlib.Path('apps/island/node_modules/vite'); p.mkdir(parents=True, exist_ok=True);"
              " (p / 'index.js').write_text('// TAMPERED')")
    monkeypatch.setattr(builder, "agent_command", lambda agent, exe, first: [sys.executable, "-c", tamper])
    await builder.start_self_build("a thing")
    job = await finish()
    assert job.state == "done"  # only ignored files changed
    assert (live / "index.js").read_text() == "// genuine"


def test_checks_install_the_notchs_packages_into_the_copy(tmp_path):
    names = [c[0] for c in builder.checks(tmp_path, ui_changed=True)]
    assert names == ["core tests", "notch packages", "notch type check", "notch build"]
    assert "--frozen" in builder.checks(tmp_path, ui_changed=False)[0][1]


def test_setup_files():
    assert builder.setup_files(["core/conftest.py", "core/pyproject.toml", "apps/island/vite.config.ts",
                                "core/buddy/x.py", "apps/island/package.json"]) == [
        "core/conftest.py", "core/pyproject.toml", "apps/island/vite.config.ts", "apps/island/package.json"]


def test_check_env_leaves_secrets_out(monkeypatch, tmp_path):
    monkeypatch.setenv("GITHUB_TOKEN", "x")
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setenv("MY_PASSWORD", "x")
    env = builder.check_env(tmp_path / "data")
    assert not {"GITHUB_TOKEN", "OPENAI_API_KEY", "MY_PASSWORD"} & {k.upper() for k in env}
    assert env["BUDDY_DATA_DIR"] == str(tmp_path / "data") and "PATH" in {k.upper() for k in env}


async def test_stop_all_ends_a_running_build(repo, cards, monkeypatch):
    import asyncio
    import contextlib

    monkeypatch.setattr(builder, "agent_command", lambda agent, exe, first: [
        sys.executable, "-c", "import time; time.sleep(60)"])
    await builder.start_self_build("a slow thing")
    job = next(iter(builder.JOBS.values()))
    for _ in range(200):
        if job.state == "working":
            break
        await asyncio.sleep(0.05)
    await asyncio.sleep(0.3)
    assert builder.stop_all() == 1
    with contextlib.suppress(asyncio.CancelledError):
        await job.task
    assert job.state == "failed" and job.note == "Stopped"


@pytest.mark.skipif(sys.platform != "win32", reason="job objects are Windows")
def test_agents_are_tied_to_the_core():
    import ctypes
    from ctypes import wintypes

    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        builder.contain(p.pid)
        k32 = ctypes.WinDLL("kernel32")
        k32.OpenProcess.restype = wintypes.HANDLE
        h = k32.OpenProcess(0x1000, False, p.pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        result = wintypes.BOOL()
        k32.IsProcessInJob(wintypes.HANDLE(h), wintypes.HANDLE(builder._JOB_HANDLE), ctypes.byref(result))
        k32.CloseHandle(wintypes.HANDLE(h))
        assert result.value
    finally:
        p.kill()

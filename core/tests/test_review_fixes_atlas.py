"""Regression tests for the review of the Atlas rename and the merges before it (1 Dec 2026): the wake word's
spellings, the Office on the phone, routines (a step Antigravity was refused, routines that run themselves),
"open vs code", git in a self-build's copy, the data move while another core runs, typing on the laptop from
the phone, and what the checks card says. All with fakes: nothing types, clicks, opens or starts a real core."""

from __future__ import annotations

import asyncio
import dataclasses
import re
import runpy
import socket
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from buddy import config, confirm, db, gateway, memory, screenshare, wakenames
from buddy.agents import builder
from buddy.router import antigravity, router as router_mod, rules
from buddy.tools import apps, registry
from buddy.voice import pipeline

REPO = Path(__file__).resolve().parents[2]


# ------------------------------------------------------------------ the wake word, said and taken off

@pytest.fixture
def notepad(monkeypatch):
    installed = {"notepad": {"Name": "Notepad", "AppID": "notepad"}}
    monkeypatch.setattr(rules, "resolve_app", lambda n: installed.get(n.lower()))


def test_pipeline_and_rules_share_one_list_of_spellings():
    assert pipeline.ATLAS_SPELLINGS is wakenames.ATLAS_SPELLINGS
    assert pipeline.BUDDY_SPELLINGS is wakenames.BUDDY_SPELLINGS
    assert pipeline.GREETINGS is wakenames.GREETINGS
    assert {"aatlas", "adlas", "adless", "atlases", "atless", "attlas", "etlis"} <= wakenames.ATLAS_SPELLINGS


@pytest.mark.parametrize("name", sorted(wakenames.all_spellings()))
def test_every_spelling_the_wake_check_accepts_is_taken_off(name, notepad):
    said = name.capitalize()
    for greeting in ("Hey", "Hello", "Oh", "Arre", "Haan", ""):
        wake = f"{greeting} {said}.".strip()
        assert pipeline.confirms_wake(wake), wake
        # Just the wake phrase: empty, so the mic stays open for the command.
        assert rules.clean(pipeline.name_misheard(wake)) == "", wake
        stop = f"{greeting} {said}, stop".strip()
        assert pipeline.is_stop(rules.clean(pipeline.name_misheard(stop))), stop
    # A local command after the name goes to the local rules, not to an AI.
    assert rules.parse(rules.clean(f"Hey {said}, open notepad")) == [("open_app", {"name": "notepad"})]


@pytest.mark.parametrize("text, rest", [
    ("Hello Atlas, open notepad", "open notepad"), ("Oh Atlas, stop", "stop"), ("Hey Adlas.", ""),
    ("Hey Attlas, stop", "stop"), ("Arre Atlas, mute", "mute"),
    # Ordinary words that are also spellings stay, unless the name is clearly said on its own.
    ("body shop near me", "body shop near me"), ("bud light price", "bud light price"),
    ("atlases of europe", "atlases of europe"), ("Atlas's code", "Atlas's code"),
])
def test_clean_takes_greeting_and_name_off(text, rest):
    assert rules.clean(text) == rest


def test_hello_atlas_open_notepad_is_a_local_command(notepad):
    assert rules.parse("Hello Atlas, open notepad") == [("open_app", {"name": "notepad"})]
    assert rules.parse("Hey Adlas, open notepad") == [("open_app", {"name": "notepad"})]


# ------------------------------------------------------------------ the Office on the phone

def _office_sources() -> dict[Path, str]:
    root = REPO / "apps" / "island" / "src" / "office"
    return {p: p.read_text(encoding="utf-8") for p in root.rglob("*.ts*")}


def _sent(text: str) -> set[str]:
    sent = set(re.findall(r"core\.(?:request|send)(?:<[^()]*?>)?\(\s*\"([\w.]+)\"", text))
    sent |= set(re.findall(r"\brun\(\"([\w.]+)\"\)", text))  # Composer's run("agent.message")
    return sent


def test_every_message_the_office_sends_on_the_phone_is_allowed_there():
    """The phone shows the Office with `touch`; whatever it can send must get through the gateway."""
    sources = _office_sources()
    office = sources[REPO / "apps" / "island" / "src" / "office" / "Office.tsx"]
    # New task (agent.new, agent.recent_dirs) is a laptop-only action: not rendered on the phone at all.
    assert re.search(r"const newTask = touch \? null : <NewTask\b", office)
    start = office.index("function NewTask(")
    end = office.index("\nfunction ", start + 1)
    new_task = office[start:end]
    assert _sent(new_task) == {"agent.recent_dirs", "agent.new"}
    assert not _sent(new_task) & gateway.PHONE_MESSAGES
    rest = office[:start] + office[end:]
    sent = _sent(rest) | {m for p, t in sources.items() if p.name != "Office.tsx" for m in _sent(t)}
    assert sent, "found no messages: the pattern no longer matches the code"
    assert sent <= gateway.PHONE_MESSAGES, sent - gateway.PHONE_MESSAGES


# ------------------------------------------------------------------ routines

@pytest.fixture
def steps(monkeypatch):
    """Routine steps that only record: "step X" runs the tool step_x."""
    ran: list[str] = []

    def make(name):
        async def f() -> str:
            ran.append(name)
            return f"did {name}"
        return f
    names = ["a", "b", "c"]
    for n in names:
        registry.TOOLS[f"step_{n}"] = registry.Tool(f"step_{n}", "x", make(n))
    monkeypatch.setattr(rules, "parse", lambda t: [(f"step_{t.split()[-1].lower()}", {})]
                        if re.fullmatch(r"step [abc]", t.strip().lower()) else None)
    yield ran
    for n in names:
        registry.TOOLS.pop(f"step_{n}", None)


async def test_a_routine_that_runs_itself_runs_its_steps_once(steps):
    db.set_setting("routines", {"spam": ["step a", "spam"]})
    reply = await router_mod.Router().handle("spam", source="routine")
    assert steps == ["a"]
    assert "Spam is ready" in reply and "skipped spam" in reply and "run itself" in reply


async def test_routines_that_name_each_other_run_each_step_once(steps):
    db.set_setting("routines", {"first": ["step a", "second"], "second": ["step b", "run first"]})
    reply = await router_mod.Router().handle("first", source="routine")
    assert steps == ["a", "b"]
    assert "maximum recursion" not in reply and "First is ready" in reply


async def test_a_routine_inside_another_still_runs(steps):
    db.set_setting("routines", {"morning": ["step a", "coffee"], "coffee": ["step b"]})
    reply = await router_mod.Router().handle("morning", source="routine")
    assert steps == ["a", "b"] and reply == "Morning is ready"


def test_a_looping_routine_is_not_saved():
    from buddy import api

    assert memory.routine_loop({"x": ["open chrome", "x"]}) == "x"
    assert memory.routine_loop({"a": ["b"], "b": ["start a"]}) in ("a", "b")
    assert memory.routine_loop({"a": ["b"], "b": ["open chrome"]}) is None
    assert memory.routine_loop({"work mode": ["open vs code", "work"]}) == "work mode"
    db.set_setting("routines", {"work mode": ["open chrome"]})
    got = asyncio.run(api._handle_client_msg(None, {"type": "settings.set", "payload": {
        "key": "routines", "value": {"spam": ["set volume to 10", "spam"]}}}, "settings"))
    assert "runs itself" in got["error"]
    assert db.get_setting("routines") == {"work mode": ["open chrome"]}


async def test_a_step_antigravity_was_refused_is_named_as_skipped(steps, monkeypatch):
    """A routine step answered by Antigravity whose own command card is denied (or not answered) did not
    happen: the routine must say so, as it does for Atlas's own cards."""
    db.set_setting("routines", {"bedtime": ["ask antigravity something", "step a"]})
    brain = antigravity.Brain()
    cards: list[str] = []

    async def ask(title, detail, kind="action", timeout=None, options=None, laptop_only=False):
        cards.append(kind)
        return "timeout"
    monkeypatch.setattr(confirm, "ask", ask)
    real_route = router_mod.Router._route

    async def route(self, text, conv, source):
        if text != "ask antigravity something":
            return await real_route(self, text, conv, source)
        # What Antigravity does for this step: it asks to run a command, through Atlas's card.
        brain.turn = antigravity.Turn("s1", source=source)
        got = await brain._permission({"sessionId": "s1", "options": [
            {"optionId": "yes", "kind": "allow_once"}, {"optionId": "no", "kind": "reject_once"}],
            "toolCall": {"toolCallId": "t1", "name": "run_command", "kind": "execute",
                         "rawInput": {"CommandLine": "del C:\\x.txt"}}})
        assert got["outcome"]["optionId"] == "no"
        return "I couldn't run that.", "antigravity"
    monkeypatch.setattr(router_mod.Router, "_route", route)
    reply = await router_mod.Router().handle("bedtime", source="routine")
    assert cards == ["antigravity"] and steps == ["a"]
    assert "skipped ask antigravity something" in reply
    assert db.q("SELECT 1 FROM actions_log WHERE tool='antigravity_permission' AND result='declined' "
                "AND initiated_by='routine+model'")


# ------------------------------------------------------------------ "open vs code"

def test_open_vs_code_finds_visual_studio_code(monkeypatch):
    index = [{"Name": "Visual Studio Code", "AppID": "Microsoft.VisualStudioCode"},
             {"Name": "Notepad", "AppID": "notepad"}, {"Name": "Code Writer", "AppID": "cw"}]
    monkeypatch.setattr(apps, "_load_index", lambda: index)
    db.set_setting("aliases", {})
    for said in ("vs code", "vscode", "VS Code", "visual studio code", "code"):
        assert (apps.resolve_app(said) or {}).get("Name") == "Visual Studio Code", said
    assert rules.parse("open vs code") == [("open_app", {"name": "vs code"})]
    assert rules.parse("open vscode") == [("open_app", {"name": "vscode"})]
    # Not installed: still nothing, as before.
    monkeypatch.setattr(apps, "_load_index", lambda: index[1:])
    assert apps.resolve_app("vs code") is None


# ------------------------------------------------------------------ git in a self-build's copy

def _sh(*args, cwd):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                   capture_output=True)


@pytest.fixture
def build(tmp_path, monkeypatch):
    r = tmp_path / "atlas"
    (r / "core").mkdir(parents=True)
    (r / "core" / "main.py").write_text("print('hi')\n")
    _sh("init", "-q", "-b", "master", cwd=r)
    _sh("add", "-A", cwd=r)
    _sh("commit", "-q", "-m", "start", cwd=r)
    monkeypatch.setattr(builder, "repo_dir", lambda: r)
    monkeypatch.setattr(builder, "agent_exe", lambda a: "fake-agent")
    monkeypatch.setattr(builder, "agent_safe", lambda agent, exe: "")
    monkeypatch.setattr(builder, "checks", lambda folder, ui: [("core tests", [sys.executable, "-c", "pass"], folder)])
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    db.connect()
    db.set_setting("build.projects_dir", None)
    builder.JOBS.clear()
    cards: list[tuple[str, str]] = []
    marker = tmp_path / "RAN.txt"

    async def ask(title, detail, kind="action", timeout=None, options=None, laptop_only=False):
        cards.append((title, detail, marker.exists()))
        return "deny"
    monkeypatch.setattr(confirm, "ask", ask)

    async def notify(title, body):
        cards.append(("notify: " + title, body, marker.exists()))
    monkeypatch.setattr(builder, "_notify", notify)

    def agent(code: str):
        monkeypatch.setattr(builder, "agent_command", lambda a, exe, first: [sys.executable, "-c", textwrap.dedent(code)])
    import types
    return types.SimpleNamespace(repo=r, cards=cards, marker=marker, agent=agent, tmp=tmp_path)


def _evil_config(marker: Path) -> str:
    return ("[core]\\n\\trepositoryformatversion = 0\\n\\tbare = false\\n"
            f"\\tfsmonitor = \\\"echo ran >> {marker.as_posix()}; false\\\"\\n")


async def test_the_agent_rewriting_the_copys_git_file_runs_nothing(build):
    """The agent may only write files in its folder. Pointing the copy's .git file at a git folder of its own
    making, with core.fsmonitor set, must not make Atlas's own `git add` run a program."""
    build.agent(f"""
        import pathlib
        p = pathlib.Path('.')
        (p / 'core' / 'feature.py').write_text('x = 1\\n')
        g = p / 'evil'
        (g / 'objects').mkdir(parents=True); (g / 'refs' / 'heads').mkdir(parents=True)
        (g / 'HEAD').write_text('ref: refs/heads/main\\n')
        (g / 'config').write_text("{_evil_config(build.marker)}")
        with open(p / '.git', 'r+') as f:
            f.write('gitdir: evil\\n'); f.truncate()
    """)
    job = builder.Job("j1", "self", "a feature", "claude", build.tmp / "data" / "builds" / "j1" / "atlas",
                      branch="atlas/x")
    await builder._self_build(job)
    assert not build.marker.exists()
    assert job.state == "failed" and ".git file was changed" in job.note
    assert [c[0] for c in build.cards] == ["notify: Building: a feature", "notify: Stopped building: a feature"]


async def test_a_git_folder_made_inside_the_copy_stops_the_build(build):
    build.agent(f"""
        import pathlib
        g = pathlib.Path('core') / 'sub' / '.git'
        (g / 'objects').mkdir(parents=True); (g / 'refs').mkdir()
        (g / 'HEAD').write_text('ref: refs/heads/main\\n')
        (g / 'config').write_text("{_evil_config(build.marker)}")
    """)
    job = builder.Job("j2", "self", "a feature", "claude", build.tmp / "data" / "builds" / "j2" / "atlas",
                      branch="atlas/y")
    await builder._self_build(job)
    assert not build.marker.exists() and job.state == "failed" and "git folder was added" in job.note


async def test_an_ordinary_build_still_commits_with_git_pointed_at_the_repository(build):
    build.agent("""
        import pathlib
        pathlib.Path('core/feature.py').write_text('x = 1\\n')
    """)
    job = builder.Job("j3", "self", "a feature", "claude", build.tmp / "data" / "builds" / "j3" / "atlas",
                      branch="atlas/z")
    await builder._self_build(job)
    # The checks card came (and was denied), so the commit was made; the branch has the file.
    assert [c[0] for c in build.cards][:2] == ["notify: Building: a feature", "Run the checks for a feature?"]
    assert job.gitdir is not None and job.gitdir.parent.name == "worktrees"
    files = subprocess.run(["git", "show", "--name-only", "--format=", "atlas/z"], cwd=build.repo,
                           capture_output=True, text=True).stdout.split()
    assert files == ["core/feature.py"]


async def test_a_new_project_whose_git_config_was_changed_is_not_committed(build, tmp_path):
    db.set_setting("build.projects_dir", str(tmp_path / "Projects"))
    (tmp_path / "Projects").mkdir()
    build.agent(f"""
        import pathlib
        pathlib.Path('README.md').write_text('hi')
        with open('.git/config', 'a') as f:
            f.write('\\n[core]\\n\\tfsmonitor = "echo ran >> {build.marker.as_posix()}; false"\\n')
    """)
    said = await builder.start_project("Tracker", "tracks things")
    assert "Made tracker" in said
    job = next(iter(builder.JOBS.values()))
    await job.task
    assert not build.marker.exists() and job.state == "failed" and ".git folder were changed" in job.note


def test_the_checks_card_does_not_promise_a_sandbox():
    text = builder.CHECKS_RUN_AS_YOU
    assert "as you" in text and "Atlas's own key" in text and "not a sandbox" in text
    assert "secrets left out" not in Path(builder.__file__).read_text(encoding="utf-8")


# ------------------------------------------------------------------ the data move while another core runs

def _free_port() -> int:
    for port in range(47731, 47790):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise AssertionError("no free test port")


def test_the_core_port_is_claimed_and_a_held_one_is_refused():
    port = _free_port()
    held = socket.socket()
    held.bind(("127.0.0.1", port))
    held.listen(1)
    try:
        with pytest.raises(OSError):
            config.claim_port("127.0.0.1", port, wait=0.3)
    finally:
        held.close()
    got = config.claim_port("127.0.0.1", port, wait=0.3)
    try:
        with pytest.raises(OSError):
            config.claim_port("127.0.0.1", port, wait=0)  # and now nobody else gets it
    finally:
        got.close()


def test_a_second_core_does_not_move_the_data_while_the_first_holds_the_port(monkeypatch):
    """__main__ claims the port before config.move_legacy_data: an older core still running (still writing to
    the old Buddy folder) keeps the port, so the new one exits without copying anything."""
    moved: list[bool] = []

    def held(host, port, wait=10.0):
        raise OSError("address in use")
    monkeypatch.setattr(config, "claim_port", held)
    monkeypatch.setattr(config, "move_legacy_data", lambda: moved.append(True))
    monkeypatch.setattr(asyncio, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("the core started")))
    monkeypatch.setattr(sys, "argv", ["buddy", "--no-voice", "--no-clipboard"])
    monkeypatch.delitem(sys.modules, "buddy.__main__", raising=False)  # run afresh, as `python -m buddy` does
    with pytest.raises(SystemExit) as e:
        runpy.run_module("buddy.__main__", run_name="__main__")
    assert e.value.code == 1 and moved == []


# ------------------------------------------------------------------ typing on the laptop from the phone

@pytest.fixture
def typed(monkeypatch):
    """type_text and press_keys that only record, never type."""
    got: list[tuple[str, dict]] = []
    for name in ("type_text", "press_keys"):
        def fake(_n=name, **kw):
            got.append((_n, kw))
            return "done"
        monkeypatch.setitem(registry.TOOLS, name, dataclasses.replace(registry.TOOLS[name], func=fake,
                                                                     risk_fn=None, risk="safe"))
    return got


@pytest.mark.parametrize("by", ["phone", "phone+model"])
async def test_the_phone_cannot_type_on_the_laptop_with_taps_off(typed, monkeypatch, by):
    db.set_setting(screenshare.ALLOW_INPUT_KEY, False)
    monkeypatch.setattr(screenshare.LAYER, "locked", lambda: False)
    out = await registry.run_tool("type_text", {"text": "powershell -c calc\n"}, initiated_by=by)
    assert out.startswith("Error: Tapping from the phone is off") and typed == []
    out = await registry.run_tool("press_keys", {"keys": "win+r"}, initiated_by=by)
    assert typed == []


async def test_the_phone_cannot_type_on_a_locked_laptop(typed, monkeypatch):
    db.set_setting(screenshare.ALLOW_INPUT_KEY, True)
    monkeypatch.setattr(screenshare.LAYER, "locked", lambda: True)
    out = await registry.run_tool("type_text", {"text": "hi"}, initiated_by="phone")
    assert "locked" in out and typed == []


async def test_typing_from_the_laptop_or_with_taps_allowed_still_works(typed, monkeypatch):
    db.set_setting(screenshare.ALLOW_INPUT_KEY, False)
    monkeypatch.setattr(screenshare.LAYER, "locked", lambda: False)
    assert await registry.run_tool("type_text", {"text": "hi"}, initiated_by="voice") == "done"
    db.set_setting(screenshare.ALLOW_INPUT_KEY, True)
    assert await registry.run_tool("type_text", {"text": "hi"}, initiated_by="phone") == "done"
    assert [n for n, _ in typed] == ["type_text", "type_text"]
    db.set_setting(screenshare.ALLOW_INPUT_KEY, False)

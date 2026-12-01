"""Tool registry. Every action Atlas takes on the PC is a registered tool.

Each tool has a JSON-schema for its arguments and a risk level:
  safe    - runs immediately
  confirm - asks in the notch first; unanswered means no
Every run is written to the action log and announced on the bus.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import inspect
import json
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .. import confirm, db
from ..bus import bus

log = logging.getLogger("buddy.tools")


class ToolError(Exception):
    """A tool failed in a way worth telling the user about."""


@dataclass
class Tool:
    name: str
    description: str
    func: Callable[..., Any]
    params: dict[str, Any] = field(default_factory=dict)  # JSON schema "properties"
    required: list[str] = field(default_factory=list)
    risk: str = "safe"
    # Optional: decide risk per call (e.g. close_app with force=True).
    risk_fn: Callable[[dict], str] | None = None
    # Optional: human summary for the confirmation card.
    summary_fn: Callable[[dict], str] | None = None
    # Risk when a model (not one of Atlas's own rules) asks for this tool.
    model_risk: str = "safe"
    # An everyday action: asks only when "confirm.basic_actions" is on (or its risk_fn says so).
    basic: bool = False
    # Optional: the card's question ("Shut down the laptop?") instead of "Allow Atlas to <name>?".
    title_fn: Callable[[dict], str] | None = None

    def schema(self) -> dict[str, Any]:
        return {"type": "object", "properties": self.params, "required": self.required}


TOOLS: dict[str, Tool] = {}


def tool(name: str, description: str, params: dict | None = None, required: list[str] | None = None,
         risk: str = "safe", risk_fn=None, summary_fn=None, model_risk: str = "safe",
         basic: bool = False, title_fn=None):
    def deco(fn):
        TOOLS[name] = Tool(name, description, fn, params or {}, required or [], risk, risk_fn, summary_fn, model_risk, basic,
                           title_fn)
        return fn
    return deco


def openai_tools(names: list[str] | None = None) -> list[dict[str, Any]]:
    out = []
    for t in TOOLS.values():
        if names and t.name not in names:
            continue
        out.append({"type": "function", "function": {"name": t.name, "description": t.description,
                                                     "parameters": t.schema()}})
    return out


# Prompt-injection guard. After a model has read text Atlas doesn't control (a web page,
# the clipboard, the screen, a window title), anything it does next that could send data out or
# persist instructions needs your OK: for the rest of that request however long it takes, and for
# a few minutes after it, for follow-up requests.
# Window and tab titles come from web pages (Chrome's title is the page's <title>), so every tool
# that returns one is an untrusted reader too. (Switching, minimizing and snapping windows answer with
# the app's name, not the title, so they aren't.)
UNTRUSTED_READERS = {"read_current_page", "read_clipboard", "look", "list_tabs", "find_files", "read_file",
                     "list_folder", "run_command", "list_running_apps", "switch_tab"}
OUTBOUND = {"open_website", "web_search", "remember", "add_name", "open_path", "write_clipboard", "add_note", "add_todo", "add_event",
            "work_on_my_code", "write_file", "make_folder", "move_file", "type_text", "press_keys"}
# Seeing and using the screen (tools/screen.py): what it reads is untrusted, and after that a model's
# clicks and typing ask first.
UNTRUSTED_READERS |= {"read_screen"}
OUTBOUND |= {"click", "type_into", "app_search"}
# Web answers read web pages, and summaries read files; both send words out (to a search engine, to YouTube).
UNTRUSTED_READERS |= {"web_answer", "summarize_file"}
OUTBOUND |= {"web_answer", "youtube_play"}
# Always ask when a model wants these, whatever they were registered with. A model filling the
# clipboard could set up a paste (ctrl+v) of text no card has shown.
MODEL_CONFIRM = {"write_clipboard"}
TAINT_SECONDS = 180
_tainted_until = 0.0


class RequestTaint:
    """One user request. Once a model in it reads untrusted text, it stays tainted until it ends."""

    def __init__(self, tainted: bool = False) -> None:
        self.tainted = tainted


_current: contextvars.ContextVar[RequestTaint | None] = contextvars.ContextVar("buddy_request", default=None)
_active: set[RequestTaint] = set()  # requests in progress


@contextlib.contextmanager
def request_scope(tainted: bool = False):
    """Wrap one user request. Yields its RequestTaint, which says afterwards whether it was tainted."""
    req = RequestTaint(tainted)
    _active.add(req)
    token = _current.set(req)
    try:
        yield req
    finally:
        _current.reset(token)
        _active.discard(req)


def current_request() -> RequestTaint | None:
    """The request this task is answering, if any."""
    return _live_request()


@contextlib.contextmanager
def in_request(req: RequestTaint | None):
    """Run code that arrives on its own (an HTTP call from Antigravity's tool bridge) as part of a
    request already in progress, so its taint is read and set on that request."""
    token = _current.set(req)
    try:
        yield req
    finally:
        _current.reset(token)


def taint(req: RequestTaint | None) -> None:
    """Mark one request as having read untrusted text (from a task that doesn't carry it)."""
    global _tainted_until
    _tainted_until = time.time() + TAINT_SECONDS
    if req is not None:
        req.tainted = True
    else:
        for r in _active:
            r.tainted = True


def _live_request() -> RequestTaint | None:
    """The request this task belongs to, if it is still in progress. A long-lived task (Claude's quick
    session) can carry a request that already ended; that one doesn't count."""
    req = _current.get()
    return req if req is not None and req in _active else None


def model_initiated(by: str) -> bool:
    """Requests from a model (free tier, Claude, MCP clients) rather than Atlas's own rules."""
    return by in ("claude", "mcp") or by.endswith("+model")


def mark_untrusted() -> None:
    global _tainted_until
    _tainted_until = time.time() + TAINT_SECONDS
    req = _live_request()
    if req is not None:
        req.tainted = True
    else:
        # Called from a task that doesn't carry the request (Claude's tool calls run in the SDK's own
        # tasks): taint every request in progress, which is the safe side.
        for r in _active:
            r.tainted = True


def tainted() -> bool:
    if time.time() < _tainted_until:
        return True
    req = _live_request()
    if req is not None:
        return req.tainted
    return any(r.tainted for r in _active)


class ToolCall:
    """One run of a tool. Stop can't end the thread a tool works in, but the tool can leave a way to end
    what it started there (a PowerShell command), and only this call's work is ended. A tool that waits in its
    thread looks at stopped before it acts."""

    def __init__(self) -> None:
        self.stopped = False
        self.acted = False  # it did something, or may have, that a Stop now doesn't take back
        self._enders: list[Callable[[], Any]] = []
        self._lock = threading.Lock()

    def on_stop(self, end: Callable[[], Any]) -> None:
        """Called from the tool. Runs at once when Stop came before the work started."""
        with self._lock:
            if not self.stopped:
                self._enders.append(end)
                return
        end()

    def run(self, func: Callable[..., Any], args: dict[str, Any]) -> Any:
        """A plain tool's work, on its thread."""
        if self.stopped:  # Stop came while it waited for a thread
            raise ToolError("stopped")
        self.acted = True
        try:
            return func(**args)
        finally:
            with self._lock:
                self._enders = []  # it is over: nothing left to end

    def stop(self) -> None:
        with self._lock:
            self.stopped = True
            if self._enders:
                self.acted = False  # what it does is ended here
            enders, self._enders = self._enders, []
        for end in enders:
            threading.Thread(target=end, daemon=True).start()


# The call a tool's code runs under (its thread gets a copy of the context).
current_call: contextvars.ContextVar[ToolCall | None] = contextvars.ContextVar("buddy_tool_call", default=None)


async def run_tool(name: str, args: dict[str, Any] | None, initiated_by: str = "voice") -> str:
    """Run a tool and return a short text result (fed back to the model)."""
    args = args or {}
    t = TOOLS.get(name)
    if t is None:
        return f"Error: no tool named {name}"
    call = ToolCall()
    token = current_call.set(call)
    try:
        return await _run_tool(t, args, initiated_by, call)
    except asyncio.CancelledError:
        # The request was stopped or replaced. A plain thread can't be ended, but the command it runs can.
        call.stop()
        said = "stopped, but it may have been done already" if call.acted else "stopped"
        db.action_log(name, args, t.risk, said, False, initiated_by)
        await bus.emit("action.done", {"tool": name, "ok": False, "result": said})
        raise
    finally:
        current_call.reset(token)


# Tools that type, press keys, click or scroll on the laptop. Asked for from the phone (said or typed there, and
# whatever a model then does for that request), they follow the same laptop-only switch as taps on the live
# screen, "Allow tapping and scrolling from the phone", and the lock (screenshare.refusal): one switch for every
# way the phone can type on the laptop.
INPUT_TOOLS = {"type_text", "press_keys", "click", "scroll", "type_into"}
# Tools that type on the laptop only for some arguments (app_search types in a search box, but opens a link for
# Settings pages, File Explorer and the Store): name -> whether these arguments type. Filled in by the tools.
INPUT_WHEN: dict[str, Callable[[dict], bool]] = {}


def from_phone(initiated_by: str) -> bool:
    return initiated_by.split("+", 1)[0] == "phone"


def _types(name: str, args: dict[str, Any]) -> bool:
    if name in INPUT_TOOLS:
        return True
    try:
        return name in INPUT_WHEN and bool(INPUT_WHEN[name](args))
    except Exception:
        return True  # can't tell: the phone rule holds


async def _run_tool(t: Tool, args: dict[str, Any], initiated_by: str, call: ToolCall) -> str:
    name = t.name
    if from_phone(initiated_by) and _types(name, args):
        from .. import screenshare

        reason = await asyncio.to_thread(screenshare.refusal)
        if reason:
            db.action_log(name, args, t.risk, "refused: input from the phone is off", False, initiated_by)
            await bus.emit("action.done", {"tool": name, "ok": False, "result": "refused"})
            if name not in INPUT_TOOLS:
                # Said plainly: this one types on the laptop, which the phone may not do now.
                where = str(args.get("app") or "that app")
                return f"Error: Searching in {where} means typing on the laptop, and {reason[:1].lower()}{reason[1:]}"
            return f"Error: {reason}"
    # risk_fn, summary_fn and title_fn may ask a window or File Explorer (UI Automation, COM) and wait a few
    # seconds: on a worker thread, so the event loop (the notch, the phone, voice) never waits for them.
    risk = await asyncio.to_thread(t.risk_fn, args) if t.risk_fn else t.risk
    ask_basic = bool(db.get_setting("confirm.basic_actions"))
    if t.basic and ask_basic:
        risk = t.risk
    why = ""
    if model_initiated(initiated_by):
        if (t.model_risk == "confirm" and not (t.basic and not ask_basic)) or name in MODEL_CONFIRM:
            risk = "confirm"
        if name in OUTBOUND and tainted():
            risk = "confirm"
            why = "\n\nThe AI asked for this after reading a web page, a file, a window title, your clipboard or your screen."
    if risk == "confirm":
        # The card shows everything that will be approved, never a truncated preview.
        summary = await asyncio.to_thread(t.summary_fn, args) if t.summary_fn \
            else f"{name}\n{json.dumps(args, indent=1, ensure_ascii=False)}"
        title = await asyncio.to_thread(t.title_fn, args) if t.title_fn else f"Allow Atlas to {name.replace('_', ' ')}?"
        choice = await confirm.ask(title, summary + why)
        if choice != "allow":
            db.action_log(name, args, risk, "declined", False, initiated_by)
            await bus.emit("action.done", {"tool": name, "ok": False, "result": "declined"})
            return "The user declined this action."
    await bus.emit("action.started", {"tool": name, "args": args})
    try:
        if inspect.iscoroutinefunction(t.func):
            result = await t.func(**args)
        else:
            result = await asyncio.to_thread(call.run, t.func, args)
        text = result if isinstance(result, str) else json.dumps(result, default=str)
        ok = True
    except ToolError as e:
        text, ok = f"Error: {e}", False
    except TypeError as e:  # bad arguments from a model
        text, ok = f"Error: bad arguments for {name}: {e}", False
    except Exception as e:
        log.exception("tool %s failed", name)
        text, ok = f"Error: {name} failed: {e}", False
    if ok and name in UNTRUSTED_READERS and model_initiated(initiated_by):
        mark_untrusted()
    db.action_log(name, args, risk, text, ok, initiated_by)
    await bus.emit("action.done", {"tool": name, "ok": ok, "result": text[:500]})
    return text

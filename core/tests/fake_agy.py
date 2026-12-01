"""A stand-in for `agy acp` in tests: the parts of the Agent Client Protocol Buddy uses.

What it does depends on words in the prompt:
- PERMCMD: asks permission to run a command, then says which option it got.
- PERMWORK <path>: asks permission to edit that file, then says which option it got.
- OWNTOOL: uses one of its own tools (a web search), then answers.
- SLOW: works until session/cancel comes, then ends the turn as cancelled.
- SIGNEDOUT in the session's cwd... not used; FAKE_AGY_SIGNED_OUT=1 makes session/new fail as signed out.
- anything else: "Hello there. How can I help?" in two pieces.
Every message it gets is appended to FAKE_AGY_LOG (one JSON per line) when that is set.
"""

import json
import os
import sys
import threading

LOG = os.environ.get("FAKE_AGY_LOG")
lock = threading.Lock()
pending: dict[int, threading.Event] = {}
answers: dict[int, dict] = {}
cancelled: set[str] = set()
next_id = [1000]


def send(obj: dict) -> None:
    with lock:
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()


def log(msg: dict) -> None:
    if LOG:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(msg) + "\n")


def update(sid: str, up: dict) -> None:
    send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": up}})


def say(sid: str, text: str) -> None:
    update(sid, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}})


def ask(method: str, params: dict) -> dict:
    next_id[0] += 1
    i = next_id[0]
    ev = threading.Event()
    pending[i] = ev
    send({"jsonrpc": "2.0", "id": i, "method": method, "params": params})
    ev.wait(30)
    return answers.pop(i, {})


OPTIONS = [{"optionId": "yes", "name": "Allow", "kind": "allow_once"},
           {"optionId": "no", "name": "Deny", "kind": "reject_once"}]


def outcome(reply: dict) -> str:
    o = (reply.get("result") or {}).get("outcome") or {}
    return o.get("optionId") or o.get("outcome") or "none"


def prompt(mid: int, p: dict) -> None:
    sid = p["sessionId"]
    text = " ".join(b.get("text", "") for b in p.get("prompt") or [])
    if "PERMCMD" in text:
        r = ask("session/request_permission", {"sessionId": sid, "options": OPTIONS, "toolCall": {
            "toolCallId": "t1", "name": "run_command", "kind": "execute", "rawInput": {"CommandLine": "del C:\\x.txt"}}})
        say(sid, f"Permission: {outcome(r)}.")
    elif "PERMWORK" in text:
        path = text.split("PERMWORK", 1)[1].split()[0]
        r = ask("session/request_permission", {"sessionId": sid, "options": OPTIONS, "toolCall": {
            "toolCallId": "t2", "name": "write_to_file", "kind": "edit", "locations": [{"path": path}],
            "rawInput": {"TargetFile": path}}})
        say(sid, f"Permission: {outcome(r)}.")
    elif "OWNTOOL" in text:
        update(sid, {"sessionUpdate": "tool_call", "toolCallId": "t3", "name": "search_web", "title": "search_web"})
        say(sid, "Found it.")
    elif "SLOW" in text:
        say(sid, "Working on it.")
        while sid not in cancelled:
            threading.Event().wait(0.02)
        send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "cancelled"}})
        return
    else:
        say(sid, "Hello there. ")
        say(sid, "How can I help?")
    send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})


def main() -> None:
    n = [0]
    for raw in sys.stdin:
        try:
            msg = json.loads(raw)
        except ValueError:
            continue
        log(msg)
        method, mid = msg.get("method"), msg.get("id")
        if method is None and mid in pending:
            answers[mid] = msg
            pending.pop(mid).set()
        elif method == "initialize":
            send({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": 1, "agentCapabilities": {}}})
        elif method == "session/new":
            if os.environ.get("FAKE_AGY_SIGNED_OUT"):
                send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32000, "message": "Authentication required: please log in"}})
                continue
            n[0] += 1
            send({"jsonrpc": "2.0", "id": mid, "result": {
                "sessionId": f"s{n[0]}",
                "models": {"currentModelId": "gemini-4-hydrogen-high", "availableModels": [
                    {"modelId": "gemini-3.8-flash-low"}, {"modelId": "gemini-3.8-flash-high"},
                    {"modelId": "gpt-oss-120b-medium"}]},
                "_meta": {"antigravity": {"tier": {"name": "Google AI Pro"}}}}})
        elif method == "session/set_model":
            send({"jsonrpc": "2.0", "id": mid, "result": {}})
        elif method == "session/prompt":
            threading.Thread(target=prompt, args=(mid, msg["params"]), daemon=True).start()
        elif method == "session/cancel":
            cancelled.add(msg["params"]["sessionId"])
        elif mid is not None:
            send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "unknown"}})


if __name__ == "__main__":
    main()

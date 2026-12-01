"""A stand-in for `codex app-server` in tests: the parts of its JSON-RPC protocol Atlas uses.

What a turn does depends on words in its text:
- COMMENTARY: says "Let me check." as commentary (while working), then "Done." as the answer.
- WEBSEARCH: runs its own web search, then answers "It is sunny."
- LIMIT: fails with "usageLimitExceeded".
- BADMODEL: fails as an unknown model when the turn's model is "gpt-test-luna"; any other model answers
  "Using <model>."
- CMD: asks to run a command, then says which decision it got.
- SLOW: says "Working on it." and works until turn/interrupt comes.
- SILENT: sends nothing until turn/interrupt comes.
- STAMP: starts its answer by echoing the time stamp ("[12:11 PM] The capital is Canberra.").
- BRACKET: an answer that starts with brackets of its own ("(Short answer) yes.").
- NODELTA: sends its answer only in item/completed (no deltas).
- SOURCES: its own web search opens a page and lists results, then answers ("**Canberra** is the capital [1]."
  with a Sources list when the turn carries the chat window's note, else a plain sentence).
- "Research this topic:" (a research job's prompt): searches, opens a page, then writes REPORT. With LIMIT in
  it, fails at its limit after searching; with SLOW, works until turn/interrupt comes.
- anything else: "Hello from ChatGPT. How can I help?" in two deltas.
FAKE_CODEX_SIGNED_OUT=1 makes account/read say nobody is signed in. Every message it gets is appended to
FAKE_CODEX_LOG (one JSON per line), and its first line there is {"argv": [...], "key": ...}.
"""

import json
import os
import sys
import threading

LOG = os.environ.get("FAKE_CODEX_LOG")
lock = threading.Lock()
pending: dict[int, threading.Event] = {}
answers: dict[int, dict] = {}
interrupted: set[str] = set()
next_id = [1000]
MODELS = [
    {"id": "gpt-test-terra", "model": "gpt-test-terra", "displayName": "Test Terra", "hidden": False,
     "description": "Balanced model for agentic coding.", "isDefault": True, "defaultReasoningEffort": "medium",
     "supportedReasoningEfforts": [{"reasoningEffort": e, "description": ""} for e in ("low", "medium", "high")]},
    {"id": "gpt-test-luna", "model": "gpt-test-luna", "displayName": "Test Luna", "hidden": False,
     "description": "Legacy fast model for simpler tasks.", "isDefault": False, "defaultReasoningEffort": "medium",
     "supportedReasoningEfforts": [{"reasoningEffort": e, "description": ""} for e in ("low", "medium")]},
]


def send(obj: dict) -> None:
    with lock:
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()


def log(msg: dict) -> None:
    if LOG:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(msg) + "\n")


def note(method: str, params: dict) -> None:
    send({"jsonrpc": "2.0", "method": method, "params": params})


def ask(method: str, params: dict) -> dict:
    next_id[0] += 1
    i = next_id[0]
    ev = threading.Event()
    pending[i] = ev
    send({"jsonrpc": "2.0", "id": i, "method": method, "params": params})
    ev.wait(30)
    return answers.pop(i, {})


def message(tid: str, turn: str, iid: str, text: str, phase: str = "final_answer", deltas: bool = True) -> None:
    note("item/started", {"threadId": tid, "turnId": turn, "startedAtMs": 0,
                          "item": {"type": "agentMessage", "id": iid, "text": "", "phase": phase}})
    if deltas:
        for piece in text.split("|"):
            note("item/agentMessage/delta", {"threadId": tid, "turnId": turn, "itemId": iid, "delta": piece})
    note("item/completed", {"threadId": tid, "turnId": turn, "completedAtMs": 0,
                            "item": {"type": "agentMessage", "id": iid, "text": text.replace("|", ""), "phase": phase}})


def done(tid: str, turn: str, status: str = "completed", error: dict | None = None) -> None:
    note("turn/completed", {"threadId": tid, "turn": {"id": turn, "items": [], "status": status, "error": error}})


def web_search(tid: str, turn: str, iid: str, action: dict | None, results: list | None, query: str = "") -> None:
    """A webSearch item: started with no action yet (as Codex does), completed with it."""
    note("item/started", {"threadId": tid, "turnId": turn, "startedAtMs": 0,
                          "item": {"type": "webSearch", "id": iid, "query": query, "action": None, "results": None}})
    note("item/completed", {"threadId": tid, "turnId": turn, "completedAtMs": 0,
                            "item": {"type": "webSearch", "id": iid, "query": query, "action": action,
                                     "results": results}})


REPORT = ("# Electric scooters in India\n\n## Summary\n\nElectric scooters in India cost 80,000 to 1.5 lakh rupees "
          "[1]. Ola and Ather sell the most [2]. Range is about 100 km.\n\n## Key findings\n\n- Prices start near "
          "80,000 rupees [1].\n- Ather leads on quality [2].\n\n| Brand | Range |\n|---|---|\n| Ola | 150 km |\n\n"
          "## Open questions\n\n- Battery life over 5 years.\n\n## Sources\n\n[1] Scooter prices - "
          "https://prices.example.com/scooters\n[2] Ather review - https://reviews.example.org/ather\n")


def research_turn(tid: str, turn: str, text: str) -> None:
    """A research job's turn (research_job.PROMPT): searches, opens a page, then writes a report."""
    web_search(tid, turn, "w1", {"type": "search", "query": "electric scooter prices India", "queries": None},
               [{"url": "https://prices.example.com/scooters", "title": "Scooter prices"}], "electric scooter prices")
    web_search(tid, turn, "w2", {"type": "openPage", "url": "https://reviews.example.org/ather"}, None)
    if "LIMIT" in text:
        done(tid, turn, "failed", {"message": "You've hit your usage limit.", "codexErrorInfo": "usageLimitExceeded",
                                   "additionalDetails": None})
        return
    if "SLOW" in text:
        while turn not in interrupted:
            threading.Event().wait(0.02)
        done(tid, turn, "interrupted")
        return
    # Sent by hand: message() splits on "|", and the report has a table.
    note("item/started", {"threadId": tid, "turnId": turn, "startedAtMs": 0,
                          "item": {"type": "agentMessage", "id": "m1", "text": "", "phase": "final_answer"}})
    for piece in (REPORT[:40], REPORT[40:]):
        note("item/agentMessage/delta", {"threadId": tid, "turnId": turn, "itemId": "m1", "delta": piece})
    note("item/completed", {"threadId": tid, "turnId": turn, "completedAtMs": 0,
                            "item": {"type": "agentMessage", "id": "m1", "text": REPORT, "phase": "final_answer"}})
    done(tid, turn)


def run_turn(tid: str, turn: str, p: dict) -> None:
    text = " ".join(i.get("text", "") for i in p.get("input") or [])
    if "Research this topic:" in text:
        research_turn(tid, turn, text)
        return
    if "SOURCES" in text:
        # Its own search, then a full answer that cites the pages and ends with a sources list.
        web_search(tid, turn, "w1", {"type": "openPage", "url": "https://found.example.com/page"},
                   [{"url": "https://found.example.com/page", "title": "Found page"},
                    {"url": "https://other.example.net/a", "title": "Other page"}, {"title": "no url"}, "not a dict"])
        if "chat window" in text:
            message(tid, turn, "m1", "**Canberra** is the capital [1].|\n\n## Sources\n[1] Found page - "
                                     "https://found.example.com/page\n")
        else:
            message(tid, turn, "m1", "Canberra is the capital.")
    elif "COMMENTARY" in text:
        message(tid, turn, "m1", "Let me check.", "commentary")
        message(tid, turn, "m2", "Done.")
    elif "WEBSEARCH" in text:
        item = {"type": "webSearch", "id": "w1", "query": "weather", "action": None, "results": None}
        note("item/started", {"threadId": tid, "turnId": turn, "startedAtMs": 0, "item": item})
        note("item/completed", {"threadId": tid, "turnId": turn, "completedAtMs": 0, "item": item})
        message(tid, turn, "m1", "It is sunny.")
    elif "LIMIT" in text:
        done(tid, turn, "failed", {"message": "You've hit your usage limit.", "codexErrorInfo": "usageLimitExceeded",
                                   "additionalDetails": None})
        return
    elif "BADMODEL" in text:
        if p.get("model") == "gpt-test-luna":
            done(tid, turn, "failed", {"message": '{"error":{"code":"model_not_found","message":"The model is not '
                                                  'supported when using Codex with a ChatGPT account."}}',
                                       "codexErrorInfo": "other", "additionalDetails": None})
            return
        message(tid, turn, "m1", f"Using {p.get('model')}.")
    elif "CMD" in text:
        r = ask("item/commandExecution/requestApproval", {"threadId": tid, "turnId": turn, "itemId": "c1",
                                                          "startedAtMs": 0, "command": "del C:\\x.txt"})
        message(tid, turn, "m1", f"Decision: {(r.get('result') or {}).get('decision')}.")
    elif "SLOW" in text or "SILENT" in text:
        if "SLOW" in text:
            message(tid, turn, "m1", "Working on it.")
        while turn not in interrupted:
            threading.Event().wait(0.02)
        done(tid, turn, "interrupted")
        return
    elif "STAMP" in text:
        message(tid, turn, "m1", "[12:11|PM] The capital |is Canberra.")
    elif "BRACKET" in text:
        message(tid, turn, "m1", "(Short answer)| yes.")
    elif "NODELTA" in text:
        message(tid, turn, "m1", "Said all at once.", deltas=False)
    else:
        message(tid, turn, "m1", "Hello from ChatGPT. |How can I help?")
    done(tid, turn)


def main() -> None:
    log({"argv": sys.argv[1:], "key": os.environ.get("BUDDY_BRAIN_KEY"), "url": os.environ.get("BUDDY_BRAIN_URL")})
    threads = [0]
    turns = [0]
    for raw in sys.stdin:
        try:
            msg = json.loads(raw)
        except ValueError:
            continue
        log(msg)
        method, mid = msg.get("method"), msg.get("id")
        p = msg.get("params") or {}
        if method is None and mid in pending:
            answers[mid] = msg
            pending.pop(mid).set()
        elif method == "initialize":
            send({"jsonrpc": "2.0", "id": mid, "result": {"userAgent": "atlas/0.145.0 (Windows; x86_64) (atlas; 1.0)",
                                                          "codexHome": "x", "platformFamily": "windows",
                                                          "platformOs": "windows"}})
        elif method == "account/read":
            if os.environ.get("FAKE_CODEX_SIGNED_OUT"):
                send({"jsonrpc": "2.0", "id": mid, "result": {"account": None, "requiresOpenaiAuth": True}})
            else:
                send({"jsonrpc": "2.0", "id": mid, "result": {
                    "account": {"type": "chatgpt", "email": None, "planType": "plus"}, "requiresOpenaiAuth": True}})
        elif method == "model/list":
            send({"jsonrpc": "2.0", "id": mid, "result": {"data": MODELS, "nextCursor": None}})
        elif method == "account/rateLimits/read":
            send({"jsonrpc": "2.0", "id": mid, "result": {"rateLimits": {
                "limitId": "codex", "primary": {"usedPercent": 12, "windowDurationMins": 300, "resetsAt": 4102444800},
                "secondary": None, "planType": "plus", "rateLimitReachedType": None}, "rateLimitsByLimitId": None}})
        elif method == "thread/start":
            threads[0] += 1
            send({"jsonrpc": "2.0", "id": mid, "result": {"thread": {"id": f"t{threads[0]}"},
                                                          "model": p.get("model") or "gpt-test-terra"}})
        elif method == "turn/start":
            turns[0] += 1
            turn = f"u{turns[0]}"
            send({"jsonrpc": "2.0", "id": mid, "result": {"turn": {"id": turn, "items": [], "status": "inProgress"}}})
            threading.Thread(target=run_turn, args=(p["threadId"], turn, p), daemon=True).start()
        elif method == "turn/interrupt":
            interrupted.add(p.get("turnId"))
            send({"jsonrpc": "2.0", "id": mid, "result": {}})
        elif method == "thread/unsubscribe":
            send({"jsonrpc": "2.0", "id": mid, "result": {"status": "unsubscribed"}})
        elif mid is not None:
            send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "unknown"}})


if __name__ == "__main__":
    main()

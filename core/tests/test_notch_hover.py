"""The notch opens only when the pointer rests on it, and agents show as two red dots at its ends.

The rest rule itself is tested with cargo (apps/island/src-tauri/src/hover.rs). The browser preview runs the same rule
(src/island/restRule.ts); here it runs in Node through the same cases, and the two are checked to agree on their
numbers. The settings that drive it (notch.hover_open, notch.hover_delay_ms) live in the core.
"""
import asyncio
import json
import re
import shutil
import subprocess

import pytest

from buddy import api, config, db
from buddy.bus import bus

ISLAND = config.REPO_DIR / "apps" / "island"
SRC = ISLAND / "src"
REST_TS = SRC / "island" / "restRule.ts"
HOVER_RS = ISLAND / "src-tauri" / "src" / "hover.rs"
LIB_RS = ISLAND / "src-tauri" / "src" / "lib.rs"


def _text(p) -> str:
    return p.read_text(encoding="utf-8")


# ---------------- the settings ----------------

def test_the_hover_settings_have_defaults_in_the_snapshot():
    assert config.DEFAULTS["notch.hover_open"] == "rest"
    assert config.DEFAULTS["notch.hover_delay_ms"] == 450
    snap = db.all_settings()
    assert snap["notch.hover_open"] in config.NOTCH_HOVER_OPEN
    assert config.NOTCH_HOVER_DELAY_MS[0] <= snap["notch.hover_delay_ms"] <= config.NOTCH_HOVER_DELAY_MS[1]


def _set(key, value):
    return asyncio.run(api._handle_client_msg(None, {"type": "settings.set", "payload": {"key": key, "value": value}},
                                              "settings"))


def test_changing_how_the_notch_opens_reaches_the_notch(monkeypatch):
    seen = []

    async def emit(type_, payload=None):
        seen.append((type_, payload))
        return {}
    monkeypatch.setattr(bus, "emit", emit)
    try:
        assert not (_set("notch.hover_open", "click") or {}).get("error")
        assert not (_set("notch.hover_delay_ms", 800) or {}).get("error")
        changed = [p["settings"] for t, p in seen if t == "settings.changed"]
        assert changed and changed[-1]["notch.hover_open"] == "click" and changed[-1]["notch.hover_delay_ms"] == 800
        assert db.all_settings()["notch.hover_open"] == "click"
    finally:
        db.set_setting("notch.hover_open", "rest")
        db.set_setting("notch.hover_delay_ms", 450)


@pytest.mark.parametrize("key,value", [
    ("notch.hover_open", "hover"),
    ("notch.hover_open", None),
    ("notch.hover_delay_ms", 20),
    ("notch.hover_delay_ms", 60000),
    ("notch.hover_delay_ms", "fast"),
    ("notch.hover_delay_ms", True),
])
def test_a_value_the_notch_cant_use_is_not_saved(key, value):
    before = db.all_settings()[key]
    got = _set(key, value)
    assert got and got.get("error")
    assert db.all_settings()[key] == before


def test_the_core_shell_and_preview_agree_on_the_numbers():
    rs, ts = _text(HOVER_RS), _text(REST_TS)

    def rust(name):
        return int(re.search(rf"pub const {name}: \w+ = (\d+);", rs).group(1))

    def tsc(name):
        return int(re.search(rf"export const {name} = (\d+);", ts).group(1))
    for name in ("REOPEN_GAP_MS", "DEFAULT_DELAY_MS", "MIN_DELAY_MS", "MAX_DELAY_MS", "DEFAULT_BOX"):
        assert rust(name) == tsc(name), name
    assert rust("REOPEN_GAP_MS") == 600 and rust("DEFAULT_BOX") == 4
    assert rust("DEFAULT_DELAY_MS") == config.DEFAULTS["notch.hover_delay_ms"]
    assert (rust("MIN_DELAY_MS"), rust("MAX_DELAY_MS")) == config.NOTCH_HOVER_DELAY_MS
    # The shell takes the setting through set_hover_open {mode, delay_ms}, and hears when the panel closes.
    lib = _text(LIB_RS)
    assert re.search(r"fn set_hover_open\(mode: String, delay_ms: f64", lib)
    assert "set_hover_open," in lib and "set_panel_open," in lib
    assert 'app.emit("hover_rest"' in lib


# ---------------- the rest rule, as the browser preview runs it ----------------

_HARNESS = r"""
import { pathToFileURL } from "node:url";
const m = await import(pathToFileURL(process.argv[2]).href);
const TICK = 16;
const at = (t, x, y, inside, extra = {}) => ({ at: t, x, y, inside, button: false, ...extra });
function run(rule, from, to, f) {
  const fired = [];
  for (let t = from; t <= to; t += TICK) if (rule.step(f(t))) fired.push(t);
  return fired;
}
const out = {};
let r = new m.RestRule();
out.pass = [...run(r, 0, 200, (t) => at(t, 100 + Math.floor(t / 3), 10, true)), ...run(r, 216, 2000, (t) => at(t, 300, 10, false))];
r = new m.RestRule();
out.rest = run(r, 0, 3000, (t) => at(t, 380, 12, true));
r = new m.RestRule();
out.wobble = run(r, 0, 1000, (t) => at(t, 380 + ((t / TICK) % 3) - 1, 12, true));
r = new m.RestRule();
out.moving = run(r, 0, 3000, (t) => at(t, 300 + ((t / TICK) * 3) % 60, 12, true));
r = new m.RestRule();
out.held = run(r, 0, 3000, (t) => at(t, 380, 12, true, { button: true }));
r = new m.RestRule();
out.drag = [
  ...run(r, 0, 300, (t) => at(t, 200 + t, 12, false, { button: true })),
  ...run(r, 316, 1500, (t) => at(t, 380, 12, true, { button: true })),
  ...run(r, 1516, 3000, (t) => at(t, 380, 12, true)),
];
r = new m.RestRule();
out.beside = run(r, 0, 5000, (t) => at(t, 460, 12, false));
r = new m.RestRule();
out.fullscreen = run(r, 0, 5000, (t) => at(t, 380, 2, true, { fullscreen: true }));
r = new m.RestRule();
const first = run(r, 0, 600, (t) => at(t, 380, 12, true));
r.panelClosed(1000);
const still = run(r, 1000, 4000, (t) => at(t, 380, 12, true));
r.step(at(4016, 380, 60, false));
const back = run(r, 4100, 5000, (t) => at(t, 380, 12, true));
r.panelClosed(6000);
r.step(at(6000, 390, 12, true));
const soon = run(r, 6016, 7000, (t) => at(t, 380, 12, true));
out.reopen = { first, still, back, soon };
r = new m.RestRule();
r.mode = "click";
out.click = run(r, 0, 3000, (t) => at(t, 380, 12, true));
r = new m.RestRule();
r.delayMs = m.clampDelay(800);
out.slow = run(r, 0, 3000, (t) => at(t, 380, 12, true));
out.clamp = [m.clampDelay(10), m.clampDelay(1e9), m.clampDelay(undefined), m.clampDelay(null), m.clampDelay("600")];
out.mode = [m.openMode("click"), m.openMode("rest"), m.openMode(undefined), m.openMode("hover")];
out.hit = {
  pill: m.hitRectFor({ left: 350, width: 60, bottom: 34 }, true, false),
  panel: m.hitRectFor({ left: 140, width: 480, bottom: 400 }, false, false),
  hidden: m.hitRectFor({ left: 350, width: 60, bottom: 34 }, true, true),
};
// The island grows under a pointer parked on a browser tab (the review's repro: a song starts at 2000).
{
  const box = (w) => ({ left: (760 - w) / 2, width: w, bottom: 34 });
  const idle = m.hitRectFor(box(60), true, false), music = m.hitRectFor(box(240), true, false);
  r = new m.RestRule(4, 4);
  const grown = run(r, 0, 6000, (t) => at(t, 470, 12, m.inRect(t < 2000 ? idle : music, 470, 12)));
  const moved = run(r, 6016, 7000, (t) => at(t, 400, 12, true));
  r = new m.RestRule(4, 4);
  const flicker = run(r, 0, 3000, (t) => at(t, 470, 12, !(t >= 1000 && t < 1100)));
  r = new m.RestRule(4, 4);
  const slow = run(r, 0, 2000, (t) => { const x = Math.min(350, 340 + t / TICK); return at(t, x, 12, x >= 346); });
  out.grow = { grown, moved, flicker, slow };
}
// Typing with the pointer on the island (a key about every 100 ms), a pause, then the pointer moves.
r = new m.RestRule(4, 4);
r.step(at(0, 300, 60, false));
out.typing = {
  typing: run(r, 16, 3000, (t) => at(t, 380, 6, true, { typing: (t / TICK) % 6 === 0 })),
  pause: run(r, 3016, 6000, (t) => at(t, 380, 6, true)),
  moved: run(r, 6016, 7000, (t) => at(t, 390, 12, true)),
};
out.mouse = ["compact", "listening", "thinking", "reply", "notice", "suggest", "screen", "panel", "permission",
  "confirm", "drop"].filter((mode) => m.takesMouseOverFullscreen?.(mode));
out.inside = [m.inRect(out.hit.hidden, 0, 0), m.inRect(out.hit.pill, 346, 0), m.inRect(out.hit.pill, 345, 10),
  m.inRect(out.hit.pill, 380, 39)];
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def preview_rule(tmp_path_factory):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node isn't installed")
    harness = tmp_path_factory.mktemp("rest") / "harness.mjs"
    harness.write_text(_HARNESS, encoding="utf-8")
    out = subprocess.run([node, str(harness), str(REST_TS)], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_passing_over_resting_beside_or_holding_a_button_never_opens_it(preview_rule):
    r = preview_rule
    assert r["pass"] == [] and r["beside"] == [] and r["held"] == [] and r["moving"] == []
    assert r["fullscreen"] == [] and r["click"] == []


def test_resting_on_the_island_opens_it_once_after_the_rest_time(preview_rule):
    assert len(preview_rule["rest"]) == 1 and 450 <= preview_rule["rest"][0] < 466
    assert len(preview_rule["wobble"]) == 1
    assert len(preview_rule["slow"]) == 1 and 800 <= preview_rule["slow"][0] < 816


def test_a_drag_ending_on_the_island_waits_for_the_release_and_a_new_rest(preview_rule):
    drag = preview_rule["drag"]
    assert len(drag) == 1 and drag[0] >= 1516 + 450


def test_no_reopening_by_itself_or_within_600_ms_of_closing(preview_rule):
    r = preview_rule["reopen"]
    assert len(r["first"]) == 1
    assert r["still"] == []  # closed with the pointer still on it: nothing until it moves
    assert len(r["back"]) == 1
    assert len(r["soon"]) == 1 and r["soon"][0] >= 6000 + 600


def test_the_island_growing_under_a_still_pointer_does_not_open_it(preview_rule):
    g = preview_rule["grow"]
    assert g["grown"] == []  # the pill widened under a parked pointer: nothing opens
    assert len(g["moved"]) == 1 and g["moved"][0] >= 6016 + 450  # moving onto it and resting still does
    assert len(g["flicker"]) == 1 and g["flicker"][0] < 1000  # off and back on under it: no second opening
    assert len(g["slow"]) == 1  # a slow pointer crossing the edge is still a pointer moving onto it


def test_typing_with_the_pointer_on_the_island_does_not_open_it(preview_rule):
    t = preview_rule["typing"]
    assert t["typing"] == [] and t["pause"] == []
    assert len(t["moved"]) == 1 and t["moved"][0] >= 6016 + 450


def test_the_shell_tells_typing_from_pointing():
    rs, lib = _text(HOVER_RS), _text(LIB_RS)
    assert re.search(r"pub typing: bool,", rs) and "pub struct KeyWatch" in rs
    assert "GetLastInputInfo" in lib and "key_watch.typed(win::last_input(), cx, cy)" in lib
    assert "let typing = inside && typed && !button;" in lib
    assert re.search(r"rule\.step\(Sample \{[^}]*typing \}\)", lib)
    # The browser preview feeds keys and the wheel the same way.
    src = _island()
    assert 'window.addEventListener("keydown", key)' in src and "typing: typed && !(held || pressed)" in src


def test_over_a_fullscreen_app_only_cards_that_need_the_owner_take_the_mouse(preview_rule):
    assert preview_rule["mouse"] == ["permission", "confirm", "drop"]
    src = _island()
    assert "const passThrough = hidden && !takesMouseOverFullscreen(mode);" in src
    assert 'hitRectFor(box, mode === "compact", passThrough)' in src


def test_the_hit_rect_is_the_pill_plus_4_px_and_nothing_while_hidden(preview_rule):
    hit = preview_rule["hit"]
    assert hit["pill"] == {"x": 346, "y": 0, "w": 68, "h": 38}
    assert hit["panel"] == {"x": 134, "y": 0, "w": 492, "h": 406}
    assert hit["hidden"] == {"x": 0, "y": 0, "w": 0, "h": 0}
    assert preview_rule["inside"] == [False, True, False, False]
    assert preview_rule["clamp"] == [150, 2000, 450, 450, 600]
    assert preview_rule["mode"] == ["click", "rest", "rest", "rest"]


# ---------------- how the notch uses it ----------------

def _island() -> str:
    return _text(SRC / "island" / "Island.tsx")


def _body(src: str, start: str) -> str:
    """The text of a callback from `start` to its closing `}, [`."""
    i = src.index(start)
    return src[i:src.index("}, [", i)]


def test_hovering_alone_never_opens_the_panel():
    src = _island()
    on_hover = _body(src, "const onHover = useCallback(")
    assert "setPanelOpen" not in on_hover and "pinOpen" not in on_hover
    # No more "open 120 ms after the pointer enters", and no 260 px hover zone around the pill.
    assert "HOVER_IN_MS" not in src and "260" not in src
    # A rest opens it, unpinned, only from the resting island (an approval card or an answer never).
    on_rest = _body(src, "const onRest = useCallback(")
    assert "REST_OPENS.has(modeRef.current)" in on_rest and 'hoverModeRef.current !== "rest"' in on_rest
    # Waiting on a button to click it (Stop, while a phone views the screen) is not a rest that opens the panel.
    assert "overButton.current" in on_rest and 'closest?.("button")' in src
    assert re.search(r'const REST_OPENS = new Set<Mode>\(\["compact", "screen"\]\);', src)
    assert 'listen<null>("hover_rest"' in src
    # The listeners subscribe once: the callbacks they use never change.
    assert re.search(r"const glanceAt = useCallback\(\(x: number\) => \{.*?\}, \[\]\);", src, re.S)
    assert re.search(r"const onHover = useCallback\(\(inside: boolean, x\?: number\) => \{[^}]*?\}, \[glanceAt\]\);",
                     src, re.S)
    assert re.search(r"const onRest = useCallback\(\(\) => \{.*?\}, \[\]\);", src, re.S)
    assert re.search(r"\}, \[core, onHover, onRest, closePanel\]\);", src)
    # The shell says where the pointer came in, so the eyes glance at it at once.
    assert re.search(r"struct HoverPayload \{\s*inside: bool,.*?x: f64,", _text(LIB_RS), re.S)


def test_clicks_count_only_on_the_island_itself():
    src = _island()
    click = src[src.index("const onIslandClick"):]
    first = click.split("\n")[3]
    assert 'if (!t.closest(".island")' in first
    assert 'if (mode === "compact" || mode === "screen") return pinOpen(true);' in click


def test_the_notch_tells_the_shell_the_setting_and_the_hit_rect():
    src = _island()
    assert 'invoke("set_hover_open", { mode: hoverMode, delay_ms: hoverDelay })' in src
    assert 'invoke("set_panel_open", { open: panelOpen })' in src
    assert 'hitRectFor(box, mode === "compact", passThrough)' in src
    assert 's.settings["notch.hover_open"]' in src and 's.settings["notch.hover_delay_ms"]' in src
    # The browser preview runs the same rule on pointer events, with the buttons.
    assert "new RestRule()" in src and "e.buttons !== 0" in src
    # Settings > General > App offers both ways.
    sections = _text(SRC / "settings" / "sections.tsx")
    assert 'set("notch.hover_open", "rest")' in sections and 'set("notch.hover_open", "click")' in sections
    assert 'set("notch.hover_delay_ms"' in sections


# ---------------- the agents' dots ----------------

def _lum(h: str) -> float:
    def ch(c: int) -> float:
        c = c / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (int(h[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def test_agents_show_as_one_red_dot_at_each_end():
    css = _text(SRC / "styles" / "island.css")
    tokens = re.search(r"\nbody\.island-body \{(.*?)\n\}", css, re.S).group(1)
    red = re.search(r"--agent-dot: (#[0-9a-f]{6});", tokens).group(1)
    r, g, b = (int(red[i:i + 2], 16) for i in (1, 3, 5))
    assert r > 200 and g < 100 and b < 100, "the agents' dots are red"
    assert (_lum(red) + 0.05) / 0.05 >= 3, "a dot on the black notch needs 3:1"
    assert re.search(r"\n\.edge-dot \{[^}]*background: var\(--agent-dot\);", css)
    # Needs you: both pulse (not colour alone); reduced motion turns them into rings instead.
    assert re.search(r"\.edge-dot\.waiting \{ animation: pulse", css)
    assert re.search(r"prefers-reduced-motion: reduce\) \{\s*\.edge-dot\.waiting \{[^}]*box-shadow", css)
    # Even padding, so both dots sit the same distance from the rounded ends.
    assert ".bar.compact.live { padding: 0 13px; gap: 9px; }" in css
    # The panel's and the Office's dots keep their colours.
    assert ".s-working { background: var(--accent); }" in css
    assert re.search(r"\.s-waiting \{ background: var\(--warn\);", css)

    src = _island()
    compact = src[src.index("function Compact("):src.index("function LiveActivity(")]
    left, eyes, right = compact.index('dot("left")'), compact.index("<Eyes mood={mood} look={look} />\n      {camera}"), \
        compact.index('dot("right")')
    assert left < eyes < right, "[dot] eyes ... [dot]"
    assert compact.count('"aria-label": agentLabel(agents)') == 1 and '"aria-hidden": true' in compact
    assert "status-dot" not in compact
    # The eyes no longer turn right at the dots.
    assert 'dots[0] === "waiting"' not in src


def test_the_label_for_the_pair_says_who_needs_the_user():
    # agentLabel is a plain function: run it in Node from the source, as the notch would.
    node = shutil.which("node")
    if not node:
        pytest.skip("Node isn't installed")
    src = _island()
    fn = src[src.index("export function agentLabel"):]
    fn = fn[:fn.index("\n}\n") + 3]
    js = re.sub(r"\(n: AgentCount\): string", "(n)", fn.replace("export ", ""))
    cases = [{"waiting": 0, "working": 1}, {"waiting": 0, "working": 3}, {"waiting": 1, "working": 0},
             {"waiting": 2, "working": 1}]
    out = subprocess.run([node, "-e", js + f"\nconsole.log(JSON.stringify({json.dumps(cases)}.map(agentLabel)))"],
                         capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == ["1 agent working", "3 agents working", "An agent needs you",
                                      "2 agents need you, 1 agent working"]

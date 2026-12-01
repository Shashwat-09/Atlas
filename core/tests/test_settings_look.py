"""The Settings window's light-mode grey text is readable, and a broken #address doesn't stop the window drawing."""
import json
import re
import shutil
import subprocess

import pytest

from buddy import config

SRC = config.REPO_DIR / "apps" / "island" / "src"
CSS = SRC / "styles" / "settings.css"
APP = SRC / "settings" / "SettingsApp.tsx"


def _text(p) -> str:
    return p.read_text(encoding="utf-8")


def _rgb(c: str) -> tuple[float, float, float, float]:
    """#rrggbb or rgba(r, g, b, a) as (r, g, b, a)."""
    c = c.strip()
    if c.startswith("#"):
        if len(c) == 4:
            c = "#" + "".join(ch * 2 for ch in c[1:])
        return int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16), 1.0
    r, g, b, a = (float(v) for v in re.match(r"rgba\(([^)]*)\)", c).group(1).split(","))
    return r, g, b, a


def _over(fg: str, bg: str) -> tuple[float, float, float]:
    r, g, b, a = _rgb(fg)
    br, bgg, bb, _ = _rgb(bg)
    return r * a + br * (1 - a), g * a + bgg * (1 - a), b * a + bb * (1 - a)


def _lum(rgb) -> float:
    def ch(c: float) -> float:
        c = c / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = rgb
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def _contrast(fg: str, bg: str) -> float:
    x, y = sorted((_lum(_over(fg, bg)), _lum(_rgb(bg)[:3])), reverse=True)
    return (x + 0.05) / (y + 0.05)


def _light_tokens() -> dict[str, str]:
    css = _text(CSS)
    block = re.search(r"@media \(prefers-color-scheme: light\) \{\s*body\.settings-body \{(.*?)\n  \}", css, re.S).group(1)
    return dict(re.findall(r"--([a-z0-9-]+): (#[0-9a-f]{3,6}|rgba\([^)]*\));", block))


def test_light_grey_text_meets_4_5_to_1_on_every_light_surface():
    tok = _light_tokens()
    for surface in ("win-bg", "sidebar-bg", "sheet-bg", "surface", "surface-2", "sel"):
        for text in ("text-2", "text-3"):
            ratio = _contrast(tok[text], tok[surface])
            assert ratio >= 4.5, f"light --{text} on --{surface} {tok[surface]} is {ratio:.2f}:1"


def test_the_contrast_comment_says_what_the_tokens_give():
    """The header comment quotes light --text-3's ratios; they match the token (to 0.1)."""
    tok = _light_tokens()
    css = _text(CSS)
    m = re.search(r"--text-3 (\d\.\d):1 \(on #f5f5f7 (\d\.\d):1, on the sidebar #ebebee (\d\.\d):1\)", css)
    assert m, "the light-mode comment names --text-3 on #fff, #f5f5f7 and #ebebee"
    for quoted, bg in zip(m.groups(), ("#ffffff", "#f5f5f7", "#ebebee")):
        assert abs(float(quoted) - _contrast(tok["text-3"], bg)) < 0.1, (quoted, bg)


def test_a_broken_address_names_no_page_instead_of_throwing():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node isn't installed")
    src = _text(APP)
    fn = src[src.index("export function parseTarget"):]
    fn = fn[:fn.index("\n}\n") + 3]
    js = fn.replace("export ", "")
    js = re.sub(r"\(raw: string \| null \| undefined\): \[PageId, string\] \| null", "(raw)", js)
    js = js.replace("as PageId", "")
    stubs = ('const MOVED = { "free-ai": ["brain", "brain.free"] };\n'
             'const pageById = (p) => (["general", "connections", "brain"].includes(p) ? { id: p } : undefined);\n')
    cases = ["#%", "%E0%A4%A", "#general%", "connections", "#brain/brain.backups", "free-ai", "#connections%2Fphone",
             "", None, "nothing"]
    out = subprocess.run([node, "-e", stubs + js + f"\nconsole.log(JSON.stringify({json.dumps(cases)}.map(parseTarget)))"],
                         capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == [
        None, None, None, ["connections", ""], ["brain", "brain.backups"], ["brain", "brain.free"],
        ["connections", "phone"], None, None, None,
    ]

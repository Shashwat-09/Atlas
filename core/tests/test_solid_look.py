"""The notch, Settings and the phone app are solid: no frosted glass, no blur, no see-through notch.

The 3D Agents Office (src/office/three) draws real glass windows in its scene and is not checked here.
Text colours on the notch's surfaces must meet WCAG AA (4.5:1), computed from the tokens in island.css.
"""
import re

import pytest

from buddy import config

SRC = config.REPO_DIR / "apps" / "island" / "src"
STYLES = SRC / "styles"
UI_FILES = [*STYLES.glob("*.css"), *(SRC / "island").glob("*.tsx"), *(SRC / "phone").glob("*.tsx"),
            *(SRC / "settings").glob("*.tsx")]


def _text(p) -> str:
    return p.read_text(encoding="utf-8")


def test_no_blur_or_glass_anywhere_in_the_ui():
    assert UI_FILES, "the island sources moved"
    for p in UI_FILES:
        t = _text(p)
        assert "backdrop-filter" not in t, f"{p.name} blurs what is behind it"
        assert not re.search(r"\bblur\(\d", t), f"{p.name} blurs content"
        assert "Liquid Glass" not in t, f"{p.name} still describes Liquid Glass"


def test_the_notch_is_solid_black_without_highlights():
    css = _text(STYLES / "island.css")
    island = re.search(r"\n\.island \{(.*?)\n\}", css, re.S).group(1)
    assert "background: var(--island);" in island
    tokens = re.search(r"\nbody\.island-body \{(.*?)\n\}", css, re.S).group(1)
    assert re.search(r"--island: #000;", tokens)
    # No specular rim or sheen layers, and no light-mode notch: it stays black like the hardware notch.
    assert ".island::before" not in css and ".island::after" not in css
    assert "--sheen" not in css and "--rim-" not in css
    assert "prefers-color-scheme: light" not in css


def test_no_shimmer_on_the_working_label():
    css = _text(STYLES / "island.css")
    assert "shimmer" not in css
    assert "shimmer" not in _text(SRC / "island" / "Island.tsx")
    assert "working-label" in _text(SRC / "island" / "Island.tsx")


def test_the_phone_tab_bar_is_solid():
    css = _text(STYLES / "phone.css")
    bar = re.search(r"\n\.tabbar \{(.*?)\n\}", css, re.S).group(1)
    assert "background: var(--bar);" in bar
    for m in re.finditer(r"--bar: (#[0-9a-f]{6});", css):
        assert len(m.group(1)) == 7  # an opaque colour, not a see-through mix


def _lum(h: str) -> float:
    def ch(c: int) -> float:
        c = c / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (int(h[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def _contrast(a: str, b: str) -> float:
    x, y = sorted((_lum(a), _lum(b)), reverse=True)
    return (x + 0.05) / (y + 0.05)


def test_notch_text_meets_wcag_aa_on_every_surface():
    css = _text(STYLES / "island.css")
    tokens = re.search(r"\nbody\.island-body \{(.*?)\n\}", css, re.S).group(1)
    tok = dict(re.findall(r"--([a-z0-9-]+): (#[0-9a-f]{6}|#000);", tokens))
    tok = {k: ("#000000" if v == "#000" else v) for k, v in tok.items()}
    for surface in ("island", "surface", "surface-2"):
        for text in ("text", "text-2", "text-3", "accent", "warn", "ok", "bad"):
            ratio = _contrast(tok[text], tok[surface])
            assert ratio >= 4.5, f"--{text} on --{surface} is {ratio:.2f}:1"
    assert _contrast(tok["stop-ink"], tok["stop-bg"]) >= 4.5
    assert _contrast(tok["accent-ink"], tok["accent"]) >= 4.5
    assert _contrast(tok["island"], tok["bad"]) >= 4.5  # Stop on hover


def test_the_built_app_has_no_glass_either():
    """What ships is the built dist (the notch embeds it, the phone is served from it), not the sources: an old build
    still shows glass. Run after `npx vite build`; skipped when nothing is built. The 3D Office's own scene
    (Office3D, three.js) draws real glass windows and is not checked."""
    assets = config.REPO_DIR / "apps" / "island" / "dist" / "assets"
    css = sorted(assets.glob("*.css"))
    if not css:
        pytest.skip("apps/island/dist isn't built")
    for p in css:
        t = _text(p)
        assert "backdrop-filter" not in t, f"dist/assets/{p.name} blurs what is behind it: rebuild (npm run build)"
        assert not re.search(r"\bblur\(\d", t), f"dist/assets/{p.name} blurs content: rebuild (npm run build)"
    for p in sorted(assets.glob("*.js")):
        if p.name.startswith("Office3D"):
            continue
        t = _text(p)
        assert "backdrop-filter" not in t and "backdropFilter" not in t, f"dist/assets/{p.name} sets a backdrop blur"

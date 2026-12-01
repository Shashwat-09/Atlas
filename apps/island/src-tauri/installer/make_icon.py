"""Draw Atlas's app icon: the notch's two eyes on a black rounded square.

Run from core/ (Pillow is a core dependency):
    uv run python ../apps/island/src-tauri/installer/make_icon.py ../apps/island/src-tauri/installer/icon-source.png
Then make the icon set from it:  npx tauri icon src-tauri/installer/icon-source.png -o src-tauri/installer/icons
"""

from __future__ import annotations

import sys

from PIL import Image, ImageDraw, ImageFilter

SIZE = 1024
SCALE = 4  # draw big, then shrink: smooth edges
ACCENT = (139, 156, 255)  # Atlas periwinkle (#8B9CFF), the eyes' colour in the notch


def draw(path: str) -> None:
    s = SIZE * SCALE
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))

    # The tile: near-black with a faint lift at the top, like the island on a lit desk.
    margin, radius = 40 * SCALE, 230 * SCALE
    tile = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    grad = Image.new("RGBA", (s, s))
    gd = ImageDraw.Draw(grad)
    for y in range(s):
        t = y / s
        c = int(26 - 20 * t)  # 26 at the top to 6 at the bottom
        gd.line([(0, y), (s, y)], fill=(c, c, c + 4, 255))
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle([margin, margin, s - margin, s - margin], radius, fill=255)
    tile.paste(grad, (0, 0), mask)
    # A hairline key line inside the edge, tinted like the notch's.
    line = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    ImageDraw.Draw(line).rounded_rectangle([margin, margin, s - margin, s - margin], radius,
                                           outline=(139, 156, 255, 70), width=10 * SCALE)
    tile.alpha_composite(Image.composite(line, Image.new("RGBA", (s, s), (0, 0, 0, 0)), mask))
    img.alpha_composite(tile)

    # The eyes: the notch draws them 6 x 11 with a gap of 7 (Eyes.tsx); same proportions here.
    unit = 31 * SCALE
    w, h, gap = 6 * unit, 11 * unit, 7 * unit
    left = (s - (2 * w + gap)) // 2
    top = (s - h) // 2 + 10 * SCALE
    glow = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    eyes = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    for i in range(2):
        x = left + i * (w + gap)
        box = [x, top, x + w, top + h]
        ImageDraw.Draw(glow).rounded_rectangle(box, w // 2, fill=ACCENT + (150,))
        ImageDraw.Draw(eyes).rounded_rectangle(box, w // 2, fill=ACCENT + (255,))
    glow = glow.filter(ImageFilter.GaussianBlur(40 * SCALE))
    clip = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    clip.paste(glow, (0, 0), mask)
    img.alpha_composite(clip)
    img.alpha_composite(eyes)

    img.resize((SIZE, SIZE), Image.LANCZOS).save(path)


if __name__ == "__main__":
    draw(sys.argv[1] if len(sys.argv) > 1 else "icon-source.png")

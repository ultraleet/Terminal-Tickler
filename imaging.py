"""Image <-> grayscale grid conversion shared by the hub (encode) and viewer (render).

The hub shrinks each image to a small grayscale grid (square pixels, at most GRID_W x GRID_H)
and sends it base64-encoded inside the message event:
    "images": [{"w": 160, "h": 90, "data": "<base64 of w*h bytes, 0=black..255=white>"}]
The viewer turns that grid into text in one of three styles: blocks, braille, ascii.
"""
from __future__ import annotations

import base64
import io

GRID_W, GRID_H = 160, 96
ASCII_RAMP = " .:-=+*#%@"


# ---- hub side ----------------------------------------------------------------------
def encode_image(raw: bytes) -> dict | None:
    """Image file bytes -> {"w","h","data"} grid, or None if it isn't a readable image."""
    from PIL import Image, ImageOps

    Image.MAX_IMAGE_PIXELS = 60_000_000  # refuse absurd images instead of exhausting memory
    try:
        im = Image.open(io.BytesIO(raw))
        im.seek(0)                        # animated GIF/WebP: first frame
        im = ImageOps.exif_transpose(im)  # phone photos come in sideways otherwise
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGBA", im.size, (0, 0, 0, 255))  # transparency -> dark background
            im = Image.alpha_composite(bg, im)
        im = im.convert("L")
        im.thumbnail((GRID_W, GRID_H), Image.LANCZOS)
    except Exception:
        return None
    return {"w": im.width, "h": im.height, "data": base64.b64encode(im.tobytes()).decode("ascii")}


# ---- viewer side ---------------------------------------------------------------------
def _decode(img: dict):
    from PIL import Image, ImageOps

    w, h = int(img["w"]), int(img["h"])
    raw = base64.b64decode(img["data"])
    if w <= 0 or h <= 0 or len(raw) != w * h:
        raise ValueError("bad image grid")
    return ImageOps.autocontrast(Image.frombytes("L", (w, h), raw), cutoff=1)


def fit(img: dict, max_cols: int, max_rows: int, style: str) -> tuple[int, int]:
    """Character cells (cols, rows) that fit the box while keeping the picture's shape.

    Terminal cells are about twice as tall as they are wide:
      blocks  = 1 px wide x 2 px tall per cell (square pixels)
      braille = 2 x 4 dots per cell           (square dots)
      ascii   = 1 cell per pixel, so squash height by half
    """
    w, h = int(img["w"]), int(img["h"])
    aspect = h / w
    per_row = {"blocks": 0.5, "braille": 0.5, "ascii": 0.5}[style]
    cols = max(1, max_cols)
    rows = max(1, round(cols * aspect * per_row))
    if rows > max_rows:
        rows = max(1, max_rows)
        cols = max(1, round(rows / (aspect * per_row)))
    return min(cols, max_cols), rows


def to_rows(img: dict, cols: int, rows: int, style: str):
    """Render to a list of rows. blocks -> [[(char, top_level, bottom_level), ...]];
    braille / ascii -> [str]. Levels are 0..255."""
    from PIL import Image

    im = _decode(img)
    if style == "blocks":
        px = im.resize((cols, rows * 2), Image.LANCZOS).load()
        return [[("▀", px[x, 2 * y], px[x, 2 * y + 1]) for x in range(cols)] for y in range(rows)]
    if style == "braille":
        bw = im.resize((cols * 2, rows * 4), Image.LANCZOS).convert("1")  # Floyd-Steinberg dither
        px = bw.load()
        bits = ((0, 0, 0x01), (0, 1, 0x02), (0, 2, 0x04), (1, 0, 0x08),
                (1, 1, 0x10), (1, 2, 0x20), (0, 3, 0x40), (1, 3, 0x80))
        out = []
        for y in range(rows):
            line = []
            for x in range(cols):
                v = 0
                for dx, dy, bit in bits:
                    if px[2 * x + dx, 4 * y + dy]:
                        v |= bit
                line.append(chr(0x2800 + v))
            out.append("".join(line))
        return out
    px = im.resize((cols, rows), Image.LANCZOS).load()
    n = len(ASCII_RAMP) - 1
    return ["".join(ASCII_RAMP[px[x, y] * n // 255] for x in range(cols)) for y in range(rows)]

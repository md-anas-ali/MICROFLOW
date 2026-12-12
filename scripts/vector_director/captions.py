"""Bangla captions + cards with Pillow's RAQM layout engine (HarfBuzz+FriBiDi).

Why Pillow+RAQM and not SVG <text> / ffmpeg subtitles: libass and cairo's text
API do not shape Bengali (conjuncts like ক্ষ / জ্ঞ and pre-base vowel signs ি ে ৈ
break). RAQM does it correctly. If RAQM is missing we say so loudly instead of
silently emitting broken text.

Markup: wrap keywords in *asterisks* (the existing render.py already strips
them) or pass scene["keywords"]; those words get an accent colour + neon glow.
"""
from __future__ import annotations

import os
import re
import sys

FONT_DIR = os.environ.get("MICROFLOW_FONT_DIR", "/usr/share/fonts/custom")
FONT_FILES = {
    "hind": "HindSiliguri-Bold.ttf",     # rounded modern: Shorts headlines/thumbnails
    "noto": "NotoSansBengali-Bold.ttf",  # most complete conjunct coverage: captions
    "dejavu": "DejaVuSans-Bold.ttf",     # Latin / digits fallback
}
_FALLBACKS = [
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]
_warned = set()


def _warn(msg):
    if msg not in _warned:
        _warned.add(msg)
        print("vector_director: WARNING:", msg, file=sys.stderr, flush=True)


def font_path(family: str = "noto") -> str:
    explicit = os.environ.get("MICROFLOW_BANGLA_FONT_PATH")
    if explicit and os.path.exists(explicit) and family != "dejavu":
        return explicit
    order = [family] + [k for k in FONT_FILES if k != family]
    for k in order:
        p = os.path.join(FONT_DIR, FONT_FILES[k])
        if os.path.exists(p):
            return p
    for p in _FALLBACKS:
        if os.path.exists(p):
            _warn("Bangla fonts not found in %s - Bengali will render as boxes" % FONT_DIR)
            return p
    raise SystemExit("vector_director: no usable font found (looked in %s)" % FONT_DIR)


def load_font(size: int, family: str | None = None):
    from PIL import ImageFont, features

    family = family or os.environ.get("MICROFLOW_BANGLA_FONT", "noto").lower()
    engine = ImageFont.Layout.BASIC
    if features.check("raqm"):
        engine = ImageFont.Layout.RAQM
    else:
        _warn("Pillow has no RAQM: Bengali conjuncts/vowel signs WILL break")
    return ImageFont.truetype(font_path(family), size, layout_engine=engine)


_KW = re.compile(r"\*([^*]+)\*")


def tokenize(text: str, keywords=()):
    """-> list of (word, is_keyword). Splits on whitespace, honours *kw*."""
    kws = {str(k).strip() for k in (keywords or []) if str(k).strip()}
    out = []
    pos = 0
    pieces = []
    for m in _KW.finditer(text):
        pieces.append((text[pos:m.start()], False))
        pieces.append((m.group(1), True))
        pos = m.end()
    pieces.append((text[pos:], False))
    for chunk, hot in pieces:
        for w in chunk.split():
            out.append((w, hot or w.strip(".,!?।;:\"'()") in kws))
    return out


def _wrap(words, font, max_w):
    space = font.getlength(" ")
    lines, cur, cur_w = [], [], 0.0
    for w, hot in words:
        ww = font.getlength(w)
        if cur and cur_w + space + ww > max_w:
            lines.append(cur)
            cur, cur_w = [], 0.0
        cur_w += (space if cur else 0) + ww
        cur.append((w, hot, ww))
    if cur:
        lines.append(cur)
    return lines


def render_caption(text, keywords=(), width=952, font_size=64, family=None,
                   text_color=(255, 255, 255, 255), neon=(34, 211, 238, 255),
                   pill=(8, 12, 24, 190), max_lines=4):
    """Dark rounded translucent pill with crisp RAQM text and neon keyword glow.
    Returns an RGBA PIL image (rendered once per scene, then just composited)."""
    from PIL import Image, ImageDraw, ImageFilter

    font = load_font(font_size, family)
    pad_x, pad_y, lead = 44, 34, int(font_size * 0.38)
    words = tokenize(text, keywords)
    size = font_size
    lines = _wrap(words, font, width - 2 * pad_x)
    while len(lines) > max_lines and size > 34:  # shrink to fit instead of overflowing
        size -= 4
        font = load_font(size, family)
        lines = _wrap(words, font, width - 2 * pad_x)
    asc, desc = font.getmetrics()
    line_h = asc + desc + lead
    h = pad_y * 2 + max(1, len(lines)) * line_h - lead
    S = 2  # supersample the pill only (Pillow shapes are not anti-aliased)
    base = Image.new("RGBA", (width * S, h * S), (0, 0, 0, 0))
    d = ImageDraw.Draw(base)
    d.rounded_rectangle((0, 0, width * S - 1, h * S - 1), radius=min(h // 2, 56) * S, fill=pill,
                        outline=(255, 255, 255, 38), width=2 * S)
    img = base.resize((width, h), Image.LANCZOS)

    glow = Image.new("RGBA", (width, h), (0, 0, 0, 0))
    gd, td = ImageDraw.Draw(glow), ImageDraw.Draw(img)
    space = font.getlength(" ")
    y = pad_y
    for ln in lines:
        total = sum(w for _, _, w in ln) + space * (len(ln) - 1)
        x = (width - total) / 2
        for w, hot, ww in ln:
            if hot:
                gd.text((x, y), w, font=font, fill=neon, language="bn")
            x += ww + space
        y += line_h
    if glow.getbbox():
        halo = glow.filter(ImageFilter.GaussianBlur(14))
        halo2 = glow.filter(ImageFilter.GaussianBlur(5))
        for layer in (halo, halo, halo2):
            img.alpha_composite(layer)
    y = pad_y
    for ln in lines:
        total = sum(w for _, _, w in ln) + space * (len(ln) - 1)
        x = (width - total) / 2
        for w, hot, ww in ln:
            td.text((x, y), w, font=font, fill=neon if hot else text_color, language="bn")
            x += ww + space
        y += line_h
    return img


def render_title(text, width=952, font_size=84, color=(255, 255, 255, 255), shadow=(0, 0, 0, 150), family="hind"):
    """Big rounded Hind Siliguri headline (thumbnails / scene titles), no pill."""
    from PIL import Image, ImageDraw, ImageFilter

    font = load_font(font_size, family)
    lines = _wrap(tokenize(text), font, width)
    asc, desc = font.getmetrics()
    lh = asc + desc + 10
    h = max(1, len(lines)) * lh + 40
    img = Image.new("RGBA", (width, h), (0, 0, 0, 0))
    sh = Image.new("RGBA", (width, h), (0, 0, 0, 0))
    sd, d = ImageDraw.Draw(sh), ImageDraw.Draw(img)
    space, y = font.getlength(" "), 12
    for ln in lines:
        total = sum(w for _, _, w in ln) + space * (len(ln) - 1)
        x = (width - total) / 2
        for w, hot, ww in ln:
            sd.text((x + 3, y + 6), w, font=font, fill=shadow, language="bn")
            x += ww + space
        y += lh
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(6)))
    y = 12
    for ln in lines:
        total = sum(w for _, _, w in ln) + space * (len(ln) - 1)
        x = (width - total) / 2
        for w, hot, ww in ln:
            d.text((x, y), w, font=font, fill=(34, 211, 238, 255) if hot else color, language="bn")
            x += ww + space
        y += lh
    return img


def fade_slide(img, k):
    """Return (image_with_scaled_alpha, y_offset_px) for entrance animation k=0..1."""
    if k >= 0.999:
        return img, 0
    a = img.getchannel("A").point([int(i * k) for i in range(256)])
    out = img.copy()
    out.putalpha(a)
    return out, int((1 - k) * 36)


def _hex(c, a=255):
    c = (c or "#2563eb").lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    try:
        return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), a)
    except ValueError:
        return (37, 99, 235, a)


def render_badge(text, font_size=34, color="#f97316"):
    """Orange topic badge (rounded pill) with Hind Siliguri text."""
    from PIL import Image, ImageDraw

    font = load_font(font_size, "hind")
    tw = int(font.getlength(text))
    asc, desc = font.getmetrics()
    w, h, S = tw + 56, asc + desc + 18, 2
    big = Image.new("RGBA", (w * S, h * S), (0, 0, 0, 0))
    ImageDraw.Draw(big).rounded_rectangle((0, 0, w * S - 1, h * S - 1), radius=14 * S, fill=_hex(color))
    img = big.resize((w, h), Image.LANCZOS)
    ImageDraw.Draw(img).text((28, 9), text, font=font, fill=(255, 255, 255, 255), language="bn")
    return img


def render_card(title, value, color="#2563eb", meter=None, frac=1.0, width=952, scale=1.0):
    """Stat card: coloured tile + title + big value + optional meter bar.
    `frac` (0..1) animates the meter fill; everything else is static."""
    from PIL import Image, ImageDraw

    h, S = int(230 * scale), 2
    f_title, f_value = load_font(int(38 * scale), "hind"), load_font(int(60 * scale), "hind")
    base = Image.new("RGBA", (width * S, h * S), (0, 0, 0, 0))
    d = ImageDraw.Draw(base)
    d.rounded_rectangle((0, 0, width * S - 1, h * S - 1), radius=36 * S, fill=(30, 41, 59, 217),
                        outline=(56, 189, 248, 77), width=2 * S)
    tile = int(76 * scale)
    d.rounded_rectangle((36 * S, 30 * S, (36 + tile) * S, (30 + tile) * S), radius=20 * S, fill=_hex(color))
    if meter is not None:
        bx0, bx1, by = 36 * S, (width - 36) * S, int((h - 46) * S)
        bh = 16 * S
        d.rounded_rectangle((bx0, by, bx1, by + bh), radius=bh // 2, fill=(148, 163, 184, 70))
        fill_w = int((bx1 - bx0) * max(0.0, min(1.0, float(meter) / 100.0)) * max(0.0, min(1.0, frac)))
        if fill_w > bh:
            d.rounded_rectangle((bx0, by, bx0 + fill_w, by + bh), radius=bh // 2, fill=_hex(color))
    img = base.resize((width, h), Image.LANCZOS)
    td = ImageDraw.Draw(img)
    td.text((36 + tile + 28, 34), str(title or ""), font=f_title, fill=(203, 213, 225, 255), language="bn")
    td.text((36 + tile + 28, 30 + int(50 * scale)), str(value or ""), font=f_value, fill=(255, 255, 255, 255), language="bn")
    return img

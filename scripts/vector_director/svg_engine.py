"""SVG building blocks + rasteriser glue (cairosvg) + easing curves.

Rules that come from cairosvg's actual capabilities (so renders never silently
lose an effect):
  * NO <filter> blur / drop-shadow (cairosvg only implements feOffset/feBlend/
    feFlood). "Shadows" are built from stacked translucent shapes instead
    (see soft_shadow); neon glow is done in Pillow (captions.py).
  * NO <text> in SVG. cairo's text path has no HarfBuzz shaping, so Bengali
    conjuncts would break. ALL text goes through Pillow + RAQM (captions.py).
  * Gradients, patterns, clip paths, opacity, transforms, dash arrays: fine.
"""
from __future__ import annotations

import re

import io
import math

CANVAS_W, CANVAS_H = 1080, 1920  # logical coordinate system (9:16)

THEMES = {
    "dark": {
        "bg0": "#0b0f19", "bg1": "#162036", "grid": "#1e293b",
        "card": "#1e293b", "card_stroke": "#38bdf8",
        "accent": "#38bdf8", "accent2": "#f97316", "neon": "#22d3ee",
        "ink": "#e2e8f0", "dot": "#94a3b8",
    },
    "light": {
        "bg0": "#f8fafc", "bg1": "#e2e8f0", "grid": "#cbd5e1",
        "card": "#ffffff", "card_stroke": "#0ea5e9",
        "accent": "#0ea5e9", "accent2": "#ea580c", "neon": "#0284c7",
        "ink": "#0f172a", "dot": "#64748b",
    },
}


_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def theme(name: str | None, palette: dict | None = None) -> dict:
    """Base theme, optionally re-coloured from a style-bible palette (scene["palette"]) so every scene of
    one video shares the same look. Invalid colours are ignored."""
    th = dict(THEMES.get((name or "dark").lower(), THEMES["dark"]))
    if isinstance(palette, dict):
        m = {"bg_top": ("bg0",), "bg_bottom": ("bg1", "card"), "accent": ("accent", "card_stroke"),
             "accent2": ("accent2",), "ink": ("ink",), "light": ("neon",)}
        for k, targets in m.items():
            v = palette.get(k)
            if isinstance(v, str) and _HEX.match(v):
                for t in targets:
                    th[t] = v
        th["grid"] = th["bg1"]
    return th


def is_dark(th: dict) -> bool:
    h = th["bg0"].lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return (0.299 * r + 0.587 * g + 0.114 * b) < 128


# ----------------------------------------------------------------- easing --
def clamp01(x: float) -> float:
    return 0.0 if x < 0 else 1.0 if x > 1 else x


def linear(x):
    return clamp01(x)


def ease_in_out_cubic(x):
    x = clamp01(x)
    return 4 * x ** 3 if x < 0.5 else 1 - (-2 * x + 2) ** 3 / 2


def ease_out_cubic(x):
    return 1 - (1 - clamp01(x)) ** 3


def ease_out_back(x, s=1.70158):
    x = clamp01(x) - 1
    return 1 + (s + 1) * x ** 3 + s * x ** 2


def ease_out_elastic(x):
    x = clamp01(x)
    if x in (0.0, 1.0):
        return x
    return 2 ** (-10 * x) * math.sin((x * 10 - 0.75) * (2 * math.pi) / 3) + 1


def pulse(t: float, hz: float = 1.0) -> float:
    """0..1 smooth periodic wave."""
    return 0.5 - 0.5 * math.cos(2 * math.pi * hz * t)


EASINGS = {
    "linear": linear, "cubic": ease_in_out_cubic, "out": ease_out_cubic,
    "back": ease_out_back, "elastic": ease_out_elastic,
}


def lerp(a, b, k):
    return a + (b - a) * k


# ---------------------------------------------------------------- helpers --
def f(v: float) -> str:
    """Compact float formatting for SVG attributes."""
    s = f"{v:.2f}"
    return s.rstrip("0").rstrip(".") if "." in s else s


def linear_gradient(gid: str, stops, x1=0, y1=0, x2=0, y2=1) -> str:
    st = "".join(
        f'<stop offset="{f(o)}" stop-color="{c}"' + (f' stop-opacity="{f(a)}"' if a is not None else "") + "/>"
        for o, c, a in ((s + (None,))[:3] if len(s) == 2 else s for s in stops)
    )
    return f'<linearGradient id="{gid}" x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}">{st}</linearGradient>'


def radial_gradient(gid: str, stops, cx=0.5, cy=0.5, r=0.5) -> str:
    st = "".join(
        f'<stop offset="{f(o)}" stop-color="{c}"' + (f' stop-opacity="{f(a)}"' if a is not None else "") + "/>"
        for o, c, a in ((s + (None,))[:3] if len(s) == 2 else s for s in stops)
    )
    return f'<radialGradient id="{gid}" cx="{cx}" cy="{cy}" r="{r}">{st}</radialGradient>'


def soft_shadow(cx, cy, rx, ry, color="#000000", layers=7, opacity=0.35) -> str:
    """Filter-free soft shadow: stacked, growing, translucent ellipses."""
    out = []
    for i in range(layers):
        k = (i + 1) / layers
        out.append(
            f'<ellipse cx="{f(cx)}" cy="{f(cy)}" rx="{f(rx * (1.5 - k * 0.5))}" '
            f'ry="{f(ry * (1.5 - k * 0.5))}" fill="{color}" fill-opacity="{f(opacity / layers * 1.4)}"/>'
        )
    return "".join(out)


def glow_circle(cx, cy, r, color, layers=6, opacity=0.5) -> str:
    out = []
    for i in range(layers):
        k = (layers - i) / layers
        out.append(f'<circle cx="{f(cx)}" cy="{f(cy)}" r="{f(r * (1 + k * 1.2))}" fill="{color}" '
                   f'fill-opacity="{f(opacity / layers)}"/>')
    return "".join(out)


def place(fragment: str, cx, cy, scale=1.0, rot=0.0, opacity=1.0) -> str:
    """Position a 400x400-local illustration fragment on the canvas."""
    tr = f"translate({f(cx)} {f(cy)}) rotate({f(rot)}) scale({f(scale)})"
    op = f' opacity="{f(opacity)}"' if opacity < 0.999 else ""
    return f'<g transform="{tr}"{op}>{fragment}</g>'


def svg_doc(body: str, defs: str = "", w: int = CANVAS_W, h: int = CANVAS_H,
            out_w: int | None = None, out_h: int | None = None) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" '
        f'width="{out_w or w}" height="{out_h or h}">'
        f"<defs>{defs}</defs>{body}</svg>"
    )


# ------------------------------------------------------ static scene layer --
def background_svg(th: dict, idx: int = 0, total: int = 1) -> tuple[str, str]:
    """Return (defs, body) for the static background: gradient, dot/line grid,
    vignette, stage card, progress dots. Rendered ONCE per scene."""
    dark = is_dark(th)
    defs = (
        linear_gradient("bgg", [(0, th["bg0"]), (1, th["bg1"])], 0, 0, 0.4, 1)
        + radial_gradient("vig", [(0.55, "#000000", 0.0), (1, "#000000", 0.45 if dark else 0.12)], 0.5, 0.45, 0.8)
        + (
            f'<pattern id="grid" width="48" height="48" patternUnits="userSpaceOnUse">'
            f'<circle cx="24" cy="24" r="2" fill="{th["grid"]}"/></pattern>'
            if dark else
            f'<pattern id="grid" width="54" height="54" patternUnits="userSpaceOnUse">'
            f'<path d="M54 0H0V54" fill="none" stroke="{th["grid"]}" stroke-width="1"/></pattern>'
        )
        + linear_gradient("cardg", [(0, th["card"], 0.92), (1, th["bg1"], 0.75)], 0, 0, 0, 1)
    )
    n = max(1, total)
    dots, x = [], CANVAS_W - 64
    for i in reversed(range(n)):
        w = 44 if i == idx else 16
        x -= w
        dots.append(f'<rect x="{x}" y="96" width="{w}" height="16" rx="8" '
                    f'fill="{th["accent"] if i == idx else th["dot"]}" fill-opacity="{1 if i == idx else 0.35}"/>')
        x -= 12
    body = (
        f'<rect width="{CANVAS_W}" height="{CANVAS_H}" fill="url(#bgg)"/>'
        f'<rect width="{CANVAS_W}" height="{CANVAS_H}" fill="url(#grid)"/>'
        f'<rect width="{CANVAS_W}" height="{CANVAS_H}" fill="url(#vig)"/>'
        + "".join(dots)
        # stage card (layered shadow + glass panel)
        + soft_shadow(540, 840, 470, 520, "#000000", 8, 0.25 if dark else 0.12)
        + f'<rect x="64" y="300" width="952" height="1060" rx="56" fill="url(#cardg)" '
          f'stroke="{th["card_stroke"]}" stroke-opacity="0.3" stroke-width="2"/>'
    )
    return defs, body


# ---------------------------------------------------------------- raster --
def rasterize(svg: str, out_w: int, out_h: int):
    """SVG string -> PIL RGBA image via cairosvg (lazy import)."""
    try:
        import cairosvg  # noqa: WPS433
    except Exception as e:  # pragma: no cover
        raise SystemExit(
            "vector_director: cairosvg is not importable (%s). Docker image needs "
            "`cairo` (libcairo) + `pip install cairosvg`." % e
        )
    from PIL import Image

    png = cairosvg.svg2png(bytestring=svg.encode("utf-8"), output_width=out_w, output_height=out_h)
    im = Image.open(io.BytesIO(png))
    im.load()
    return im.convert("RGBA")

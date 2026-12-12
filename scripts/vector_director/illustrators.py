"""Animated SVG illustrations. Every function returns an SVG *fragment* drawn
in a 400x400 local box centred on (0,0) (x,y in -200..200) and takes:

    t     seconds since scene start (drives loops: bobbing, spinning, blinking)
    p     scene progress 0..1       (drives one-shot reveals: charts, sweeps)
    data  the scene dict            (optional per-scene parameters)

No <text>, no <filter> (cairosvg limits, see svg_engine.py). Shadows/glows are
stacked translucent shapes. numpy is imported lazily and only where used.
"""
from __future__ import annotations

import math

from .svg_engine import (ease_in_out_cubic, ease_out_cubic, f, glow_circle,
                         linear_gradient, pulse, radial_gradient, soft_shadow, place)

# ------------------------------------------------------------------ shark --
def shark(t, p, data):
    sway = 5 * math.sin(t * 3.0)
    bob = 8 * math.sin(t * 1.6)
    wag = 9 * math.sin(t * 4.2)
    body = ("M-175 12 C-125 -52 20 -74 92 -22 C128 4 150 -32 192 -64 C182 -22 176 2 192 54 "
            "C152 22 122 42 92 32 C20 64 -112 74 -175 12 Z")
    belly = "M-170 14 C-110 52 20 60 92 32 C40 40 -100 40 -170 14 Z"
    defs = linear_gradient("shk", [(0, "#64748b"), (1, "#1e293b")]) + linear_gradient("shb", [(0, "#f1f5f9"), (1, "#cbd5e1")])
    bubbles = "".join(
        f'<circle cx="{f(-190 + i * 22 + 6 * math.sin(t * 2 + i))}" cy="{f(-20 - ((t * 40 + i * 37) % 160))}" '
        f'r="{3 + i % 3}" fill="#bae6fd" fill-opacity="0.55"/>' for i in range(6))
    teeth = "".join(f'<path d="M{-168 + i * 9} 16 l4 9 l4 -9z" fill="#fff"/>' for i in range(5))
    return (
        f"<defs>{defs}</defs>" + soft_shadow(0, 130, 150, 14, "#000", 6, 0.3) + bubbles
        + f'<g transform="translate(0 {f(bob)}) rotate({f(sway * 0.4)})">'
        + f'<g transform="rotate({f(wag)} 150 0)">'
        f'<path d="{body}" fill="url(#shk)"/></g>'
        + f'<path d="{belly}" fill="url(#shb)" opacity="0.95"/>'
        + '<path d="M-14 -58 C8 -126 44 -128 58 -46 Z" fill="#475569"/>'
        + '<path d="M-40 30 C-34 72 -10 92 24 98 C10 72 12 52 22 36 Z" fill="#475569"/>'
        + '<circle cx="-122" cy="-6" r="8" fill="#0f172a"/><circle cx="-120" cy="-8" r="2.6" fill="#fff"/>'
        + '<path d="M-92 -14 q6 14 0 28 M-80 -16 q6 14 0 30 M-68 -16 q6 14 0 30" stroke="#0f172a" stroke-opacity="0.45" '
          'stroke-width="3" fill="none" stroke-linecap="round"/>' + teeth + "</g>"
    )


# -------------------------------------------------------------- satellite --
def satellite(t, p, data):
    rot = 12 * math.sin(t * 0.9) - 8
    blink = 1.0 if int(t * 2) % 2 == 0 else 0.25
    panel = ""
    for sx in (-1, 1):
        x0 = 56 if sx > 0 else -176
        panel += (f'<rect x="{x0}" y="-44" width="120" height="88" rx="6" fill="#1d4ed8" stroke="#93c5fd" stroke-width="3"/>'
                  + "".join(f'<line x1="{x0 + 24 * i}" y1="-44" x2="{x0 + 24 * i}" y2="44" stroke="#93c5fd" stroke-opacity="0.7" stroke-width="2"/>' for i in range(1, 5))
                  + f'<line x1="{x0}" y1="0" x2="{x0 + 120}" y2="0" stroke="#93c5fd" stroke-opacity="0.7" stroke-width="2"/>')
    waves = "".join(
        f'<path d="M{-30 - k * 22} {80 + k * 22} q{30 + k * 22} {40 + k * 22} {60 + k * 44} 0" fill="none" stroke="#22d3ee" '
        f'stroke-width="5" stroke-linecap="round" stroke-opacity="{f(max(0, 1 - ((t * 0.9 + k * 0.33) % 1)))}"/>'
        for k in range(3))
    return (
        f'<g transform="rotate({f(rot)})">' + panel
        + '<rect x="-56" y="-52" width="112" height="104" rx="18" fill="#e2e8f0" stroke="#94a3b8" stroke-width="4"/>'
        + '<rect x="-56" y="-12" width="112" height="22" fill="#f97316"/>'
        + '<line x1="0" y1="-52" x2="0" y2="-100" stroke="#cbd5e1" stroke-width="5"/>'
        + f'<circle cx="0" cy="-104" r="9" fill="#ef4444" opacity="{f(blink)}"/>'
        + '<path d="M-22 52 L22 52 L0 78 Z" fill="#94a3b8"/>'
        + '<path d="M-44 86 Q0 130 44 86 Z" fill="#cbd5e1" stroke="#64748b" stroke-width="3"/>' + "</g>" + waves
    )


# ----------------------------------------------------------------- anchor --
def anchor(t, p, data):
    ang = 9 * math.sin(t * 1.5)
    water = "".join(
        f'<path d="M-220 {150 + r * 22} q55 -{14 + 4 * math.sin(t * 2 + r)} 110 0 t110 0 t110 0 t110 0" fill="none" '
        f'stroke="#38bdf8" stroke-opacity="{f(0.5 - r * 0.12)}" stroke-width="5"/>' for r in range(3))
    return (
        water + f'<g transform="rotate({f(ang)} 0 -150)" stroke="#e2e8f0" fill="none" stroke-linecap="round" stroke-linejoin="round">'
        '<circle cx="0" cy="-150" r="26" stroke-width="16"/>'
        '<line x1="0" y1="-124" x2="0" y2="120" stroke-width="20"/>'
        '<line x1="-58" y1="-84" x2="58" y2="-84" stroke-width="18"/>'
        '<path d="M-130 30 C-120 130 -40 150 0 120 C40 150 120 130 130 30" stroke-width="20"/>'
        '<path d="M-130 30 l-22 -6 l8 28 M130 30 l22 -6 l-8 28" stroke-width="14"/></g>'
    )


# ---------------------------------------------------------------- volcano --
def volcano(t, p, data):
    sparks, smoke = [], []
    for i in range(14):
        ph = (t * 0.9 + i * 0.137) % 1
        x = -10 + 60 * math.sin(i * 2.4) * ph
        y = -70 - 190 * ease_out_cubic(ph) + 120 * ph * ph
        sparks.append(f'<circle cx="{f(x)}" cy="{f(y)}" r="{f(7 * (1 - ph) + 2)}" fill="#fb923c" fill-opacity="{f(1 - ph)}"/>')
    for i in range(5):
        ph = (t * 0.35 + i * 0.2) % 1
        smoke.append(f'<circle cx="{f(10 + 40 * ph + 12 * math.sin(i))}" cy="{f(-90 - 110 * ph)}" r="{f(20 + 40 * ph)}" '
                     f'fill="#94a3b8" fill-opacity="{f(0.45 * (1 - ph))}"/>')
    defs = linear_gradient("vol", [(0, "#7c2d12"), (1, "#431407")])
    flow = 0.5 + 0.5 * pulse(t, 0.6)
    return (
        f"<defs>{defs}</defs>" + soft_shadow(0, 150, 190, 16, "#000", 6, 0.3) + "".join(smoke)
        + '<path d="M-190 150 L-60 -80 Q0 -100 60 -80 L190 150 Z" fill="url(#vol)"/>'
        + '<path d="M-60 -80 Q0 -62 60 -80 Q0 -100 -60 -80Z" fill="#fdba74"/>'
        + f'<path d="M-6 -76 C-20 -20 20 20 -10 60 C-30 100 10 120 -30 150 L10 150 C40 110 6 90 24 50 C40 10 8 -30 20 -74Z" '
          f'fill="#f97316" fill-opacity="{f(0.65 + 0.35 * flow)}"/>'
        + "".join(sparks)
    )


# ------------------------------------------------------------ wind turbine --
def wind_turbine(t, p, data):
    a = t * 110
    blades = "".join(f'<g transform="rotate({f(a + k * 120)})"><path d="M-7 0 C-10 -60 -6 -110 0 -150 C6 -110 10 -60 7 0Z" fill="#f1f5f9"/></g>' for k in range(3))
    clouds = "".join(f'<g opacity="0.4" transform="translate({f(-260 + ((t * (14 + k * 5) + k * 170) % 520))} {-120 + k * 60})">'
                     f'<ellipse rx="44" ry="14" fill="#cbd5e1"/><ellipse cx="22" cy="-8" rx="26" ry="12" fill="#cbd5e1"/></g>' for k in range(3))
    return (
        clouds + soft_shadow(0, 176, 130, 12, "#000", 6, 0.28)
        + '<path d="M-12 170 L-5 -40 L5 -40 L12 170 Z" fill="#e2e8f0"/>'
        + '<rect x="-16" y="166" width="32" height="10" rx="4" fill="#94a3b8"/>'
        + f'<g transform="translate(0 -52) scale(1.05)">{blades}<circle r="13" fill="#38bdf8" stroke="#e2e8f0" stroke-width="4"/></g>'
    )


# ------------------------------------------------------------ solar panel --
def solar_panel(t, p, data):
    rays = "".join(f'<line x1="0" y1="-62" x2="0" y2="-92" stroke="#fde047" stroke-width="8" stroke-linecap="round" '
                   f'transform="rotate({f(k * 30 + t * 25)})"/>' for k in range(12))
    cells = "".join(f'<line x1="{-110 + 44 * i + 8}" y1="40" x2="{-110 + 44 * i - 8 + 20}" y2="150" stroke="#93c5fd" stroke-opacity="0.7" stroke-width="2"/>' for i in range(1, 6))
    rows = "".join(f'<line x1="{-122 + 6 * r}" y1="{40 + 36 * r}" x2="{122 - 6 * (3 - r) + 8}" y2="{40 + 36 * r}" stroke="#93c5fd" stroke-opacity="0.7" stroke-width="2"/>' for r in range(1, 3))
    return (
        f'<g transform="translate(-100 -90)">{glow_circle(0, 0, 56, "#fde047", 6, 0.6 + 0.2 * pulse(t, 0.8))}'
        f'<circle r="58" fill="#facc15"/>{rays}</g>'
        + soft_shadow(10, 186, 150, 12, "#000", 6, 0.3)
        + '<path d="M-130 150 L-96 40 L140 40 L150 150 Z" fill="#1d4ed8" stroke="#bfdbfe" stroke-width="5" stroke-linejoin="round"/>'
        + cells + rows
        + '<path d="M10 150 L0 186 M-20 150 L-40 186" stroke="#94a3b8" stroke-width="10" stroke-linecap="round"/>'
    )


# ------------------------------------------------------------------ heart --
def heart(t, p, data):
    beat = 1 + 0.12 * math.exp(-((t % 0.9) * 7)) * math.sin((t % 0.9) * 40) + 0.05 * pulse(t, 1.1)
    off = -((t * 220) % 480)
    ecg = "M-200 150 H-120 L-95 150 L-80 110 L-60 190 L-40 150 H40 L55 150 L70 100 L90 200 L105 150 H200"
    return (
        glow_circle(0, -10, 110, "#f43f5e", 6, 0.35)
        + f'<g transform="translate(0 -10) scale({f(beat)})">'
        '<path d="M0 90 C-170 -30 -80 -150 0 -60 C80 -150 170 -30 0 90 Z" fill="#e11d48"/>'
        '<path d="M-60 -70 C-90 -70 -110 -40 -104 -10" fill="none" stroke="#fda4af" stroke-width="10" stroke-linecap="round" stroke-opacity="0.8"/></g>'
        + f'<path d="{ecg}" fill="none" stroke="#22d3ee" stroke-width="6" stroke-linecap="round" stroke-linejoin="round" '
          f'stroke-dasharray="140 340" stroke-dashoffset="{f(off)}"/>'
    )


# ------------------------------------------------------------- microscope --
def microscope(t, p, data):
    knob = t * 60
    spokes = "".join(f'<line x1="0" y1="-14" x2="0" y2="14" stroke="#475569" stroke-width="4" transform="rotate({f(knob + k * 60)})"/>' for k in range(3))
    return (
        soft_shadow(0, 176, 130, 12, "#000", 6, 0.3)
        + '<rect x="-110" y="150" width="220" height="26" rx="12" fill="#475569"/>'
        + '<path d="M60 150 C140 140 150 20 70 -30" fill="none" stroke="#94a3b8" stroke-width="26" stroke-linecap="round"/>'
        + f'<g transform="rotate({f(-24 + 2 * math.sin(t * 1.2))} 20 -20)"><rect x="-8" y="-170" width="56" height="170" rx="14" fill="#cbd5e1" stroke="#64748b" stroke-width="4"/>'
          '<rect x="2" y="-190" width="36" height="26" rx="8" fill="#334155"/><rect x="8" y="0" width="24" height="46" rx="6" fill="#64748b"/></g>'
        + '<rect x="-70" y="96" width="120" height="14" rx="6" fill="#64748b"/>'
        + '<rect x="-48" y="84" width="76" height="12" rx="3" fill="#bae6fd" fill-opacity="0.8"/>'
        + glow_circle(-10, 132, 22, "#fde047", 5, 0.5 + 0.2 * pulse(t, 1.2))
        + f'<g transform="translate(60 100)"><circle r="20" fill="#e2e8f0" stroke="#64748b" stroke-width="4"/>{spokes}</g>'
    )


# ----------------------------------------------------------------- server --
def server(t, p, data):
    units = []
    for i in range(3):
        y = -150 + i * 100
        leds = "".join(
            f'<circle cx="{-110 + 22 * k}" cy="{y + 40}" r="6" fill="{"#22c55e" if (int(t * 3) + i + k) % 3 else "#166534"}"/>' for k in range(4))
        vents = "".join(f'<line x1="{20 + 18 * k}" y1="{y + 28}" x2="{20 + 18 * k}" y2="{y + 52}" stroke="#475569" stroke-width="4" stroke-linecap="round"/>' for k in range(5))
        units.append(f'<rect x="-150" y="{y}" width="300" height="80" rx="14" fill="#1e293b" stroke="#64748b" stroke-width="4"/>{leds}{vents}')
    return (
        soft_shadow(0, 176, 160, 12, "#000", 6, 0.3) + "".join(units)
        + f'<path d="M-130 160 C-130 200 -190 160 -190 200" fill="none" stroke="#38bdf8" stroke-width="6" stroke-linecap="round" stroke-dasharray="14 10" stroke-dashoffset="{f(-t * 40)}"/>'
    )


# ------------------------------------------------------------------ tower --
def tower(t, p, data):
    lat = "".join(f'<line x1="{-60 + 12 * k}" y1="{-40 + 40 * k}" x2="{60 - 12 * k}" y2="{0 + 40 * k}" stroke="#cbd5e1" stroke-width="5"/>'
                  f'<line x1="{60 - 12 * k}" y1="{-40 + 40 * k}" x2="{-60 + 12 * k}" y2="{0 + 40 * k}" stroke="#cbd5e1" stroke-width="5"/>' for k in range(3))
    waves = "".join(
        f'<circle cx="0" cy="-130" r="{f(30 + ((t * 0.8 + r * 0.33) % 1) * 130)}" fill="none" stroke="#22d3ee" stroke-width="5" '
        f'stroke-opacity="{f(max(0, 0.9 - ((t * 0.8 + r * 0.33) % 1)))}"/>' for r in range(3))
    return (
        soft_shadow(0, 186, 110, 10, "#000", 6, 0.3) + waves
        + '<path d="M-64 180 L-10 -120 L10 -120 L64 180" fill="none" stroke="#e2e8f0" stroke-width="10" stroke-linejoin="round"/>'
        + f'<g transform="translate(0 20)">{lat}</g>'
        + '<line x1="-64" y1="180" x2="64" y2="180" stroke="#e2e8f0" stroke-width="10"/>'
        + f'<circle cx="0" cy="-130" r="12" fill="#ef4444" opacity="{f(0.4 + 0.6 * pulse(t, 1.5))}"/>'
    )


# ------------------------------------------------------------ line chart --
def line_chart(t, p, data):
    vals = [float(v) for v in (data.get("chart", {}) or {}).get("values", [10, 24, 18, 42, 36, 62, 84])] or [1]
    n, lo, hi = len(vals), min(vals), max(vals)
    span = (hi - lo) or 1
    pts = [(-170 + 340 * i / max(1, n - 1), 140 - 260 * (v - lo) / span) for i, v in enumerate(vals)]
    k = ease_in_out_cubic(min(1.0, p / 0.7)) * (n - 1)
    shown = pts[: int(k) + 1]
    if int(k) < n - 1:
        (x0, y0), (x1, y1) = pts[int(k)], pts[int(k) + 1]
        fr = k - int(k)
        shown = shown + [(x0 + (x1 - x0) * fr, y0 + (y1 - y0) * fr)]
    poly = " ".join(f"{f(x)},{f(y)}" for x, y in shown)
    area = poly + f" {f(shown[-1][0])},160 {f(shown[0][0])},160"
    grid = "".join(f'<line x1="-190" y1="{y}" x2="190" y2="{y}" stroke="#64748b" stroke-opacity="0.35" stroke-width="2"/>' for y in (-120, -40, 40, 120))
    dots = "".join(f'<circle cx="{f(x)}" cy="{f(y)}" r="8" fill="#0b0f19" stroke="#22d3ee" stroke-width="5"/>' for x, y in shown)
    defs = linear_gradient("lca", [(0, "#22d3ee", 0.45), (1, "#22d3ee", 0.0)])
    return (f"<defs>{defs}</defs>" + grid
            + '<path d="M-190 -170 V160 H190" fill="none" stroke="#94a3b8" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/>'
            + f'<polygon points="{area}" fill="url(#lca)"/>'
            + f'<polyline points="{poly}" fill="none" stroke="#22d3ee" stroke-width="9" stroke-linecap="round" stroke-linejoin="round"/>' + dots)


# ------------------------------------------------------------- pie chart --
def pie_chart(t, p, data):
    import numpy as np  # lazy: only when a pie is drawn

    vals = np.array((data.get("chart", {}) or {}).get("values", [40, 25, 20, 15]), dtype=float)
    vals = vals if vals.sum() > 0 else np.array([1.0])
    sweep = ease_out_cubic(min(1.0, p / 0.6)) * 2 * math.pi
    cols = ["#38bdf8", "#f97316", "#a78bfa", "#22c55e", "#f43f5e", "#facc15"]
    ang, out, R = -math.pi / 2, [], 150
    for i, v in enumerate(vals / vals.sum() * 2 * math.pi):
        a0, a1 = ang, ang + min(v, max(0.0, sweep - (ang + math.pi / 2)))
        ang += v
        if a1 - a0 < 1e-3:
            continue
        mid = (a0 + a1) / 2
        dx, dy = 10 * math.cos(mid), 10 * math.sin(mid)
        large = 1 if a1 - a0 > math.pi else 0
        if a1 - a0 > 2 * math.pi - 1e-3:
            out.append(f'<circle r="{R}" fill="{cols[i % 6]}"/>')
            continue
        out.append(f'<path d="M{f(dx)} {f(dy)} L{f(dx + R * math.cos(a0))} {f(dy + R * math.sin(a0))} '
                   f'A{R} {R} 0 {large} 1 {f(dx + R * math.cos(a1))} {f(dy + R * math.sin(a1))} Z" fill="{cols[i % 6]}" '
                   f'stroke="#0b0f19" stroke-opacity="0.5" stroke-width="4" stroke-linejoin="round"/>')
    return soft_shadow(0, 170, 140, 14, "#000", 6, 0.28) + "".join(out)


# ------------------------------------------------------------- character --
_EMOTIONS = {
    "happy": ('M-30 62 Q0 92 30 62', -4, 0),
    "surprised": ('M-12 66 Q0 90 12 66 Q0 58 -12 66Z', -14, 1),
    "sad": ('M-26 78 Q0 56 26 78', 8, 0),
    "thinking": ('M-22 70 H20', -8, 0),
}


def mouth_level(t, data):
    """Voice loudness (0..1) at time t from scene["_env"] (list sampled at scene["_env_fps"]); None if absent."""
    env = data.get("_env")
    if not env:
        return None
    i = min(len(env) - 1, max(0, int(t * float(data.get("_env_fps", 30)))))
    return max(0.0, min(1.0, float(env[i])))


def character(t, p, data):
    """Friendly, expressive South-Asian character (waist-up). Mouth follows the voice when scene["_env"] exists."""
    emo = _EMOTIONS.get(str(data.get("emotion", "happy")).lower(), _EMOTIONS["happy"])
    mouth, brow, open_m = emo
    ml = mouth_level(t, data)
    if ml is not None:      # lip-sync: closed line when silent, growing oval when loud
        if ml < 0.06:
            mouth, open_m = "M-22 70 Q0 76 22 70", 0
        else:
            h = 6 + 30 * ml
            mouth, open_m = f"M-{f(14 + 10 * ml)} 66 Q0 {f(66 + h)} {f(14 + 10 * ml)} 66 Q0 {f(62 - 2 * ml)} -{f(14 + 10 * ml)} 66Z", 1
    tilt = 3 * math.sin(t * 1.4)
    blink = 0.12 if (t % 3.2) < 0.12 else 1.0
    wave = 22 * math.sin(t * 5) if data.get("wave", True) else 0
    skin, skin_sh = "#b9794a", "#9a6238"
    shirt = data.get("shirt", "#2563eb")
    if data.get("skin"):
        skin = data["skin"]
    eye = lambda x: (f'<ellipse cx="{x}" cy="14" rx="11" ry="{f(13 * blink)}" fill="#fff"/>'
                     f'<circle cx="{x + 1}" cy="15" r="{f(6.5 * blink)}" fill="#1f130a"/>')
    return (
        soft_shadow(0, 190, 120, 10, "#000", 6, 0.28)
        # torso / kurta
        + f'<path d="M-120 200 C-120 120 -70 100 0 100 C70 100 120 120 120 200 Z" fill="{shirt}"/>'
        + '<path d="M0 100 L0 200" stroke="#ffffff" stroke-opacity="0.35" stroke-width="4"/>'
        + f'<path d="M-26 100 L0 138 L26 100" fill="{skin_sh}"/>'
        # waving arm
        + f'<g transform="rotate({f(-30 + wave)} 112 150)"><rect x="104" y="40" width="30" height="120" rx="15" fill="{shirt}"/>'
          f'<circle cx="119" cy="34" r="19" fill="{skin}"/></g>'
        # neck + head
        + f'<rect x="-20" y="80" width="40" height="34" rx="12" fill="{skin_sh}"/>'
        + f'<g transform="rotate({f(tilt)} 0 90)">'
        + f'<ellipse cx="-86" cy="20" rx="12" ry="18" fill="{skin_sh}"/><ellipse cx="86" cy="20" rx="12" ry="18" fill="{skin_sh}"/>'
        + f'<ellipse cx="0" cy="20" rx="88" ry="98" fill="{skin}"/>'
        + '<path d="M-92 4 C-96 -90 -40 -120 4 -118 C60 -118 98 -80 92 4 C70 -40 30 -52 -6 -48 C-44 -46 -80 -30 -92 4 Z" fill="#17120e"/>'
        + eye(-38) + eye(38)
        + f'<path d="M-60 {-12 + brow} Q-38 {-26 + brow} -16 {-12 + brow}" stroke="#17120e" stroke-width="7" fill="none" stroke-linecap="round"/>'
        + f'<path d="M16 {-12 + brow} Q38 {-26 + brow} 60 {-12 + brow}" stroke="#17120e" stroke-width="7" fill="none" stroke-linecap="round"/>'
        + f'<path d="M-6 36 Q0 46 8 38" stroke="{skin_sh}" stroke-width="5" fill="none" stroke-linecap="round"/>'
        + f'<path d="{mouth}" stroke="#4a1d12" stroke-width="7" fill="{"#7f1d1d" if open_m else "none"}" stroke-linecap="round" stroke-linejoin="round"/>'
        + '<ellipse cx="-62" cy="52" rx="14" ry="8" fill="#e11d48" fill-opacity="0.18"/><ellipse cx="62" cy="52" rx="14" ry="8" fill="#e11d48" fill-opacity="0.18"/></g>'
    )



# ------------------------------------------------------ studio composite --
def _layer_anim(svg, an, t, talk, ml):
    k = an.get("kind", "none")
    amp, hz, d = an.get("amp", 6), an.get("hz", 0.6), an.get("delay", 0)
    tx = ty = rot = 0.0
    sc, op = 1.0, 1.0
    tt = max(0.0, t - d)
    if k == "float":
        ty = amp * math.sin(t * 2 * math.pi * hz)
    elif k == "pulse":
        sc = 1 + amp / 100 * math.sin(t * 2 * math.pi * hz)
    elif k == "spin":
        rot = (amp * 6 * t) % 360
    elif k == "sway":
        rot = an.get("deg", 6) * math.sin(t * 2 * math.pi * hz)
    elif k == "slide_in":
        e = 1 - ease_out_cubic(min(1.0, tt / 0.8))
        dist = an.get("dist", 120)
        dx, dy = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}.get(an.get("from", "left"), (-1, 0))
        tx, ty, op = dx * dist * e, dy * dist * e, min(1.0, tt / 0.3)
    elif k == "fade_in":
        op = min(1.0, tt / 0.7)
    elif k == "draw_on":
        op = min(1.0, tt / 0.9)
        sc = 0.85 + 0.15 * ease_out_cubic(min(1.0, tt / 0.9))
    if talk and ml is not None:
        sc_y = 0.35 + 1.1 * ml
        return f'<g opacity="{f(op)}"><g transform="translate({f(tx)} {f(ty)}) scale(1 {f(sc_y)})">{svg}</g></g>'
    return f'<g opacity="{f(op)}"><g transform="translate({f(tx)} {f(ty)}) rotate({f(rot)}) scale({f(sc)})">{svg}</g></g>'


def studio(t, p, data):
    """AI-authored art layers (already sanitized by studio.svgsafe) plus the consistent guide character."""
    out = []
    ml = mouth_level(t, data)
    for ly in (data.get("ai_svg") or {}).get("layers", []):
        out.append(_layer_anim(ly["svg"], ly.get("anim") or {}, t, ly.get("talk"), ml))
    cp = data.get("character_pose") or {}
    if cp.get("show"):
        cd = dict(data)
        cd["wave"] = bool(cp.get("wave", False))
        out.append(place(character(t, p, cd), max(-150, min(150, cp.get("x", 120) / 2.0)),
                         max(-120, min(120, cp.get("y", 40) / 2.0)), max(0.25, min(0.9, cp.get("scale", 0.6)))))
    return "".join(out) or character(t, p, data)


# ------------------------------------------------------------- particles --
def particles(t, w, h, n=36, seed=7, color="#22d3ee", kind="dust"):
    """Full-canvas particle layer (canvas coordinates, not the 400 box).
    Vectorised with numpy; deterministic for a given seed."""
    import numpy as np

    rng = np.random.default_rng(seed)
    x0, y0 = rng.random(n) * w, rng.random(n) * h
    sp, r = 20 + rng.random(n) * 50, 2 + rng.random(n) * 5
    ph = rng.random(n) * 6.28
    sign = -1 if kind != "confetti" else 1
    y = (y0 + sign * sp * t) % h
    x = x0 + 18 * np.sin(t * 0.8 + ph)
    a = 0.15 + 0.35 * (0.5 + 0.5 * np.sin(t * 2 + ph))
    if kind == "confetti":
        cols = ["#f97316", "#38bdf8", "#a78bfa", "#22c55e", "#f43f5e"]
        return "".join(f'<rect x="{f(x[i])}" y="{f(y[i])}" width="{f(r[i] * 2.2)}" height="{f(r[i] * 1.2)}" '
                       f'fill="{cols[i % 5]}" fill-opacity="{f(a[i] + 0.2)}" transform="rotate({f(t * 90 + ph[i] * 57)} {f(x[i])} {f(y[i])})"/>' for i in range(n))
    return "".join(f'<circle cx="{f(x[i])}" cy="{f(y[i])}" r="{f(r[i])}" fill="{color}" fill-opacity="{f(a[i])}"/>' for i in range(n))


# -------------------------------------------------------------- registry --
ILLUSTRATORS = {
    "shark": shark, "satellite": satellite, "anchor": anchor, "volcano": volcano,
    "wind_turbine": wind_turbine, "solar_panel": solar_panel, "heart": heart,
    "microscope": microscope, "server": server, "tower": tower,
    "line_chart": line_chart, "pie_chart": pie_chart, "character": character,
    "studio": studio,
}

# Keyword -> illustration (English + Bangla). First match wins; explicit
# scene["visual"] always overrides this.
KEYWORDS = [
    ("shark", ("shark", "হাঙর", "হাঙ্গর", "সামুদ্রিক")),
    ("satellite", ("satellite", "উপগ্রহ", "স্যাটেলাইট", "মহাকাশ", "space")),
    ("anchor", ("anchor", "নোঙর", "জাহাজ", "ship")),
    ("volcano", ("volcano", "আগ্নেয়গিরি", "লাভা", "অগ্ন্যুৎপাত")),
    ("wind_turbine", ("turbine", "wind", "বায়ু", "টারবাইন", "বাতাস")),
    ("solar_panel", ("solar", "সৌর", "সূর্য", "সোলার")),
    ("heart", ("heart", "হৃদ", "হার্ট", "ভালোবাসা", "স্বাস্থ্য", "health")),
    ("microscope", ("microscope", "অণুবীক্ষণ", "গবেষণা", "বিজ্ঞান", "science")),
    ("server", ("server", "সার্ভার", "ডেটা", "ডাটা", "cloud", "ক্লাউড", "database")),
    ("tower", ("tower", "টাওয়ার", "নেটওয়ার্ক", "network", "5g", "সিগন্যাল")),
    ("pie_chart", ("pie", "শতাংশ", "অনুপাত", "ভাগ")),
    ("line_chart", ("chart", "graph", "growth", "চার্ট", "গ্রাফ", "বৃদ্ধি", "প্রবৃদ্ধি", "দাম", "অর্থনীতি")),
]
FALLBACK_ORDER = ["character", "line_chart", "server", "satellite", "heart", "tower", "solar_panel"]


def pick(scene: dict, idx: int = 0) -> str:
    if (scene.get("ai_svg") or {}).get("layers") or scene.get("studio"):
        return "studio"
    v = str(scene.get("visual") or scene.get("illustration") or "").strip().lower().replace(" ", "_")
    if v in ILLUSTRATORS:
        return v
    blob = " ".join(str(scene.get(k, "")) for k in ("keywords_text", "title", "caption", "text", "voice", "visual")).lower()
    kws = scene.get("keywords")
    if isinstance(kws, (list, tuple)):
        blob += " " + " ".join(map(str, kws)).lower()
    for name, words in KEYWORDS:
        if any(w in blob for w in words):
            return name
    return FALLBACK_ORDER[idx % len(FALLBACK_ORDER)]

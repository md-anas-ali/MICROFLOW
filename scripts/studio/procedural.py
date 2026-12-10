"""Procedural art written by CODE (no stock image, no drawing library, no pre-built asset of any kind).

This is the safety net of the zero-asset pipeline. The AI model writes every character, background and prop itself;
when one of its drawings is unusable even after the repair rounds, this module draws a clean replacement from scratch
so that a scene is never empty and the run never stops.

Coordinate contracts (the same ones the AI is told to follow, see prompts_lib):
  character rig   viewBox 0 0 200 420   feet touch y=412, head ellipse centre (100,112) rx 46 ry 54, neck y 150-180,
                  eyes at (80,112) and (120,112), brows y~94, mouth centre (100,142), shoulders y~185
  background      viewBox 0 0 540 960   (drawn as 5 depth layers: sky, sky-details, far, mid, ground)
  prop            viewBox 0 0 200 200
All functions return plain SVG fragments (no <svg> wrapper) that already satisfy svgsafe's allow-list.
"""
from __future__ import annotations

import math
import random
import re

EMOTIONS = ("neutral", "happy", "laughing", "surprised", "sad", "scared", "angry", "thinking")
SKINS = ["#c68642", "#a9714b", "#8d5524", "#e0ac69", "#b9794a"]
HAIR_DARK, HAIR_WHITE = "#241611", "#e8e6e1"


# ------------------------------------------------------------------ colour ----
def _rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def shade(h: str, f: float) -> str:
    """f<0 darker, f>0 lighter (-1..1)."""
    r, g, b = _rgb(h)
    if f >= 0:
        r, g, b = (int(c + (255 - c) * f) for c in (r, g, b))
    else:
        r, g, b = (int(c * (1 + f)) for c in (r, g, b))
    return f"#{r:02x}{g:02x}{b:02x}"


def mix(a: str, b: str, t: float) -> str:
    (r1, g1, b1), (r2, g2, b2) = _rgb(a), _rgb(b)
    return f"#{int(r1 + (r2 - r1) * t):02x}{int(g1 + (g2 - g1) * t):02x}{int(b1 + (b2 - b1) * t):02x}"


def _f(x: float) -> str:
    return f"{x:.1f}".rstrip("0").rstrip(".")


# --------------------------------------------------------------- characters ----
def pick_look(tags: list[str], idx: int = 0) -> dict:
    t = {x.lower() for x in tags}
    old = "old" in t
    female = bool(t & {"woman", "girl", "mother", "hijab", "grandma"})
    hair = HAIR_WHITE if old else HAIR_DARK
    if "hijab" in t:
        style = "hijab"
    elif old and female:
        style = "bun"
    elif old:
        style = "bald_sides"
    elif female and "girl" in t:
        style = "pigtails"
    elif female:
        style = "long"
    else:
        style = "short"
    shirts = ["#3b6cf6", "#d2691e", "#2f9e6e", "#c0392b", "#8e44ad", "#e0a100"]
    return {"style": style, "hair": hair, "skin": SKINS[(idx * 2 + (3 if old else 0)) % len(SKINS)],
            "shirt": shirts[idx % len(shirts)], "beard": "beard" in t or (old and not female and "farmer" in t) or (old and not female),
            "glasses": "glasses" in t or "teacher" in t, "child": bool(t & {"boy", "girl", "child"}) and not old, "female": female}


def _hair_back(look: dict) -> str:
    h, st = look["hair"], look["style"]
    hd = shade(h, -0.25)
    if st == "long":
        return f"<path d='M52 105 Q48 60 100 52 Q152 60 148 105 L152 190 Q130 198 124 168 L76 168 Q70 198 48 190 Z' fill='{h}'/>"
    if st == "bun":
        return f"<circle cx='100' cy='46' r='18' fill='{h}'/><circle cx='100' cy='46' r='18' fill='none' stroke='{hd}' stroke-width='2'/>"
    if st == "pigtails":
        return (f"<ellipse cx='48' cy='125' rx='13' ry='28' fill='{h}' transform='rotate(12 48 125)'/>"
                f"<ellipse cx='152' cy='125' rx='13' ry='28' fill='{h}' transform='rotate(-12 152 125)'/>")
    if st == "hijab":
        return f"<path d='M44 120 Q40 50 100 44 Q160 50 156 120 L162 215 Q100 235 38 215 Z' fill='{look['shirt']}'/>"
    return ""


def _hair_front(look: dict) -> str:
    h, st = look["hair"], look["style"]
    hd = shade(h, -0.2)
    if st == "short":
        return (f"<path d='M54 98 Q52 56 100 54 Q148 56 146 98 Q132 76 100 78 Q68 76 54 98 Z' fill='{h}'/>"
                f"<path d='M62 84 Q100 62 138 84' fill='none' stroke='{hd}' stroke-width='2' opacity='0.5'/>")
    if st == "long":
        return f"<path d='M54 104 Q52 56 100 54 Q148 56 146 104 Q128 74 100 76 Q72 74 54 104 Z' fill='{h}'/>"
    if st == "bun":
        return f"<path d='M54 100 Q54 60 100 58 Q146 60 146 100 Q130 78 100 80 Q70 78 54 100 Z' fill='{h}'/>"
    if st == "pigtails":
        return (f"<path d='M52 104 Q50 54 100 52 Q150 54 148 104 Q132 70 100 74 Q68 70 52 104 Z' fill='{h}'/>"
                f"<path d='M100 56 Q96 76 80 86' fill='none' stroke='{shade(h, -0.2)}' stroke-width='2'/>")
    if st == "bald_sides":
        return (f"<path d='M54 112 Q50 86 60 78 Q58 100 62 118 Z' fill='{h}'/><path d='M146 112 Q150 86 140 78 Q142 100 138 118 Z' fill='{h}'/>"
                f"<path d='M72 66 Q100 54 128 66' fill='none' stroke='{h}' stroke-width='4' stroke-linecap='round' opacity='0.8'/>")
    if st == "hijab":
        return (f"<path d='M50 118 Q44 56 100 48 Q156 56 150 118 Q150 80 100 78 Q50 80 50 118 Z' fill='{look['shirt']}'/>"
                f"<path d='M50 118 Q50 80 100 78 Q150 80 150 118' fill='none' stroke='{shade(look['shirt'], -0.3)}' stroke-width='3'/>")
    return ""


def _beard(look: dict) -> str:
    if not look["beard"]:
        return ""
    h = look["hair"]
    return (f"<path d='M62 128 Q64 176 100 182 Q136 176 138 128 Q132 150 100 152 Q68 150 62 128 Z' fill='{h}'/>"
            f"<path d='M82 134 Q100 128 118 134 Q100 140 82 134 Z' fill='{h}'/>")


def make_rig(char_id: str, tags: list[str], idx: int = 0) -> dict:
    """A complete character drawn by code: body, head, gesture arm, 8 faces, talking mouth, blink."""
    L = pick_look(tags, idx)
    skin, shirt, pants = L["skin"], L["shirt"], mix(shade(L["shirt"], -0.5), "#2b2f3a", 0.55)
    sk_d = shade(skin, -0.18)
    shoe = "#2a2320"
    female = L["female"]
    body = (
        f"<defs><linearGradient id='sh' x1='0' y1='0' x2='1' y2='0'><stop offset='0' stop-color='{shade(shirt, 0.12)}'/><stop offset='1' stop-color='{shade(shirt, -0.22)}'/></linearGradient>"
        f"<linearGradient id='pn' x1='0' y1='0' x2='1' y2='0'><stop offset='0' stop-color='{shade(pants, 0.1)}'/><stop offset='1' stop-color='{shade(pants, -0.2)}'/></linearGradient></defs>"
        f"<ellipse cx='100' cy='410' rx='62' ry='8' fill='#000' opacity='0.18'/>"
        + (f"<path d='M62 262 L138 262 L150 392 L50 392 Z' fill='url(#sh)'/>" if female and "hijab" not in tags and L["style"] != "hijab"
           else f"<path d='M72 270 L94 270 L92 400 L66 400 Z' fill='url(#pn)'/><path d='M106 270 L128 270 L134 400 L108 400 Z' fill='url(#pn)'/>")
        + f"<path d='M58 400 Q64 392 92 396 L92 410 L56 410 Z' fill='{shoe}'/><path d='M142 400 Q136 392 108 396 L108 410 L144 410 Z' fill='{shoe}'/>"
        f"<path d='M52 192 Q56 176 84 174 L116 174 Q144 176 148 192 L152 282 Q100 296 48 282 Z' fill='url(#sh)'/>"
        f"<path d='M84 174 Q100 190 116 174' fill='{sk_d}'/>"
        f"<path d='M62 200 Q100 214 138 200' fill='none' stroke='{shade(shirt, -0.3)}' stroke-width='2' opacity='0.45'/>"
        f"<rect x='90' y='148' width='20' height='32' rx='8' fill='{sk_d}'/>"
        f"<path d='M52 196 Q36 232 38 276' fill='none' stroke='{shade(shirt, -0.05)}' stroke-width='18' stroke-linecap='round'/>"
        f"<circle cx='38' cy='284' r='9' fill='{skin}'/>"
    )
    arm = (f"<path d='M148 196 Q164 232 162 276' fill='none' stroke='{shade(shirt, -0.12)}' stroke-width='18' stroke-linecap='round'/>"
           f"<circle cx='162' cy='284' r='9' fill='{skin}'/>")
    head = (
        _hair_back(L)
        + f"<defs><radialGradient id='hd' cx='0.4' cy='0.35' r='0.8'><stop offset='0' stop-color='{shade(skin, 0.14)}'/><stop offset='1' stop-color='{shade(skin, -0.1)}'/></radialGradient></defs>"
        f"<ellipse cx='55' cy='116' rx='7' ry='11' fill='{sk_d}'/><ellipse cx='145' cy='116' rx='7' ry='11' fill='{sk_d}'/>"
        f"<ellipse cx='100' cy='112' rx='46' ry='54' fill='url(#hd)'/>"
        f"<ellipse cx='72' cy='134' rx='9' ry='5' fill='#e0605a' opacity='0.18'/><ellipse cx='128' cy='134' rx='9' ry='5' fill='#e0605a' opacity='0.18'/>"
        f"<path d='M96 118 Q100 128 104 122' fill='none' stroke='{sk_d}' stroke-width='2' stroke-linecap='round'/>"
        + _beard(L)
        + _hair_front(L)
    )
    front = ""
    if L["glasses"]:
        front = ("<circle cx='80' cy='112' r='14' fill='#fff' fill-opacity='0.12' stroke='#2a2a2a' stroke-width='3'/>"
                 "<circle cx='120' cy='112' r='14' fill='#fff' fill-opacity='0.12' stroke='#2a2a2a' stroke-width='3'/>"
                 "<path d='M94 112 Q100 108 106 112' fill='none' stroke='#2a2a2a' stroke-width='3'/>")
    faces = {e: {"face": face_svg(e, L["hair"], "a"), "talk": talk_svg(e)} for e in EMOTIONS}
    blink = (f"<ellipse cx='80' cy='112' rx='12' ry='12' fill='{skin}'/><ellipse cx='120' cy='112' rx='12' ry='12' fill='{skin}'/>"
             "<path d='M70 113 Q80 118 90 113' fill='none' stroke='#2a1a10' stroke-width='3' stroke-linecap='round'/>"
             "<path d='M110 113 Q120 118 130 113' fill='none' stroke='#2a1a10' stroke-width='3' stroke-linecap='round'/>")
    return {"id": char_id, "vb": [0, 0, 200, 420], "body": f"<g>{body}</g>", "head": f"<g>{head}</g>", "front": f"<g>{front}</g>" if front else "",
            "arm": f"<g>{arm}</g>", "head_pivot": [100, 162], "arm_pivot": [148, 192], "faces": faces, "blink": f"<g>{blink}</g>",
            "skin": skin, "source": "procedural"}


def _eye(cx: float, ry: float = 10, look=(0, 0), pr: float = 4.6, squint: bool = False) -> str:
    if squint:
        return f"<path d='M{_f(cx - 9)} 114 Q{_f(cx)} 102 {_f(cx + 9)} 114' fill='none' stroke='#2a1a10' stroke-width='3.4' stroke-linecap='round'/>"
    return (f"<ellipse cx='{_f(cx)}' cy='112' rx='9.5' ry='{_f(ry)}' fill='#fff' stroke='#2a1a10' stroke-width='1.6'/>"
            f"<circle cx='{_f(cx + look[0])}' cy='{_f(112 + look[1])}' r='{_f(pr)}' fill='#2b1b12'/>"
            f"<circle cx='{_f(cx + look[0] + 1.6)}' cy='{_f(110 + look[1])}' r='1.5' fill='#fff'/>")


def _brow(x1: float, y1: float, x2: float, y2: float, cy: float, col: str) -> str:
    return f"<path d='M{_f(x1)} {_f(y1)} Q{_f((x1 + x2) / 2)} {_f(cy)} {_f(x2)} {_f(y2)}' fill='none' stroke='{col}' stroke-width='4' stroke-linecap='round'/>"


def face_svg(emo: str, hair: str, _tag: str = "a") -> str:
    b = shade(hair, -0.1) if hair != HAIR_WHITE else "#9a9690"
    mo = "#7a1f2b"
    if emo == "happy":
        s = (_eye(80) + _eye(120) + _brow(68, 95, 92, 95, 88, b) + _brow(108, 95, 132, 95, 88, b)
             + f"<path d='M82 137 Q100 160 118 137 Z' fill='{mo}'/><path d='M86 139 Q100 146 114 139 L114 138 Q100 143 86 138 Z' fill='#fff'/>")
    elif emo == "laughing":
        s = (_eye(80, squint=True) + _eye(120, squint=True) + _brow(68, 93, 92, 92, 84, b) + _brow(108, 92, 132, 93, 84, b)
             + f"<path d='M78 134 Q100 170 122 134 Z' fill='{mo}'/><path d='M82 136 Q100 144 118 136 L118 134 Q100 141 82 134 Z' fill='#fff'/><ellipse cx='100' cy='154' rx='9' ry='5' fill='#e0707e'/>")
    elif emo == "surprised":
        s = (_eye(80, 12.5, pr=4) + _eye(120, 12.5, pr=4) + _brow(66, 86, 92, 84, 76, b) + _brow(108, 84, 134, 86, 76, b)
             + f"<ellipse cx='100' cy='146' rx='9' ry='12' fill='{mo}'/><ellipse cx='100' cy='152' rx='5' ry='4' fill='#e0707e'/>")
    elif emo == "sad":
        s = (_eye(80, 9, (0, 2)) + _eye(120, 9, (0, 2)) + _brow(68, 98, 92, 90, 90, b) + _brow(108, 90, 132, 98, 90, b)
             + f"<path d='M86 150 Q100 136 114 150' fill='none' stroke='{mo}' stroke-width='4' stroke-linecap='round'/>"
             "<path d='M74 124 Q71 134 74 140 Q77 134 74 124 Z' fill='#7ec8ff' opacity='0.85'/>")
    elif emo == "scared":
        s = (_eye(80, 12, pr=3) + _eye(120, 12, pr=3) + _brow(66, 90, 92, 82, 80, b) + _brow(108, 82, 134, 90, 80, b)
             + f"<path d='M84 148 Q92 140 100 148 Q108 156 116 148 Q108 160 100 156 Q92 160 84 148 Z' fill='{mo}'/>"
             "<path d='M138 84 Q142 92 138 98 Q134 92 138 84 Z' fill='#7ec8ff' opacity='0.85'/>")
    elif emo == "angry":
        s = (_eye(80, 7.5) + _eye(120, 7.5) + _brow(66, 86, 92, 98, 94, b) + _brow(108, 98, 134, 86, 94, b)
             + f"<path d='M86 148 Q100 140 114 148' fill='none' stroke='{mo}' stroke-width='4.5' stroke-linecap='round'/>")
    elif emo == "thinking":
        s = (_eye(80, 10, (3, -3)) + _eye(120, 10, (3, -3)) + _brow(68, 96, 92, 96, 92, b) + _brow(108, 92, 132, 84, 78, b)
             + f"<path d='M92 144 Q104 140 114 146' fill='none' stroke='{mo}' stroke-width='4' stroke-linecap='round'/>")
    else:
        s = (_eye(80) + _eye(120) + _brow(68, 96, 92, 95, 91, b) + _brow(108, 95, 132, 96, 91, b)
             + f"<path d='M88 143 Q100 150 112 143' fill='none' stroke='{mo}' stroke-width='4' stroke-linecap='round'/>")
    return f"<g>{s}</g>"


def talk_svg(emo: str) -> str:
    """Open mouth drawn over the closed one while the character speaks."""
    if emo in ("surprised", "scared"):
        return "<g><ellipse cx='100' cy='147' rx='11' ry='13' fill='#5a1420'/><ellipse cx='100' cy='154' rx='7' ry='5' fill='#e0707e'/></g>"
    return ("<g><path d='M84 138 Q100 168 116 138 Q100 134 84 138 Z' fill='#5a1420'/>"
            "<path d='M88 139 Q100 143 112 139 L112 137 Q100 135 88 137 Z' fill='#fff'/><ellipse cx='100' cy='153' rx='8' ry='4.5' fill='#e0707e'/></g>")


# -------------------------------------------------------------- backgrounds ----
def _clouds(rng: random.Random, n: int, col: str, y0: int, y1: int) -> str:
    out = []
    for _ in range(n):
        x, y, s = rng.uniform(-20, 520), rng.uniform(y0, y1), rng.uniform(0.7, 1.5)
        out.append(f"<g transform='translate({_f(x)} {_f(y)}) scale({_f(s)})' fill='{col}' opacity='0.92'>"
                   "<ellipse cx='0' cy='0' rx='46' ry='14'/><ellipse cx='-22' cy='-8' rx='24' ry='16'/><ellipse cx='12' cy='-14' rx='28' ry='19'/></g>")
    return "".join(out)


def _hills(rng: random.Random, y: float, amp: float, col: str, steps: int = 6) -> str:
    pts, w = [], 540 / steps
    d = f"M0 {_f(y)}"
    prev = (0, y)
    for i in range(1, steps + 1):
        x = i * w
        yy = y + rng.uniform(-amp, amp)
        d += f" Q{_f((prev[0] + x) / 2)} {_f(min(prev[1], yy) - amp * 0.8)} {_f(x)} {_f(yy)}"
        prev = (x, yy)
    return f"<path d='{d} L540 960 L0 960 Z' fill='{col}'/>"


def _tree(x: float, y: float, s: float, leaf: str, trunk: str = "#6b4a2b") -> str:
    return (f"<g transform='translate({_f(x)} {_f(y)}) scale({_f(s)})'><rect x='-4' y='-46' width='8' height='46' rx='3' fill='{trunk}'/>"
            f"<circle cx='0' cy='-62' r='30' fill='{shade(leaf, -0.12)}'/><circle cx='-14' cy='-52' r='20' fill='{leaf}'/><circle cx='15' cy='-54' r='22' fill='{shade(leaf, 0.1)}'/></g>")


def _palm(x: float, y: float, s: float, leaf: str) -> str:
    fr = "".join(f"<path d='M0 -80 Q{_f(30 * math.cos(a))} {_f(-80 - 25 * math.sin(a) - 8)} {_f(46 * math.cos(a))} {_f(-80 + 12 * abs(math.sin(a)) + 6)}' fill='none' stroke='{leaf}' stroke-width='6' stroke-linecap='round'/>"
                 for a in (0.1, 0.8, 1.6, 2.4, 3.05))
    return f"<g transform='translate({_f(x)} {_f(y)}) scale({_f(s)})'><path d='M0 0 Q6 -40 0 -80' fill='none' stroke='#7a5638' stroke-width='7' stroke-linecap='round'/>{fr}</g>"


def _hut(x: float, y: float, s: float, wall: str = "#d9b98a", roof: str = "#8a6a3a") -> str:
    return (f"<g transform='translate({_f(x)} {_f(y)}) scale({_f(s)})'><rect x='-30' y='-34' width='60' height='34' fill='{wall}'/>"
            f"<path d='M-40 -34 L0 -66 L40 -34 Z' fill='{roof}'/><rect x='-7' y='-22' width='14' height='22' rx='2' fill='{shade(wall, -0.4)}'/>"
            f"<rect x='12' y='-28' width='10' height='10' fill='{shade(wall, -0.25)}'/></g>")


def make_background(kind: str, palette: dict, seed: int = 1) -> list[dict]:
    """Five parallax layers [{svg, depth, anim}] on a 540x960 canvas, drawn from scratch."""
    rng = random.Random(seed * 7919 + sum(map(ord, kind)) % 1000)
    top, bot = palette.get("bg_top", "#f6e7c8"), palette.get("bg_bottom", "#e9c98f")
    acc, acc2, ink = palette.get("accent", "#d2691e"), palette.get("accent2", "#3f7d4e"), palette.get("ink", "#3a2a1a")
    night, dusk = kind == "night", kind == "rural_dusk"
    rural = kind in ("rural_day", "rural_dusk", "night", "river", "field")
    if night:
        sky_a, sky_b = "#0a1230", "#2c3a73"
    elif dusk:
        sky_a, sky_b = "#f08a5d", "#fbd9a0"
    elif kind == "rural_day" or kind in ("river", "field"):
        sky_a, sky_b = "#7ec8f2", mix("#e8f6ff", bot, 0.25)
    else:
        sky_a, sky_b = top, bot
    grass = "#4f8f4a" if not night else "#1f3b33"
    if dusk:
        grass = "#6a8a3c"
    layers: list[dict] = []

    # 0 sky
    sun = ""
    if rural:
        cx, cy = (410, 150) if not dusk else (360, 400)
        col = "#f5f1d0" if night else ("#ff7b3a" if dusk else "#ffd95a")
        sun = (f"<defs><radialGradient id='glow'><stop offset='0' stop-color='{col}' stop-opacity='0.85'/><stop offset='1' stop-color='{col}' stop-opacity='0'/></radialGradient></defs>"
               f"<circle cx='{cx}' cy='{cy}' r='{150 if not night else 110}' fill='url(#glow)'/><circle cx='{cx}' cy='{cy}' r='{38 if not dusk else 54}' fill='{col}'/>")
        if night:
            sun += f"<circle cx='{cx + 14}' cy='{cy - 8}' r='34' fill='{sky_a}' opacity='0.25'/>"
    elif kind == "city":
        sun = "<defs><radialGradient id='glow'><stop offset='0' stop-color='#fff' stop-opacity='0.7'/><stop offset='1' stop-color='#fff' stop-opacity='0'/></radialGradient></defs><circle cx='140' cy='200' r='170' fill='url(#glow)'/>"
    elif kind == "room":
        sky_a, sky_b = shade(top, -0.04), shade(bot, -0.02)
    else:  # plain / modern
        sun = (f"<defs><radialGradient id='g1'><stop offset='0' stop-color='{acc}' stop-opacity='0.35'/><stop offset='1' stop-color='{acc}' stop-opacity='0'/></radialGradient>"
               f"<radialGradient id='g2'><stop offset='0' stop-color='{acc2}' stop-opacity='0.3'/><stop offset='1' stop-color='{acc2}' stop-opacity='0'/></radialGradient></defs>"
               "<circle cx='90' cy='170' r='230' fill='url(#g1)'/><circle cx='470' cy='640' r='260' fill='url(#g2)'/>")
    layers.append({"svg": f"<defs><linearGradient id='sk' x1='0' y1='0' x2='0' y2='1'><stop offset='0' stop-color='{sky_a}'/><stop offset='1' stop-color='{sky_b}'/></linearGradient></defs>"
                          f"<rect width='540' height='960' fill='url(#sk)'/>{sun}", "depth": 0.0, "anim": {"kind": "none"}})

    # 1 sky details
    det = ""
    if night:
        det = "".join(f"<circle cx='{_f(rng.uniform(5, 535))}' cy='{_f(rng.uniform(5, 420))}' r='{_f(rng.uniform(0.8, 2.2))}' fill='#fff' opacity='{_f(rng.uniform(0.4, 1))}'/>" for _ in range(70))
    elif kind in ("rural_day", "river", "field", "rural_dusk"):
        det = _clouds(rng, 4, "#ffffff" if not dusk else "#ffe6c9", 70, 360)
    elif kind == "plain":
        det = "".join(f"<circle cx='{_f(rng.uniform(0, 540))}' cy='{_f(rng.uniform(0, 960))}' r='{_f(rng.uniform(1.5, 4))}' fill='{ink}' opacity='0.07'/>" for _ in range(60))
    elif kind == "city":
        det = _clouds(rng, 3, "#ffffff", 80, 300)
    layers.append({"svg": f"<g>{det}</g>", "depth": 0.05, "anim": {"kind": "drift", "amp": 14, "hz": 0.12}})

    # 2 far / 3 mid / 4 ground
    if rural:
        far = shade("#6f9fb0", -0.35) if night else ("#c07a5a" if dusk else "#8fb7c9")
        layers.append({"svg": f"<g>{_hills(rng, 470, 26, far)}<g opacity='0.9'>{_hut(rng.uniform(80, 200), 470, 0.9)}</g></g>", "depth": 0.2, "anim": {"kind": "none"}})
        mid = shade(grass, 0.1) if not night else grass
        trees = "".join((_palm if i % 3 == 1 else _tree)(*(x, y, s), shade(grass, -0.1 + 0.05 * (i % 3))) for i, (x, y, s) in enumerate(
            [(rng.uniform(20, 520), rng.uniform(540, 600), rng.uniform(0.6, 1.0)) for _ in range(6)]))
        layers.append({"svg": f"<g>{_hills(rng, 560, 24, mid)}{trees}</g>", "depth": 0.45, "anim": {"kind": "sway", "amp": 0.6, "hz": 0.35}})
        water = ("<path d='M120 960 Q250 760 380 680 L540 640 L540 700 Q400 740 330 800 Q290 880 330 960 Z' fill='#4ea6d8'/>"
                 "<path d='M200 960 Q300 810 420 730' fill='none' stroke='#bfe6fa' stroke-width='3' opacity='0.8'/>") if kind == "river" else ""
        rows = "".join(f"<path d='M{x} 960 L{_f(270 + (x - 270) * 0.35)} 640' stroke='{shade(grass, -0.2)}' stroke-width='4' opacity='0.45'/>" for x in range(-200, 760, 80)) if kind == "field" else ""
        blades = "".join(f"<path d='M{_f(x)} 960 q-3 -22 -1 -34 M{_f(x + 7)} 960 q3 -26 1 -40' stroke='{shade(grass, -0.3)}' stroke-width='3' fill='none' stroke-linecap='round'/>" for x in (rng.uniform(0, 540) for _ in range(26)))
        layers.append({"svg": f"<g>{_hills(rng, 700, 18, grass)}{water}{rows}<g>{blades}</g></g>", "depth": 0.8, "anim": {"kind": "none"}})
    elif kind == "city":
        def block(depth_col, y0, n, hmin, hmax):
            out, x = "", -10
            for _ in range(n):
                w, h = rng.uniform(46, 90), rng.uniform(hmin, hmax)
                out += f"<rect x='{_f(x)}' y='{_f(y0 - h)}' width='{_f(w)}' height='{_f(h)}' fill='{depth_col}'/>"
                for wy in range(int(y0 - h + 12), int(y0 - 8), 22):
                    for wx in range(int(x + 8), int(x + w - 10), 16):
                        if rng.random() < 0.5:
                            out += f"<rect x='{wx}' y='{wy}' width='8' height='11' fill='#ffe9a8' opacity='0.8'/>"
                x += w + rng.uniform(2, 8)
            return out
        layers.append({"svg": f"<g>{block('#aab6c8', 640, 8, 140, 330)}</g>", "depth": 0.2, "anim": {"kind": "none"}})
        layers.append({"svg": f"<g>{block('#6f7d94', 700, 7, 120, 260)}</g>", "depth": 0.45, "anim": {"kind": "none"}})
        layers.append({"svg": "<g><rect x='0' y='700' width='540' height='260' fill='#4a5468'/><rect x='0' y='700' width='540' height='10' fill='#8a94a8'/>"
                              + "".join(f"<rect x='{x}' y='820' width='44' height='6' rx='3' fill='#f5f1d0' opacity='0.8'/>" for x in range(10, 540, 90)) + "</g>", "depth": 0.8, "anim": {"kind": "none"}})
    elif kind == "room":
        layers.append({"svg": f"<g><rect y='0' width='540' height='620' fill='{shade(top, -0.02)}'/><rect y='520' width='540' height='14' fill='{shade(top, -0.2)}'/>"
                              "<rect x='330' y='120' width='150' height='200' rx='6' fill='#cfe9ff' stroke='#8a6a4a' stroke-width='8'/><path d='M405 120 V320 M330 220 H480' stroke='#8a6a4a' stroke-width='5'/>"
                              "<path d='M330 320 L180 640 L440 640 L480 320 Z' fill='#fff7d6' opacity='0.28'/></g>", "depth": 0.2, "anim": {"kind": "none"}})
        layers.append({"svg": f"<g><rect x='36' y='170' width='150' height='10' rx='4' fill='#8a6a4a'/><rect x='36' y='290' width='150' height='10' rx='4' fill='#8a6a4a'/>"
                              + "".join(f"<rect x='{44 + i * 18}' y='{170 - 38 + (i % 3) * 6}' width='14' height='{38 - (i % 3) * 6}' fill='{c}'/>" for i, c in enumerate([acc, acc2, "#e0a100", "#3b6cf6", "#c0392b", "#2f9e6e", acc, acc2])) + "</g>", "depth": 0.45, "anim": {"kind": "none"}})
        layers.append({"svg": "<g><rect x='0' y='620' width='540' height='340' fill='#b88a5e'/>" + "".join(f"<path d='M0 {y} H540' stroke='#9a7044' stroke-width='3' opacity='0.6'/>" for y in range(660, 960, 44)) + "</g>", "depth": 0.8, "anim": {"kind": "none"}})
    else:  # plain: soft layered waves
        layers.append({"svg": f"<g><path d='M0 640 Q135 560 270 620 T540 600 V960 H0 Z' fill='{acc}' opacity='0.10'/></g>", "depth": 0.2, "anim": {"kind": "sway", "amp": 0.5, "hz": 0.3}})
        layers.append({"svg": f"<g><path d='M0 740 Q150 680 300 730 T540 700 V960 H0 Z' fill='{acc2}' opacity='0.12'/></g>", "depth": 0.45, "anim": {"kind": "sway", "amp": 0.7, "hz": 0.25}})
        layers.append({"svg": f"<g><path d='M0 820 Q180 780 360 820 T540 800 V960 H0 Z' fill='{ink}' opacity='0.07'/></g>", "depth": 0.8, "anim": {"kind": "none"}})
    return layers


# -------------------------------------------------------------------- props ----
def make_prop(name: str, palette: dict, seed: int = 1) -> str | None:
    """A few generic props drawn from scratch (200x200). Returns None for names it cannot draw."""
    n = re.sub(r"[^a-z]", "", name.lower())
    acc, acc2, ink = palette.get("accent", "#d2691e"), palette.get("accent2", "#3f7d4e"), palette.get("ink", "#3a2a1a")
    if n in ("tree", "plant", "mango", "banyan"):
        return f"<g transform='translate(100 190)'>{_tree(0, 0, 1.6, '#4f9a4a')}</g>"
    if n in ("palm", "coconut"):
        return f"<g transform='translate(100 195)'>{_palm(0, 0, 1.5, '#3f8f4a')}</g>"
    if n in ("house", "hut", "home", "village"):
        return f"<g transform='translate(100 190)'>{_hut(0, 0, 2.2)}</g>"
    if n in ("sun",):
        return "<defs><radialGradient id='p'><stop offset='0' stop-color='#ffd95a' stop-opacity='0.8'/><stop offset='1' stop-color='#ffd95a' stop-opacity='0'/></radialGradient></defs><circle cx='100' cy='100' r='96' fill='url(#p)'/><circle cx='100' cy='100' r='40' fill='#ffd95a'/>"
    if n in ("cloud",):
        return "<g fill='#fff' transform='translate(100 110) scale(1.7)'><ellipse rx='46' ry='14'/><ellipse cx='-22' cy='-8' rx='24' ry='16'/><ellipse cx='12' cy='-14' rx='28' ry='19'/></g>"
    if n in ("star",):
        pts = " ".join(f"{_f(100 + (80 if i % 2 == 0 else 34) * math.sin(i * math.pi / 5))},{_f(100 - (80 if i % 2 == 0 else 34) * math.cos(i * math.pi / 5))}" for i in range(10))
        return f"<polygon points='{pts}' fill='#ffd95a' stroke='#e0a100' stroke-width='4'/>"
    if n in ("book", "notebook"):
        return f"<g><path d='M20 60 L100 76 L180 60 L180 160 L100 176 L20 160 Z' fill='#fff' stroke='{ink}' stroke-width='5' stroke-linejoin='round'/><path d='M100 76 V176' stroke='{ink}' stroke-width='4'/><path d='M36 88 L88 98 M36 108 L88 118 M112 98 L164 88 M112 118 L164 108' stroke='{acc}' stroke-width='4' stroke-linecap='round'/></g>"
    if n in ("coin", "money", "taka"):
        return f"<g><circle cx='100' cy='100' r='70' fill='#f2c230' stroke='#b88a00' stroke-width='8'/><circle cx='100' cy='100' r='50' fill='none' stroke='#b88a00' stroke-width='4'/><path d='M80 120 L120 80' stroke='#b88a00' stroke-width='8' stroke-linecap='round'/></g>"
    if n in ("phone", "mobile"):
        return f"<g><rect x='60' y='14' width='80' height='172' rx='16' fill='#1d2433'/><rect x='68' y='30' width='64' height='132' rx='6' fill='{acc}' opacity='0.85'/><circle cx='100' cy='174' r='5' fill='#8a94a8'/></g>"
    if n in ("lamp", "light", "bulb"):
        return "<g><circle cx='100' cy='80' r='46' fill='#fff2a8' stroke='#e0a100' stroke-width='5'/><rect x='84' y='122' width='32' height='30' rx='5' fill='#8a94a8'/><path d='M100 14 V2 M44 36 L36 28 M156 36 L164 28' stroke='#e0a100' stroke-width='5' stroke-linecap='round'/></g>"
    if n in ("table", "desk"):
        return f"<g><rect x='20' y='90' width='160' height='14' rx='4' fill='#8a6a4a'/><rect x='34' y='104' width='12' height='84' fill='#6d5238'/><rect x='154' y='104' width='12' height='84' fill='#6d5238'/></g>"
    if n in ("heart",):
        return "<path d='M100 170 C20 110 40 40 100 80 C160 40 180 110 100 170 Z' fill='#e0405a'/>"
    if n in ("question", "mystery"):
        return f"<g><circle cx='100' cy='100' r='84' fill='{acc}'/><path d='M70 78 Q70 48 100 48 Q130 48 130 76 Q130 94 106 106 Q100 110 100 124' fill='none' stroke='#fff' stroke-width='14' stroke-linecap='round'/><circle cx='100' cy='154' r='8' fill='#fff'/></g>"
    return None

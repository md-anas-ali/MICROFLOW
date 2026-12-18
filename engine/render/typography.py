"""Fonts for every supported writing system (Pillow + RAQM does the shaping: conjuncts, matras, RTL) and the Zack-style caption engine:
word-timed 1-2 word chunks (zack_chunks) and an Advanced SubStation Alpha writer (build_ass) with pop-in scale, heavy outline + drop shadow and
keyword colour highlighting (yellow / cyan), dead-centre on the 1080x1920 frame."""
from __future__ import annotations

import functools
import os
import re
import subprocess
from pathlib import Path

from ..languages import Language

NOTO = {"bn": "NotoSansBengali", "hi": "NotoSansDevanagari", "mr": "NotoSansDevanagari", "ta": "NotoSansTamil",
        "te": "NotoSansTelugu", "ar": "NotoSansArabic", "ur": "NotoSansArabic"}


@functools.lru_cache(maxsize=None)
def font_path(code: str) -> str:
    name = f"{NOTO.get(code, 'NotoSans')}-Bold.ttf"
    dirs = [os.environ.get("MICROFLOW_FONT_DIR") or ".fonts", "/usr/share/fonts/truetype/noto", "/usr/share/fonts/noto"]
    preferred = ["HindSiliguri-Bold.ttf", name] if code == "bn" else [name]
    for file in preferred:
        for d in dirs:
            if (p := Path(d) / file).exists():
                return str(p)
    found = subprocess.run(["fc-match", "-f", "%{file}", f":lang={code}:weight=bold"], capture_output=True, text=True).stdout.strip()
    if not found:
        raise RuntimeError(f"no font for language '{code}': run engine/fetch_fonts.sh or install fonts-noto-core")
    return found


def load_font(size: int, lang: Language):
    from PIL import ImageFont, features
    layout = ImageFont.Layout.RAQM if features.check("raqm") else ImageFont.Layout.BASIC
    return ImageFont.truetype(font_path(lang.code), size, layout_engine=layout)


# ------------------------------------------------------------------------------------------------ Zack captions ----
HIGHLIGHTS = ("#FFD400", "#00E5FF")                       # active-keyword colours, alternating: yellow, cyan
_PUNCT_END = "।,;:?!.…؟،۔"


def is_hot(word: str, keywords) -> bool:
    b = word.strip(_PUNCT_END + "\"'()")
    if not b:
        return False
    if any(ch.isdigit() for ch in b):
        return True
    return len(b) > 1 and any(b.lower() in k.lower() or k.lower() in b.lower() for k in keywords if k and len(k) > 1)


def display_text(text: str) -> str:
    """ALL CAPS for Latin-script words (the Shorts look); other scripts have no case and stay untouched."""
    return text.upper() if not re.search(r"[^\x00-\u024F\W\d_]", text) else text


def zack_chunks(words: list[dict], keywords=(), max_words: int = 2, hold: float = 0.22) -> list[dict]:
    """Word timings -> caption chunks of 1-2 words. A keyword or a long word stands alone (more punch); two short words share a chunk; punctuation
    ends a chunk. Each chunk stays on screen until the next one starts (max `hold` s after its last word), so the centre never flickers empty.
    -> [{start, end, words:[{w, start, end, hot, color}]}]"""
    out, cur = [], []
    hot_n = 0

    def flush():
        nonlocal cur
        if cur:
            out.append({"start": max(0.0, cur[0]["start"] - 0.02), "end": cur[-1]["end"], "words": cur})
        cur = []
    for w in words:
        hot = is_hot(w["w"], keywords)
        item = {"w": w["w"], "start": w["start"], "end": w["end"], "hot": hot, "color": None}
        if hot:
            item["color"] = HIGHLIGHTS[hot_n % 2]
            hot_n += 1
        long_w = len(w["w"].strip(_PUNCT_END)) >= 9
        if cur:
            prev_end = cur[-1]["w"][-1:] in _PUNCT_END
            if len(cur) >= max_words or prev_end or hot or cur[0]["hot"] or long_w or len(cur[0]["w"].strip(_PUNCT_END)) >= 9:
                flush()
        cur.append(item)
        if w["w"][-1:] in _PUNCT_END:
            flush()
    flush()
    for a, b in zip(out, out[1:]):
        a["end"] = min(max(a["end"], b["start"]), a["end"] + hold) if b["start"] - a["end"] > hold else b["start"]
    if out:
        out[-1]["end"] += 0.3
    return out


def _ass_color(hexcol: str, alpha: int = 0) -> str:
    h = hexcol.lstrip("#")
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{alpha:02X}{b}{g}{r}&".upper().replace("&H", "&H", 1)


def _ts(sec: float) -> str:
    sec = max(0.0, sec)
    cs = int(round(sec * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def ass_font(lang: Language) -> tuple[str, str]:
    """(family name, directory) for libass: the same bold font file Pillow uses."""
    from PIL import ImageFont
    path = font_path(lang.code)
    try:
        fam = ImageFont.truetype(path, 20).getname()[0]
    except Exception:  # noqa: BLE001
        fam = "Noto Sans"
    return fam, str(Path(path).parent)


def fit_font_size(chunk_text: str, lang: Language, W: int, base: int) -> int:
    from PIL import Image, ImageDraw, ImageFont
    d = ImageDraw.Draw(Image.new("L", (4, 4)))
    fs = base
    while fs > 24:
        f = load_font(fs, lang)
        if d.textlength(chunk_text, font=f) <= W * 0.9:
            break
        fs = int(fs * 0.92)
    return fs


def build_ass(chunks: list[dict], W: int, H: int, lang: Language, offset: float = 0.0, scene_end: float | None = None, base_ratio: float = 0.135) -> str:
    """One .ass document. Each chunk = one Dialogue line at the exact centre (\\an5\\pos(W/2,H/2)); the pop-in is a \\t() scale animation
    60% -> 118% -> 100% in 210 ms with a 60 ms fade; outline ~11% of the font size + soft drop shadow; keywords carry their yellow / cyan override."""
    fam, _ = ass_font(lang)
    base = int(W * base_ratio)
    outline, shadow = max(4, int(base * 0.11)), max(3, int(base * 0.055))
    head = ("[Script Info]\nScriptType: v4.00+\nPlayResX: %d\nPlayResY: %d\nWrapStyle: 2\nScaledBorderAndShadow: yes\n\n[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, "
            "Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
            "Style: Zack,%s,%d,&H00FFFFFF,&H00FFFFFF,&H00000000,&HA0000000,-1,0,0,0,100,100,0,0,1,%d,%d,5,40,40,0,1\n\n[Events]\n"
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n") % (W, H, fam, base, outline, shadow)
    lines = []
    for c in chunks:
        a, b = c["start"] + offset, c["end"] + offset
        if scene_end is not None:
            b = min(b, scene_end + offset)
        if b <= a:
            continue
        shown = [display_text(w["w"]) for w in c["words"]]
        if lang.rtl:
            shown, ws = shown[::-1], c["words"][::-1]
        else:
            ws = c["words"]
        fs = fit_font_size(" ".join(shown), lang, W, base)
        parts = []
        for w, txt in zip(ws, shown):
            txt = txt.replace("{", "(").replace("}", ")").replace("\\", "")
            parts.append(("{\\1c%s}%s{\\1c&HFFFFFF&}" % (_ass_color(w["color"]), txt)) if w.get("color") else txt)
        pop = "\\an5\\pos(%d,%d)\\fs%d\\fscx60\\fscy60\\alpha&HFF&\\t(0,60,\\alpha&H00&)\\t(0,110,\\fscx118\\fscy118)\\t(110,210,\\fscx100\\fscy100)" % (W // 2, H // 2, fs)
        lines.append("Dialogue: 0,%s,%s,Zack,,0,0,0,,{%s}%s" % (_ts(a), _ts(b), pop, " ".join(parts)))
    return head + "\n".join(lines) + "\n"

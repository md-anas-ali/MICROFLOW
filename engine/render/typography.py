"""Fonts for every supported writing system. Pillow + RAQM does the shaping (conjuncts, matras, RTL)."""
from __future__ import annotations

import functools
import os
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

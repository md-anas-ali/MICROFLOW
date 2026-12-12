"""Composes the 1280x720 thumbnail from a dedicated hero render and the AI designer's decision."""
from __future__ import annotations

from pathlib import Path

from ..languages import Language
from ..render import typography
from ..render.overlay import hex_rgb


def compose(still: Path, design: dict, accent: str, lang: Language, out: Path) -> None:
    from PIL import Image, ImageDraw, ImageFilter
    W, H = 1280, 720
    im = Image.open(still).convert("RGB").resize((W, H), Image.LANCZOS)
    im.save(out.with_name("thumb_src.jpg"), "JPEG", quality=92)
    right = design.get("side") == "right"
    shade = Image.linear_gradient("L").rotate(90 if not right else 270).resize((W, H)).point(lambda v: int((255 - v) * 0.62))
    im.paste((0, 0, 0), (0, 0), shade)
    font, probe = typography.load_font(104, lang), ImageDraw.Draw(im)
    lines, cur = [], ""
    for word in design["headline"].split():
        trial = f"{cur} {word}".strip()
        if cur and probe.textlength(trial, font=font) > 700:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    lines.append(cur)

    def draw(layer, **style):
        d, y = ImageDraw.Draw(layer), (H - len(lines) * 132) // 2
        for line in lines:
            x = W - 60 - d.textlength(line, font=font) if right else 60
            d.text((x, y), line, font=font, **style)
            y += 132

    glow = Image.new("RGBA", im.size, (0, 0, 0, 0))
    draw(glow, fill=hex_rgb(design.get("accent") or accent) + (200,))
    im = Image.alpha_composite(im.convert("RGBA"), glow.filter(ImageFilter.GaussianBlur(14))).convert("RGB")
    draw(im, fill=(255, 255, 255), stroke_width=7, stroke_fill=(0, 0, 0))
    im.save(out, "JPEG", quality=93)

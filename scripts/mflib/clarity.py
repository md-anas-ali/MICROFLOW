"""Clarity helpers: make every element beautiful, readable and understandable (Pillow, 1080x1920).

Import next to toon2d:   from clarity import *
Rules these helpers enforce (see ~/.claude/skills/mf-clarity/SKILL.md):
  - one palette, colours always mean the same thing (ROLE)
  - every important object gets a name tag or callout (never an unlabeled symbol)
  - text is big (>= MIN_TEXT px), high contrast (>= 4.5:1), inside the safe zones
  - labels never overlap each other or the caption; arrows point at what they explain
Run `python3 clarity.py demo out.png` to see every helper on one frame.
"""
import math
import os
import sys
from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H = 1080, 1920
FONT = os.environ.get("MF_FONT", "/usr/share/fonts/truetype/noto/NotoSansBengali-Bold.ttf")
MIN_TEXT = 40                       # smallest allowed label size (px) on a 1080 wide frame
STAGE = (90, 250, 990, 1250)        # main picture zone  (x0, y0, x1, y1)
CAPTION_ZONE = (90, 1300, 990, 1550)
EDGE = 60                           # nothing important closer than this to the frame edge

# One palette for the whole video. Colour = meaning, so the viewer learns it once.
PALETTE = {
    "bg": "#FFF6E5", "ink": "#1E2240", "paper": "#FFFFFF", "shadow": "#1E224055",
    "cause": "#FF8A3D",      # orange : where it starts / the cause / energy in
    "effect": "#3D8BFF",     # blue   : what happens / the result / flow
    "good": "#2DBE7E",       # green  : correct, safe, gain
    "bad": "#F0476A",        # red    : wrong, danger, loss
    "key": "#FFC93C",        # yellow : THE one thing to look at right now
    "calm": "#8E7CF0",       # purple : idea, analogy, thought
}
ROLE_TEXT = {"cause": "ink", "effect": "ink", "good": "ink", "bad": "ink", "key": "ink", "calm": "ink"}

_fonts = {}


def font(size):
    if size not in _fonts:
        _fonts[size] = ImageFont.truetype(FONT, size, layout_engine=ImageFont.Layout.RAQM)
    return _fonts[size]


def rgb(c):
    if isinstance(c, tuple):
        return c[:3]
    c = PALETTE.get(c, c).lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def _lum(c):
    def f(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (f(v) for v in rgb(c))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    """WCAG contrast ratio, 1..21. Text needs >= 4.5."""
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def readable_on(bg):
    """Best text colour (ink or white) for a background."""
    return "ink" if contrast("ink", bg) >= contrast("#FFFFFF", bg) else "#FFFFFF"


def wrap(text, size, max_w):
    f, lines, cur = font(size), [], ""
    d = ImageDraw.Draw(Image.new("RGB", (4, 4)))
    for word in text.split():
        nxt = (cur + " " + word).strip()
        if d.textlength(nxt, font=f) > max_w and cur:
            lines.append(cur)
            cur = word
        else:
            cur = nxt
    return lines + [cur] if cur else lines


def _shadow(img, box, radius, off=10, blur=14):
    sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
    x0, y0, x1, y1 = box
    ImageDraw.Draw(sh).rounded_rectangle((x0, y0 + off, x1, y1 + off), radius, fill=(30, 34, 64, 90))
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(blur)))


def label(img, text, xy, role="key", size=48, anchor="mm", max_w=520, scale=1.0, icon=None):
    """Name tag: rounded pill with shadow and a coloured edge. Returns its bbox (x0,y0,x1,y1).
    scale < 1 is for pop-in animation (use pop(t))."""
    size = max(MIN_TEXT, size)
    lines = wrap(text, size, max_w)
    f = font(size)
    d0 = ImageDraw.Draw(Image.new("RGB", (4, 4)))
    tw = max(d0.textlength(l, font=f) for l in lines)
    lh = int(size * 1.35)
    pad_x, pad_y = int(size * 0.55), int(size * 0.32)
    iw = int(size * 1.1) if icon else 0
    w, h = int(tw + 2 * pad_x + iw), int(lh * len(lines) + 2 * pad_y)
    x, y = xy
    if anchor[0] == "m":
        x -= w / 2
    elif anchor[0] == "r":
        x -= w
    if anchor[1] == "m":
        y -= h / 2
    elif anchor[1] == "b":
        y -= h
    box = [x, y, x + w, y + h]
    if scale != 1.0:
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        box = [cx + (v - c) * scale for v, c in zip(box, (cx, cy, cx, cy))]
        if scale < 0.05:
            return tuple(int(v) for v in box)
    box = [int(v) for v in box]
    _shadow(img, box, int(size * 0.5))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle(box, int(size * 0.5), fill=rgb("paper"), outline=rgb(role), width=max(6, size // 8))
    if icon:
        icon(d, (box[0] + pad_x + iw // 2, (box[1] + box[3]) // 2), int(size * 0.8), role)
    fs = font(max(MIN_TEXT, int(size * scale)))
    for i, line in enumerate(lines):
        d.text((box[0] + pad_x + iw + tw / 2, box[1] + pad_y + lh * (i + 0.5)), line, font=fs, anchor="mm", fill=rgb("ink"))
    return tuple(box)


def arrow(img, p0, p1, role="effect", width=12, progress=1.0, curve=0.0):
    """Arrow from p0 to p1 (draws itself with progress 0..1). curve bends it (-0.3..0.3)."""
    d = ImageDraw.Draw(img)
    (x0, y0), (x1, y1) = p0, p1
    mx, my = (x0 + x1) / 2, (y0 + y1) / 2
    dx, dy = x1 - x0, y1 - y0
    cx, cy = mx - dy * curve, my + dx * curve
    pts = []
    n = 28
    for i in range(int(n * max(0.0, min(1.0, progress))) + 1):
        t = i / n
        pts.append(((1 - t) ** 2 * x0 + 2 * (1 - t) * t * cx + t * t * x1,
                    (1 - t) ** 2 * y0 + 2 * (1 - t) * t * cy + t * t * y1))
    if len(pts) < 2:
        return
    col = rgb(role)
    d.line(pts, fill=col, width=width, joint="curve")
    if progress >= 0.98:
        (ax, ay), (bx, by) = pts[-2], pts[-1]
        ang = math.atan2(by - ay, bx - ax)
        s = width * 2.6
        d.polygon([(bx + math.cos(ang) * s * 0.6, by + math.sin(ang) * s * 0.6),
                   (bx + math.cos(ang + 2.5) * s, by + math.sin(ang + 2.5) * s),
                   (bx + math.cos(ang - 2.5) * s, by + math.sin(ang - 2.5) * s)], fill=col)


def callout(img, text, target, box_xy, role="key", size=46, progress=1.0, max_w=480):
    """Label placed at box_xy with an arrow that points at `target` (the object it names).
    This is the main tool: name the thing, show which thing."""
    arrow(img, box_xy, target, role, progress=progress, curve=0.12)
    return label(img, text, box_xy, role, size, max_w=max_w, scale=min(1.0, 0.4 + progress * 0.6))


def number_badge(img, n, xy, role="cause", r=44):
    """Numbered circle for steps (1, 2, 3...). Put it on the object the step is about."""
    d = ImageDraw.Draw(img)
    x, y = xy
    d.ellipse((x - r + 4, y - r + 10, x + r + 4, y + r + 10), fill=(30, 34, 64, 80))
    d.ellipse((x - r, y - r, x + r, y + r), fill=rgb(role), outline=rgb("paper"), width=7)
    d.text((x, y - 2), str(n), font=font(int(r * 1.15)), anchor="mm", fill=rgb(readable_on(role)))


def highlight(img, bbox, role="key", pad=22, t=0.0):
    """Pulsing ring around the thing to look at right now (t = seconds, for the pulse)."""
    d = ImageDraw.Draw(img)
    k = 4 * (0.5 + 0.5 * math.sin(t * 6))
    x0, y0, x1, y1 = bbox
    d.rounded_rectangle((x0 - pad - k, y0 - pad - k, x1 + pad + k, y1 + pad + k), 34, outline=rgb(role), width=10)


def spotlight(frame, bbox, dim=0.55, pad=30, feather=40):
    """Dim everything except bbox so the eye goes to one thing. Returns a new RGBA frame."""
    frame = frame.convert("RGBA")
    mask = Image.new("L", frame.size, int(255 * dim))
    x0, y0, x1, y1 = bbox
    ImageDraw.Draw(mask).rounded_rectangle((x0 - pad, y0 - pad, x1 + pad, y1 + pad), 40, fill=0)
    mask = mask.filter(ImageFilter.GaussianBlur(feather))
    shade = Image.new("RGBA", frame.size, rgb("ink") + (255,))
    shade.putalpha(mask)
    frame.alpha_composite(shade)
    return frame


def backdrop(role="bg", tint="effect", t=0.0):
    """Calm warm background with a soft moving gradient, so objects (not the background) pop."""
    base = Image.new("RGBA", (W, H), rgb(role) + (255,))
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    cx, cy = W * (0.3 + 0.1 * math.sin(t * 0.8)), H * (0.25 + 0.05 * math.cos(t * 0.6))
    gd.ellipse((cx - 520, cy - 520, cx + 520, cy + 520), fill=rgb(tint) + (46,))
    base.alpha_composite(glow.filter(ImageFilter.GaussianBlur(120)))
    return base


def stage_panel(img, role="paper"):
    """Rounded white panel behind the main picture: gives all objects one clean surface."""
    x0, y0, x1, y1 = STAGE
    _shadow(img, STAGE, 48, off=14, blur=22)
    ImageDraw.Draw(img).rounded_rectangle(STAGE, 48, fill=rgb(role) + (255,))


def progress_dots(img, i, n, y=1590):
    """Story position (scene i of n) so the viewer knows how far along they are."""
    d = ImageDraw.Draw(img)
    gap = 34
    x = W / 2 - (n - 1) * gap / 2
    for k in range(n):
        d.ellipse((x + k * gap - 9, y - 9, x + k * gap + 9, y + 9), fill=rgb("cause" if k == i else "#D9CDB8"))


def reveal(t, start, dur=0.5):
    """0..1 progress of something that appears at `start` seconds (eased). Use for staged reveals:
    show ONE new element per spoken phrase, never everything at once."""
    x = max(0.0, min(1.0, (t - start) / dur))
    return x * x * (3 - 2 * x)


def layout_labels(boxes, bounds=STAGE, gap=24, avoid=()):
    """Nudge label boxes (x0,y0,x1,y1) so none overlap each other, `avoid` boxes or leave `bounds`.
    Returns new boxes in the same order."""
    out = [list(b) for b in boxes]

    def hit(a, b):
        return a[0] < b[2] + gap and a[2] > b[0] - gap and a[1] < b[3] + gap and a[3] > b[1] - gap

    for _ in range(40):
        moved = False
        for i, a in enumerate(out):
            for b in list(out[:i]) + [list(v) for v in avoid]:
                if hit(a, b):
                    h = a[3] - a[1]
                    dy = (b[3] + gap - a[1]) if (a[1] + a[3]) / 2 >= (b[1] + b[3]) / 2 else -(a[3] + gap - b[1])
                    a[1] += dy
                    a[3] = a[1] + h
                    moved = True
            w, h = a[2] - a[0], a[3] - a[1]
            a[0] = min(max(a[0], bounds[0]), bounds[2] - w)
            a[2] = a[0] + w
            a[1] = min(max(a[1], bounds[1]), bounds[3] - h)
            a[3] = a[1] + h
        if not moved:
            break
    return [tuple(int(v) for v in b) for b in out]


def check_layout(boxes, caption=True):
    """Return a list of problems for label boxes in one frame (empty = good). Call it in render.py
    for the busiest frame of every scene and fix whatever it prints."""
    bad = []
    for i, b in enumerate(boxes):
        if b[0] < EDGE or b[2] > W - EDGE or b[1] < EDGE or b[3] > H - EDGE:
            bad.append("box %d touches the frame edge %s" % (i, b))
        if caption and b[3] > CAPTION_ZONE[1] and b[1] < CAPTION_ZONE[3]:
            bad.append("box %d sits on the caption zone %s" % (i, b))
        for j in range(i):
            a = boxes[j]
            if a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]:
                bad.append("boxes %d and %d overlap" % (j, i))
    return bad


# -- tiny icons for label(icon=...): icon(draw, (cx, cy), size, role) ---------------------------------
def icon_dot(d, c, s, role):
    d.ellipse((c[0] - s / 3, c[1] - s / 3, c[0] + s / 3, c[1] + s / 3), fill=rgb(role))


def icon_check(d, c, s, role):
    x, y = c
    d.line([(x - s / 3, y), (x - s / 10, y + s / 3), (x + s / 3, y - s / 3)], fill=rgb("good"), width=max(8, int(s / 6)), joint="curve")


def icon_cross(d, c, s, role):
    x, y = c
    k = s / 3
    d.line([(x - k, y - k), (x + k, y + k)], fill=rgb("bad"), width=max(8, int(s / 6)))
    d.line([(x - k, y + k), (x + k, y - k)], fill=rgb("bad"), width=max(8, int(s / 6)))


def _demo(path):
    img = backdrop()
    stage_panel(img)
    d = ImageDraw.Draw(img)
    d.ellipse((380, 600, 700, 920), fill=rgb("cause"))          # stand-in object
    d.rounded_rectangle((720, 640, 940, 800), 30, fill=rgb("effect"))
    t1 = label(img, "Sun", (300, 400), "cause", icon=icon_dot)
    t2 = callout(img, "Water pump", (830, 720), (760, 500), "effect")
    t3 = label(img, "Safe", (300, 1100), "good", icon=icon_check)
    t4 = label(img, "Danger", (700, 1100), "bad", icon=icon_cross)
    number_badge(img, 1, (380, 600))
    highlight(img, (380, 600, 700, 920), t=0.3)
    progress_dots(img, 2, 7)
    caption_bar = (90, 1380, 990, 1500)
    print("layout problems:", check_layout([t1, t2, t3, t4]) or "none")
    print("contrast ink on paper: %.1f:1" % contrast("ink", "paper"))
    spotlight(img, (380, 600, 700, 920)).convert("RGB").save(path)
    print("wrote", path)


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "demo":
        _demo(sys.argv[2])
    else:
        print(__doc__)

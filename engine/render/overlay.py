"""2-D layer on top of the Blender picture: Bangla callouts with leader lines pinned to 3-D anchors, big counters and karaoke subtitles.

Bangla is shaped by Pillow + RAQM (HarfBuzz), never by Blender or ffmpeg, so conjuncts stay correct.
`Overlay.frame(img, t)` draws one frame; `compose()` streams JPEG frames -> ffmpeg (interpolate to 30 fps + cinematic grade) -> Pillow -> ffmpeg (+ audio).
Layout rules (so text is never cut): every box is clamped inside the safe area, a callout is skipped (not drawn half) when its anchor is off-screen,
and `layout_issues()` reports boxes that had to be moved, which the self-review shows to the vision model.
"""
from __future__ import annotations

import math
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from .. import languages
from . import typography

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

def hex_rgb(h: str, d=(56, 189, 248)):
    h = str(h or "").lstrip("#")
    try:
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4)) if len(h) == 6 else d
    except ValueError:
        return d


def typography_rgb(h: str) -> tuple:
    h = h.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def clamp01(v):
    return 0.0 if v < 0 else 1.0 if v > 1 else v


def ease_out(t):
    return 1 - (1 - clamp01(t)) ** 3


def window(t, a, b, fin=0.3, fout=0.3):
    if t < a or t > b:
        return 0.0
    return min(clamp01((t - a) / max(1e-3, fin)), clamp01((b - t) / max(1e-3, fout)))


class Overlay:
    def __init__(self, W: int, H: int, prog: dict):
        self.lang = languages.get(prog.get("lang"))
        self.W, self.H, self.k = W, H, W / 1080.0
        self.p = prog
        self.accent = hex_rgb(prog.get("palette", {}).get("accent"), (56, 189, 248))
        self.accent2 = hex_rgb(prog.get("palette", {}).get("accent2"), (251, 146, 60))
        self.kw = set(prog.get("keywords") or [])
        self._fonts: dict = {}
        self._sprites: dict = {}
        self.moved: list[str] = []
        self.path = prog.get("screen_path") or {}                   # {anchor: [[x,y,vis], ...]} one entry per RENDERED frame
        self.rfps = float(prog.get("render_fps") or 30)
        self.grad = self._bottom_gradient()
        self.zack = prog.get("caption_style") == "zack" and bool(prog.get("zack"))
        self._zsp: dict = {}

    # ---------------------------------------------------------------- helpers ----
    def font(self, size: int):
        size = max(8, int(size))
        if size not in self._fonts:
            self._fonts[size] = typography.load_font(size, self.lang)
        return self._fonts[size]

    def _bottom_gradient(self):
        h = int(self.H * 0.28)
        col = Image.linear_gradient("L").resize((self.W, h)).point(lambda v: int(v * 0.55))
        return col, self.H - h

    def screen(self, name: str, t: float, override: dict | None = None):
        if override is not None:
            v = override.get(name)
            return (v[0] * self.W, v[1] * self.H, bool(v[2])) if v else None
        pts = self.path.get(name)
        if not pts:
            return None
        f = max(0.0, t * self.rfps)
        i = min(len(pts) - 1, int(f))
        j = min(len(pts) - 1, i + 1)
        a, b, u = pts[i], pts[j], f - int(f)
        if not a or not b:
            return None
        return (a[0] * (1 - u) + b[0] * u) * self.W, (a[1] * (1 - u) + b[1] * u) * self.H, bool(a[2] and b[2])

    def text_sprite(self, text: str, size: int, color, weight_shadow=True, max_w: int | None = None) -> Image.Image:
        key = ("t", text, size, color, max_w)
        if key in self._sprites:
            return self._sprites[key]
        f = self.font(size)
        words, lines, cur = text.split(), [], ""
        d0 = ImageDraw.Draw(Image.new("L", (4, 4)))
        for w in words:
            tr = (cur + " " + w).strip()
            if max_w and d0.textlength(tr, font=f) > max_w and cur:
                lines.append(cur)
                cur = w
            else:
                cur = tr
        lines.append(cur)
        lh = int(size * 1.28)
        wd = int(max(d0.textlength(ln, font=f) for ln in lines)) + 24
        im = Image.new("RGBA", (wd, lh * len(lines) + 20), (0, 0, 0, 0))
        if weight_shadow:
            sh = Image.new("RGBA", im.size, (0, 0, 0, 0))
            sd = ImageDraw.Draw(sh)
            for n, ln in enumerate(lines):
                sd.text((12, 10 + n * lh + 4), ln, font=f, fill=(0, 0, 0, 215))
            im = Image.alpha_composite(im, sh.filter(ImageFilter.GaussianBlur(size * 0.12)))
        d = ImageDraw.Draw(im)
        for n, ln in enumerate(lines):
            d.text((12, 10 + n * lh), ln, font=f, fill=tuple(color) + (255,), stroke_width=max(1, size // 22), stroke_fill=(0, 0, 0, 120))
        self._sprites[key] = im
        return im

    @staticmethod
    def paste(img: Image.Image, sp: Image.Image, xy, op: float = 1.0):
        if op <= 0:
            return
        if op < 0.999:
            a = sp.getchannel("A").point(lambda v: int(v * op))
            sp = sp.copy()
            sp.putalpha(a)
        img.paste(sp, (int(xy[0]), int(xy[1])), sp)

    # ---------------------------------------------------------------- callouts ----
    def draw_callouts(self, img: Image.Image, t: float, override=None):
        W, H, k = self.W, self.H, self.k
        for c in self.p.get("callouts", []):
            op = window(t, c["from"], c["to"], 0.35, 0.3)
            if op <= 0:
                continue
            s = self.screen(c["anchor"], t, override)
            if not s or not s[2]:
                continue                                            # anchor off-screen: draw nothing rather than a label pointing at nothing
            sx, sy = s[0], s[1]
            col = self.accent
            draw = ease_out((t - c["from"]) / 0.55)
            title = self.text_sprite(c["title"], int(46 * k), (255, 255, 255), max_w=int(W * 0.46))
            sub = self.text_sprite(c["sub"], int(32 * k), col, max_w=int(W * 0.46)) if c.get("sub") else None
            badge = 56 * k if c.get("n") else 0
            bw = max(title.width, sub.width if sub else 0) + badge + 14 * k
            bh = title.height + (sub.height if sub else 0)
            side = c.get("side", "right")
            if side == "right" and sx + W * 0.1 + bw > W * 0.97:
                side = "left"
            if side == "left" and sx - W * 0.1 - bw < W * 0.03:
                side = "right"
            bx = min(W * 0.97 - bw, sx + W * 0.1) if side == "right" else max(W * 0.03, sx - W * 0.1 - bw)
            by = max(H * 0.1, min(H * 0.7 - bh, sy - bh * 1.15))
            if (bx < W * 0.02) or (bx + bw > W * 0.985):
                self.moved.append(f"callout {c['id']} wider than the frame")
            ex = bx if side == "right" else bx + bw
            ey = by + bh * 0.5
            dr = 1 if side == "right" else -1
            pts = [(sx, sy), (ex - dr * 36 * k, ey), (ex, ey)]
            self._leader(img, pts, col, max(0.02, draw), t, k)
            ox = (1 - draw) * 24 * dr * k
            if badge:
                self._badge(img, (bx + ox + (badge / 2 if side == "right" else bw - badge / 2), by + title.height / 2 + 4), badge, col, self.lang.digits_of(c["n"]), op * draw)
            tx = bx + ox + (badge + 8 * k if side == "right" else 0)
            if side == "left":
                tx = bx + ox + bw - badge - 8 * k - title.width
            self.paste(img, title, (tx - 12, by - 10), op * draw)
            if sub:
                sx2 = tx if side == "right" else bx + ox + bw - badge - 8 * k - sub.width
                self.paste(img, sub, (sx2 - 12, by + title.height - 14), op * draw)

    def _leader(self, img, pts, col, prog, t, k):
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        pad = 40
        x0, y0 = int(max(0, min(xs) - pad)), int(max(0, min(ys) - pad))
        x1, y1 = int(min(self.W, max(xs) + pad)), int(min(self.H, max(ys) + pad))
        if x1 <= x0 or y1 <= y0:
            return
        S = 2                                                               # 2x supersampling: smooth lines without an extra library
        lay = Image.new("RGBA", ((x1 - x0) * S, (y1 - y0) * S), (0, 0, 0, 0))
        d = ImageDraw.Draw(lay)
        P = [((x - x0) * S, (y - y0) * S) for x, y in pts]
        seg = [math.dist(a, b) for a, b in zip(P, P[1:])]
        total, run, drawn = sum(seg) or 1.0, prog * (sum(seg) or 1.0), [P[0]]
        for a, b, L in zip(P, P[1:], seg):
            if run <= 0:
                break
            u = min(1.0, run / max(L, 1e-6))
            drawn.append((a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u))
            run -= L
        glow = tuple(col) + (70,)
        d.line(drawn, fill=glow, width=int(9 * k * S), joint="curve")
        d.line(drawn, fill=tuple(col) + (255,), width=int(3.4 * k * S), joint="curve")
        r = (9 + 4 * math.sin(t * 6)) * k * S
        d.ellipse((P[0][0] - r, P[0][1] - r, P[0][0] + r, P[0][1] + r), outline=tuple(col) + (255,), width=int(2.6 * k * S))
        r2 = 5 * k * S
        d.ellipse((P[0][0] - r2, P[0][1] - r2, P[0][0] + r2, P[0][1] + r2), fill=tuple(col) + (255,))
        lay = lay.resize((x1 - x0, y1 - y0), Image.LANCZOS)
        img.paste(lay, (x0, y0), lay)

    def _badge(self, img, c, size, col, txt, op):
        key = ("b", txt, int(size), tuple(col))
        if key not in self._sprites:
            S = int(size) + 6
            im = Image.new("RGBA", (S * 2, S * 2), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            d.ellipse((6, 6, S * 2 - 6, S * 2 - 6), fill=tuple(col) + (255,))
            f = self.font(int(size * 1.05))
            tw = d.textlength(txt, font=f)
            d.text((S - tw / 2, S - size * 0.72), txt, font=f, fill=(4, 18, 26, 255))
            self._sprites[key] = im.resize((S, S), Image.LANCZOS)
        sp = self._sprites[key]
        self.paste(img, sp, (c[0] - sp.width / 2, c[1] - sp.height / 2), op)

    # ---------------------------------------------------------------- counters ----
    def draw_counters(self, img, t):
        W, H, k = self.W, self.H, self.k
        for c in self.p.get("counters", []):
            op = window(t, c["from"], c["to"], 0.3, 0.3)
            if op <= 0:
                continue
            e = ease_out((t - c["from"]) / 1.4)
            txt = self.lang.number(c["value"] * e) if c.get("count") and c.get("value") is not None else str(c.get("text") or "")
            big = self.text_sprite(txt, int(150 * k), (255, 255, 255), max_w=int(W * 0.94))
            slide = (1 - ease_out((t - c["from"]) / 0.4)) * 30 * k
            y = H * c.get("y", 0.16) + slide
            y = min(y, H * 0.62)
            self.paste(img, big, ((W - big.width) / 2, y), op)
            yy = y + big.height - 10
            if c.get("label"):
                lb = self.text_sprite(c["label"], int(44 * k), self.accent, max_w=int(W * 0.9))
                self.paste(img, lb, ((W - lb.width) / 2, yy), op)
                yy += lb.height - 14
            if c.get("sub"):
                sb = self.text_sprite(c["sub"], int(32 * k), (207, 233, 245), max_w=int(W * 0.9))
                self.paste(img, sb, ((W - sb.width) / 2, yy), op)

    # --------------------------------------------------------------- subtitles ----
    def draw_subs(self, img, t):
        W, H, k = self.W, self.H, self.k
        ch = next((s for s in self.p.get("subs", []) if s["start"] <= t <= s["end"] + 0.05), None)
        if not ch:
            return
        fs = int(W * 0.056)
        f = self.font(fs)
        d0 = ImageDraw.Draw(Image.new("L", (4, 4)))
        gap = fs * 0.22
        maxw = W * 0.86
        lines, cur, curw = [], [], 0.0
        for i, w in enumerate(ch["words"]):
            ww = d0.textlength(w["w"], font=f)
            if cur and curw + gap + ww > maxw:
                lines.append(cur)
                cur, curw = [], 0.0
            cur.append((i, w, ww))
            curw += ww + (gap if len(cur) > 1 else 0)
        lines.append(cur)
        act = max([i for i, w in enumerate(ch["words"]) if t >= w["start"]] or [-1])
        key = ("s", id(ch), act)
        if key not in self._sprites:
            lh = int(fs * 1.4)
            pw = int(max(sum(x[2] for x in ln) + gap * (len(ln) - 1) for ln in lines)) + int(60 * k)
            ph = lh * len(lines) + int(30 * k)
            im = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            d.rounded_rectangle((0, 0, pw - 1, ph - 1), radius=int(30 * k), fill=(8, 14, 20, 184))
            for r, ln in enumerate(lines):
                x = (pw - (sum(x[2] for x in ln) + gap * (len(ln) - 1))) / 2
                for i, w, ww in (ln[::-1] if self.lang.rtl else ln):
                    hot = self._is_kw(w["w"])
                    col = self.accent2 if hot else (255, 255, 255)
                    a = 255 if i <= act else 140
                    if i == act:
                        d.rounded_rectangle((x - 6, r * lh + 12 * k, x + ww + 6, (r + 1) * lh - 2), radius=int(12 * k), fill=tuple(self.accent) + (70,))
                    d.text((x, r * lh + 10 * k), w["w"], font=f, fill=tuple(col) + (a,), stroke_width=max(1, fs // 26), stroke_fill=(0, 0, 0, 150))
                    x += ww + gap
            self._sprites[key] = im
            if len(self._sprites) > 600:
                self._sprites = {k_: v for k_, v in list(self._sprites.items())[-300:]}
        sp = self._sprites[key]
        self.paste(img, sp, ((W - sp.width) / 2, H - H * 0.085 - sp.height))

    # ------------------------------------------------------------- zack captions ----
    @staticmethod
    def _pop(age: float) -> tuple[float, float]:
        """(scale, opacity) of the pop-in: 60% -> 118% -> 100% over 0.21 s (easeOutBack-like), fade-in over 0.06 s."""
        if age >= 0.21:
            return 1.0, 1.0
        if age < 0.11:
            return 0.6 + (1.18 - 0.6) * ease_out(age / 0.11), min(1.0, age / 0.06)
        return 1.18 - 0.18 * ease_out((age - 0.11) / 0.10), 1.0

    def _zack_sprite(self, ch: dict, fs: int) -> Image.Image:
        """1-2 bold uppercase words, heavy black outline (~11% of the size) + blurred drop shadow; keyword words yellow / cyan."""
        key = (id(ch), fs)
        if key in self._zsp:
            return self._zsp[key]
        W = self.W
        words = [(typography.display_text(w["w"]), w.get("color")) for w in ch["words"]]
        if self.lang.rtl:
            words = words[::-1]
        d0 = ImageDraw.Draw(Image.new("L", (4, 4)))
        while True:
            f = self.font(fs)
            gap = fs * 0.28
            widths = [d0.textlength(t, font=f) for t, _ in words]
            total = sum(widths) + gap * (len(words) - 1)
            if total <= W * 0.9 or fs <= 28:
                break
            fs = int(fs * 0.93)
        sw = max(3, int(fs * 0.11))
        pad = sw * 3 + int(fs * 0.25)
        ph = int(fs * 1.45) + pad * 2
        im = Image.new("RGBA", (int(total) + pad * 2, ph), (0, 0, 0, 0))
        sh = Image.new("RGBA", im.size, (0, 0, 0, 0))
        ds, d = ImageDraw.Draw(sh), ImageDraw.Draw(im)
        x = pad
        for (t, col), ww in zip(words, widths):
            ds.text((x + fs * 0.05, pad + fs * 0.09), t, font=f, fill=(0, 0, 0, 200), stroke_width=sw, stroke_fill=(0, 0, 0, 200))
            d.text((x, pad), t, font=f, fill=(typography_rgb(col) if col else (255, 255, 255)) + (255,), stroke_width=sw, stroke_fill=(0, 0, 0, 255))
            x += ww + gap
        sh = sh.filter(ImageFilter.GaussianBlur(max(2, fs * 0.05)))
        out = Image.alpha_composite(sh, im)
        if len(self._zsp) > 300:
            self._zsp = {}
        self._zsp[key] = out
        return out

    def draw_zack(self, img, t):
        W, H = self.W, self.H
        ch = next((c for c in self.p.get("zack", []) if c["start"] <= t < c["end"]), None)
        if not ch:
            return
        sp = self._zack_sprite(ch, int(W * 0.135))
        sc, op = self._pop(max(0.0, t - ch["start"]))
        if abs(sc - 1.0) > 0.005:
            sp = sp.resize((max(1, int(sp.width * sc)), max(1, int(sp.height * sc))), Image.BICUBIC)
        self.paste(img, sp, ((W - sp.width) / 2, (H - sp.height) / 2), op)

    def _is_kw(self, w: str) -> bool:
        b = w.strip("।,?!.…")
        return len(b) > 1 and any(b in x or x in b for x in self.kw)

    # ------------------------------------------------------------------ frame ----
    def frame(self, img: Image.Image, t: float, override: dict | None = None) -> Image.Image:
        if not self.zack:
            g, y = self.grad
            img.paste((0, 0, 0), (0, y), g)                              # soft dark band so the subtitle is always readable
        self.draw_callouts(img, t, override)
        self.draw_counters(img, t)
        if self.p.get("brand"):
            sp = self.text_sprite(self.p["brand"], int(30 * self.k), (255, 255, 255), weight_shadow=True)
            self.paste(img, sp, (30 * self.k, 30 * self.k), 0.85)
        if self.zack:
            self.draw_zack(img, t)
        else:
            self.draw_subs(img, t)
        return img


# ====================================================================== video ====
INTERP = {
    "dup": "fps={out}",
    "blend": "framerate=fps={out}",
    "mci": "minterpolate=fps={out}:mi_mode=mci:mc_mode=aobmc:vsbmc=1",
}


def compose(frames_dir: Path, render_fps: int, out_fps: int, W: int, H: int, dur: float, prog: dict, grade: str, audio: Path, out: Path,
            interp: str = "blend", crf: int = 18, threads: int = 2) -> int:
    """JPEG sequence (Blender) -> interpolate to out_fps -> grade -> scale to W x H -> overlay -> H.264 + audio. Returns frames written."""
    ov = Overlay(W, H, {**prog, "render_fps": render_fps})
    vf = []
    if render_fps != out_fps:
        vf.append(INTERP.get(interp, INTERP["blend"]).format(out=out_fps))
    if grade:
        vf.append(grade)
    vf += [f"scale={W}:{H}:flags=lanczos", "format=rgb24"]
    dec = subprocess.Popen(["ffmpeg", "-v", "error", "-framerate", str(render_fps), "-start_number", "0", "-i", str(frames_dir / "f_%04d.jpg"),
                            "-vf", ",".join(vf), "-t", f"{dur:.3f}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-threads", str(threads), "-"],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    enc = subprocess.Popen(["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(out_fps), "-i", "-", "-i", str(audio),
                            "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-pix_fmt", "yuv420p",
                            "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-t", f"{dur:.3f}", "-movflags", "+faststart", "-threads", str(threads), str(out)],
                          stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    size, n, want, last = W * H * 3, 0, int(round(dur * out_fps)), None
    try:
        while n < want:
            buf = dec.stdout.read(size)
            if len(buf) < size:
                break
            last = Image.frombytes("RGB", (W, H), buf)
            enc.stdin.write(ov.frame(last, n / out_fps).tobytes())
            n += 1
        while n < want and last is not None:                           # the sequence was a frame or two short: hold the last picture
            enc.stdin.write(ov.frame(last.copy(), n / out_fps).tobytes())
            n += 1
    finally:
        try:
            enc.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        dec.stdout.close()
        e1 = dec.stderr.read().decode("utf-8", "ignore")[-400:]
        dec.stderr.close()
        dec.wait()
        e2 = enc.stderr.read().decode("utf-8", "ignore")[-400:]
        enc.stderr.close()
        enc.wait()
    if n == 0 or enc.returncode != 0 or not out.exists():
        raise RuntimeError(f"overlay compose failed (frames={n}): {e1 or e2}")
    return n


def composite_stills(stills: list[Path], times: list[float], screen: dict, prog: dict, W: int, H: int) -> list[bytes]:
    """The test frames WITH the overlay drawn on them (JPEG bytes): this is what the vision critic judges."""
    import io
    ov = Overlay(W, H, prog)
    out = []
    for k, (p, t) in enumerate(zip(stills, times)):
        im = Image.open(p).convert("RGB").resize((W, H), Image.LANCZOS)
        ov.frame(im, t, override=screen.get(str(k)) or {})
        b = io.BytesIO()
        im.save(b, "JPEG", quality=88)
        out.append(b.getvalue())
    return out


def pixel_issues(stills: list[Path]) -> list[str]:
    """Cheap numeric checks on the raw stills (no overlay): too dark, blown out, flat."""
    import numpy as np
    msgs = []
    for k, p in enumerate(stills):
        a = np.asarray(Image.open(p).convert("L").resize((270, 480)), dtype=np.float32)
        body = a[30:400]
        if body.mean() < 14 and (body < 14).mean() > 0.93:
            msgs.append(f"frame {k + 1} is almost completely black (lights, world or camera framing)")
        elif body.mean() > 232:
            msgs.append(f"frame {k + 1} is blown out white (lower light energy / emission)")
        elif body.std() < 8:
            msgs.append(f"frame {k + 1} is nearly flat: the subject is missing, too small or hidden")
        elif (np.percentile(body, 99) < 70):
            msgs.append(f"frame {k + 1} is very dark overall (brightest 1% below 70/255): raise key light / emission or move the camera closer")
    return msgs

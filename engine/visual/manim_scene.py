"""Manim scene driven by a JSON spec (env MF_SPEC). Run by engine/visual/motion.py through `manim render` - not imported by the engine.

Text uses Pango (no LaTeX needed on the runner), so Bangla / Hindi / Arabic render with the installed Noto fonts.
Everything on screen lives between y=-4.2 and y=+7 so the burned-in subtitles (bottom band) never cover it.
"""
import json
import os

from manim import *  # noqa: F403

SPEC = json.load(open(os.environ["MF_SPEC"], encoding="utf-8"))
DUR = float(SPEC["duration"])
PAL = SPEC.get("palette", {})
BG, ACC, ACC2, INK = PAL.get("bg", "#0b1020"), PAL.get("accent", "#38bdf8"), PAL.get("accent2", "#fb923c"), PAL.get("ink", "#ffffff")
FONT = SPEC.get("font") or "Noto Sans"

config.pixel_width, config.pixel_height, config.frame_rate = int(SPEC["w"]), int(SPEC["h"]), int(SPEC["fps"])
config.frame_width, config.frame_height = 9.0, 16.0
config.background_color = BG


def T(text, size=44, color=INK, max_w=8.0):
    m = Text(str(text), font=FONT, color=color).scale(size / 48)
    if m.width > max_w:
        m.scale_to_fit_width(max_w)
    return m


def fmt(v, unit=""):
    s = f"{v:,.0f}" if abs(v - round(v)) < 1e-9 else f"{v:,.1f}"
    return s + unit


class MotionScene(Scene):
    def play_(self, *a, **k):
        self.play(*a, **k)

    def construct(self):
        ring = DashedVMobject(Circle(radius=5.2, stroke_color=ACC, stroke_width=5, stroke_opacity=0.22), num_dashes=28).move_to([3.2, -5.5, 0])
        ring2 = DashedVMobject(Circle(radius=3.6, stroke_color=ACC2, stroke_width=4, stroke_opacity=0.2), num_dashes=20).move_to([-3.6, 6.8, 0])
        self.add(ring, ring2)
        kind = SPEC["kind"]
        title = SPEC.get("title") or ""
        if title and kind not in ("title", "kinetic_text"):
            t = T(title, 54, INK, 8.0).move_to([0, 6.2, 0])
            self.play(FadeIn(t, shift=DOWN * 0.4), run_time=0.6)
        getattr(self, "k_" + {"kinetic_text": "title"}.get(kind, kind), self.k_title)()
        cap = SPEC.get("caption")
        if cap and kind not in ("title", "kinetic_text"):
            self.play(FadeIn(T(cap, 36, ACC2, 8.0).move_to([0, -4.0, 0]), shift=UP * 0.3), run_time=0.5)
        rest = max(0.1, DUR - self.renderer.time)               # keep moving until the narration ends
        self.play(Rotate(ring, PI / 1.5, about_point=ring.get_center(), rate_func=linear),
                  Rotate(ring2, -PI / 1.5, about_point=ring2.get_center(), rate_func=linear), run_time=rest)

    # -------------------------------------------------------------- kinds
    def bars(self, colors):
        items = SPEC["items"][:6]
        vmax = max(abs(i["value"]) for i in items) or 1.0
        n, base, area_h, bw = len(items), -2.6, 7.2, min(1.25, 7.4 / len(items) * 0.72)
        xs = [(-3.7 + 7.4 * (k + 0.5) / n) for k in range(n)]
        bars, vals, labs = VGroup(), VGroup(), VGroup()
        for it, x, c in zip(items, xs, colors):
            h = max(0.12, area_h * abs(it["value"]) / vmax)
            b = Rectangle(width=bw, height=h, fill_color=c, fill_opacity=1, stroke_width=0).move_to([x, base + h / 2, 0])
            bars.add(b)
            vals.add(T(fmt(it["value"], SPEC.get("unit", "")), 40, INK, bw * 1.6).move_to([x, base + h + 0.45, 0]))
            labs.add(T(it["label"], 34, INK, bw * 1.7).move_to([x, base - 0.5, 0]))
        self.play(LaggedStart(*[GrowFromEdge(b, DOWN) for b in bars], lag_ratio=0.18), run_time=min(2.2, DUR * 0.4))
        self.play(FadeIn(labs, shift=UP * 0.2), LaggedStart(*[FadeIn(v, scale=0.6) for v in vals], lag_ratio=0.15), run_time=0.9)

    def k_bar_chart(self):
        self.bars([ACC, ACC2, "#a3e635", "#f472b6", "#facc15", "#60a5fa"])

    def k_compare(self):
        self.bars([ACC, ACC2])
        self.play(FadeIn(T("VS", 60, INK).move_to([0, 3.4, 0]), scale=0.4), run_time=0.5)

    def k_line_chart(self):
        items = SPEC["items"][:8]
        vs = [i["value"] for i in items]
        lo, hi = min(vs), max(vs)
        span = (hi - lo) or 1.0
        n = len(items)
        pts = [[-3.5 + 7.0 * k / max(1, n - 1), -2.2 + 7.0 * (v - lo) / span, 0] for k, v in enumerate(vs)]
        line = VMobject(stroke_color=ACC, stroke_width=9)
        line.set_points_as_corners(pts)
        dots = VGroup(*[Dot(p, radius=0.14, color=ACC2) for p in pts])
        self.play(Create(line), run_time=min(2.4, DUR * 0.45), rate_func=linear)
        self.play(LaggedStart(*[FadeIn(d, scale=0.4) for d in dots], lag_ratio=0.12), run_time=0.9)
        keep = sorted({0, n - 1, n // 2})
        labels = VGroup(*[T(items[k]["label"], 30, INK, 2.6).move_to([pts[k][0], -3.1, 0]) for k in keep])
        last = T(fmt(vs[-1], SPEC.get("unit", "")), 46, ACC2, 3.0).next_to(dots[-1], UP, buff=0.3)
        self.play(FadeIn(labels), FadeIn(last, scale=0.6), run_time=0.7)

    def k_counter(self):
        num = float(SPEC.get("number") or 0)
        tr = ValueTracker(0)
        unit = SPEC.get("unit", "")
        big = always_redraw(lambda: T(fmt(tr.get_value(), unit), 130, ACC, 8.0).move_to([0, 1.4, 0]))
        self.add(big)
        self.play(tr.animate.set_value(num), run_time=min(2.6, DUR * 0.55), rate_func=smooth)
        self.play(Flash(big, color=ACC2, flash_radius=2.2, line_length=0.5), run_time=0.7)

    def k_steps(self):
        steps = SPEC["steps"][:5]
        gap = 1.9
        top = 3.6
        rows = []
        for k, s in enumerate(steps):
            y = top - k * gap
            dot = VGroup(Circle(radius=0.5, color=ACC, fill_color=ACC, fill_opacity=1, stroke_width=0), T(str(k + 1), 40, BG, 0.6)).move_to([-3.4, y, 0])
            txt = T(s, 40, INK, 6.4).move_to([0.5 + (0 if False else 0), y, 0])
            txt.align_to([-2.6, y, 0], LEFT)
            rows.append(VGroup(dot, txt))
        for r in rows:
            self.play(FadeIn(r, shift=RIGHT * 0.5), run_time=min(0.8, DUR * 0.12))
            self.wait(min(0.4, DUR * 0.05))

    def k_formula(self):
        box = RoundedRectangle(corner_radius=0.4, width=8.2, height=3.4, stroke_color=ACC, stroke_width=6, fill_color=BG, fill_opacity=0.0).move_to([0, 1.8, 0])
        f = T(SPEC.get("text") or SPEC.get("title") or "", 72, INK, 7.4).move_to(box)
        self.play(Create(box), run_time=0.8)
        self.play(Write(f), run_time=min(2.0, DUR * 0.4))

    def k_title(self):
        main = T(SPEC.get("title") or SPEC.get("text") or "", 78, INK, 8.0).move_to([0, 2.4, 0])
        bar = Line([-3.2, 1.2, 0], [3.2, 1.2, 0], color=ACC, stroke_width=10)
        self.play(Write(main), run_time=min(1.4, DUR * 0.3))
        self.play(Create(bar), run_time=0.6)
        sub = SPEC.get("text") if SPEC.get("title") else ""
        if sub:
            self.play(FadeIn(T(sub, 42, ACC2, 8.0).move_to([0, -0.2, 0]), shift=UP * 0.3), run_time=0.7)

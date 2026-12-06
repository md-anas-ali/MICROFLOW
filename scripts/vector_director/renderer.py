#!/usr/bin/python3
"""One-shot scene renderer: scene JSON/env -> /tmp/scene_<idx>_anim.mp4

ON-DEMAND ONLY. This process renders exactly one scene, deletes its scratch
directory, and exits (RAM returns to the OS). It never forks a daemon, never
opens a browser, and never listens on a port.

Usage
  python3 /app/scripts/vector_director/renderer.py --idx 2 --total 7 \
      --scene-json scene.json [--audio /tmp/scene_2.mp3] [--duration 6.8] \
      [--out /tmp/scene_2_anim.mp4] [--thumb /tmp/scene_2.jpg]

Scene input (first found wins):
  --scene-json FILE|-      a scene object, or {"scenes":[...]} (then --idx picks)
  env SCENE_JSON           same, inline JSON
  env PAYLOAD_JSON         GitHub Actions payload ({"scenes":[...]})
  env SCENE_TEXT [SCENE_KEYWORDS=a,b] [SCENE_VISUAL]   legacy minimal form

Scene keys (all optional but one of caption/text/voice):
  caption|text|voice  Bangla text; *word* marks neon keywords
  keywords [..]       words to highlight        title   big headline (Hind Siliguri)
  visual              shark|satellite|anchor|volcano|wind_turbine|solar_panel|heart|
                      microscope|server|tower|line_chart|pie_chart|character
                      (auto-picked from keywords/text when absent)
  chart {values,..}   data for line_chart / pie_chart
  emotion             character: happy|surprised|sad|thinking
  theme               dark|light     particles  dust|confetti|none
  duration | audio    seconds, or an audio file whose length is probed

Env flags
  MICROFLOW_ANIM=1            0 => exit 0 immediately, writes nothing
  MICROFLOW_HD=1              1 => 1080x1920, 0 => 720x1280 (less CPU/RAM)
  MICROFLOW_SCENE_COUNT=7     fallback duration per scene =
  MICROFLOW_TARGET_SECONDS=48   TARGET_SECONDS / SCENE_COUNT
  MICROFLOW_FPS=30  MICROFLOW_FFMPEG_THREADS=2  MICROFLOW_FFMPEG=ffmpeg

Exit codes: 0 ok (or disabled), 2 bad input, 5 render failure.
"""
from __future__ import annotations

import argparse
import glob
import gc
import json
import math
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

# works both as `python3 /app/scripts/vector_director/renderer.py` and as a module
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from vector_director import captions, illustrators, svg_engine as S  # noqa: E402

LOGO = "vector_director"


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def env_flag(name, default=True):
    v = os.environ.get(name)
    return default if v is None else v.strip().lower() not in ("0", "false", "no", "off", "")


# --------------------------------------------------------------- inputs ----
def load_scene(args):
    raw = None
    if args.scene_json:
        raw = sys.stdin.read() if args.scene_json == "-" else open(args.scene_json, encoding="utf-8").read()
    elif os.environ.get("SCENE_JSON"):
        raw = os.environ["SCENE_JSON"]
    elif os.environ.get("PAYLOAD_JSON"):
        raw = os.environ["PAYLOAD_JSON"]
    if raw is not None:
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError as e:
            raise SystemExit(_bad("invalid scene JSON: %s" % e))
        if isinstance(obj, list):
            obj = {"scenes": obj}
        if "scenes" in obj:
            sc = obj["scenes"]
            if not (0 <= args.idx < len(sc)):
                raise SystemExit(_bad("--idx %d out of range (%d scenes)" % (args.idx, len(sc))))
            args.total = args.total or len(sc)
            return sc[args.idx]
        return obj
    if os.environ.get("SCENE_TEXT"):
        kw = [k for k in os.environ.get("SCENE_KEYWORDS", "").split(",") if k.strip()]
        return {"text": os.environ["SCENE_TEXT"], "keywords": kw, "visual": os.environ.get("SCENE_VISUAL", "")}
    raise SystemExit(_bad("no scene input (use --scene-json, SCENE_JSON, PAYLOAD_JSON or SCENE_TEXT)"))


def _bad(msg):
    log("%s: ERROR: %s" % (LOGO, msg))
    return 2


def probe_duration(path):
    try:
        r = subprocess.run(
            [os.environ.get("MICROFLOW_FFPROBE", "ffprobe"), "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", path], capture_output=True, text=True, timeout=20)
        return float(r.stdout.strip())
    except Exception:
        return None


def resolve_duration(scene, args):
    if args.duration:
        return args.duration
    if scene.get("duration"):
        return float(scene["duration"])
    for cand in (args.audio, scene.get("audio"), *(f"/tmp/scene_{args.idx}.{e}" for e in ("mp3", "wav", "m4a"))):
        if cand and os.path.exists(cand):
            d = probe_duration(cand)
            if d:
                return max(1.5, d)
    tgt = env_int("MICROFLOW_TARGET_SECONDS", 48)
    cnt = max(1, env_int("MICROFLOW_SCENE_COUNT", 7))
    return tgt / cnt


# --------------------------------------------------------------- render ----
def render_scene(scene, idx=0, total=7, out=None, audio=None, duration=None, thumb=None,
                 hd=None, fps=None, scratch_root=None):
    """Render one scene to `out` (mp4, H.264, yuv420p). Returns a result dict.
    All scratch data lives in one temp dir that is removed before returning,
    even on error. Output is written atomically (never a half-written mp4)."""
    hd = env_flag("MICROFLOW_HD", True) if hd is None else hd
    fps = fps or env_int("MICROFLOW_FPS", 30)
    W, H = (1080, 1920) if hd else (720, 1280)
    out = out or f"/tmp/scene_{idx}_anim.mp4"
    dur = max(1.0, min(45.0, duration or 6.0))
    frames = max(2, int(round(dur * fps)))

    th = S.theme(scene.get("theme"), scene.get("palette"))
    name = illustrators.pick(scene, idx)
    draw = illustrators.ILLUSTRATORS[name]
    text = scene.get("caption") or scene.get("text") or scene.get("voice") or ""
    kws = scene.get("keywords") or []

    scratch = tempfile.mkdtemp(prefix="mf_vec_", dir=scratch_root or None)
    proc = None
    t0 = time.time()
    try:
        # ---- static layers: built ONCE, reused by every frame -------------
        defs, bg_body = S.background_svg(th, idx, total)
        bg = S.rasterize(S.svg_doc(bg_body, defs, out_w=W, out_h=H), W, H)
        k = W / S.CANVAS_W
        cap = None
        if text.strip():
            fs = 64
            for _ in range(3):      # long Bangla lines: shrink the font until the caption box fits above the screen edge
                cap = captions.render_caption(text, kws, width=int(952 * k), font_size=int(fs * k))
                if cap.height <= int(440 * k):
                    break
                fs = int(fs * 0.84)
        title = captions.render_title(scene["title"], width=int(952 * k), font_size=int(84 * k)) if scene.get("title") else None
        cap_y = int(1440 * k)
        badge = captions.render_badge(str(scene.get("badge") or "জানেন কি?"), int(34 * k), th["accent2"])
        cards = [c for c in (scene.get("cards") or []) if isinstance(c, dict)]
        explicit_visual = bool(scene.get("visual") or scene.get("illustration") or name == "studio")
        show_art = explicit_visual or not cards
        card_top = 900 if (cards and show_art) else 340
        cards = cards[: max(1, int((1340 - card_top) // 258))]
        card_cache = {}
        particle_kind = str(scene.get("particles", "dust")).lower()
        seed = int(scene.get("seed", idx * 101 + 7))

        # ---- ffmpeg raw-video pipe -----------------------------------------
        part = os.path.join(scratch, "out.mp4")
        cmd = [os.environ.get("MICROFLOW_FFMPEG", "ffmpeg"), "-y", "-loglevel", "error",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-"]
        if audio and os.path.exists(audio):
            cmd += ["-i", audio]
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                "-threads", str(env_int("MICROFLOW_FFMPEG_THREADS", 2)), "-movflags", "+faststart"]
        if audio and os.path.exists(audio):
            cmd += ["-c:a", "aac", "-b:a", "128k", "-shortest"]
        cmd += [part]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)

        thumb_at = int(frames * 0.6)
        for n in range(frames):
            t, p = n / fps, n / (frames - 1)
            # camera: gentle push-in; illustration pops in with overshoot
            cam = str(scene.get("camera") or "push_in")
            ep = S.ease_in_out_cubic(p)
            zoom = {"push_in": 1.0 + 0.06 * ep, "pull_out": 1.06 - 0.06 * ep, "static": 1.0}.get(cam, 1.0 + 0.03 * ep)
            pan = {"pan_left": -40 * ep, "pan_right": 40 * ep}.get(cam, 0.0)
            pop = S.ease_out_back(min(1.0, t / 0.7))
            body = ""
            if particle_kind not in ("none", "off", "0"):
                body += illustrators.particles(t, S.CANVAS_W, S.CANVAS_H, 34, seed, th["neon"], particle_kind)
            if show_art:
                cy, sc = (600, 1.25) if cards else (830, 2.0)
                body += S.place(draw(t, p, scene), 540 + pan, cy + 6 * math.sin(t * 1.3), sc * zoom * max(0.01, pop),
                                opacity=S.clamp01(t / 0.3))
            layer = S.rasterize(S.svg_doc(body, "", out_w=W, out_h=H), W, H)
            frame = bg.copy()
            frame.alpha_composite(layer)
            del layer
            frame.alpha_composite(badge, (int(64 * k), int(84 * k)))
            for ci, c in enumerate(cards):
                start = ci * 0.22
                if p < start:
                    continue
                ak = S.ease_out_cubic((p - start) / 0.08)
                fr = round(S.ease_out_cubic((p - start - 0.1) / 0.25) * 25) / 25 if c.get("meter") is not None else 1.0
                key = (ci, fr)
                if key not in card_cache:
                    card_cache[key] = captions.render_card(c.get("title"), c.get("value"), c.get("color"),
                                                           c.get("meter"), fr, int(952 * k), k)
                ck, dy = captions.fade_slide(card_cache[key], ak)
                frame.alpha_composite(ck, (int(64 * k), int((card_top + ci * 258) * k) + dy))
            if title is not None:
                tk, dy = captions.fade_slide(title, S.ease_out_cubic(t / 0.5))
                frame.alpha_composite(tk, (int(54 * k), int(170 * k) + dy))
            if cap is not None:
                ck, dy = captions.fade_slide(cap, S.ease_out_cubic((t - 0.25) / 0.4))
                frame.alpha_composite(ck, (int(64 * k), cap_y + dy))
            rgb = frame.convert("RGB")
            if thumb and n == thumb_at:
                rgb.save(thumb, "JPEG", quality=90)
            proc.stdin.write(rgb.tobytes())
            del frame, rgb
            if n % 60 == 59:
                gc.collect()
        proc.stdin.close()
        if proc.wait() != 0:
            raise RuntimeError("ffmpeg exited with %s" % proc.returncode)
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        tmp_dst = out + ".part"
        shutil.move(part, tmp_dst)          # may cross filesystems
        os.replace(tmp_dst, out)            # atomic publish
        return {"ok": True, "out": out, "idx": idx, "visual": name, "frames": frames,
                "fps": fps, "size": f"{W}x{H}", "seconds": round(time.time() - t0, 1)}
    finally:
        if proc is not None and proc.poll() is None:
            try:
                proc.stdin.close()
            except Exception:
                pass
            proc.kill()
            proc.wait()
        shutil.rmtree(scratch, ignore_errors=True)   # scratch gone on success AND failure
        gc.collect()


def sweep_stale(max_age_s=3600):
    """Remove scratch dirs orphaned by a hard-killed earlier run."""
    now = time.time()
    for d in glob.glob(os.path.join(tempfile.gettempdir(), "mf_vec_*")):
        try:
            if now - os.path.getmtime(d) > max_age_s:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--idx", type=int, default=int(os.environ.get("MICROFLOW_SCENE_IDX", os.environ.get("SCENE_IDX", 0))))
    ap.add_argument("--total", type=int, default=0)
    ap.add_argument("--scene-json")
    ap.add_argument("--audio")
    ap.add_argument("--duration", type=float)
    ap.add_argument("--out")
    ap.add_argument("--thumb")
    ap.add_argument("--selftest", action="store_true", help="render a 1s demo scene and exit")
    args = ap.parse_args(argv)

    if not env_flag("MICROFLOW_ANIM", True):
        print(json.dumps({"ok": True, "skipped": "MICROFLOW_ANIM=0"}))
        return 0
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))   # let `finally` clean up
    sweep_stale()
    if args.selftest:
        # strict: every dependency the real pipeline needs must be present
        from PIL import features
        missing = [n for n, fn in captions.FONT_FILES.items()
                   if not os.path.exists(os.path.join(captions.FONT_DIR, fn))]
        if missing or not features.check("raqm"):
            log("%s: selftest FAILED: missing fonts=%s raqm=%s" % (LOGO, missing, features.check("raqm")))
            return 5
        scene, args.duration = {"text": "পরীক্ষা: *ক্ষমতা* ও জ্ঞান", "visual": "shark"}, 1.0
        args.out = args.out or "/tmp/vector_selftest.mp4"
    else:
        scene = load_scene(args)
    total = args.total or env_int("MICROFLOW_SCENE_COUNT", 7)
    dur = resolve_duration(scene, args)
    try:
        res = render_scene(scene, args.idx, total, args.out, args.audio, dur, args.thumb)
    except SystemExit:
        raise
    except Exception as e:
        log("%s: render failed: %r" % (LOGO, e))
        return 5
    print(json.dumps(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())

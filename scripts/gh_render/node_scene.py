#!/usr/bin/env python3
"""node_scene.py — GitHub Actions scene renderer.

Primary:  video_engine/render_cli.mjs (Remotion)
Fallback: scripts/vector_director/ (Pillow, noise-free)
Exit 0 on success, 1 on total failure.
"""
import argparse, os, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

def parse():
    p = argparse.ArgumentParser()
    p.add_argument("--input",  required=True)
    p.add_argument("--output", required=True)
    p.add_argument("--audio",  default=None)
    p.add_argument("--engine", default=os.environ.get("NODE_SCENE_ENGINE", "auto"),
                   choices=["auto", "remotion", "pillow"])
    return p.parse_args()

def try_remotion(inp, out, audio):
    engine_dir = ROOT / "video_engine"
    cli = engine_dir / "render_cli.mjs"
    if not cli.exists():
        print(f"[node_scene] remotion: cli missing at {cli}")
        return False
    if not (engine_dir / "node_modules").exists():
        print("[node_scene] remotion: node_modules missing — run npm install")
        return False
    cmd = ["node", str(cli), "--payload", inp, "--out", out, "--quality", "production"]
    if audio and os.path.exists(audio):
        cmd += ["--audio", audio]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=1500, cwd=str(engine_dir))
        ok = r.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 0
        if ok:
            print("[node_scene] remotion: OK")
            return True
        print(f"[node_scene] remotion: FAIL rc={r.returncode} tail={r.stderr[-400:]}")
    except subprocess.TimeoutExpired:
        print("[node_scene] remotion: TIMEOUT")
    except Exception as e:
        print(f"[node_scene] remotion: EXCEPTION {e}")
    return False

def try_pillow(inp, out, audio):
    try:
        sys.path.insert(0, str(ROOT))
        from scripts.vector_director.render_scene import render_scene
        from scripts.vector_director.make_clip import make_clip
    except Exception as e:
        print(f"[node_scene] pillow: import failed {e}")
        return False
    tmp = out + ".pillow.mp4"
    try:
        # Try several known signatures gracefully
        for call in (
            lambda: render_scene(inp, tmp, audio=audio),
            lambda: render_scene(inp, tmp),
            lambda: render_scene(payload=inp, output=tmp, audio=audio),
        ):
            try:
                res = call()
                break
            except TypeError:
                continue
        else:
            print("[node_scene] pillow: no compatible render_scene signature")
            return False
        src = res if isinstance(res, str) and os.path.exists(res) else tmp
        if not os.path.exists(src):
            print("[node_scene] pillow: render produced no file")
            return False
        try:
            make_clip(src, out, audio=audio)
        except TypeError:
            make_clip(src, out)
        if os.path.exists(out) and os.path.getsize(out) > 0:
            print("[node_scene] pillow: OK")
            return True
        print("[node_scene] pillow: make_clip produced no file")
        return False
    except Exception as e:
        print(f"[node_scene] pillow: EXCEPTION {e}")
        return False

def main():
    a = parse()
    if not os.path.exists(a.input):
        print(f"[node_scene] input missing: {a.input}")
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(a.output)) or ".", exist_ok=True)

    if a.engine in ("auto", "remotion") and try_remotion(a.input, a.output, a.audio):
        return 0
    if a.engine in ("auto", "pillow") and try_pillow(a.input, a.output, a.audio):
        return 0
    print("[node_scene] ALL ENGINES FAILED")
    return 1

if __name__ == "__main__":
    sys.exit(main())

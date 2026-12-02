#!/usr/bin/env python3
import argparse, os, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

def parse():
    p = argparse.ArgumentParser()
    p.add_argument("--payload", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--audio", default=None)
    return p.parse_args()

def try_remotion(payload, out, audio):
    cli = ROOT / "video_engine" / "render_cli.mjs"
    if not cli.exists():
        print("[node_scene] Remotion CLI missing")
        return False
    cmd = ["node", str(cli), "--payload", payload, "--out", out]
    if audio and os.path.exists(audio):
        cmd += ["--audio", audio]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=1500, cwd=str(ROOT / "video_engine"))
        if r.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 0:
            print("[node_scene] Remotion OK")
            return True
        print(f"[node_scene] Remotion FAIL: {r.stderr[-300:]}")
    except Exception as e:
        print(f"[node_scene] Remotion EXCEPTION: {e}")
    return False

def try_pillow(payload, out, audio):
    try:
        sys.path.insert(0, str(ROOT))
        from scripts.vector_director.render_scene import render_scene
        from scripts.vector_director.make_clip import make_clip
    except ImportError as e:
        print(f"[node_scene] Pillow import failed: {e}")
        return False
    try:
        tmp = out + ".pillow.mp4"
        render_scene(payload, tmp, audio=audio)
        if not os.path.exists(tmp):
            print("[node_scene] Pillow render produced no file")
            return False
        make_clip(tmp, out, audio=audio)
        if os.path.exists(out) and os.path.getsize(out) > 0:
            print("[node_scene] Pillow OK")
            return True
    except Exception as e:
        print(f"[node_scene] Pillow EXCEPTION: {e}")
    return False

def main():
    a = parse()
    if not os.path.exists(a.payload):
        print(f"Payload not found: {a.payload}")
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    if try_remotion(a.payload, a.out, a.audio):
        return 0
    if try_pillow(a.payload, a.out, a.audio):
        return 0
    print("ALL ENGINES FAILED")
    return 1

if __name__ == "__main__":
    sys.exit(main())

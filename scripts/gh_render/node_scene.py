#!/usr/bin/env python3
import argparse, os, subprocess, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
p = argparse.ArgumentParser()
p.add_argument("--payload", required=True)
p.add_argument("--out", required=True)
a = p.parse_args()
os.makedirs(os.path.dirname(a.out), exist_ok=True)
cli = ROOT / "video_engine" / "render_cli.mjs"
if cli.exists():
    print("Trying Remotion...")
    r = subprocess.run(["node", str(cli), "--payload", a.payload, "--out", a.out], cwd=str(ROOT/"video_engine"))
    if r.returncode == 0 and os.path.exists(a.out):
        print("REMOTION_OK"); sys.exit(0)
print("Falling back to Pillow...")
# Placeholder for Pillow fallback
print("ALL_FAILED"); sys.exit(1)

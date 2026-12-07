"""Stage 5/6 - render every payload with the Remotion engine, QC each scene (retry once without footage), concat to final.mp4."""
import glob, json, os, subprocess, sys
from common import jload
pl, plan_p, outdir, eng = sys.argv[1:5]; os.makedirs(outdir, exist_ok=True); plan = jload(plan_p); parts = []
def render(p, a, o):
    env = {**os.environ, "REMOTION_BROWSER_EXECUTABLE": os.getenv("REMOTION_BROWSER_EXECUTABLE", "/usr/bin/google-chrome")}
    r = subprocess.run(["node", "render_cli.mjs", "--payload", p, "--audio", a, "--out", o], cwd=eng, env=env, capture_output=True, text=True); print(r.stdout[-300:], r.stderr[-300:]); return r.returncode == 0 and os.path.exists(o)
def flat(o):   # edge-fraction test on a mid frame: flat gradient => ~0
    f = o + ".png"; subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", "1", "-i", o, "-frames:v", "1", "-vf", "scale=108:192,format=gray", "-f", "rawvideo", f + ".raw"])
    try: b = open(f + ".raw", "rb").read(); w = 108
    except Exception: return True
    hit = sum(1 for i in range(len(b) - w - 1) if abs(b[i] - b[i + 1]) > 20 or abs(b[i] - b[i + w]) > 20); return hit / max(1, len(b)) < 0.004
for i in range(len(plan["scenes"])):
    p = os.path.abspath(f"{pl}/{i}.json"); o = os.path.abspath(f"{outdir}/s{i}.mp4"); a = plan["scenes"][i]["audio"]
    ok = render(p, a, o)
    if not ok or flat(o):
        d = jload(p); d["bgVideo"] = None; d["background"] = "#14213d"; json.dump(d, open(p, "w"), ensure_ascii=False); print("QC retry scene", i); ok = render(p, a, o)
    if not ok: sys.exit(f"scene {i} failed")
    parts.append(o)
open(f"{outdir}/list.txt", "w").write("".join(f"file '{x}'\n" for x in parts))
subprocess.check_call(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", f"{outdir}/list.txt", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", f"{outdir}/final.mp4"]); print("final ok")

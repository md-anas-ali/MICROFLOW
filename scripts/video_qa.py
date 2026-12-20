#!/usr/bin/env python3
"""Rendered video gate: exit 1 and print what is wrong."""
import argparse, colorsys, glob, json, os, re, subprocess, sys, tempfile

V, META = "output/final.mp4", "output/video_meta.json"


def run(*cmd):
    r = subprocess.run(cmd, capture_output=True, text=True, errors="ignore")
    return r.stdout + r.stderr


def clarity_meta(m):
    """Every scene must say what is shown and which labels are drawn (mf-clarity skill)."""
    bad = []
    sc = m.get("scenes") or []
    no_shows = [i + 1 for i, s in enumerate(sc) if not (isinstance(s.get("shows"), list) and s["shows"])]
    if no_shows:
        bad.append("scenes %s have no \"shows\" list (objects on screen)" % no_shows[:8])
    labelled = [s for s in sc if isinstance(s.get("labels"), list) and len([x for x in s["labels"] if str(x).strip()]) >= 2]
    if sc and len(labelled) < max(1, int(len(sc) * 0.7)):
        bad.append("at least 70%% of scenes need 2+ \"labels\" (name every important object); only %d of %d have" % (len(labelled), len(sc)))
    long_l = [x for s in sc for x in (s.get("labels") or []) if len(str(x).split()) > 5]
    if long_l:
        bad.append("labels must be 1-5 words, too long: %r" % long_l[0])
    too_many = [i + 1 for i, s in enumerate(sc) if len(s.get("shows") or []) > 6]
    if too_many:
        bad.append("scenes %s show more than 6 objects: split them, one idea per scene" % too_many[:8])
    return bad


def clarity_frames(path):
    """Look at sample frames: empty picture, washed-out look, too many colours at once."""
    try:
        import numpy as np
        from PIL import Image
    except ImportError:
        return []
    tmp = tempfile.mkdtemp(prefix="qa_frames_")
    run("ffmpeg", "-v", "error", "-i", path, "-an", "-vf", "fps=1/3,scale=270:480", os.path.join(tmp, "f_%03d.png"))
    files = sorted(glob.glob(os.path.join(tmp, "f_*.png")))
    empty, flat, busy = [], [], []
    for i, f in enumerate(files):
        im = Image.open(f).convert("RGB")
        a = np.asarray(im, dtype=np.float32)
        stage = a[62:312, 22:248]                        # main picture zone (y 250-1250, x 90-990 at 1080x1920)
        if stage.mean(axis=2).std() < 5:
            empty.append(i * 3)
        if a.mean(axis=2).std() < 18:
            flat.append(i * 3)
        hsv = np.array([colorsys.rgb_to_hsv(*(p / 255)) for p in stage.reshape(-1, 3)[::7]])
        vivid = hsv[(hsv[:, 1] > 0.35) & (hsv[:, 2] > 0.35)]
        if len(vivid) > 200:
            hist, _ = np.histogram(vivid[:, 0], bins=12, range=(0, 1))
            if (hist / len(vivid) > 0.06).sum() >= 9:
                busy.append(i * 3)
    bad = []
    if len(empty) >= 2:
        bad.append("picture zone is empty/plain around %s s: show the objects, not just text" % empty[:5])
    if len(flat) >= 2:
        bad.append("frames look washed out / no contrast around %s s: use a clearer palette" % flat[:5])
    if len(busy) >= 3:
        bad.append("too many different colours at once around %s s: use max 5 colours, colour = meaning" % busy[:5])
    return bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenes", default="7")
    ap.add_argument("--language", default="bn")
    ap.add_argument("--mode", default="auto")
    ap.add_argument("--smoke", action="store_true", help="smoke-test limits (2 short scenes) instead of the 35-100 s production limits")
    a = ap.parse_args()
    need = int(a.scenes) if a.scenes.isdigit() else 7
    bad = []
    if not os.path.isfile(V):
        print("QA FAIL: output/final.mp4 is missing")
        return 1
    try:
        m = json.load(open(META, encoding="utf-8"))
        engine = m.get("pipeline") == "3d-open"             # written by engine/pipeline.py (scene key "text"), not by the legacy agent flow ("voice")
        voices = [str(s.get("voice") or s.get("text") or "").strip() for s in m["scenes"]]
        if not m.get("title"):
            bad.append("video_meta.json: title is empty")
        if len(voices) < need or not all(voices):
            bad.append("need at least %d scenes, each with voice text" % need)
        text = " ".join(voices)
        if not engine:                                      # shows/labels are authored by the legacy render.py flow; the engine draws its own callouts
            bad += clarity_meta(m)
        mode = m.get("mode")
        if mode not in ("2d", "2.5d", "3d"):
            bad.append("video_meta.json: mode must be 2d, 2.5d or 3d")
        elif a.mode in ("2d", "2.5d", "3d") and mode != a.mode:
            bad.append("requested mode is %s but video is %s" % (a.mode, mode))
        if mode == "3d" and not engine:
            code = open("work/render.py", encoding="utf-8").read() if os.path.isfile("work/render.py") else ""
            if "bpy" not in code and "toon3d" not in code:
                bad.append("3d mode must be rendered with Blender")
        if len(text.split()) < (8 if a.smoke else 80):
            bad.append("narration too short to explain (%d words, need 100-150)" % len(text.split()))
        if a.language == "bn" and len(re.findall(r"[\u0980-\u09FF]", text)) < len(text) * 0.5:
            bad.append("narration is not mainly Bangla")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        bad.append("video_meta.json invalid: %s" % type(e).__name__)

    info = run("ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height:format=duration", "-of", "json", V)
    try:
        j = json.loads(info)
        codecs = {s["codec_name"]: s for s in j["streams"]}
        dur = float(j["format"]["duration"])
        if "h264" not in codecs or "aac" not in codecs:
            bad.append("needs h264 video and aac audio")
        elif (codecs["h264"]["width"], codecs["h264"]["height"]) != (1080, 1920):
            bad.append("resolution must be 1080x1920")
        lo, hi = (4, 100) if a.smoke else (35, 100)
        if not lo <= dur <= hi:
            bad.append("duration %.0fs, must be %d-%ds" % (dur, lo, hi))
    except (ValueError, KeyError):
        bad.append("ffprobe cannot read final.mp4")

    if os.path.isfile(V):
        bad += clarity_frames(V)

    vol = re.search(r"mean_volume: (-?[\d.]+) dB", run("ffmpeg", "-nostats", "-i", V, "-vn", "-af", "volumedetect", "-f", "null", "-"))
    if not vol or float(vol.group(1)) < -35:
        bad.append("audio is missing or almost silent")
    quiet = [float(x) for x in re.findall(r"silence_duration: ([\d.]+)",
             run("ffmpeg", "-nostats", "-i", V, "-vn", "-af", "silencedetect=n=-40dB:d=4", "-f", "null", "-"))]
    if quiet:
        bad.append("narration has a silent gap of %.0fs" % max(quiet))
    frozen = [float(x) for x in re.findall(r"freeze_duration: ([\d.]+)",
              run("ffmpeg", "-nostats", "-i", V, "-an", "-vf", "freezedetect=n=-60dB:d=3", "-f", "null", "-"))]
    if frozen:
        bad.append("picture stays still for %.0fs: add real motion" % max(frozen))
    if "black_start" in run("ffmpeg", "-nostats", "-i", V, "-an", "-vf", "blackdetect=d=0.5", "-f", "null", "-"):
        bad.append("video has a black/blank part")

    try:                                                    # engine output: Stage 6 sidecars must exist unless captions are switched off
        m2 = json.load(open(META, encoding="utf-8"))
        if m2.get("pipeline") == "3d-open" and os.environ.get("CAPTION_BACKEND", "auto").lower() != "off":
            for f in ("captions.srt", "captions.ass"):
                fp = os.path.join(os.path.dirname(META) or ".", f)
                if not os.path.isfile(fp) or os.path.getsize(fp) < 20:
                    bad.append("%s is missing or empty (Stage 6 captions)" % f)
    except (OSError, ValueError):
        pass

    for p in bad:
        print("QA FAIL: " + p)
    if not bad:
        print("QA PASSED")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

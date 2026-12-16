#!/usr/bin/env python3
"""Rendered video gate: exit 1 and print what is wrong."""
import argparse, json, os, re, subprocess, sys

V, META = "output/final.mp4", "output/video_meta.json"


def run(*cmd):
    r = subprocess.run(cmd, capture_output=True, text=True, errors="ignore")
    return r.stdout + r.stderr


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenes", default="7")
    ap.add_argument("--language", default="bn")
    ap.add_argument("--mode", default="auto")
    a = ap.parse_args()
    need = int(a.scenes) if a.scenes.isdigit() else 7
    bad = []
    if not os.path.isfile(V):
        print("QA FAIL: output/final.mp4 is missing")
        return 1
    try:
        m = json.load(open(META, encoding="utf-8"))
        voices = [str(s.get("voice", "")).strip() for s in m["scenes"]]
        if not m.get("title"):
            bad.append("video_meta.json: title is empty")
        if len(voices) < need or not all(voices):
            bad.append("need at least %d scenes, each with voice text" % need)
        text = " ".join(voices)
        mode = m.get("mode")
        if mode not in ("2d", "2.5d", "3d"):
            bad.append("video_meta.json: mode must be 2d, 2.5d or 3d")
        elif a.mode in ("2d", "2.5d", "3d") and mode != a.mode:
            bad.append("requested mode is %s but video is %s" % (a.mode, mode))
        if mode == "3d":
            code = open("work/render.py", encoding="utf-8").read() if os.path.isfile("work/render.py") else ""
            if "bpy" not in code and "toon3d" not in code:
                bad.append("3d mode must be rendered with Blender")
        if len(text.split()) < 80:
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
        if not 35 <= dur <= 100:
            bad.append("duration %.0fs, must be 35-100s" % dur)
    except (ValueError, KeyError):
        bad.append("ffprobe cannot read final.mp4")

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

    for p in bad:
        print("QA FAIL: " + p)
    if not bad:
        print("QA PASSED")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

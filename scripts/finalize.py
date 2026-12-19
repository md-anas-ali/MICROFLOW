#!/usr/bin/env python3
"""Deterministic clean-up that runs BEFORE the QA gate, so weak-model slips don't fail the job.

 - video_meta.json: fixes "mode" (auto/Mode/blank -> 2d | 2.5d | 3d) and "style", string/array types
 - final.mp4: re-encodes to H.264 yuv420p 1080x1920 30fps + AAC when the codecs/size are wrong,
   and loudness-normalises (-14 LUFS) when the audio exists but is too quiet
Never invents content: it only repairs format. Content problems (too few words, still picture)
are left for the QA gate and the retry prompt.
"""
import json, os, re, shutil, subprocess, sys

V, META, RENDER = "output/final.mp4", "output/video_meta.json", "work/render.py"


def run(*cmd):
    r = subprocess.run(cmd, capture_output=True, text=True, errors="ignore")
    return r.returncode, r.stdout + r.stderr


def fix_meta():
    if not os.path.isfile(META):
        return
    try:
        m = json.load(open(META, encoding="utf-8"))
    except ValueError:
        print("finalize: video_meta.json is not valid JSON, left as is")
        return
    if not isinstance(m, dict):
        return
    changed = False
    raw = str(m.get("mode", "")).lower().replace(" ", "").replace("_", "").replace("-", "")
    mode = {"2d": "2d", "25d": "2.5d", "2.5d": "2.5d", "3d": "3d"}.get(raw)
    if not mode and m.get("pipeline") == "3d-open":
        mode = "3d"
    if not mode:
        code = open(RENDER, encoding="utf-8", errors="ignore").read() if os.path.isfile(RENDER) else ""
        mode = "3d" if ("bpy" in code or "toon3d" in code) else ("2.5d" if "parallax" in code.lower() else "2d")
    if m.get("mode") != mode:
        m["mode"] = mode
        changed = True
    if not str(m.get("style", "")).strip() or str(m.get("style")).lower() == "auto":
        m["style"] = "flat"
        changed = True
    if isinstance(m.get("tags"), str):
        m["tags"] = [t.strip() for t in re.split(r"[,#\n]", m["tags"]) if t.strip()]
        changed = True
    if changed:
        json.dump(m, open(META, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        print("finalize: video_meta.json repaired (mode=%s)" % m["mode"])


def probe():
    _, out = run("ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name,width,height,pix_fmt",
                 "-of", "json", V)
    try:
        return json.loads(out).get("streams", [])
    except ValueError:
        return None


def mean_volume():
    _, out = run("ffmpeg", "-nostats", "-i", V, "-vn", "-af", "volumedetect", "-f", "null", "-")
    m = re.search(r"mean_volume: (-?[\d.]+) dB", out)
    return float(m.group(1)) if m else None


def fix_video():
    if not os.path.isfile(V) or os.path.getsize(V) == 0:
        return
    st = probe()
    if st is None:
        print("finalize: final.mp4 unreadable, left as is")
        return
    v = next((s for s in st if s.get("codec_type") == "video"), None)
    a = next((s for s in st if s.get("codec_type") == "audio"), None)
    if not v:
        return
    vol = mean_volume() if a else None
    bad_video = v.get("codec_name") != "h264" or v.get("pix_fmt") != "yuv420p" or (v.get("width"), v.get("height")) != (1080, 1920)
    bad_audio = a is None or a.get("codec_name") != "aac"
    quiet = vol is not None and vol < -35
    if not (bad_video or bad_audio or quiet):
        return
    tmp = "output/_final_fixed.mp4"
    vf = "scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2,fps=30,format=yuv420p"
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", V]
    if a is None:
        # no audio at all: use a narration track left by the model, if any
        voices = sorted(f for f in (os.listdir("work") if os.path.isdir("work") else [])
                        if re.search(r"(voice|narration|audio).*\.(mp3|wav|m4a)$", f, re.I) and "scene" not in f.lower())
        if voices:
            cmd += ["-i", os.path.join("work", voices[0]), "-map", "0:v:0", "-map", "1:a:0"]
            print("finalize: muxing audio from work/%s" % voices[0])
        else:
            print("finalize: no audio stream and no narration file found; QA will report it")
            cmd += ["-map", "0:v:0"]
    else:
        cmd += ["-map", "0:v:0", "-map", "0:a:0"]
    cmd += ["-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]
    if a is not None or "1:a:0" in cmd:
        cmd += ["-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-ac", "2"]
    cmd += ["-movflags", "+faststart", tmp]
    code, out = run(*cmd)
    if code == 0 and os.path.isfile(tmp) and os.path.getsize(tmp) > 0:
        shutil.move(tmp, V)
        print("finalize: final.mp4 re-encoded (video_fix=%s audio_fix=%s quiet=%s)" % (bad_video, bad_audio, quiet))
    else:
        print("finalize: re-encode failed, original kept\n" + out[-400:])
        if os.path.exists(tmp):
            os.remove(tmp)


if __name__ == "__main__":
    fix_meta()
    fix_video()
    sys.exit(0)

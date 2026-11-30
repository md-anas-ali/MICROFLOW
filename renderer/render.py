"""GitHub Actions renderer (offloaded on demand via scripts/gh_render).

Same payload contract as before ({"scenes":[{voice,theme,badge,cards,...}]}),
same outputs (output/final.mp4, output/thumb.jpg) -- but drawing now goes
through scripts/vector_director (cairosvg + Pillow/RAQM + ffmpeg) instead of a
headless Chromium. Scenes are rendered strictly one at a time; each scene's
scratch data and RAM are released before the next one starts.
"""
import asyncio
import gc
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from vector_director.renderer import render_scene  # noqa: E402

import edge_tts  # noqa: E402

os.makedirs("output", exist_ok=True)
os.makedirs("work", exist_ok=True)

payload = json.loads(os.environ.get("PAYLOAD_JSON", "{}"))
scenes = payload.get("scenes", [])
if not scenes:
    raise SystemExit("payload has no scenes - nothing to render")
el_key = os.environ.get("ELEVENLABS_API_KEY", "").strip()
el_voice = os.environ.get("ELEVENLABS_VOICE_ID", "").strip()


async def synth_voice(text, out_mp3):
    clean = text.replace("*", "")
    if el_key and el_voice:
        try:
            req = urllib.request.Request(
                f"https://api.elevenlabs.io/v1/text-to-speech/{el_voice}?output_format=mp3_44100_128",
                data=json.dumps({"text": clean, "model_id": "eleven_flash_v2_5"}).encode(),
                headers={"xi-api-key": el_key, "Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=45) as resp:
                Path(out_mp3).write_bytes(resp.read())
                return
        except Exception as e:
            print("ElevenLabs fallback to Edge:", e)
    comm = edge_tts.Communicate(clean, "bn-BD-PradeepNeural", rate="+5%")
    await comm.save(out_mp3)


def get_duration(mp3_path):
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", mp3_path],
        capture_output=True, text=True,
    )
    return max(2.2, float(res.stdout.strip() or 3.0))


async def main():
    clips = []
    for i, sc in enumerate(scenes):
        mp3 = f"work/s_{i}.mp3"
        await synth_voice(sc.get("voice", ""), mp3)
        clip = f"work/clip_{i}.mp4"
        render_scene(
            sc, idx=i, total=len(scenes), out=clip, audio=mp3, duration=get_duration(mp3),
            thumb="output/thumb.jpg" if i == 0 else None,
        )
        clips.append(clip)
        Path(mp3).unlink(missing_ok=True)   # keep the runner's disk small
        gc.collect()

    with open("work/concat.txt", "w") as f:
        for c in clips:
            f.write(f"file '{Path(c).resolve()}'\n")
    subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "work/concat.txt",
                    "-c", "copy", "output/final.mp4"], check=True)


asyncio.run(main())

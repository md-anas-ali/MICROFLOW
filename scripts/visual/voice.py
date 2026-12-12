"""Stage 2 - Voice. plan.json -> scenes/N.mp3 + word timings (edge-tts WordBoundary) written back to plan.json."""
import asyncio, os, sys, subprocess
from common import jload, jsave
import edge_tts
async def one(text, mp3, voice):
    words = []; c = edge_tts.Communicate(text, voice, boundary="WordBoundary")
    with open(mp3, "wb") as f:
        async for ch in c.stream():
            if ch["type"] == "audio": f.write(ch["data"])
            elif ch["type"] == "WordBoundary": words.append({"w": ch["text"], "s": ch["offset"] / 1e7, "e": (ch["offset"] + ch["duration"]) / 1e7})
    return words
def dur(p): return float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p]).decode().strip())
async def main(plan_p, out_dir, voice):
    plan = jload(plan_p); os.makedirs(out_dir, exist_ok=True)
    for i, s in enumerate(plan["scenes"]):
        mp3 = f"{out_dir}/{i}.mp3"; s["words"] = await one(s["text"], mp3, voice); s["audio"] = os.path.abspath(mp3); s["duration"] = round(dur(mp3) + 0.35, 2)
    jsave(plan_p, plan)
asyncio.run(main(sys.argv[1], sys.argv[2], os.getenv("TTS_VOICE", "bn-BD-NabanitaNeural")))

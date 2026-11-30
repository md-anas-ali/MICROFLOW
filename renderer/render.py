import os, json, asyncio, subprocess, urllib.request
from pathlib import Path
from playwright.async_api import async_playwright
import edge_tts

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
                method="POST"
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
        capture_output=True, text=True
    )
    return max(2.2, float(res.stdout.strip() or 3.0))

async def main():
    clip_files = []
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page(viewport={"width": 1080, "height": 1920})
        tpl_url = Path("renderer/template.html").resolve().as_uri()
        await page.goto(tpl_url)
        await page.wait_for_timeout(500)

        for i, sc in enumerate(scenes):
            mp3 = f"work/s_{i}.mp3"
            await synth_voice(sc.get("voice", ""), mp3)
            dur = get_duration(mp3)
            fps = 30
            total_frames = int(dur * fps)
            clip = f"work/clip_{i}.mp4"

            cmd = [
                "ffmpeg", "-y", "-f", "image2pipe", "-vcodec", "png", "-r", str(fps), "-i", "-",
                "-i", mp3, "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "128k", "-shortest", clip
            ]
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
            for f in range(total_frames):
                prog = f / max(1, total_frames - 1)
                await page.evaluate("(args) => renderScene(...args)", [sc, i, len(scenes), prog])
                png = await page.screenshot(type="png")
                proc.stdin.write(png)
                if i == 0 and f == int(total_frames * 0.6):
                    Path("output/thumb.jpg").write_bytes(await page.screenshot(type="jpeg", quality=90))
            proc.stdin.close()
            proc.wait()
            clip_files.append(clip)

        await browser.close()

    with open("work/concat.txt", "w") as f:
        for c in clip_files:
            f.write(f"file '{Path(c).resolve()}'\n")

    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "work/concat.txt",
        "-c", "copy", "output/final.mp4"
    ], check=True)

asyncio.run(main())

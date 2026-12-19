"""Cinematic / story visuals: AI image -> FFmpeg Ken Burns.

Image sources, in order (each failure just moves to the next; the last one cannot fail):
  1. ComfyUI API      only when COMFYUI_URL answers (a GPU box / tunnel). COMFYUI_WORKFLOW = API-format workflow json with the
                      placeholders {{prompt}} {{seed}} {{width}} {{height}}; without it a plain SDXL text-to-image graph is used
                      (checkpoint name from COMFYUI_CKPT).
  2. FreeLLMAPI       POST <gateway>/images/generations - only with ENGINE_IMAGE_VIA_GATEWAY=1 (the gateway routes free image models)
  3. Pollinations.ai  free, key-less, high-res (flux)
  4. procedural       palette gradient + soft light blobs (PIL) so the scene still moves and the video still finishes
"""
from __future__ import annotations

import base64
import json
import random
import subprocess
import time
import urllib.parse
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from .. import config
from ..core import PipelineError, env, env_int, http_bytes, http_json, log, truthy

SD_SIZE = (832, 1472)          # tall SDXL-friendly bucket; Ken Burns crops it to the exact video frame


def _valid_image(path: Path) -> bool:
    try:
        with Image.open(path) as im:
            im.verify()
        return path.stat().st_size > 8_000
    except Exception:  # noqa: BLE001
        return False


# -------------------------------------------------------------------- ComfyUI
def comfy_available() -> bool:
    url = env("COMFYUI_URL")
    if not url:
        return False
    try:
        http_json(url.rstrip("/") + "/system_stats", timeout=4)
        return True
    except Exception:  # noqa: BLE001
        return False


def _comfy_graph(prompt: str, seed: int, w: int, h: int) -> dict:
    wf = env("COMFYUI_WORKFLOW")
    if wf and Path(wf).is_file():
        raw = Path(wf).read_text(encoding="utf-8")
        for k, v in (("{{prompt}}", json.dumps(prompt)[1:-1]), ("{{seed}}", str(seed)), ("{{width}}", str(w)), ("{{height}}", str(h))):
            raw = raw.replace(k, v)
        return json.loads(raw)
    return {
        "3": {"class_type": "KSampler", "inputs": {"seed": seed, "steps": 25, "cfg": 7, "sampler_name": "dpmpp_2m", "scheduler": "karras", "denoise": 1,
                                                    "model": ["4", 0], "positive": ["6", 0], "negative": ["7", 0], "latent_image": ["5", 0]}},
        "4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": env("COMFYUI_CKPT", "sd_xl_base_1.0.safetensors")}},
        "5": {"class_type": "EmptyLatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["4", 1]}},
        "7": {"class_type": "CLIPTextEncode", "inputs": {"text": "text, watermark, logo, blurry, low quality, deformed, extra fingers", "clip": ["4", 1]}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
        "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "microflow", "images": ["8", 0]}}}


def comfy_image(prompt: str, seed: int, out: Path) -> None:
    base = env("COMFYUI_URL").rstrip("/")
    w, h = SD_SIZE
    sub = http_json(base + "/prompt", method="POST", body={"prompt": _comfy_graph(prompt, seed, w, h), "client_id": "microflow"}, timeout=30)
    pid = sub["prompt_id"]
    deadline = time.time() + env_int("COMFYUI_TIMEOUT", 420)
    while time.time() < deadline:
        hist = http_json(f"{base}/history/{pid}", timeout=20).get(pid)
        if hist and hist.get("outputs"):
            for node in hist["outputs"].values():
                for im in node.get("images", []):
                    q = urllib.parse.urlencode({"filename": im["filename"], "subfolder": im.get("subfolder", ""), "type": im.get("type", "output")})
                    out.write_bytes(http_bytes(f"{base}/view?{q}", timeout=60))
                    return
            raise PipelineError("ComfyUI finished without an image")
        time.sleep(2)
    raise PipelineError("ComfyUI timed out")


# -------------------------------------------------------------------- others
def gateway_image(prompt: str, out: Path) -> None:
    d = http_json(config.gateway_base() + "/images/generations", method="POST", timeout=120,
                  headers={"Authorization": "Bearer " + config.gateway_key()}, body={"prompt": prompt, "n": 1, "size": "1024x1792"})
    item = d["data"][0]
    if item.get("b64_json"):
        out.write_bytes(base64.b64decode(item["b64_json"]))
    elif item.get("url"):
        out.write_bytes(http_bytes(item["url"], timeout=90))
    else:
        raise PipelineError("gateway image answer had no image")


def pollinations_image(prompt: str, seed: int, out: Path) -> None:
    q = urllib.parse.urlencode({"width": 1080, "height": 1920, "seed": seed, "nologo": "true", "model": env("POLLINATIONS_MODEL", "flux"), "enhance": "false"})
    url = f"https://image.pollinations.ai/prompt/{urllib.parse.quote(prompt[:700])}?{q}"
    last: Exception | None = None
    for attempt in range(3):
        try:
            out.write_bytes(http_bytes(url, timeout=150))
            if _valid_image(out):
                return
            last = PipelineError("Pollinations answer was not an image")
        except Exception as e:  # noqa: BLE001
            last = e
        time.sleep(3 + 4 * attempt)
        url = url.replace(f"seed={seed}", f"seed={seed + attempt + 1}")
    raise PipelineError(f"Pollinations failed ({type(last).__name__}: {str(last)[:80]})")


def procedural_image(prompt: str, seed: int, pal: dict, out: Path) -> None:
    """Never fails: a palette gradient with soft glowing blobs. Better than a black frame, and Ken Burns still gives it motion."""
    rnd = random.Random(seed)
    W, H = 1080, 1920

    def rgb(h, d):
        try:
            h = h.lstrip("#")
            return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
        except Exception:  # noqa: BLE001
            return d
    top, a1, a2 = rgb(pal.get("bg", "#101820"), (16, 24, 32)), rgb(pal.get("accent", "#38bdf8"), (56, 189, 248)), rgb(pal.get("accent2", "#fb923c"), (251, 146, 60))
    img = Image.new("RGB", (W, H), top)
    px = ImageDraw.Draw(img)
    for y in range(H):
        k = y / H
        px.line([(0, y), (W, y)], fill=tuple(int(top[c] * (1 - 0.55 * k) + a1[c] * 0.18 * k) for c in range(3)))
    glow = Image.new("RGB", (W, H), (0, 0, 0))
    g = ImageDraw.Draw(glow)
    for j in range(7):
        r, x, y = rnd.randint(160, 420), rnd.randint(0, W), rnd.randint(0, H)
        col = a1 if j % 2 else a2
        g.ellipse([x - r, y - r, x + r, y + r], fill=tuple(int(c * 0.5) for c in col))
    glow = glow.filter(ImageFilter.GaussianBlur(120))
    Image.blend(img, Image.composite(glow, img, Image.new("L", (W, H), 255)), 0.55).save(out, "JPEG", quality=92)


_FLUX_PLAN: dict | None = None


def set_flux_plan(plan: dict | None) -> None:
    global _FLUX_PLAN
    _FLUX_PLAN = plan


def _flux_plan() -> dict | None:
    return _FLUX_PLAN


def make_image(prompt: str, seed: int, pal: dict, out: Path, report: dict | None = None) -> str:
    """-> name of the source that produced the image."""
    tries = []
    if truthy("ENGINE_FLUX_IN_CINEMATIC", True) and config.image_backend() in ("auto", "flux", "comfy"):
        from . import flux as _flux
        plan = _flux_plan()
        if plan and _flux.available(plan):
            tries.append(("flux", lambda: _flux.keyframe(prompt, seed, out, 832, 1472, plan)))
    if comfy_available():
        tries.append(("comfyui", lambda: comfy_image(prompt, seed, out)))
    if truthy("ENGINE_IMAGE_VIA_GATEWAY"):
        tries.append(("gateway", lambda: gateway_image(prompt, out)))
    if truthy("ENGINE_POLLINATIONS", True):
        tries.append(("pollinations", lambda: pollinations_image(prompt, seed, out)))
    for name, fn in tries:
        try:
            fn()
            if _valid_image(out):
                return name
            raise PipelineError("not a valid image")
        except Exception as e:  # noqa: BLE001 - next source
            log("image", f"{name} failed ({type(e).__name__}: {str(e)[:90]}); next source")
            out.unlink(missing_ok=True)
    procedural_image(prompt, seed, pal, out)
    if report is not None:
        report["limits"].append("an image source was unreachable: procedural background used")
    return "procedural"


# -------------------------------------------------------------------- Ken Burns
def _expr(move: str, n: int) -> tuple[str, str, str]:
    """zoompan z / x / y expressions (no commas, so no escaping is needed). `on` = output frame number."""
    k = f"on/{max(1, n - 1)}"
    cx, cy = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    return {
        "zoom_in": (f"1+0.22*{k}", cx, cy),
        "zoom_out": (f"1.22-0.22*{k}", cx, cy),
        "pan_left": ("1.2", f"(iw-iw/zoom)*(1-{k})", cy),
        "pan_right": ("1.2", f"(iw-iw/zoom)*{k}", cy),
        "pan_up": ("1.2", cx, f"(ih-ih/zoom)*(1-{k})"),
    }.get(move, (f"1+0.22*{k}", cx, cy))


def ken_burns(image: Path, move: str, frames: int, fps: int, w: int, h: int, out_dir: Path, start: int) -> None:
    """Write `frames` JPEGs f_<start>.. of a slow camera move over `image` (frame size w x h)."""
    z, x, y = _expr(move, frames)
    vf = (f"scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase,crop={w * 2}:{h * 2},"
          f"zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s={w}x{h}:fps={fps},format=yuvj420p")
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(image), "-vf", vf, "-frames:v", str(frames), "-q:v", "3",
                        "-start_number", str(start), str(out_dir / "f_%04d.jpg")], capture_output=True, text=True, timeout=300)
    if r.returncode != 0 or not (out_dir / f"f_{start:04d}.jpg").exists():
        raise PipelineError("Ken Burns failed: " + (r.stderr or "")[-200:])


def render(spec: dict, i: int, dur: float, fps: int, w: int, h: int, pal: dict, work: Path, out_dir: Path, report: dict) -> dict:
    """Images + Ken Burns -> out_dir/f_0000.jpg ... Returns {"sources": [...]}."""
    out_dir.mkdir(parents=True, exist_ok=True)
    shots = spec["shots"]
    total = max(2, int(round(dur * fps)))
    per = [total // len(shots)] * len(shots)
    per[-1] += total - sum(per)
    sources, start = [], 0
    for k, (shot, n) in enumerate(zip(shots, per)):
        img = work / f"img_{i}_{k}.jpg"
        prompt = f"{shot['prompt']}, {spec.get('style_suffix', 'cinematic')}, vertical 9:16, highly detailed, no text"
        sources.append(make_image(prompt, 1000 * (i + 1) + k, pal, img, report))
        ken_burns(img, shot["move"], n, fps, w, h, out_dir, start)
        start += n
    return {"sources": sources}

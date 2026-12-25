"""Headless ComfyUI for the 3D pipeline: server manager, HTTP client, and PROGRAMMATIC workflow builders (API-format JSON, no template files).

  flux_graph()      FLUX.1 schnell text -> keyframe (4 steps). GGUF Q4 (UnetLoaderGGUF) or fp8 safetensors (UNETLoader)
  wan5b_graph()     Wan 2.2 TI2V-5B: keyframe -> 121 frames @24 fps (about 5 s, 704x1280). GGUF Q4_K_M or fp16 safetensors, 20 steps
  wana14b_graph()   Wan 2.2 I2V-A14B: high-noise expert -> low-noise expert (two KSamplerAdvanced), 4-step Lightning LoRAs (lightx2v), 81 frames @16 fps
  wan5b_graph(image=None)   same TI2V-5B graph; with no image it runs TEXT-TO-VIDEO (start_image is simply left out)
  wana14b_t2v_graph()       Wan 2.2 T2V-A14B text -> video: same two-expert layout as I2V, EmptyHunyuanLatentVideo as the empty latent, T2V Lightning LoRAs v1.1

Node names follow ComfyUI core (UNETLoader, CLIPLoader type "wan", ModelSamplingSD3, WanImageToVideo, Wan22ImageToVideoLatent, KSamplerAdvanced,
CreateVideo, SaveVideo) plus city96's ComfyUI-GGUF (UnetLoaderGGUF). `validate_graph()` checks every link locally; /object_info is checked against
the live server by `missing_nodes()`, so a missing custom node is reported BEFORE a 20-minute render starts.
"""
from __future__ import annotations

import json
import os
import shutil
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from ..core import PipelineError, env, env_int, http_bytes, http_json, log
from .. import runtime

NEG_VIDEO = "blurry, low quality, static, jitter, flicker, deformed, extra limbs, text, watermark, subtitles, logo, overexposed"
NEG_IMAGE = ""        # FLUX schnell is distilled (cfg 1): the negative conditioning is zeroed, not written


def base() -> str:
    return (env("COMFYUI_URL") or "http://127.0.0.1:8188").rstrip("/")


def up(timeout: float = 3.0) -> bool:
    try:
        http_json(base() + "/system_stats", timeout=timeout)
        return True
    except Exception:  # noqa: BLE001
        return False


# ================================================================== graph builders (pure functions)
def _unet(file: str, gguf: bool, fp8: bool = False) -> dict:
    if gguf:
        return {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": file}}
    return {"class_type": "UNETLoader", "inputs": {"unet_name": file, "weight_dtype": "fp8_e4m3fn" if fp8 else "default"}}


def flux_graph(prompt: str, seed: int, w: int, h: int, *, gguf: bool = True, unet: str | None = None, prefix: str = "mf_key") -> dict:
    unet = unet or ("flux1-schnell-Q4_K_S.gguf" if gguf else "flux1-schnell.safetensors")
    return {
        "1": _unet(unet, gguf, fp8=not gguf),
        "2": {"class_type": "DualCLIPLoader", "inputs": {"clip_name1": "t5xxl_fp8_e4m3fn.safetensors", "clip_name2": "clip_l.safetensors", "type": "flux"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": "ae.safetensors"}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["2", 0]}},
        "5": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["4", 0]}},
        "6": {"class_type": "EmptySD3LatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}},
        "7": {"class_type": "KSampler", "inputs": {"model": ["1", 0], "seed": seed, "steps": 4, "cfg": 1.0, "sampler_name": "euler", "scheduler": "simple",
                                                    "positive": ["4", 0], "negative": ["5", 0], "latent_image": ["6", 0], "denoise": 1.0}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["7", 0], "vae": ["3", 0]}},
        "9": {"class_type": "SaveImage", "inputs": {"images": ["8", 0], "filename_prefix": prefix}},
    }


def zimage_graph(prompt: str, seed: int, w: int, h: int, *, prefix: str = "mf_key") -> dict:
    """Z-Image-Turbo, same settings as the official ComfyUI template (8 steps, cfg 1, shift 3)."""
    return {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "z_image_turbo_bf16.safetensors", "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen_3_4b_fp8_mixed.safetensors", "type": "lumina2"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": "ae.safetensors"}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["2", 0]}},
        "5": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["4", 0]}},
        "6": {"class_type": "EmptySD3LatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}},
        "10": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1", 0], "shift": 3.0}},
        "7": {"class_type": "KSampler", "inputs": {"model": ["10", 0], "seed": seed, "steps": 8, "cfg": 1.0, "sampler_name": "res_multistep", "scheduler": "simple",
                                                    "positive": ["4", 0], "negative": ["5", 0], "latent_image": ["6", 0], "denoise": 1.0}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["7", 0], "vae": ["3", 0]}},
        "9": {"class_type": "SaveImage", "inputs": {"images": ["8", 0], "filename_prefix": prefix}},
    }


def wan5b_graph(image: str | None, prompt: str, seed: int, w: int, h: int, length: int, *, gguf: bool = True, unet: str | None = None, steps: int = 20,
                fps: int = 24, prefix: str = "mf_clip", negative: str = NEG_VIDEO) -> dict:
    unet = unet or ("Wan2.2-TI2V-5B-Q4_K_M.gguf" if gguf else "wan2.2_ti2v_5B_fp16.safetensors")
    g = {
        "1": _unet(unet, gguf),
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": "umt5_xxl_fp8_e4m3fn_scaled.safetensors", "type": "wan", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": "wan2.2_vae.safetensors"}},
        "4": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["1", 0], "shift": 8.0}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["2", 0]}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": negative, "clip": ["2", 0]}},
        "8": {"class_type": "Wan22ImageToVideoLatent", "inputs": {"vae": ["3", 0], "width": w, "height": h, "length": length, "batch_size": 1}},
        "9": {"class_type": "KSampler", "inputs": {"model": ["4", 0], "seed": seed, "steps": steps, "cfg": 5.0, "sampler_name": "uni_pc", "scheduler": "simple",
                                                    "positive": ["5", 0], "negative": ["6", 0], "latent_image": ["8", 0], "denoise": 1.0}},
        "10": {"class_type": "VAEDecode", "inputs": {"samples": ["9", 0], "vae": ["3", 0]}},
        "11": {"class_type": "CreateVideo", "inputs": {"images": ["10", 0], "fps": float(fps)}},
        "12": {"class_type": "SaveVideo", "inputs": {"video": ["11", 0], "filename_prefix": prefix, "format": "mp4", "codec": "h264"}},
    }
    if image:                                                    # image-to-video; without it the same graph is text-to-video
        g["7"] = {"class_type": "LoadImage", "inputs": {"image": image}}
        g["8"]["inputs"]["start_image"] = ["7", 0]
    return g


def wana14b_graph(image: str, prompt: str, seed: int, w: int, h: int, length: int, *, gguf: bool = True, steps: int = 4, split: int = 2, fps: int = 16,
                  lightning: bool = True, prefix: str = "mf_clip", negative: str = NEG_VIDEO, high: str | None = None, low: str | None = None) -> dict:
    """Two-expert Wan 2.2: the high-noise model denoises steps [0, split), the low-noise model finishes [split, steps).
    lightning=True: 4-step LoRAs on both experts, cfg 1. lightning=False: the plain 20-step / cfg 3.5 recipe."""
    high = high or ("Wan2.2-I2V-A14B-HighNoise-Q4_K_M.gguf" if gguf else "wan2.2_i2v_high_noise_14B_fp8_scaled.safetensors")
    low = low or ("Wan2.2-I2V-A14B-LowNoise-Q4_K_M.gguf" if gguf else "wan2.2_i2v_low_noise_14B_fp8_scaled.safetensors")
    if not lightning:
        steps, split = max(steps, 20), 10
    cfg, shift = (1.0, 5.0) if lightning else (3.5, 8.0)
    g = {
        "1": _unet(high, gguf, fp8=not gguf),
        "2": _unet(low, gguf, fp8=not gguf),
        "3": {"class_type": "CLIPLoader", "inputs": {"clip_name": "umt5_xxl_fp8_e4m3fn_scaled.safetensors", "type": "wan", "device": "default"}},
        "4": {"class_type": "VAELoader", "inputs": {"vae_name": "wan_2.1_vae.safetensors"}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["3", 0]}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": negative, "clip": ["3", 0]}},
        "7": {"class_type": "LoadImage", "inputs": {"image": image}},
        "8": {"class_type": "WanImageToVideo", "inputs": {"positive": ["5", 0], "negative": ["6", 0], "vae": ["4", 0], "width": w, "height": h, "length": length,
                                                          "batch_size": 1, "start_image": ["7", 0]}},
    }
    hi_src, lo_src = ["1", 0], ["2", 0]
    if lightning:
        g["20"] = {"class_type": "LoraLoaderModelOnly", "inputs": {"model": hi_src, "lora_name": "wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors", "strength_model": 1.0}}
        g["21"] = {"class_type": "LoraLoaderModelOnly", "inputs": {"model": lo_src, "lora_name": "wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors", "strength_model": 1.0}}
        hi_src, lo_src = ["20", 0], ["21", 0]
    g["9"] = {"class_type": "ModelSamplingSD3", "inputs": {"model": hi_src, "shift": shift}}
    g["10"] = {"class_type": "ModelSamplingSD3", "inputs": {"model": lo_src, "shift": shift}}
    g["11"] = {"class_type": "KSamplerAdvanced", "inputs": {"model": ["9", 0], "add_noise": "enable", "noise_seed": seed, "steps": steps, "cfg": cfg, "sampler_name": "euler",
                                                              "scheduler": "simple", "positive": ["8", 0], "negative": ["8", 1], "latent_image": ["8", 2],
                                                              "start_at_step": 0, "end_at_step": split, "return_with_leftover_noise": "enable"}}
    g["12"] = {"class_type": "KSamplerAdvanced", "inputs": {"model": ["10", 0], "add_noise": "disable", "noise_seed": 0, "steps": steps, "cfg": cfg, "sampler_name": "euler",
                                                              "scheduler": "simple", "positive": ["8", 0], "negative": ["8", 1], "latent_image": ["11", 0],
                                                              "start_at_step": split, "end_at_step": 10000, "return_with_leftover_noise": "disable"}}
    g["13"] = {"class_type": "VAEDecode", "inputs": {"samples": ["12", 0], "vae": ["4", 0]}}
    g["14"] = {"class_type": "CreateVideo", "inputs": {"images": ["13", 0], "fps": float(fps)}}
    g["15"] = {"class_type": "SaveVideo", "inputs": {"video": ["14", 0], "filename_prefix": prefix, "format": "mp4", "codec": "h264"}}
    return g


def wana14b_t2v_graph(prompt: str, seed: int, w: int, h: int, length: int, *, gguf: bool = True, steps: int = 4, split: int = 2, fps: int = 16,
                      lightning: bool = True, prefix: str = "mf_clip", negative: str = NEG_VIDEO, high: str | None = None, low: str | None = None) -> dict:
    """Wan 2.2 T2V-A14B, pure text -> video. Same two-expert split as wana14b_graph (high-noise [0, split), low-noise [split, steps)).
    The empty latent is EmptyHunyuanLatentVideo (no start image). lightning=True: T2V 4-step LoRAs v1.1 on both experts, cfg 1."""
    high = high or ("Wan2.2-T2V-A14B-HighNoise-Q4_K_M.gguf" if gguf else "wan2.2_t2v_high_noise_14B_fp8_scaled.safetensors")
    low = low or ("Wan2.2-T2V-A14B-LowNoise-Q4_K_M.gguf" if gguf else "wan2.2_t2v_low_noise_14B_fp8_scaled.safetensors")
    if not lightning:
        steps, split = max(steps, 20), 10
    cfg, shift = (1.0, 5.0) if lightning else (3.5, 8.0)
    g = {
        "1": _unet(high, gguf, fp8=not gguf),
        "2": _unet(low, gguf, fp8=not gguf),
        "3": {"class_type": "CLIPLoader", "inputs": {"clip_name": "umt5_xxl_fp8_e4m3fn_scaled.safetensors", "type": "wan", "device": "default"}},
        "4": {"class_type": "VAELoader", "inputs": {"vae_name": "wan_2.1_vae.safetensors"}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["3", 0]}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": negative, "clip": ["3", 0]}},
        "8": {"class_type": "EmptyHunyuanLatentVideo", "inputs": {"width": w, "height": h, "length": length, "batch_size": 1}},
    }
    hi_src, lo_src = ["1", 0], ["2", 0]
    if lightning:
        g["20"] = {"class_type": "LoraLoaderModelOnly", "inputs": {"model": hi_src, "lora_name": "wan2.2_t2v_lightx2v_4steps_lora_v1.1_high_noise.safetensors", "strength_model": 1.0}}
        g["21"] = {"class_type": "LoraLoaderModelOnly", "inputs": {"model": lo_src, "lora_name": "wan2.2_t2v_lightx2v_4steps_lora_v1.1_low_noise.safetensors", "strength_model": 1.0}}
        hi_src, lo_src = ["20", 0], ["21", 0]
    g["9"] = {"class_type": "ModelSamplingSD3", "inputs": {"model": hi_src, "shift": shift}}
    g["10"] = {"class_type": "ModelSamplingSD3", "inputs": {"model": lo_src, "shift": shift}}
    g["11"] = {"class_type": "KSamplerAdvanced", "inputs": {"model": ["9", 0], "add_noise": "enable", "noise_seed": seed, "steps": steps, "cfg": cfg, "sampler_name": "euler",
                                                              "scheduler": "simple", "positive": ["5", 0], "negative": ["6", 0], "latent_image": ["8", 0],
                                                              "start_at_step": 0, "end_at_step": split, "return_with_leftover_noise": "enable"}}
    g["12"] = {"class_type": "KSamplerAdvanced", "inputs": {"model": ["10", 0], "add_noise": "disable", "noise_seed": 0, "steps": steps, "cfg": cfg, "sampler_name": "euler",
                                                              "scheduler": "simple", "positive": ["5", 0], "negative": ["6", 0], "latent_image": ["11", 0],
                                                              "start_at_step": split, "end_at_step": 10000, "return_with_leftover_noise": "disable"}}
    g["13"] = {"class_type": "VAEDecode", "inputs": {"samples": ["12", 0], "vae": ["4", 0]}}
    g["14"] = {"class_type": "CreateVideo", "inputs": {"images": ["13", 0], "fps": float(fps)}}
    g["15"] = {"class_type": "SaveVideo", "inputs": {"video": ["14", 0], "filename_prefix": prefix, "format": "mp4", "codec": "h264"}}
    return g



def _resolve_model_file(subdir: str, preferred: str, exts: tuple[str, ...], accept=None) -> str:
    """Resolve exact filename in $T2V_MODEL_DIR/<subdir> (or models root) so ComfyUI validation matches disk."""
    roots = [Path(p) for p in (os.environ.get("T2V_MODEL_DIR"), os.environ.get("ENGINE_MODELS_DIR")) if p]
    roots.append(runtime.models_root())
    subdirs = [subdir, "text_encoders"] if subdir == "clip" else [subdir]
    for root in roots:
      for sub in subdirs:
        d = root / sub
        if not d.is_dir():
            continue
        exact = d / preferred
        if exact.is_file():
            return exact.name
        candidates = sorted(
            (f for f in d.iterdir() if f.is_file() and f.suffix.lower() in exts and f.stat().st_size > 1_000_000 and (accept is None or accept(f.name))),
            key=lambda f: (0 if "q4_k_m" in f.name.lower() else 1, f.name),
        )
        if candidates:
            return candidates[0].name
    return preferred


def wan13b_t2v_graph(prompt: str, seed: int, w: int, h: int, length: int, *, unet: str = "Wan2.1-T2V-1.3B-Q4_K_M.gguf",
                     clip: str = "umt5_xxl_fp8_e4m3fn_scaled.safetensors", vae: str = "wan_2.1_vae.safetensors",
                     steps: int = 20, fps: int = 16, prefix: str = "mf_clip", negative: str = NEG_VIDEO) -> dict:
    """Wan 2.1 T2V 1.3B GGUF Q4_K_M text -> video for free Colab T4 (16 GB VRAM)."""
    from .. import modelcatalog as mc
    unet_name = _resolve_model_file("unet", unet, (".gguf",), accept=mc.is_wan_13b_t2v)
    clip_name = _resolve_model_file("text_encoders", clip, (".safetensors", ".gguf"))
    vae_name = _resolve_model_file("vae", vae, (".safetensors", ".pt"))
    return {
        "1": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": unet_name}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": clip_name, "type": "wan", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": vae_name}},
        "4": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["1", 0], "shift": 5.0}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["2", 0]}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": negative, "clip": ["2", 0]}},
        "8": {"class_type": "EmptyHunyuanLatentVideo", "inputs": {"width": w, "height": h, "length": length, "batch_size": 1}},
        "9": {"class_type": "KSampler", "inputs": {"model": ["4", 0], "seed": seed, "steps": steps, "cfg": 5.0, "sampler_name": "uni_pc",
                                                    "scheduler": "simple", "positive": ["5", 0], "negative": ["6", 0], "latent_image": ["8", 0], "denoise": 1.0}},
        "10": {"class_type": "VAEDecode", "inputs": {"samples": ["9", 0], "vae": ["3", 0]}},
        "11": {"class_type": "CreateVideo", "inputs": {"images": ["10", 0], "fps": float(fps)}},
        "12": {"class_type": "SaveVideo", "inputs": {"video": ["11", 0], "filename_prefix": prefix, "format": "mp4", "codec": "h264"}},
    }


def validate_graph(g: dict) -> list[str]:
    """Local lint: every [node, slot] link must point at an existing node. Returns problems ([] = fine)."""
    bad = []
    for nid, node in g.items():
        for k, v in node["inputs"].items():
            if isinstance(v, list) and len(v) == 2 and isinstance(v[1], int) and isinstance(v[0], str) and v[0] not in g:
                bad.append(f"node {nid}.{k} -> missing node {v[0]}")
    return bad


def needed_nodes(g: dict) -> set[str]:
    return {n["class_type"] for n in g.values()}


def missing_nodes(g: dict) -> list[str]:
    """Node classes the RUNNING server does not know (typically ComfyUI-GGUF not installed)."""
    try:
        info = http_json(base() + "/object_info", timeout=60)
    except Exception:  # noqa: BLE001
        return []
    return sorted(c for c in needed_nodes(g) if c not in info)


# ================================================================== server + client
_PROC: subprocess.Popen | None = None


def ensure_server(work: Path, tier: str = "cpu") -> bool:
    """Reuse a server that already answers at COMFYUI_URL, else start one from COMFYUI_DIR (headless). False = no ComfyUI available."""
    global _PROC
    if up():
        runtime.register_unloader("comfyui", free)
        return True
    root = Path(env("COMFYUI_DIR") or Path.home() / "ComfyUI")
    if not (root / "main.py").is_file():
        log("comfy", f"no ComfyUI at {root} (set COMFYUI_DIR / COMFYUI_URL)")
        return False
    port = urllib.parse.urlparse(base()).port or 8188
    cmd = [sys.executable, "main.py", "--listen", "127.0.0.1", "--port", str(port), "--disable-auto-launch", "--dont-print-server"]
    if env("ENGINE_COMFY_EXTRA_PATHS"):
        cmd += ["--extra-model-paths-config", env("ENGINE_COMFY_EXTRA_PATHS")]
    if tier == "cpu":
        cmd.append("--cpu")
    elif tier in ("gpu_lo", "gpu_mid"):
        cmd += ["--lowvram", "--disable-smart-memory"]            # models are swapped out as soon as the next one needs the room
    work.mkdir(parents=True, exist_ok=True)
    log_file = open(work / "comfyui.log", "ab")
    _PROC = subprocess.Popen(cmd, cwd=root, stdout=log_file, stderr=subprocess.STDOUT, env={**os.environ, "PYTHONUNBUFFERED": "1"})
    for _ in range(env_int("COMFYUI_BOOT_S", 180) // 2):
        time.sleep(2)
        if _PROC.poll() is not None:
            log("comfy", f"server exited early (code {_PROC.returncode}); see comfyui.log")
            _PROC = None
            return False
        if up():
            log("comfy", f"server ready at {base()} (tier {tier})")
            runtime.register_unloader("comfyui", free)
            return True
    stop_server()
    return False


def stop_server() -> None:
    global _PROC
    free()
    if _PROC is not None:
        try:
            _PROC.terminate()
            _PROC.wait(timeout=20)
        except Exception:  # noqa: BLE001
            _PROC.kill()
        _PROC = None
    runtime.unregister_unloader("comfyui")


def free() -> None:
    """Ask ComfyUI to unload every model and free VRAM (POST /free). Cheap no-op when the server is not up."""
    if not up(1.5):
        return
    try:
        http_json(base() + "/free", method="POST", body={"unload_models": True, "free_memory": True}, timeout=30)
    except Exception:  # noqa: BLE001
        pass


def upload_image(path: Path) -> str:
    """POST /upload/image (multipart) -> the name LoadImage must use."""
    boundary = uuid.uuid4().hex
    name = f"mf_{uuid.uuid4().hex[:8]}{path.suffix or '.png'}"
    head = (f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="{name}"\r\nContent-Type: application/octet-stream\r\n\r\n').encode()
    tail = f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="overwrite"\r\n\r\ntrue\r\n--{boundary}--\r\n'.encode()
    req = urllib.request.Request(base() + "/upload/image", data=head + path.read_bytes() + tail, method="POST",
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())["name"]


def run_graph(graph: dict, timeout: int | None = None) -> list[dict]:
    """Queue a workflow, wait, return its output files [{filename, subfolder, type}]. Raises PipelineError with ComfyUI's own message."""
    problems = validate_graph(graph)
    if problems:
        raise PipelineError("workflow graph invalid: " + "; ".join(problems[:3]))
    client = uuid.uuid4().hex
    try:
        sub = http_json(base() + "/prompt", method="POST", body={"prompt": graph, "client_id": client}, timeout=30)
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(raw)
            node_errors = parsed.get("node_errors")
            if node_errors:
                log("comfy", f"node_errors: {json.dumps(node_errors, ensure_ascii=False)}")
            detail = json.dumps(parsed, ensure_ascii=False)
        except Exception:  # noqa: BLE001
            detail = raw
        log("comfy", f"HTTP {e.code} response body: {detail}")
        raise PipelineError(f"ComfyUI rejected the workflow ({e.code}): {detail}") from e
    pid, deadline = sub["prompt_id"], time.time() + (timeout or env_int("COMFYUI_TIMEOUT", 1500))
    while time.time() < deadline:
        hist = http_json(f"{base()}/history/{pid}", timeout=20).get(pid)
        if hist:
            st = hist.get("status", {})
            if st.get("status_str") == "error":
                msgs = [m[1] for m in st.get("messages", []) if m and m[0] == "execution_error"]
                raise PipelineError("ComfyUI execution error: " + (str(msgs[-1].get("exception_message", ""))[:400] if msgs else "unknown"))
            files = [f for node in hist.get("outputs", {}).values() for key in ("images", "gifs", "videos") for f in node.get(key, [])]
            if files:
                return files
            if st.get("completed"):
                raise PipelineError("ComfyUI finished without an output file")
        time.sleep(2)
    try:
        http_json(base() + "/interrupt", method="POST", body={}, timeout=10)
    except Exception:  # noqa: BLE001
        pass
    raise PipelineError("ComfyUI timed out")


def fetch(file: dict, out: Path) -> Path:
    q = urllib.parse.urlencode({"filename": file["filename"], "subfolder": file.get("subfolder", ""), "type": file.get("type", "output")})
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(http_bytes(f"{base()}/view?{q}", timeout=180))
    return out


# ================================================================== high-level calls used by visual/motion.py
def flux_keyframe(prompt: str, seed: int, out: Path, w: int, h: int, plan: dict) -> Path:
    if env("IMAGE_MODEL", "none").lower() == "none":
        raise PipelineError("IMAGE_MODEL=none: direct T2V mode (no keyframe graph)")
    g = flux_graph(prompt, seed, w, h, gguf=plan.get("flux") == "gguf")
    if miss := missing_nodes(g):
        raise PipelineError("ComfyUI is missing nodes: " + ", ".join(miss) + " (install ComfyUI-GGUF)")
    return fetch(run_graph(g, env_int("COMFYUI_FLUX_TIMEOUT", 600))[0], out)


def video_geometry(plan: dict, dry_run: bool = False) -> dict:
    """Resolution / frame count / fps per Wan variant (all portrait 9:16)."""
    if plan.get("wan") == "1.3b_gguf":
        return {"w": 480, "h": 832, "fps": 16, "frames": 25 if dry_run else 81}
    if plan.get("wan") == "5b" and plan.get("flux") == "gguf":       # 5B is native 24 fps; sized for a 16 GB T4
        return {"w": 576, "h": 1024, "fps": 24, "frames": 17 if dry_run else 81}
    big = plan["tier"] in ("gpu_hi", "gpu_xl")
    return {"w": 576 if big else 480, "h": 1024 if big else 832, "fps": 16, "frames": 17 if dry_run else 81}


def wan_clip(image: Path, prompt: str, seed: int, out: Path, plan: dict, dry_run: bool = False) -> dict:
    """One 5-second clip from a keyframe. -> {"path", "fps", "frames"}."""
    geo = video_geometry(plan, dry_run)
    name = upload_image(image)
    gguf = "gguf" in plan["wan"] or plan["wan"] == "5b"
    if plan["wan"].startswith("5b"):
        g = wan5b_graph(name, prompt, seed, geo["w"], geo["h"], geo["frames"], gguf=plan["wan"] != "5b-fp16", steps=8 if dry_run else 20, fps=geo["fps"])
    else:
        g = wana14b_graph(name, prompt, seed, geo["w"], geo["h"], geo["frames"], gguf=gguf, fps=geo["fps"])
    if miss := missing_nodes(g):
        raise PipelineError("ComfyUI is missing nodes: " + ", ".join(miss) + " (install ComfyUI-GGUF / update ComfyUI)")
    fetch(run_graph(g, env_int("COMFYUI_WAN_TIMEOUT", 2400))[0], out)
    return {"path": out, "fps": geo["fps"], "frames": geo["frames"]}


def t2v_prompt(picture: str, motion: str) -> str:
    """Text-to-video sees no keyframe, so the subject description has to travel with the motion. "NO text" style
    phrases are dropped: in a positive prompt they tend to draw the thing they forbid (the negative prompt covers it)."""
    picture = re.sub(r"(?i)[,.]?\s*\bno (?:text|logos?|real people)\b", "", picture).strip(" ,.")
    return f"{picture}. {motion.strip()}"


def wan_t2v_clip(prompt: str, seed: int, out: Path, plan: dict, dry_run: bool = False) -> dict:
    """One clip straight from text (no keyframe). Uses T2V-A14B on the big tiers, TI2V-5B without an image on the small ones. -> {"path", "fps", "frames"}."""
    geo = video_geometry(plan, dry_run)
    if plan.get("wan") == "1.3b_gguf":
        g = wan13b_t2v_graph(prompt, seed, geo["w"], geo["h"], geo["frames"], steps=12 if dry_run else 20, fps=geo["fps"])
    else:
        g = wana14b_t2v_graph(prompt, seed, geo["w"], geo["h"], geo["frames"], gguf="gguf" in plan["wan"], fps=geo["fps"])
    if miss := missing_nodes(g):
        raise PipelineError("ComfyUI is missing nodes: " + ", ".join(miss) + " (install ComfyUI-GGUF / update ComfyUI)")
    fetch(run_graph(g, env_int("COMFYUI_WAN_TIMEOUT", 2400))[0], out)
    return {"path": out, "fps": geo["fps"], "frames": geo["frames"]}


def last_frame(video: Path, out: Path) -> Path:
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-sseof", "-0.1", "-i", str(video), "-frames:v", "1", "-update", "1", str(out)], capture_output=True, text=True, timeout=60)
    if r.returncode != 0 or not out.exists():
        raise PipelineError("could not read the last frame: " + (r.stderr or "")[-160:])
    return out


def have_models(plan: dict, root: Path | None = None) -> list[str]:
    """Names of catalogue files the plan needs that are NOT on disk yet (so the pipeline can skip Wan early with a clear reason)."""
    from .. import modelcatalog as mc
    from ..render import hardware
    root = root or runtime.models_root()
    missing = []
    for b in hardware.bundles_for(plan):
        for k in mc.BUNDLES.get(b, []):
            dest, name = mc.FILES[k][2], mc.FILES[k][3]
            if k == "wan_13b_unet_gguf" and any(mc.is_wan_13b_t2v(f.name) for f in (root / dest).glob("*.gguf")):
                continue
            if not (root / dest / name).is_file():
                missing.append(name)
    return missing


__all__ = ["flux_graph", "wan5b_graph", "wana14b_graph", "wana14b_t2v_graph", "validate_graph", "ensure_server", "stop_server", "flux_keyframe", "wan_clip", "wan_t2v_clip", "last_frame", "free", "shutil"]

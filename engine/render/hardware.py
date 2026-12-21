"""Render-hardware probe. Decides ONCE at start-up whether Blender can use an NVIDIA GPU (OPTIX, else CUDA) and tells the pipeline.

ENGINE_GPU = auto (default) | optix | cuda | cpu | off     (cpu / off = never touch a GPU)
ENGINE_USE_GPU = 1/true/yes/on (= auto) | 0/false/no/off (= off)   alias used by the GPU-pool workflows; ENGINE_GPU wins when both are set
Steps: nvidia-smi (is there a card?) -> optional Blender probe (does Cycles list an OPTIX/CUDA device?). Any failure means CPU - never an error.
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from ..core import env, env_int, log

PROBE = """
import bpy, json, sys
out = {}
try:
    p = bpy.context.preferences.addons['cycles'].preferences
    for t in ('OPTIX', 'CUDA'):
        try:
            p.compute_device_type = t
        except Exception:
            continue
        try:
            p.get_devices()
        except Exception:
            try:
                p.refresh_devices()
            except Exception:
                pass
        out[t] = [d.name for d in p.devices if d.type == t]
except Exception as e:
    out['error'] = str(e)[:120]
open(sys.argv[sys.argv.index('--') + 1], 'w').write(json.dumps(out))
"""


def nvidia_smi() -> dict:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return {}
    try:
        r = subprocess.run([exe, "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=15)
        line = (r.stdout or "").strip().splitlines()[0] if r.returncode == 0 and (r.stdout or "").strip() else ""
        if not line:
            return {}
        name, mem, drv = [x.strip() for x in line.split(",")[:3]]
        return {"name": name, "vram_mb": int(float(mem or 0)), "driver": drv}
    except Exception:  # noqa: BLE001
        return {}


def blender_devices(exe: Path | str) -> dict:
    try:
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "dev.json"
            r = subprocess.run([str(exe), "-b", "--factory-startup", "--python-expr", PROBE, "--", str(out)], capture_output=True, text=True, timeout=env_int("ENGINE_GPU_PROBE_TIMEOUT", 90))
            if out.exists():
                import json
                return json.loads(out.read_text())
    except Exception:  # noqa: BLE001
        pass
    return {}


def detect(exe: Path | str | None = None) -> dict:
    """-> {"gpu": "OPTIX"|"CUDA"|"", "name", "vram_mb", "mode", "note"}"""
    mode = (env("ENGINE_GPU") or "").lower()
    if not mode:                                                    # alias: ENGINE_USE_GPU=0/1 (set by the ephemeral GPU-pool workflows)
        use = env("ENGINE_USE_GPU").lower()
        mode = "off" if use in ("0", "false", "no", "off", "none") else "auto"
    elif mode in ("true", "yes", "on"):
        mode = "auto"
    elif mode in ("false", "no"):
        mode = "off"
    info = {"gpu": "", "name": "", "vram_mb": 0, "mode": mode, "note": ""}
    if mode in ("cpu", "off", "0", "none"):
        info["note"] = "GPU disabled by ENGINE_GPU / ENGINE_USE_GPU"
        return info
    smi = nvidia_smi()
    if not smi:
        info["note"] = "no NVIDIA GPU found: optimised CPU rendering"
        return info
    info.update(name=smi["name"], vram_mb=smi["vram_mb"])
    devs = blender_devices(exe) if exe else {}
    order = ["OPTIX", "CUDA"] if mode in ("auto", "1") else [mode.upper()]
    for t in order:
        if devs.get(t) or (not devs and t == order[0]):          # no Blender answer: trust nvidia-smi and let Blender fall back by itself
            info.update(gpu=t, note=f"{smi['name']} via {t}")
            break
    else:
        info["note"] = f"{smi['name']} present but Blender lists no {'/'.join(order)} device: CPU used"
    log("hardware", info["note"])
    return info


# ==================================================================== ML hardware profile (3D open-source pipeline)
# Blender detection above is unchanged. Everything below decides which open models (Ollama Qwen, FLUX, Wan 2.2, Kokoro / Qwen3-TTS, TangoFlux,
# Faster-Whisper) a machine can really run, so the SAME workflow passes a dry-run on a 4-core CPU runner and runs at full quality once a GPU
# runner is attached. Pure functions: easy to unit-test and to override (ENGINE_VRAM_MB, ENGINE_HW_TIER).

TIERS = ("cpu", "gpu_lo", "gpu_mid", "gpu_hi", "gpu_xl")        # <6 GB or none | 6-11 | 12-19 | 20-39 | >=40 GB VRAM


def tier_for(vram_mb: int) -> str:
    if vram_mb >= 40_000:
        return "gpu_xl"
    if vram_mb >= 20_000:
        return "gpu_hi"
    if vram_mb >= 12_000:
        return "gpu_mid"
    if vram_mb >= 6_000:
        return "gpu_lo"
    return "cpu"


def detect_ml() -> dict:
    """-> {tier, gpu, vram_mb, ram_mb, cpus, disk_gb}. Never raises; no GPU (or ENGINE_USE_GPU=0) means tier 'cpu'."""
    import os
    from .. import runtime
    smi = {} if env("ENGINE_USE_GPU").lower() in ("0", "false", "no", "off", "none") or env("ENGINE_GPU").lower() in ("cpu", "off") else nvidia_smi()
    vram = env_int("ENGINE_VRAM_MB", smi.get("vram_mb", 0))
    tier = env("ENGINE_HW_TIER").lower()
    if tier not in TIERS:
        tier = tier_for(vram)
    return {"tier": tier, "gpu": smi.get("name", ""), "vram_mb": vram, "ram_mb": runtime.ram_mb().get("total", 0), "cpus": os.cpu_count() or 1,
            "disk_gb": runtime.disk_free_gb(runtime.models_root())}


def plan_models(hw: dict, *, dry_run: bool = False) -> dict:
    """Which model variant each stage uses on this machine. Every decision can be forced with the env var named in the comment."""
    from .. import modelcatalog as mc
    tier, gpu = hw["tier"], hw["tier"] != "cpu"
    # Stage 1 LLM (OLLAMA_MODEL)
    llm = env("OLLAMA_MODEL") or (mc.OLLAMA_MODELS["gpu"] if gpu and not dry_run else mc.OLLAMA_MODELS["cpu"])
    # Stage 2 keyframes (FLUX_VARIANT = fp8 | gguf | none)
    flux = env("FLUX_VARIANT").lower() or ("fp8" if tier in ("gpu_hi", "gpu_xl") else "gguf" if gpu else "none")
    # Stage 3 video (WAN_VARIANT = a14b-fp8 | a14b-gguf | 5b | 5b-fp16 | none)
    wan = env("WAN_VARIANT").lower() or {"gpu_xl": "a14b-fp8", "gpu_hi": "a14b-fp8", "gpu_mid": "a14b-gguf", "gpu_lo": "5b"}.get(tier, "none")
    if dry_run and wan != "none":
        wan = "5b"                                       # smallest Wan checkpoint for the smoke test
    # Stage 4 voice
    qwen3 = "1.7B" if tier in ("gpu_mid", "gpu_hi", "gpu_xl") else "0.6B"
    # Stage 6 captions
    whisper = env("ENGINE_WHISPER_MODEL") or ("small" if gpu else "base")
    dev = "cuda" if gpu else "cpu"
    plan = {"tier": tier, "llm": llm, "flux": flux, "wan": wan, "qwen3_size": qwen3, "device": dev,
            "whisper": {"model": whisper, "device": dev if gpu else "cpu", "compute_type": "float16" if gpu else "int8"},
            "wan_capable": wan != "none" and flux != "none", "note": ""}
    if not plan["wan_capable"]:
        plan["note"] = f"tier '{tier}': FLUX + Wan 2.2 are skipped (need a GPU with >= 6 GB VRAM); scenes use the Blender / cinematic fallback"
    return plan


def bundles_for(plan: dict) -> list[str]:
    """modelcatalog bundles that the plan needs on disk."""
    out = []
    if plan["flux"] in ("fp8", "gguf"):
        out.append("zimage" if env("IMAGE_MODEL", "zimage").lower() != "flux" else "flux_fp8" if plan["flux"] == "fp8" else "flux_gguf")
    out += {"a14b-fp8": ["wan_a14b_fp8"], "a14b-gguf": ["wan_a14b_gguf"], "5b": ["wan_5b"], "5b-fp16": ["wan_5b_fp16"]}.get(plan["wan"], [])
    return out

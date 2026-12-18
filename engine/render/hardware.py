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

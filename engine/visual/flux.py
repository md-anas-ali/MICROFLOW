"""Stage 2: FLUX.1 schnell keyframes (Apache-2.0, 4 steps, no CFG).

Routes, in order (IMAGE_BACKEND = auto | comfy | flux | pollinations):
  comfy      ComfyUI workflow (visual/comfy.py flux_graph): GGUF Q4_K_S on 6-12 GB cards, fp8 on 20 GB+. The route used on the production GPU runner.
  flux       diffusers FluxPipeline in-process: GGUF transformer (GGUFQuantizationConfig) + enable_model_cpu_offload / sequential offload for low RAM.
  (callers fall back to visual/cinematic.make_image: Pollinations -> procedural, which cannot fail)
Both routes unload completely through engine.runtime so Wan 2.2 gets the whole GPU next.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

from .. import config, runtime
from ..core import PipelineError, env, log
from . import comfy

_PIPE = None


def diffusers_ok() -> bool:
    return all(importlib.util.find_spec(m) is not None for m in ("torch", "diffusers", "transformers", "gguf"))


def _unload_pipe() -> None:
    global _PIPE
    _PIPE = None


def _diffusers_pipe(plan: dict):
    """FluxPipeline with a Q4 GGUF transformer. Text encoders / VAE come from the original (ungated, Apache-2.0) repo through the shared HF cache."""
    global _PIPE
    if _PIPE is not None:
        return _PIPE
    import torch
    from diffusers import FluxPipeline, FluxTransformer2DModel, GGUFQuantizationConfig
    if not torch.cuda.is_available() and env("ENGINE_FORCE_FLUX_CPU") != "1":
        raise PipelineError("diffusers FLUX needs a GPU (set ENGINE_FORCE_FLUX_CPU=1 to force a very slow CPU run)")
    gguf = runtime.models_root() / "unet" / "flux1-schnell-Q4_K_S.gguf"
    if not gguf.is_file():
        raise PipelineError(f"{gguf.name} is not downloaded (scripts/ci/models.py fetch flux_gguf)")
    tr = FluxTransformer2DModel.from_single_file(str(gguf), quantization_config=GGUFQuantizationConfig(compute_dtype=torch.bfloat16), torch_dtype=torch.bfloat16)
    pipe = FluxPipeline.from_pretrained("black-forest-labs/FLUX.1-schnell", transformer=tr, torch_dtype=torch.bfloat16)
    if plan["tier"] in ("cpu", "gpu_lo"):
        pipe.enable_sequential_cpu_offload()            # slowest, lowest VRAM
    else:
        pipe.enable_model_cpu_offload()
    pipe.vae.enable_tiling()
    runtime.register_unloader("flux-diffusers", _unload_pipe)
    _PIPE = pipe
    return pipe


def _diffusers_image(prompt: str, seed: int, out: Path, w: int, h: int, plan: dict) -> None:
    import torch
    pipe = _diffusers_pipe(plan)
    img = pipe(prompt, guidance_scale=0.0, num_inference_steps=4, max_sequence_length=256, width=w, height=h,
               generator=torch.Generator("cpu").manual_seed(seed)).images[0]
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)


def available(plan: dict) -> bool:
    return plan.get("flux", "none") != "none" and config.image_backend() != "pollinations"


def keyframe(prompt: str, seed: int, out: Path, w: int, h: int, plan: dict) -> str:
    """-> name of the route that produced `out`. Raises PipelineError when no FLUX route works (the caller then uses cinematic.make_image)."""
    backend, errors = config.image_backend(), []
    routes = []
    if backend in ("auto", "comfy") and comfy.up():
        routes.append(("comfy", lambda: comfy.flux_keyframe(prompt, seed, out, w, h, plan)))
    if backend in ("auto", "flux") and diffusers_ok() and env("IMAGE_MODEL", "zimage").lower() == "flux":
        routes.append(("diffusers", lambda: _diffusers_image(prompt, seed, out, w, h, plan)))
    for name, fn in routes:
        try:
            fn()
            if out.is_file() and out.stat().st_size > 8_000:
                return "flux-" + name
            raise PipelineError("no image written")
        except Exception as e:  # noqa: BLE001
            errors.append(f"{name}: {type(e).__name__}: {str(e)[:100]}")
            log("flux", errors[-1])
            out.unlink(missing_ok=True)
            runtime.release_memory("flux failure")
    raise PipelineError("FLUX unavailable: " + ("; ".join(errors) or "no ComfyUI server and no diffusers install"))

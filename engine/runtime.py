"""Memory and disk discipline for ephemeral runners.

The 3D pipeline loads five different heavy things in one job (headless Chromium, an Ollama LLM, FLUX, Wan 2.2, TTS / TangoFlux models).
They must NEVER be resident together, so every heavy stage runs inside `with stage("name"):` and, when it ends (normally or by error):

  1. every registered unloader runs (Ollama `keep_alive: 0`, ComfyUI `/free`, the Playwright browser registry, TTS / SFX model caches)
  2. gc.collect() twice, then torch.cuda.empty_cache() + ipc_collect() when torch is already imported
  3. RAM / VRAM / disk are logged before and after, so a leak shows up in the log of the stage that caused it

Nothing here imports torch unless something else already did, so a CPU smoke test never pays for it.
"""
from __future__ import annotations

import contextlib
import gc
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Callable, Iterator

from .core import env_int, log

_UNLOADERS: dict[str, Callable[[], None]] = {}


def register_unloader(name: str, fn: Callable[[], None]) -> None:
    """Register something that frees memory (idempotent; last registration for a name wins)."""
    _UNLOADERS[name] = fn


def unregister_unloader(name: str) -> None:
    _UNLOADERS.pop(name, None)


# ------------------------------------------------------------------ probes
def ram_mb() -> dict:
    """{'total','available'} in MB from /proc/meminfo ({} on platforms without it)."""
    try:
        info = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            k, _, v = line.partition(":")
            if k in ("MemTotal", "MemAvailable"):
                info[k] = int(v.split()[0]) // 1024
        return {"total": info.get("MemTotal", 0), "available": info.get("MemAvailable", 0)}
    except (OSError, ValueError):
        return {}


def vram_mb() -> dict:
    """{'free','total'} in MB when torch + CUDA are already loaded, else {} (never imports torch itself)."""
    torch = sys.modules.get("torch")
    try:
        if torch is not None and torch.cuda.is_available():
            free, total = torch.cuda.mem_get_info()
            return {"free": int(free) // 2**20, "total": int(total) // 2**20}
    except Exception:  # noqa: BLE001
        pass
    return {}


def disk_free_gb(path: str | Path = ".") -> float:
    try:
        return round(shutil.disk_usage(str(path)).free / 1e9, 1)
    except OSError:
        return 0.0


def snapshot(path: str | Path = ".") -> dict:
    return {"ram_avail_mb": ram_mb().get("available"), "vram_free_mb": vram_mb().get("free"), "disk_free_gb": disk_free_gb(path)}


# ------------------------------------------------------------------ release
def release_memory(tag: str = "") -> dict:
    """Run every unloader, collect garbage, empty the CUDA cache. Never raises."""
    for name, fn in list(_UNLOADERS.items()):
        try:
            fn()
        except Exception as e:  # noqa: BLE001 - one broken unloader must not block the others
            log("memory", f"unloader '{name}' failed ({type(e).__name__}: {str(e)[:100]})")
    gc.collect()
    gc.collect()
    torch = sys.modules.get("torch")
    if torch is not None:
        try:
            if torch.cuda.is_available():
                torch.cuda.synchronize()
                torch.cuda.empty_cache()
                torch.cuda.ipc_collect()
        except Exception as e:  # noqa: BLE001
            log("memory", f"cuda cleanup skipped ({type(e).__name__}: {str(e)[:80]})")
    snap = snapshot()
    if tag:
        log("memory", f"released after {tag}: {snap}")
    return snap


@contextlib.contextmanager
def stage(name: str, report: dict | None = None, free_before: bool = True) -> Iterator[None]:
    """Heavy-stage guard: log resources, time the stage, ALWAYS free everything afterwards (even on an exception)."""
    if free_before:
        release_memory()                      # whatever the previous stage left resident (LLM, browser, ComfyUI models) goes first
    t0 = time.time()
    before = snapshot()
    log("stage", f"{name}: start {before}")
    try:
        yield
    finally:
        after = release_memory()
        secs = round(time.time() - t0, 1)
        log("stage", f"{name}: done in {secs}s {after}")
        if report is not None:
            report.setdefault("resources", {})[name] = {"seconds": secs, "before": before, "after": after}


# ------------------------------------------------------------------ disk
def clean_paths(paths: list[Path], keep: tuple[str, ...] = ()) -> int:
    """Delete files / folders, return freed MB. `keep` = path fragments that are never deleted."""
    freed = 0
    for p in paths:
        try:
            if not p.exists() or any(k in str(p) for k in keep):
                continue
            size = sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.is_dir() else p.stat().st_size
            shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
            freed += size // 2**20
        except OSError:
            continue
    return freed


def ensure_disk(path: str | Path, need_gb: float, what: str) -> None:
    """Fail EARLY (clear message) instead of half-way through a 20 GB model download."""
    free = disk_free_gb(path)
    if free and free < need_gb:
        from .core import PipelineError
        raise PipelineError(f"{what}: needs about {need_gb:.0f} GB free, only {free} GB left on {path}")


def models_root() -> Path:
    """One folder for every model weight (ENGINE_MODELS_DIR; the workflow points it at the cached volume)."""
    p = Path(os.environ.get("ENGINE_MODELS_DIR") or Path.home() / ".cache" / "microflow-models")
    p.mkdir(parents=True, exist_ok=True)
    return p


def min_free_gb() -> int:
    return env_int("ENGINE_MIN_FREE_GB", 6)

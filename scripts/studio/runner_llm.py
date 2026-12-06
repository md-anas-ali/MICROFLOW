"""OPTIONAL runner-side open model (priority tier 'a'): llama.cpp's llama-server + a small GGUF model, started on the
GitHub runner (CPU only). Enabled with STUDIO_RUNNER_MODEL=1. Everything is best-effort: if the download or start
fails, the pipeline silently continues with free API providers. Honest limits: 3B-class CPU models are slow and weak
in Bangla, so only tasks marked runner_ok use it and every answer must pass validation.
Needs outbound access to github.com (binary) and huggingface.co (weights)."""
from __future__ import annotations

import io
import os
import subprocess
import time
import urllib.request
import zipfile
from pathlib import Path

from .common import env, http_json, log

PORT = 8089


def start(workdir: Path) -> tuple[subprocess.Popen, str, str] | None:
    repo = env("STUDIO_RUNNER_REPO", "Qwen/Qwen2.5-3B-Instruct-GGUF")
    fname = env("STUDIO_RUNNER_FILE", "qwen2.5-3b-instruct-q4_k_m.gguf")
    try:
        rel = http_json("https://api.github.com/repos/ggml-org/llama.cpp/releases/latest", timeout=30)
        asset = next(a for a in rel["assets"] if "bin-ubuntu-x64" in a["name"] and a["name"].endswith(".zip") and "vulkan" not in a["name"] and "rocm" not in a["name"])
        bindir = workdir / "llama"
        bindir.mkdir(parents=True, exist_ok=True)
        log("runner", f"downloading {asset['name']}")
        with zipfile.ZipFile(io.BytesIO(urllib.request.urlopen(asset["browser_download_url"], timeout=300).read())) as z:
            z.extractall(bindir)
        server = next(bindir.rglob("llama-server"))
        server.chmod(0o755)
        model = workdir / fname
        if not model.exists():
            log("runner", f"downloading model {repo}/{fname}")
            urllib.request.urlretrieve(f"https://huggingface.co/{repo}/resolve/main/{fname}", model)
        proc = subprocess.Popen([str(server), "-m", str(model), "--port", str(PORT), "-c", "6144", "-t", str(os.cpu_count() or 4)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={**os.environ, "LD_LIBRARY_PATH": str(server.parent)})
        for _ in range(120):
            time.sleep(2)
            try:
                if http_json(f"http://127.0.0.1:{PORT}/health", timeout=3).get("status") == "ok":
                    log("runner", f"open model ready: {repo}/{fname}")
                    return proc, f"http://127.0.0.1:{PORT}/v1", fname
            except Exception:  # noqa: BLE001
                pass
        proc.kill()
    except Exception as e:  # noqa: BLE001
        log("runner", f"not available ({type(e).__name__}: {str(e)[:120]}); using API providers only")
    return None

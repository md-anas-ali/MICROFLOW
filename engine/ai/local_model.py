"""Runner-side open model (priority tier 'a'): llama.cpp's llama-server + Qwen3-4B (Q4_K_M), started on the GitHub
runner (CPU only). Started lazily, only when every cloud tier is exhausted (ENGINE_LOCAL_MODELS=1). Everything is best-effort: if the download or start fails, or an answer fails
validation, the pipeline continues with the free API providers.
Honest limits: a 4B CPU model is slow and its drawings are simple; its output goes through the same validators and QC.
Needs outbound access to github.com (binary) and huggingface.co (weights).
Env: ENGINE_RUNNER_REPO (Qwen/Qwen3-4B-GGUF), ENGINE_RUNNER_FILE (Qwen3-4B-Q4_K_M.gguf), ENGINE_RUNNER_SHA256 (optional)."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import time
import urllib.request
from pathlib import Path

from ..core import env, env_int, http_json, log

PORT = 8089
# Pinned llama.cpp build: same tag + SHA-256 as internal/localmodel/spec.go (linux/amd64).
TAG = "b11982"
ARCHIVE = f"llama-{TAG}-bin-ubuntu-x64.tar.gz"
URL = f"https://github.com/ggml-org/llama.cpp/releases/download/{TAG}/{ARCHIVE}"
SHA256 = "a7e6cc16d423fc88c204a8d8e646c1d11b1d0de9ec4a56942f6c02936e9bf09c"
MODEL_MIN, MODEL_MAX = 2_000_000_000, 3_300_000_000   # Qwen3-4B Q4_K_M is about 2.5 GB


def llama_home(workdir: Path) -> Path:
    """Folder for the llama.cpp archive + extracted binaries.
    The CLI wipes `workdir` on every run, so the binary lives in a SEPARATE folder that the workflow keeps in
    actions/cache (ENGINE_LLAMA_DIR). Without the env var it falls back to workdir (old behaviour)."""
    d = env("ENGINE_LLAMA_DIR")
    p = Path(d) if d else workdir
    p.mkdir(parents=True, exist_ok=True)
    return p


def _download(url: str, dest: Path, timeout: int) -> None:
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "microflow-engine"})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(tmp, "wb") as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
    tmp.replace(dest)


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def _safe_extract(tar: tarfile.TarFile, dest: Path) -> None:
    root = dest.resolve()
    for m in tar.getmembers():
        t = (dest / m.name).resolve()
        if root != t and root not in t.parents:
            raise RuntimeError("unsafe path in archive")
        if m.issym() or m.islnk():
            l = (t.parent / m.linkname).resolve()
            if root != l and root not in l.parents:
                raise RuntimeError("unsafe link in archive")
    tar.extractall(dest)


def start(workdir: Path) -> tuple[subprocess.Popen, str, str] | None:
    repo = env("ENGINE_RUNNER_REPO", "Qwen/Qwen3-4B-GGUF")
    fname = env("ENGINE_RUNNER_FILE", "Qwen3-4B-Q4_K_M.gguf")
    try:
        home = llama_home(workdir)
        bindir = home / f"llama-{TAG}"          # tag in the name: a new TAG never reuses a stale cache
        server = next(bindir.rglob("llama-server"), None) if bindir.exists() else None
        if server is None:
            arc = home / ARCHIVE
            if not arc.exists():
                log("runner", f"downloading llama.cpp {TAG}")
                _download(URL, arc, 300)
            if _sha(arc) != SHA256:
                arc.unlink(missing_ok=True)
                raise RuntimeError("llama.cpp archive hash mismatch")
            bindir.mkdir(parents=True, exist_ok=True)
            with tarfile.open(arc, "r:gz") as t:
                _safe_extract(t, bindir)
            arc.unlink(missing_ok=True)          # keep the cache small: only the extracted binaries stay
            server = next(bindir.rglob("llama-server"))
        else:
            log("runner", f"llama.cpp {TAG} found in cache - no download")
        server.chmod(0o755)
        model = workdir / fname
        if not model.exists():
            log("runner", f"downloading model {repo}/{fname}")
            _download(f"https://huggingface.co/{repo}/resolve/main/{fname}", model, 900)
        if not MODEL_MIN <= model.stat().st_size <= MODEL_MAX:
            model.unlink(missing_ok=True)
            raise RuntimeError("model file size outside the expected range")
        want = env("ENGINE_RUNNER_SHA256").lower()
        if want and _sha(model) != want:
            model.unlink(missing_ok=True)
            raise RuntimeError("model SHA-256 mismatch")
        proc = subprocess.Popen(
            [str(server), "-m", str(model), "--host", "127.0.0.1", "--port", str(PORT), "-c", "8192",
             "-t", str(os.cpu_count() or 4), "--jinja"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env={**os.environ, "LD_LIBRARY_PATH": str(server.parent)})
        for _ in range(150):
            time.sleep(2)
            if proc.poll() is not None:
                raise RuntimeError(f"llama-server exited early (code {proc.returncode})")
            try:
                if http_json(f"http://127.0.0.1:{PORT}/health", timeout=3).get("status") == "ok":
                    log("runner", f"open model ready: {repo}/{fname}")
                    return proc, f"http://127.0.0.1:{PORT}/v1", "qwen3-4b-q4_k_m"
            except Exception:  # noqa: BLE001
                pass
        proc.kill()
        raise RuntimeError("llama-server did not become ready in time")
    except Exception as e:  # noqa: BLE001
        log("runner", f"not available ({type(e).__name__}: {str(e)[:140]}); using API providers only")
    return None


class LocalModel:
    """Adapter the router expects from its local factory: .url and .spec(label, qwen, timeout)."""

    class spec:
        label, qwen, timeout = "qwen3-4b-q4_k_m", True, 240

    def __init__(self, workdir: Path):
        self.workdir, self.proc, self.url = workdir, None, ""

    def start(self):
        started = start(self.workdir)
        if not started:
            return None
        self.proc, self.url, _ = started
        return self

    def stop(self) -> None:
        if self.proc:
            self.proc.kill()
            self.proc = None


# ==================================================================== Ollama (Stage 1: Qwen 2.5)
# The router's last-resort slot ("runner") only needs an OpenAI-compatible URL, and Ollama serves one at /v1. So Ollama plugs in without touching
# the router's prompt / validation / repair machinery. With LLM_BACKEND=ollama it is the ONLY route; with auto it backs the gateway up.
OLLAMA_HOST = "127.0.0.1"
OLLAMA_PORT = int(os.environ.get("OLLAMA_PORT") or 11434)


def ollama_base() -> str:
    return (env("OLLAMA_HOST_URL") or f"http://{OLLAMA_HOST}:{OLLAMA_PORT}").rstrip("/")


def ollama_up(timeout: float = 2.5) -> bool:
    try:
        http_json(ollama_base() + "/api/version", timeout=timeout)
        return True
    except Exception:  # noqa: BLE001
        return False


def ollama_models() -> list[str]:
    try:
        return [m.get("name", "") for m in http_json(ollama_base() + "/api/tags", timeout=10).get("models", [])]
    except Exception:  # noqa: BLE001
        return []


def _has_model(model: str) -> bool:
    have = ollama_models()
    return model in have or (":" not in model and f"{model}:latest" in have)


def ollama_pull(model: str, timeout: int = 1800) -> None:
    """Pull a model through the Ollama API (streamed, so a stalled download is noticed). No-op when it is already there."""
    if _has_model(model):
        log("ollama", f"{model} already present")
        return
    log("ollama", f"pulling {model} (cached after the first run)")
    req = urllib.request.Request(ollama_base() + "/api/pull", data=json.dumps({"model": model, "stream": True}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    t0, last = time.time(), 0.0
    with urllib.request.urlopen(req, timeout=120) as r:
        for line in r:
            if time.time() - t0 > timeout:
                raise TimeoutError(f"ollama pull {model} took more than {timeout}s")
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("error"):
                raise RuntimeError("ollama pull failed: " + str(ev["error"])[:160])
            if ev.get("total") and time.time() - last > 20:
                last = time.time()
                log("ollama", f"  {ev.get('status', '')} {100 * (ev.get('completed') or 0) // ev['total']}%")
    if not _has_model(model):
        raise RuntimeError(f"ollama pull of {model} finished but the model is not listed")


def ollama_unload(model: str) -> None:
    """keep_alive=0 makes Ollama free the model's RAM / VRAM immediately (the server stays up)."""
    if not ollama_up(1.5):
        return
    try:
        http_json(ollama_base() + "/api/generate", method="POST", body={"model": model, "keep_alive": 0, "prompt": ""}, timeout=30)
    except Exception:  # noqa: BLE001
        pass


class OllamaModel:
    """Adapter the router expects from its local factory: .url and .spec(label, qwen, timeout). `start()` returns self or None."""

    def __init__(self, workdir: Path, model: str | None = None):
        self.workdir, self.proc, self.url, self.model = workdir, None, "", model or env("OLLAMA_MODEL") or "qwen2.5:1.5b"
        self.spawned = False
        self.spec = type("spec", (), {"label": self.model, "qwen": False, "timeout": env_int("ENGINE_OLLAMA_TIMEOUT", 600)})   # Qwen2.5 has no /no_think switch (that is Qwen3)

    def _serve(self) -> None:
        if ollama_up():
            return
        exe = shutil.which("ollama")
        if not exe:
            if env("ENGINE_OLLAMA_AUTO_INSTALL") == "1":
                log("ollama", "installing Ollama (official install script)")
                subprocess.run("curl -fsSL https://ollama.com/install.sh | sh", shell=True, check=True, timeout=900)
                exe = shutil.which("ollama")
            if not exe:
                raise RuntimeError("the `ollama` binary is not installed (the workflow installs it; or set ENGINE_OLLAMA_AUTO_INSTALL=1)")
        server_env = {**os.environ, "OLLAMA_HOST": f"{OLLAMA_HOST}:{OLLAMA_PORT}", "OLLAMA_KEEP_ALIVE": env("OLLAMA_KEEP_ALIVE", "10m"),
                      "OLLAMA_MAX_LOADED_MODELS": "1", "OLLAMA_NUM_PARALLEL": "1", "OLLAMA_FLASH_ATTENTION": "1",
                      "OLLAMA_CONTEXT_LENGTH": env("OLLAMA_CONTEXT_LENGTH", "8192")}
        if env("ENGINE_MODELS_DIR"):
            server_env.setdefault("OLLAMA_MODELS", str(Path(env("ENGINE_MODELS_DIR")) / "ollama"))
        self.proc = subprocess.Popen([exe, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=server_env)
        self.spawned = True
        for _ in range(60):
            time.sleep(1)
            if self.proc.poll() is not None:
                raise RuntimeError(f"ollama serve exited early (code {self.proc.returncode})")
            if ollama_up(1.5):
                return
        raise RuntimeError("ollama serve did not answer in 60 s")

    def start(self):
        try:
            self._serve()
            ollama_pull(self.model, env_int("ENGINE_OLLAMA_PULL_TIMEOUT", 1800))
            self.url = ollama_base() + "/v1"
            from .. import runtime
            runtime.register_unloader("ollama", lambda: ollama_unload(self.model))
            log("ollama", f"ready: {self.model} at {self.url}")
            return self
        except Exception as e:  # noqa: BLE001 - the router then reports "no model answered" and the pipeline uses its fallbacks
            log("ollama", f"not available ({type(e).__name__}: {str(e)[:160]})")
            self.stop()
            return None

    def unload(self) -> None:
        ollama_unload(self.model)

    def stop(self) -> None:
        ollama_unload(self.model)
        if self.proc and self.spawned:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=15)
            except Exception:  # noqa: BLE001
                self.proc.kill()
        self.proc = None
        if self.url:
            from .. import runtime
            runtime.unregister_unloader("ollama")
        self.url = ""

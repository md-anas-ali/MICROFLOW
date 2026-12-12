"""Runner-side open model (priority tier 'a'): llama.cpp's llama-server + Qwen3-4B (Q4_K_M), started on the GitHub
runner (CPU only). Started lazily, only when every cloud tier is exhausted (ENGINE_LOCAL_MODELS=1). Everything is best-effort: if the download or start fails, or an answer fails
validation, the pipeline continues with the free API providers.
Honest limits: a 4B CPU model is slow and its drawings are simple; its output goes through the same validators and QC.
Needs outbound access to github.com (binary) and huggingface.co (weights).
Env: ENGINE_RUNNER_REPO (Qwen/Qwen3-4B-GGUF), ENGINE_RUNNER_FILE (Qwen3-4B-Q4_K_M.gguf), ENGINE_RUNNER_SHA256 (optional)."""
from __future__ import annotations

import hashlib
import os
import subprocess
import tarfile
import time
import urllib.request
from pathlib import Path

from ..core import env, http_json, log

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

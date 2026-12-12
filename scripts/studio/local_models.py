"""LAST-RESORT local model: Qwen3-4B (GGUF Q4_K_M, ~2.5 GB), run with llama.cpp on the Actions runner.

The cloud tiers (Gemini, Groq, Cerebras, Mistral, OpenRouter :free, Cloudflare) do the work. This model is started LAZILY and
only when every one of them is exhausted (see Finder.ask / Finder.set_local), so a normal run never downloads or loads it.
The big Qwen3-14B that used to hang the runner is gone. The small model is limited by design: it only gets short text tasks
(research, script, storyboard); drawing code (characters, scenes) stays with the code-drawn fallback unless STUDIO_LOCAL_ART=1.

The old keys "qwen14", "gemma" and "qwen8" are kept as ALIASES of "qwen4" so old workflow inputs / env values still work.

Release layout (created by .github/workflows/upload-models.yml or scripts/models/upload_models.sh):
  tag STUDIO_MODELS_TAG (default "models-v1"), for each model file F:
    F.part000 F.part001 ...   (every part < 2 GiB, GitHub's per-asset limit)
    F.manifest.json           {"file","bytes","sha256","parts":[{"name","bytes","sha256"}]}
  If the release copy is missing, the file is downloaded from Hugging Face instead (STUDIO_MODEL_HF_FALLBACK, default on).

Memory / disk safety (ubuntu-latest: 16 GB RAM; the 4B model needs ~4 GB):
  * start() launches llama-server once and stop() KILLS it and waits until the RAM is really free.
  * Parts are appended to the model file one by one and deleted right after (peak disk = model + one part).
  * A model that needs more RAM than the machine has is refused up front (the caller then fails the task cleanly).
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

from . import runner_llm as R
from .common import PipelineError, env, env_int, http_json, log, truthy

PORT = 8089
PART_BYTES = 1_900_000_000          # < 2 GiB (2_147_483_648) with a safe margin


@dataclass(frozen=True)
class ModelSpec:
    key: str
    label: str
    filename: str
    hf_repo: str
    ram_gb: float          # RAM the loaded model + KV cache needs
    size_min: int
    size_max: int
    qwen: bool
    ctx: int
    timeout: int           # seconds for one completion


SPECS: dict[str, ModelSpec] = {
    # Qwen3-4B Q4_K_M is ~2.5 GB on disk (2 release parts of <1.9 GB); loaded it needs ~3 GB + KV cache (ctx 8192 ~ 1.2 GB).
    "qwen4": ModelSpec("qwen4", "qwen3-4b-q4_k_m", "Qwen3-4B-Q4_K_M.gguf", "Qwen/Qwen3-4B-GGUF",
                       4.5, 2_000_000_000, 3_300_000_000, True, 8192, 240),
}
ALIASES = {"qwen14": "qwen4", "gemma": "qwen4", "qwen8": "qwen4", "qwen": "qwen4", "all": "qwen4"}   # old names -> the one model
MODEL_KEY = "qwen4"


def canon(key: str) -> str:
    """Old model keys (gemma / qwen8) resolve to the single model."""
    return ALIASES.get(key, key)


class ModelUnavailable(PipelineError):
    """This local model cannot be used right now (no RAM / not in the release / start failed): use the backup."""


# ------------------------------------------------------------------ system ----
def _meminfo() -> dict[str, float]:
    out: dict[str, float] = {}
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            k, v = line.split(":", 1)
            out[k] = float(v.split()[0]) / 1024 / 1024          # kB -> GB
    except Exception:  # noqa: BLE001
        pass
    return out


def mem_total_gb() -> float:
    return _meminfo().get("MemTotal", 0.0)


def mem_available_gb() -> float:
    return _meminfo().get("MemAvailable", 0.0)


def free_disk_gb(path: Path) -> float:
    return shutil.disk_usage(path).free / 1e9


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for c in iter(lambda: f.read(1 << 22), b""):
            h.update(c)
    return h.hexdigest()


# ---------------------------------------------------------------- download ----
def release_repo() -> str:
    return env("STUDIO_MODELS_REPO") or env("GITHUB_REPOSITORY") or env("GITHUB_REPO")


def release_tag() -> str:
    return env("STUDIO_MODELS_TAG", "models-v1")


def fetch_release_asset(name: str, out: Path) -> None:
    """Download one release asset. `gh` (works for private repos with GH_TOKEN) first, plain HTTPS second."""
    repo, tag = release_repo(), release_tag()
    if not repo:
        raise ModelUnavailable("no repository set for the model release (GITHUB_REPOSITORY / STUDIO_MODELS_REPO)")
    out.parent.mkdir(parents=True, exist_ok=True)
    token = env("GH_TOKEN") or env("GITHUB_TOKEN")
    if shutil.which("gh") and token:
        r = subprocess.run(["gh", "release", "download", tag, "-R", repo, "-p", name, "-O", str(out), "--clobber"],
                           capture_output=True, text=True, env={**os.environ, "GH_TOKEN": token}, timeout=env_int("STUDIO_MODEL_DL_MAX_S", 900))
        if r.returncode == 0 and out.exists():
            return
        err = (r.stderr or "")[-200:]
        if "not found" in err.lower() or "no assets match" in err.lower():
            raise ModelUnavailable(f"release asset {name} not found in {repo}@{tag}")
        log("models", f"gh download failed ({err.strip()[:120]}); trying plain HTTPS")
    url = f"https://github.com/{repo}/releases/download/{tag}/{name}"
    req = urllib.request.Request(url, headers={"User-Agent": "microflow-studio", **({"Authorization": "Bearer " + token} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=60) as r, open(out, "wb") as f:
            shutil.copyfileobj(r, f, 1 << 22)
    except urllib.error.HTTPError as e:
        raise ModelUnavailable(f"release asset {name}: HTTP {e.code}") from e


def _hf_fallback(spec: ModelSpec, dest: Path) -> None:
    url = f"https://huggingface.co/{spec.hf_repo}/resolve/main/{spec.filename}"
    log("models", f"release copy missing; downloading {spec.filename} from Hugging Face (fallback)")
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "microflow-studio"})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f, 1 << 22)
    tmp.replace(dest)


def fetch_model(spec: ModelSpec, workdir: Path, fetch: Callable[[str, Path], None] = fetch_release_asset) -> Path:
    """Return the path of the merged GGUF (downloading/merging if needed). Raises ModelUnavailable."""
    dest = workdir / spec.filename
    if dest.exists() and spec.size_min <= dest.stat().st_size <= spec.size_max:
        return dest
    dest.unlink(missing_ok=True)
    need = spec.size_max / 1e9 + PART_BYTES / 1e9 + 1.0
    if free_disk_gb(workdir) < need:
        raise ModelUnavailable(f"not enough free disk for {spec.filename} ({free_disk_gb(workdir):.1f} GB free, {need:.1f} needed)")
    mf_path = workdir / (spec.filename + ".manifest.json")
    try:
        fetch(spec.filename + ".manifest.json", mf_path)
        manifest = json.loads(mf_path.read_text(encoding="utf-8"))
        parts = manifest["parts"]
        assert parts and all("name" in p and "sha256" in p for p in parts)
    except ModelUnavailable:
        if truthy("STUDIO_MODEL_HF_FALLBACK", True):
            try:
                _hf_fallback(spec, dest)
            except Exception as e:  # noqa: BLE001
                dest.unlink(missing_ok=True)
                raise ModelUnavailable(f"{spec.filename}: not in the release and Hugging Face fallback failed ({type(e).__name__})") from e
            return _check_size(spec, dest, None)
        raise
    finally:
        mf_path.unlink(missing_ok=True)
    tmp = workdir / (spec.filename + ".merging")
    tmp.unlink(missing_ok=True)
    whole = hashlib.sha256()
    log("models", f"{spec.filename}: merging {len(parts)} part(s) from the release")
    try:
        for p in parts:
            part = workdir / p["name"]
            for attempt in (1, 2):
                fetch(p["name"], part)
                if sha256_file(part) == p["sha256"]:
                    break
                part.unlink(missing_ok=True)
                if attempt == 2:
                    raise ModelUnavailable(f"part {p['name']} is corrupt (SHA-256 mismatch twice)")
            with open(part, "rb") as src, open(tmp, "ab") as dst:
                for c in iter(lambda: src.read(1 << 22), b""):
                    dst.write(c)
                    whole.update(c)
            part.unlink(missing_ok=True)                       # keep peak disk = merged file + one part
        if manifest.get("sha256") and whole.hexdigest() != manifest["sha256"]:
            raise ModelUnavailable(f"{spec.filename}: merged file SHA-256 mismatch")
        tmp.replace(dest)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return _check_size(spec, dest, manifest.get("bytes"))


def _check_size(spec: ModelSpec, dest: Path, want: int | None) -> Path:
    n = dest.stat().st_size
    if not spec.size_min <= n <= spec.size_max or (want and n != int(want)):
        dest.unlink(missing_ok=True)
        raise ModelUnavailable(f"{spec.filename}: unexpected size {n}")
    return dest


# ------------------------------------------------------------------ runtime ----
def ensure_llama(workdir: Path) -> Path:
    home = R.llama_home(workdir)                 # cached folder (STUDIO_LLAMA_DIR) survives the work-dir wipe
    bindir = home / f"llama-{R.TAG}"
    server = next(bindir.rglob("llama-server"), None) if bindir.exists() else None
    if server is None:
        arc = home / R.ARCHIVE
        if not arc.exists():
            log("models", f"downloading llama.cpp {R.TAG}")
            R._download(R.URL, arc, 300)
        if R._sha(arc) != R.SHA256:
            arc.unlink(missing_ok=True)
            raise ModelUnavailable("llama.cpp archive hash mismatch")
        bindir.mkdir(parents=True, exist_ok=True)
        with tarfile.open(arc, "r:gz") as t:
            R._safe_extract(t, bindir)
        arc.unlink(missing_ok=True)
        server = next(bindir.rglob("llama-server"))
    else:
        log("models", f"llama.cpp {R.TAG} found in cache - no download")
    server.chmod(0o755)
    return server


class Runner:
    """A loaded model: what Finder needs to talk to it."""

    def __init__(self, spec: ModelSpec, url: str, proc: subprocess.Popen | None):
        self.spec, self.url, self.proc = spec, url, proc


def _port_free(port: int) -> bool:
    import socket
    with contextlib.closing(socket.socket()) as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def start_server(spec: ModelSpec, model: Path, server: Path, port: int = PORT) -> Runner:
    ctx = env_int("STUDIO_LOCAL_CTX", spec.ctx)
    threads = env_int("STUDIO_LOCAL_THREADS", os.cpu_count() or 4)
    base = [str(server), "-m", str(model), "--host", "127.0.0.1", "--port", str(port), "-c", str(ctx), "-t", str(threads), "--jinja", "-np", "1"]
    last = ""
    for extra in (["--cache-ram", "0"], []):                    # newer builds keep a RAM prompt cache: switch it off; old builds reject the flag
        proc = subprocess.Popen(base + extra, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                                env={**os.environ, "LD_LIBRARY_PATH": str(server.parent)})
        t0 = time.time()
        while time.time() - t0 < env_int("STUDIO_LOCAL_START_TIMEOUT", 180):
            time.sleep(2)
            if proc.poll() is not None:
                last = (proc.stderr.read() or "")[-300:] if proc.stderr else ""
                break
            try:
                if http_json(f"http://127.0.0.1:{port}/health", timeout=3).get("status") == "ok":
                    log("models", f"{spec.label} ready in {time.time() - t0:.0f}s (ctx {ctx}, {threads} threads)")
                    return Runner(spec, f"http://127.0.0.1:{port}/v1", proc)
            except Exception:  # noqa: BLE001
                pass
        else:
            proc.kill()
            raise ModelUnavailable(f"{spec.label}: llama-server did not become ready in time")
        proc.wait(timeout=10)
    raise ModelUnavailable(f"{spec.label}: llama-server exited early ({last.strip()[-160:]})")


def stop_server(r: Runner, wait_s: int = 45) -> None:
    """Kill the server and WAIT until its memory is really back (the next model must not overlap)."""
    before = mem_available_gb()
    if r.proc and r.proc.poll() is None:
        r.proc.terminate()
        try:
            r.proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            r.proc.kill()
            r.proc.wait(timeout=20)
    t0 = time.time()
    port = int(r.url.rsplit(":", 1)[1].split("/")[0])
    while time.time() - t0 < wait_s and not _port_free(port):
        time.sleep(0.5)
    want = min(before + r.spec.ram_gb * 0.6, mem_total_gb() * 0.85) if before else 0
    while time.time() - t0 < wait_s and want and mem_available_gb() < want:
        time.sleep(1)
    log("models", f"{r.spec.label} unloaded (RAM available {before:.1f} -> {mem_available_gb():.1f} GB)")


class Manager:
    """Loads the single local model (once) and unloads it at the end."""

    def __init__(self, workdir: Path):
        self.work = workdir
        self.server: Path | None = None
        self.disabled: dict[str, str] = {}

    def usable(self, key: str) -> str | None:
        """None if the model may be tried, else the reason it is skipped."""
        key = canon(key)
        if key in self.disabled:
            return self.disabled[key]
        spec = SPECS[key]
        total = mem_total_gb()
        if total and total < spec.ram_gb + 1.0 and not truthy("STUDIO_LOCAL_IGNORE_RAM"):
            return f"needs ~{spec.ram_gb:.0f} GB RAM, this machine has {total:.1f} GB"
        return None

    def start(self, key: str) -> Runner | None:
        """Download (if needed) and start the model. Returns the loaded Runner, or None when it cannot be used."""
        key = canon(key)
        spec = SPECS[key]
        why = self.usable(key)
        if why:
            self.disabled[key] = why
            log("models", f"{spec.label}: skipped - {why}")
            return None
        try:
            for other in SPECS.values():                       # free disk: only the model in use stays
                if other.key != key:
                    (self.work / other.filename).unlink(missing_ok=True)
            model = fetch_model(spec, self.work)
            self.server = self.server or ensure_llama(self.work)
            return start_server(spec, model, self.server)
        except ModelUnavailable as e:
            self.disabled[key] = str(e)
            log("models", f"{spec.label}: not available - {e}")
        except Exception as e:  # noqa: BLE001 - a local model must never break the run
            self.disabled[key] = f"{type(e).__name__}: {str(e)[:120]}"
            log("models", f"{spec.label}: failed to start ({self.disabled[key]})")
        return None

    @staticmethod
    def stop(runner: Runner | None) -> None:
        if runner:
            stop_server(runner)

    @contextlib.contextmanager
    def session(self, key: str) -> Iterator[Runner | None]:
        """Yield a loaded Runner, or None when the model cannot be used (caller falls back to the cloud providers)."""
        runner = self.start(key)
        try:
            yield runner
        finally:
            self.stop(runner)

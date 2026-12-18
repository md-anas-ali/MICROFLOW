#!/usr/bin/env python3
"""
MICROFLOW - Hardware-agnostic, zero-waste ephemeral GPU runner connector
========================================================================

Turns any free cloud-GPU machine (Modal, Hugging Face Space, Kaggle, Lightning AI,
Saturn Cloud, Colab, Paperspace, anything else) into a GitHub Actions self-hosted
runner for md-anas-ali/MICROFLOW. Labels: self-hosted, linux, x64, gpu.

Default mode = EPHEMERAL (GitHub's --ephemeral flag):
  register  ->  take exactly ONE job  ->  GitHub deregisters the runner  ->  the machine shuts itself down.
A runner that is never given a job (idle timeout) deregisters and shuts down as well, so an idle
GPU never burns free quota. Use --persistent only for a long-lived manually managed runner.

Hardware-agnostic: the GPU is detected at runtime through nvidia-smi / CUDA device nodes / ROCm /
OptiX / torch. No GPU model name is ever inspected or compared - any current or future accelerator
that exposes one of those interfaces is accepted.

Runner name:  gpu-<platform>-<random_id>     (fresh random id per ephemeral launch -> never collides)

Authentication (at least one)
  RUNNER_TOKEN         short-lived registration token. wake_gpu_pool.py creates one per wake, so the
                       provider never sees your PAT. Optional RUNNER_REMOVE_TOKEN lets the script
                       deregister an idle runner without a PAT.
  GITHUB_PAT           PAT with repo admin rights (classic: `repo`, fine-grained: Administration R/W).
                       The script then fetches its own registration / remove tokens.

Environment variables / flags
  MICROFLOW_REPO / --repo            owner/name                       (default md-anas-ali/MICROFLOW)
  RUNNER_PLATFORM / --platform       force the platform id            (default: auto-detect)
  RUNNER_SUFFIX / --suffix           force the random id part
  RUNNER_DIR / --dir                 install directory                (default ~/microflow-runner)
  RUNNER_EXTRA_LABELS / --extra-labels   extra comma separated labels (the wake engine adds a per-run label)
  RUNNER_IDLE_TIMEOUT / --idle-timeout   seconds to wait for a job before giving up (default 900, 0 = never)
  --persistent                       long-lived runner (re-registers after every job / crash)
  --no-shutdown                      do not stop the machine at the end (the notebook does it itself)
  --allow-no-gpu                     no GPU? register anyway with label `cpu` instead of `gpu`
  --no-gpu-check                     skip detection and always label the runner `gpu`
  GPU_SHUTDOWN_WEBHOOK / GPU_SHUTDOWN_COMMAND   generic stop hooks for providers without a built-in one

Only the Python standard library is used.
"""
from __future__ import annotations

import argparse
import getpass
import glob
import importlib.util
import json
import os
import platform as py_platform
import re
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_REPO = "md-anas-ali/MICROFLOW"
BASE_LABELS = ["self-hosted", "linux", "x64"]
FALLBACK_RUNNER_VERSION = "2.321.0"   # used only if the GitHub API cannot tell us the latest version
DEFAULT_IDLE_TIMEOUT = 900
API = "https://api.github.com"
API_VERSION = "2022-11-28"

_stopping = False
_child: subprocess.Popen | None = None


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def die(msg: str, code: int = 1) -> "None":
    log(f"ERROR: {msg}")
    sys.exit(code)


# ----------------------------------------------------------------- platform
def detect_platform() -> str:
    """Best-effort platform detection from environment variables. Unknown -> 'local'."""
    env = os.environ
    if env.get("MODAL_TASK_ID") or env.get("MODAL_IS_REMOTE") or env.get("MODAL_IMAGE_ID"):
        return "modal"
    if env.get("KAGGLE_KERNEL_RUN_TYPE") or env.get("KAGGLE_URL_BASE") or Path("/kaggle/working").exists():
        return "kaggle"
    if env.get("COLAB_RELEASE_TAG") or env.get("COLAB_GPU") or "google.colab" in sys.modules:
        return "colab"
    if (env.get("LIGHTNING_CLOUDSPACE_HOST") or env.get("LIGHTNING_CLOUD_PROJECT_ID")
            or env.get("LIGHTNING_CLOUDSPACE_ID") or env.get("LIGHTNING_CLOUD_SPACE_ID")):
        return "lightning"
    if env.get("SATURN_RESOURCE_ID") or env.get("SATURN_TOKEN") or env.get("SATURN_BASE_URL"):
        return "saturn"
    if env.get("SPACE_ID") or env.get("SPACE_HOST"):
        return "huggingface"
    if any(k.startswith("PAPERSPACE_") for k in env) or env.get("PS_API_KEY") or Path("/notebooks").is_dir():
        return "paperspace"
    if (any(k.startswith(("STUDIOLAB", "SAGEMAKER")) for k in env)
            or Path("/home/studio-lab-user").exists() or getpass.getuser() == "studio-lab-user"):
        return "sagemaker"
    return "local"


def clean_platform(p: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (p or "").lower()).strip("-") or "custom"


def _sh(cmd: list[str], timeout: int = 20) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout or ""
    except Exception:
        return 1, ""


def _has_optix() -> bool:
    """OptiX ships inside the NVIDIA driver as libnvoptix; presence = ray-tracing cores usable by Blender."""
    rc, out = _sh(["ldconfig", "-p"]) if shutil.which("ldconfig") else (1, "")
    if rc == 0 and "libnvoptix" in out:
        return True
    pats = ["/usr/lib/x86_64-linux-gnu/libnvoptix.so*", "/usr/lib64/libnvoptix.so*", "/usr/lib/libnvoptix.so*",
            "/usr/local/nvidia/lib*/libnvoptix.so*"]
    return any(glob.glob(p) for p in pats)


def detect_accelerators() -> dict:
    """
    Detect any usable GPU WITHOUT looking at model names.
    Returns {"devices": [{"backend": "cuda|rocm", "info": "<raw text, informational only>"}],
             "backends": ["cuda", ...], "optix": bool}
    Probe order: nvidia-smi -> NVIDIA device nodes / procfs -> ROCm (rocm-smi / rocminfo / /dev/kfd) -> torch.
    """
    devices: list[dict] = []

    exe = shutil.which("nvidia-smi")
    if exe:
        rc, out = _sh([exe, "-L"])
        if rc == 0:
            devices += [{"backend": "cuda", "info": l.strip()} for l in out.splitlines() if l.strip().upper().startswith("GPU")]
    if not devices:  # driver loaded but nvidia-smi missing from PATH
        nodes = sorted(glob.glob("/dev/nvidia[0-9]*"))
        procdir = Path("/proc/driver/nvidia/gpus")
        if nodes:
            devices += [{"backend": "cuda", "info": n} for n in nodes]
        elif procdir.is_dir():
            devices += [{"backend": "cuda", "info": p.name} for p in procdir.iterdir()]

    if not devices:
        smi = shutil.which("rocm-smi")
        if smi:
            rc, out = _sh([smi, "--showid"])
            ids = sorted(set(re.findall(r"GPU\[(\d+)\]", out)))
            if rc == 0 and ids:
                devices += [{"backend": "rocm", "info": f"GPU[{i}]"} for i in ids]
        if not devices and shutil.which("rocminfo"):
            rc, out = _sh(["rocminfo"])
            n = len(re.findall(r"Device Type:\s+GPU", out))
            devices += [{"backend": "rocm", "info": f"rocminfo gpu #{i}"} for i in range(n)]
        if not devices and Path("/dev/kfd").exists() and glob.glob("/dev/dri/renderD*"):
            devices.append({"backend": "rocm", "info": "/dev/kfd"})

    if not devices and importlib.util.find_spec("torch") is not None:  # CUDA or ROCm build of torch
        try:
            import torch  # type: ignore
            if torch.cuda.is_available():
                be = "rocm" if getattr(torch.version, "hip", None) else "cuda"
                devices += [{"backend": be, "info": f"torch device {i}"} for i in range(torch.cuda.device_count())]
        except Exception:
            pass

    backends = sorted({d["backend"] for d in devices})
    optix = bool(devices) and any(d["backend"] == "cuda" for d in devices) and _has_optix()
    return {"devices": devices, "backends": backends, "optix": optix}


def instance_id(install_dir: Path, forced: str | None, ephemeral: bool) -> str:
    """Random id. Ephemeral launches always get a fresh one; persistent installs keep theirs across restarts."""
    if forced:
        return "".join(c for c in forced.lower() if c.isalnum())[:12] or secrets.token_hex(4)
    if ephemeral:
        return secrets.token_hex(4)
    f = install_dir / ".microflow_instance"
    try:
        if f.is_file():
            v = f.read_text().strip()
            if v:
                return v
    except OSError:
        pass
    v = secrets.token_hex(3)
    try:
        install_dir.mkdir(parents=True, exist_ok=True)
        f.write_text(v)
    except OSError:
        pass
    return v


# ------------------------------------------------------------------ GitHub
def gh_request(method: str, path: str, pat: str, data: bytes | None = None) -> dict:
    req = urllib.request.Request(
        API + path, data=data, method=method,
        headers={"Authorization": f"Bearer {pat}", "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": API_VERSION, "User-Agent": "microflow-gpu-runner"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:300]
        hint = ""
        if e.code in (401, 403, 404):
            hint = (" - check that the PAT is valid and has `repo` scope (classic) or "
                    "`Administration: read/write` on this repository (fine-grained)")
        raise RuntimeError(f"GitHub API {method} {path} -> HTTP {e.code}{hint}: {detail}") from None


def fetch_token(repo: str, pat: str, kind: str = "registration-token") -> str:
    tok = gh_request("POST", f"/repos/{repo}/actions/runners/{kind}", pat, data=b"").get("token")
    if not tok:
        raise RuntimeError(f"GitHub returned no {kind}")
    return tok


def latest_runner_version() -> str:
    try:
        req = urllib.request.Request(f"{API}/repos/actions/runner/releases/latest",
                                     headers={"Accept": "application/vnd.github+json", "User-Agent": "microflow-gpu-runner"})
        with urllib.request.urlopen(req, timeout=20) as r:
            ver = json.loads(r.read().decode()).get("tag_name", "").lstrip("v")
        if ver and ver[0].isdigit():
            return ver
    except Exception as e:
        log(f"could not query latest runner version ({e}); using {FALLBACK_RUNNER_VERSION}")
    return FALLBACK_RUNNER_VERSION


# ------------------------------------------------------------ runner install
def download_runner(install_dir: Path) -> None:
    if (install_dir / "config.sh").exists() and (install_dir / "run.sh").exists():
        log(f"actions-runner already present in {install_dir}")
        return
    ver = latest_runner_version()
    url = f"https://github.com/actions/runner/releases/download/v{ver}/actions-runner-linux-x64-{ver}.tar.gz"
    install_dir.mkdir(parents=True, exist_ok=True)
    archive = install_dir / f"actions-runner-{ver}.tar.gz"
    log(f"downloading actions-runner v{ver} ...")
    try:
        urllib.request.urlretrieve(url, archive)
    except Exception as e:
        die(f"download failed ({url}): {e}")
    with tarfile.open(archive) as tf:
        try:
            tf.extractall(install_dir, filter="data")
        except TypeError:
            tf.extractall(install_dir)
    archive.unlink(missing_ok=True)
    for name in ("config.sh", "run.sh", "env.sh"):
        p = install_dir / name
        if p.exists():
            p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def prepare_system(install_dir: Path) -> None:
    """Make the box behave like a GitHub-hosted runner for the workflow steps."""
    is_root = hasattr(os, "geteuid") and os.geteuid() == 0
    if is_root and not shutil.which("sudo"):
        shim_dir = install_dir / "shim"
        shim_dir.mkdir(parents=True, exist_ok=True)
        shim = shim_dir / "sudo"
        shim.write_text(
            "#!/bin/sh\n# MICROFLOW shim: we are already root, so just run the command.\n"
            'while [ $# -gt 0 ]; do case "$1" in -E|-H|-n|-S|-k) shift ;; *) break ;; esac; done\n'
            'exec "$@"\n')
        shim.chmod(0o755)
        os.environ["PATH"] = f"{shim_dir}:{os.environ['PATH']}"
        log("running as root without sudo -> installed a sudo shim for workflow steps")
    elif not is_root and not shutil.which("sudo"):
        log("WARNING: not root and no sudo - workflow steps that run `apt-get` will fail on this machine.")
    if is_root:
        os.environ["RUNNER_ALLOW_RUNASROOT"] = "1"
    os.environ.setdefault("DEBIAN_FRONTEND", "noninteractive")
    os.environ.setdefault("DOTNET_SYSTEM_GLOBALIZATION_INVARIANT", "1")


def is_configured(install_dir: Path) -> bool:
    return (install_dir / ".runner").is_file()


def reset_local_config(install_dir: Path) -> None:
    """A previous (crashed) registration in the same directory would make config.sh refuse to run."""
    for n in (".runner", ".credentials", ".credentials_rsaparams"):
        try:
            (install_dir / n).unlink()
        except OSError:
            pass


def configure(install_dir: Path, repo: str, token: str, name: str, labels: str, ephemeral: bool) -> None:
    cmd = ["./config.sh", "--unattended", "--replace", "--url", f"https://github.com/{repo}",
           "--token", token, "--name", name, "--labels", labels, "--work", "_work"]
    if ephemeral:
        cmd += ["--ephemeral", "--disableupdate"]
    log(f"registering runner '{name}' with labels [{labels}]{' (ephemeral)' if ephemeral else ''} ...")
    r = subprocess.run(cmd, cwd=install_dir, env=os.environ.copy(), capture_output=True, text=True)
    if r.returncode != 0:
        full = r.stdout + r.stderr
        tail = full.strip().splitlines()[-8:]
        hint = ""
        if any(k in full.lower() for k in ("libicu", "libssl", "shared librar", "error while loading")):
            hint = "\n  (missing shared libs? try: ./bin/installdependencies.sh)"
        raise RuntimeError("config.sh failed:\n  " + "\n  ".join(tail) + hint)
    try:
        (install_dir / ".path").write_text(os.environ["PATH"])  # freeze PATH (incl. sudo shim) for job steps
    except OSError:
        pass
    log("runner registered")


def unregister(install_dir: Path, repo: str, pat: str | None, remove_token: str | None = None) -> None:
    if not is_configured(install_dir):
        return
    try:
        tok = remove_token or (fetch_token(repo, pat, "remove-token") if pat else None)
        if not tok:
            log("no remove token / PAT - runner stays registered until GitHub prunes it")
            return
        subprocess.run(["./config.sh", "remove", "--token", tok], cwd=install_dir,
                       env=os.environ.copy(), capture_output=True, text=True, timeout=60)
        log("runner de-registered from GitHub")
    except Exception as e:
        log(f"could not de-register runner ({e}) - it will show as offline until GitHub prunes it")


# ------------------------------------------------------- zero-waste shutdown
def _http(method: str, url: str, headers: dict | None = None, body: dict | None = None, timeout: int = 30) -> int:
    data = json.dumps(body).encode() if body is not None else None
    h = {"User-Agent": "microflow-gpu-runner", **(headers or {})}
    if data is not None:
        h.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status


def _stop_huggingface() -> None:
    sid, tok = os.environ.get("SPACE_ID"), os.environ.get("HF_TOKEN")
    if sid and tok:
        _http("POST", f"https://huggingface.co/api/spaces/{sid}/pause", {"Authorization": f"Bearer {tok}"})
        log("Hugging Face Space paused")
    else:
        log("SPACE_ID / HF_TOKEN missing - cannot pause the Space")


def _stop_lightning() -> None:
    code = "from lightning_sdk import Studio; Studio().stop()"
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    log("Lightning Studio stop requested" if r.returncode == 0 else f"Lightning stop failed: {r.stderr.strip()[-200:]}")


def _stop_saturn() -> None:
    base = (os.environ.get("SATURN_BASE_URL") or "https://app.community.saturnenterprise.io").rstrip("/")
    rid, tok = os.environ.get("SATURN_RESOURCE_ID"), os.environ.get("SATURN_TOKEN")
    if rid and tok:
        _http("POST", f"{base}/api/jupyter_servers/{rid}/stop", {"Authorization": f"token {tok}"})
        log("Saturn Cloud resource stop requested")


def _stop_paperspace() -> None:
    key = os.environ.get("PAPERSPACE_API_KEY")
    nid = os.environ.get("PAPERSPACE_NOTEBOOK_ID") or os.environ.get("PAPERSPACE_METRIC_WORKLOAD_ID")
    if key and nid:
        _http("POST", "https://api.paperspace.io/notebooks/v2/stopNotebook", {"x-api-key": key}, {"notebookId": nid})
        log("Paperspace notebook stop requested")


def _stop_colab() -> None:
    try:
        from google.colab import runtime  # type: ignore   (only importable inside the notebook process)
        runtime.unassign()
    except Exception:
        pass


def shutdown_machine(plat: str) -> None:
    """
    Best-effort: release the GPU so no free quota is burnt while idle. Safe to call twice.
    Modal / Kaggle script kernels end by themselves when this process exits; the others get an explicit stop.
    """
    plat = clean_platform(plat)
    log(f"zero-waste shutdown ({plat}) ...")
    hooks = {"huggingface": _stop_huggingface, "lightning": _stop_lightning, "saturn": _stop_saturn,
             "paperspace": _stop_paperspace, "colab": _stop_colab}
    fn = hooks.get(plat)
    if fn:
        try:
            fn()
        except Exception as e:
            log(f"{plat} stop failed: {e}")
    hook = os.environ.get("GPU_SHUTDOWN_WEBHOOK")
    if hook:
        try:
            _http("POST", hook, body={"event": "gpu_runner_finished", "platform": plat})
        except Exception as e:
            log(f"shutdown webhook failed: {e}")
    cmd = os.environ.get("GPU_SHUTDOWN_COMMAND")
    if cmd:
        subprocess.run(cmd, shell=True, timeout=120)


# ----------------------------------------------------------------- listener
def _on_signal(signum, _frame) -> None:
    global _stopping
    _stopping = True
    log(f"signal {signum} received - shutting down")
    _terminate_child()


def _terminate_child(grace: int = 30) -> None:
    c = _child
    if c and c.poll() is None:
        try:
            c.send_signal(signal.SIGINT)   # run.sh -> listener exits gracefully
            c.wait(timeout=grace)
        except Exception:
            try:
                c.kill()
            except Exception:
                pass


def job_started(install_dir: Path) -> bool:
    """The runner creates a Worker_*.log in _diag the moment it accepts a job."""
    d = install_dir / "_diag"
    return d.is_dir() and any(d.glob("Worker_*.log"))


def run_listener_once(install_dir: Path, idle_timeout: int) -> tuple[int, bool]:
    """Run ./run.sh until it exits. Returns (exit_code, gave_up_idle)."""
    global _child
    log("starting ./run.sh - waiting for exactly one job")
    started = time.time()
    _child = subprocess.Popen(["./run.sh"], cwd=install_dir, env=os.environ.copy())
    seen = False
    idle_out = False
    while _child.poll() is None:
        time.sleep(2)
        if _stopping:
            break
        if not seen:
            seen = job_started(install_dir)
            if seen:
                log("job accepted - running it")
            elif idle_timeout and time.time() - started > idle_timeout:
                log(f"no job within {idle_timeout}s - giving up so the GPU is released")
                idle_out = True
                _terminate_child()
                break
    rc = _child.wait() if _child else 0
    _child = None
    return rc, idle_out


# ---------------------------------------------------------------------- main
def run_ephemeral(args, install_dir: Path, name: str, label_str: str, pat: str | None,
                  rtok: str | None, rm_tok: str | None, idle_timeout: int) -> None:
    reset_local_config(install_dir)
    candidates: list[str] = []
    if rtok:
        candidates.append(rtok)
    if pat:
        try:
            candidates.append(fetch_token(args.repo, pat))
        except Exception as e:
            log(f"could not fetch a registration token: {e}")
    if not candidates:
        die("no usable registration token")
    last: Exception | None = None
    for tok in candidates:
        try:
            configure(install_dir, args.repo, tok, name, label_str, True)
            last = None
            break
        except Exception as e:
            last = e
            log(str(e))
    if last:
        die("could not register the runner")
    rc, idle_out = run_listener_once(install_dir, idle_timeout)
    log(f"runner process exited with code {rc}" + (" (idle timeout)" if idle_out else " - job finished"))
    unregister(install_dir, args.repo, pat, rm_tok)   # no-op if GitHub already removed the ephemeral runner


def run_persistent(args, install_dir: Path, name: str, label_str: str, pat: str | None, rtok: str | None) -> None:
    global _child
    backoff, first = 5, True
    while not _stopping:
        if not is_configured(install_dir):
            token = None
            try:
                token = rtok if (first and rtok and not pat) else fetch_token(args.repo, pat)  # type: ignore[arg-type]
            except Exception as e:
                if rtok and not pat and not first:
                    die("RUNNER_TOKEN is single-use / expired and no GITHUB_PAT was given - cannot re-register")
                log(f"token error: {e}")
            if token:
                try:
                    configure(install_dir, args.repo, token, name, label_str, False)
                except Exception as e:
                    log(str(e))
                    token = None
            if not token:
                if first and not pat:
                    die("registration failed with the supplied RUNNER_TOKEN (expired or wrong repo?)")
                log(f"retrying in {backoff}s")
                time.sleep(backoff)
                backoff = min(backoff * 2, 120)
                continue
        first = False
        log("starting ./run.sh - listening for jobs (Ctrl-C / stop the cell to quit)")
        started = time.time()
        _child = subprocess.Popen(["./run.sh"], cwd=install_dir, env=os.environ.copy())
        rc = _child.wait()
        _child = None
        if _stopping:
            break
        ran = time.time() - started
        log(f"runner process exited with code {rc} after {int(ran)}s")
        backoff = 5 if ran > 120 else min(backoff * 2, 120)
        if not pat and not is_configured(install_dir):
            die("runner lost its registration and there is no GITHUB_PAT to re-register")
        log(f"auto-restart in {backoff}s")
        time.sleep(backoff)
    unregister(install_dir, args.repo, pat)


def _main(args, plat: str, ephemeral: bool) -> None:
    pat = (os.environ.get("GITHUB_PAT") or "").strip() or None
    rtok = (os.environ.get("RUNNER_TOKEN") or "").strip() or None
    rm_tok = (os.environ.get("RUNNER_REMOVE_TOKEN") or "").strip() or None
    if not pat and not rtok and sys.stdin.isatty():
        pat = getpass.getpass("GITHUB_PAT (input hidden): ").strip() or None
    if not pat and not rtok:
        die("set RUNNER_TOKEN (wake engine) or GITHUB_PAT - see the header of this file")

    install_dir = Path(args.dir).expanduser().resolve()

    labels = list(BASE_LABELS)
    acc = {"devices": [], "backends": [], "optix": False}
    if args.no_gpu_check:
        labels.append("gpu")
        log("GPU check skipped - labelling runner `gpu` as requested")
    else:
        acc = detect_accelerators()
        if acc["devices"]:
            labels.append("gpu")
            log(f"GPU detected: {len(acc['devices'])} device(s), backend(s): {', '.join(acc['backends'])}"
                f"{', OptiX available' if acc['optix'] else ''}")
            for i, d in enumerate(acc["devices"]):
                log(f"  device {i}: {d['info']}")
        elif args.allow_no_gpu:
            labels.append("cpu")
            log("no GPU detected - registering with label `cpu` (it will NOT receive GPU-routed jobs)")
        else:
            die(f"no GPU detected on platform '{plat}' (checked nvidia-smi, CUDA nodes, ROCm, torch).\n"
                "  Switch the runtime to a GPU accelerator and retry, or pass --allow-no-gpu.")
    labels.append(f"gpu-{plat}")
    labels += [x.strip() for x in args.extra_labels.split(",") if x.strip()]
    label_str = ",".join(dict.fromkeys(labels))

    sid = instance_id(install_dir, args.suffix, ephemeral)
    name = f"gpu-{plat}-{sid}" if "gpu" in labels else f"cpu-{plat}-{sid}"
    log(f"platform: {plat} | runner: {name} | repo: {args.repo} | mode: {'ephemeral' if ephemeral else 'persistent'}")

    download_runner(install_dir)
    prepare_system(install_dir)
    signal.signal(signal.SIGINT, _on_signal)
    signal.signal(signal.SIGTERM, _on_signal)

    if ephemeral:
        run_ephemeral(args, install_dir, name, label_str, pat, rtok, rm_tok, args.idle_timeout)
    else:
        run_persistent(args, install_dir, name, label_str, pat, rtok)


def main() -> None:
    ap = argparse.ArgumentParser(description="Connect this GPU machine to MICROFLOW as a one-job ephemeral self-hosted runner")
    ap.add_argument("--repo", default=os.environ.get("MICROFLOW_REPO", DEFAULT_REPO))
    ap.add_argument("--platform", default=os.environ.get("RUNNER_PLATFORM"))
    ap.add_argument("--suffix", default=os.environ.get("RUNNER_SUFFIX"))
    ap.add_argument("--dir", default=os.environ.get("RUNNER_DIR", str(Path.home() / "microflow-runner")))
    ap.add_argument("--extra-labels", default=os.environ.get("RUNNER_EXTRA_LABELS", ""))
    ap.add_argument("--idle-timeout", type=int, default=int(os.environ.get("RUNNER_IDLE_TIMEOUT") or DEFAULT_IDLE_TIMEOUT))
    ap.add_argument("--ephemeral", action="store_true", help="(default) one job, then deregister + shut down")
    ap.add_argument("--persistent", action="store_true", help="long-lived runner instead of ephemeral")
    ap.add_argument("--no-shutdown", action="store_true", help="do not stop the machine when done")
    ap.add_argument("--allow-no-gpu", action="store_true", help="register without a GPU, with label `cpu`")
    ap.add_argument("--no-gpu-check", action="store_true", help="skip GPU detection and always label `gpu`")
    args = ap.parse_args()

    if not sys.platform.startswith("linux"):
        die("this script supports Linux only")
    if py_platform.machine().lower() not in ("x86_64", "amd64"):
        die(f"unsupported CPU architecture {py_platform.machine()} (need x86_64)")

    ephemeral = not args.persistent
    plat = clean_platform(args.platform or detect_platform())
    try:
        _main(args, plat, ephemeral)
    finally:
        if ephemeral and not args.no_shutdown:
            shutdown_machine(plat)
    log("bye")


if __name__ == "__main__":
    main()

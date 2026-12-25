#!/usr/bin/env python3
"""
MICROFLOW - Priority-based multi-provider GPU auto-wake engine
==============================================================

Called by the `check-gpu-runner` pre-job of claude-video.yml / video-engine.yml when NO idle
gpu-labelled self-hosted runner is online. It wakes ONE free GPU machine, then polls GitHub
until that machine's runner registers (default 120 s). If nothing registers it tries the next
candidate; when every candidate is exhausted the workflow falls back to ubuntu-latest (CPU).

Priority order (each secret may hold SEVERAL accounts, comma or newline separated):
  1  Modal                  MODAL_TOKENS            token_id:token_secret,token_id:token_secret
     Hugging Face Spaces    HF_TOKENS (+ HF_TOKEN)  hf_xxx,hf_yyy
  2  Kaggle                 KAGGLE_KEYS             username:key,username:key
     Lightning AI           LIGHTNING_API_KEYS      user_id:api_key,user_id:api_key
  3  Saturn Cloud           SATURN_API_TOKENS       token,token
     Google Colab           (cannot be woken remotely - active-runner check only)
     Paperspace Gradient    PAPERSPACE_API_KEYS     key,key
     Custom webhooks        CUSTOM_GPU_WAKE_WEBHOOKS  https://a/wake,https://b/wake

Account rotation: accounts of a provider are tried starting at (run_id mod N) so usage is spread
evenly; an account whose wake call fails (limit hit, bad key, no quota) is skipped immediately and the
next one is used.

No GPU model name appears anywhere. Hardware is whatever the provider hands out; optional pins are
plain env vars (MODAL_GPU, LIGHTNING_MACHINE, HF_SPACE_HARDWARE) that you set yourself.

Security: providers never receive your PAT. This script asks GitHub for a short-lived (1 h),
single-use registration token (+ remove token) and passes only those. Secrets are never printed.

Outputs (GITHUB_OUTPUT): use_gpu, gpu_online, runs_on (JSON), woke
Env: GH_TOKEN (=GPU_RUNNER_PAT), GITHUB_REPOSITORY, GITHUB_RUN_ID, GITHUB_RUN_ATTEMPT,
     GPU_WAKE_POLL_SECONDS (per-provider default), GPU_WAKE_MAX_ATTEMPTS (all accounts), GPU_WAKE_TOTAL_SECONDS (2400),
     GPU_RUNNER_IDLE_TIMEOUT (900), GPU_ALLOW_CPU_FALLBACK=1 (re-enable CPU fallback), GPU_WAKE_DRY_RUN=1 (print the plan, wake nothing)
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
CONNECT_SCRIPT = HERE / "connect_gpu_runner.py"
API = "https://api.github.com"


def log(msg: str) -> None:
    print(f"[wake {time.strftime('%H:%M:%S')}] {msg}", flush=True)


def envs(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def split_keys(*values: str) -> list[str]:
    """'a,b\\nc' -> ['a','b','c'] (de-duplicated, order kept)."""
    out: list[str] = []
    for v in values:
        for part in (v or "").replace("\n", ",").replace(";", ",").split(","):
            p = part.strip()
            if p and p not in out:
                out.append(p)
    return out


def tag(secret: str) -> str:
    """Safe-to-print fingerprint of a secret."""
    return hashlib.sha256(secret.encode()).hexdigest()[:4]


def set_output(key: str, value: str) -> None:
    p = os.environ.get("GITHUB_OUTPUT")
    if p:
        with open(p, "a") as f:
            f.write(f"{key}={value}\n")
    log(f"output {key}={value}")


def summary(text: str) -> None:
    p = os.environ.get("GITHUB_STEP_SUMMARY")
    if p:
        with open(p, "a") as f:
            f.write(text + "\n")


def pip_install(*pkgs: str) -> None:
    base = [sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check", *pkgs]
    r = subprocess.run(base, capture_output=True, text=True)
    if r.returncode != 0:  # PEP 668 "externally managed" system python
        r = subprocess.run(base + ["--break-system-packages"], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"pip install {' '.join(pkgs)} failed: {r.stderr.strip()[-200:]}")


# ------------------------------------------------------------------- GitHub
def gh(method: str, path: str, pat: str, body: bytes | None = None) -> dict:
    req = urllib.request.Request(API + path, data=body, method=method, headers={
        "Authorization": f"Bearer {pat}", "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "microflow-gpu-wake"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode() or "{}")


@dataclass
class Ctx:
    repo: str
    pat: str
    run_id: str
    run_label: str
    idle_timeout: int
    _tokens: tuple[str, str] | None = field(default=None, repr=False)

    def runners(self) -> list[dict]:
        return gh("GET", f"/repos/{self.repo}/actions/runners?per_page=100", self.pat).get("runners", [])

    def tokens(self) -> tuple[str, str]:
        if not self._tokens:
            reg = gh("POST", f"/repos/{self.repo}/actions/runners/registration-token", self.pat, b"")["token"]
            rem = gh("POST", f"/repos/{self.repo}/actions/runners/remove-token", self.pat, b"")["token"]
            for t in (reg, rem):
                print(f"::add-mask::{t}", flush=True)
            self._tokens = (reg, rem)
        return self._tokens

    def runner_env(self, platform: str) -> dict[str, str]:
        reg, rem = self.tokens()
        return {"RUNNER_TOKEN": reg, "RUNNER_REMOVE_TOKEN": rem, "MICROFLOW_REPO": self.repo,
                "RUNNER_EXTRA_LABELS": self.run_label, "RUNNER_IDLE_TIMEOUT": str(self.idle_timeout),
                "RUNNER_PLATFORM": platform}


def labels_of(r: dict) -> set[str]:
    return {l.get("name", "") for l in r.get("labels", [])}


def online_gpu(runners: list[dict]) -> list[dict]:
    return [r for r in runners if r.get("status") == "online" and "gpu" in labels_of(r)]


# ---------------------------------------------------------------- providers
class WakeError(RuntimeError):
    pass


def wake_modal(ctx: Ctx, acct: str) -> bool:
    """Spawn a detached GPU function that runs the ephemeral runner; the container ends with the job."""
    if ":" not in acct:
        raise WakeError("MODAL_TOKENS entry must look like token_id:token_secret")
    tid, tsec = acct.split(":", 1)
    pip_install("modal")
    work = Path(tempfile.mkdtemp(prefix="mf-modal-"))
    shutil.copy(CONNECT_SCRIPT, work / "connect_gpu_runner.py")
    (work / "modal_runner_app.py").write_text('''\
import json, os, subprocess, sys
import modal

GPU = os.environ.get("MODAL_GPU") or "any"          # provider decides the hardware unless you pin one
MAX_SECONDS = int(os.environ.get("MF_MAX_SECONDS") or 12600)
HERE = os.path.dirname(os.path.abspath(__file__))

image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("curl", "git", "ca-certificates", "libicu-dev", "libssl-dev")
    .add_local_file(os.path.join(HERE, "connect_gpu_runner.py"), "/app/connect_gpu_runner.py")
)
app = modal.App("microflow-gpu-runner", image=image)


@app.function(gpu=GPU, timeout=MAX_SECONDS,
              secrets=[modal.Secret.from_dict({"MF_RUNNER_ENV": os.environ.get("MF_RUNNER_ENV", "{}")})])
def run_runner():
    env = dict(os.environ)
    env.update(json.loads(env.get("MF_RUNNER_ENV", "{}")))
    subprocess.run([sys.executable, "/app/connect_gpu_runner.py", "--ephemeral", "--platform", "modal"], env=env)


@app.local_entrypoint()
def main():
    call = run_runner.spawn()
    print("spawned runner call", call.object_id)
''')
    env = {**os.environ, "MODAL_TOKEN_ID": tid, "MODAL_TOKEN_SECRET": tsec,
           "MF_RUNNER_ENV": json.dumps(ctx.runner_env("modal"))}
    r = subprocess.run([sys.executable, "-m", "modal", "run", "--detach", str(work / "modal_runner_app.py")],
                       cwd=work, env=env, capture_output=True, text=True, timeout=600)
    shutil.rmtree(work, ignore_errors=True)
    if r.returncode != 0:
        raise WakeError("modal run failed: " + _scrub((r.stderr or r.stdout)[-300:], ctx))
    return True


HF_DOCKERFILE = '''\
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends curl git ca-certificates libicu-dev libssl-dev \\
 && rm -rf /var/lib/apt/lists/*
COPY connect_gpu_runner.py /app/connect_gpu_runner.py
EXPOSE 7860
CMD ["sh", "-c", "python3 -m http.server 7860 --directory /tmp & exec python3 /app/connect_gpu_runner.py --ephemeral --platform huggingface --dir /tmp/microflow-runner"]
'''


def _blob_sha(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def wake_huggingface(ctx: Ctx, token: str) -> bool:
    """Create/refresh a private Docker Space (once), hand it the run's tokens as secrets, restart it."""
    pip_install("huggingface_hub")
    from huggingface_hub import HfApi
    api = HfApi(token=token)
    user = api.whoami()["name"]
    space = f"{user}/{envs('HF_SPACE_NAME') or 'microflow-gpu-runner'}"
    api.create_repo(space, repo_type="space", space_sdk="docker", private=True, exist_ok=True)
    files = {"Dockerfile": HF_DOCKERFILE.encode(), "connect_gpu_runner.py": CONNECT_SCRIPT.read_bytes()}
    try:
        have = {p.path: getattr(p, "blob_id", None) for p in
                api.get_paths_info(space, list(files), repo_type="space")}
    except Exception:          # brand-new Space: nothing there yet
        have = {}
    for path, data in files.items():           # upload only on change: every commit triggers a Space rebuild
        if have.get(path) != _blob_sha(data):
            api.upload_file(path_or_fileobj=data, path_in_repo=path, repo_id=space, repo_type="space")
    env = ctx.runner_env("huggingface")
    env["HF_TOKEN"] = token                     # lets the Space pause itself after the job
    for k, v in env.items():
        api.add_space_secret(space, k, v)
    hw = envs("HF_SPACE_HARDWARE")              # optional pin; empty = keep whatever hardware/grant the Space has
    if hw:
        api.request_space_hardware(space, hw)
    api.restart_space(space)
    log(f"huggingface: restarted Space {space}")
    return True


def _pkg_version(name: str) -> str:
    try:
        from importlib.metadata import version
        return version(name)
    except Exception:
        return "?"


def wake_kaggle(ctx: Ctx, acct: str) -> bool:
    """Push a private script kernel with GPU enabled; it runs the ephemeral runner and ends with it."""
    if ":" not in acct:
        raise WakeError("KAGGLE_KEYS entry must look like username:key")
    user, key = acct.split(":", 1)
    user, key = user.strip().strip('"\''), key.strip().strip('"\'')
    pip_install("kaggle", "six", "python-slugify")
    work = Path(tempfile.mkdtemp(prefix="mf-kaggle-"))
    creds_root = Path(tempfile.mkdtemp(prefix="mf-kaggle-home-"))   # outside the pushed folder
    b64 = lambda b: base64.b64encode(b).decode()
    (work / "kernel.py").write_text(
        "import base64, json, os, sys\n"
        f"os.environ.update(json.loads(base64.b64decode('{b64(json.dumps(ctx.runner_env('kaggle')).encode())}').decode()))\n"
        f"src = base64.b64decode('{b64(CONNECT_SCRIPT.read_bytes())}').decode()\n"
        "sys.argv = ['connect_gpu_runner.py', '--ephemeral', '--platform', 'kaggle']\n"
        "exec(compile(src, 'connect_gpu_runner.py', 'exec'), {'__name__': '__main__'})\n")
    if user.startswith("{"):
        raise WakeError("KAGGLE_KEYS looks like the raw kaggle.json. Write it as username:key (no braces/quotes)")
    if key.startswith("KGAT_"):
        # New-style token: ask Kaggle who owns it. The kernel id must use THAT username.
        try:
            from kaggle.api.kaggle_api_extended import KaggleApi
            owner = KaggleApi()._introspect_token(key)
            if isinstance(owner, (tuple, list)):
                owner = owner[0] if owner else None
            if isinstance(owner, str):
                owner = owner.strip() or None
            if owner is None:
                log("::warning::kaggle: the KGAT token is INACTIVE/expired/invalid - generate a new one at kaggle.com/settings")
            elif owner != user:
                log(f"::notice::kaggle: token belongs to '{owner}', not '{user}' - using '{owner}'")
                user = owner
            else:
                log("kaggle: token is active and matches the username")
        except Exception as e:
            log(f"kaggle: could not introspect token ({type(e).__name__}: {str(e)[:150]})")
    slug = "microflow-gpu-runner"
    (work / "kernel-metadata.json").write_text(json.dumps({
        "id": f"{user}/{slug}", "title": slug, "code_file": "kernel.py", "language": "python",
        "kernel_type": "script", "is_private": True, "enable_gpu": True, "enable_internet": True,
        "dataset_sources": [], "competition_sources": [], "kernel_sources": [], "model_sources": []}))
    shape = (f"user_len={len(user)} key_len={len(key)} key_kind={'KGAT-token' if key.startswith('KGAT_') else 'legacy-or-other'}"
             f" kaggle_cli={_pkg_version('kaggle')}")
    variants = []                                   # (label, extra env, write kaggle.json?)
    variants.append(("legacy-key", {"KAGGLE_USERNAME": user, "KAGGLE_KEY": key}, True))
    variants.append(("api-token", {"KAGGLE_USERNAME": user, "KAGGLE_API_TOKEN": key}, False))
    errors = []
    for label, extra, write_json in variants:
        home = creds_root / label
        (home / ".kaggle").mkdir(parents=True)
        if write_json:
            cfg = home / ".kaggle" / "kaggle.json"
            cfg.write_text(json.dumps({"username": user, "key": key}))
            cfg.chmod(0o600)
        else:
            tok = home / ".kaggle" / "access_token"
            tok.write_text(key)
            tok.chmod(0o600)
        env = {k: v for k, v in os.environ.items() if not k.startswith("KAGGLE_")}
        env.update({"HOME": str(home), "KAGGLE_CONFIG_DIR": str(home / ".kaggle"), **extra})
        r = subprocess.run([sys.executable, "-c", "from kaggle.cli import main; main()", "kernels", "push",
                            "-p", str(work), "-t", "12600"], env=env, capture_output=True, text=True, timeout=300)
        out = r.stdout + r.stderr
        if r.returncode == 0 and "successfully" in out.lower():
            shutil.rmtree(work, ignore_errors=True)
            shutil.rmtree(creds_root, ignore_errors=True)
            log(f"kaggle: kernel pushed for {user} (auth: {label})")
            return True
        errors.append(f"[{label}] " + " ".join(out.split())[:350])
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(creds_root, ignore_errors=True)
    raise WakeError(_scrub(f"kaggle push failed ({shape}) " + " || ".join(errors), ctx))


def _lightning_machine(Machine):
    """Pin via LIGHTNING_MACHINE, else the cheapest single-accelerator GPU machine the SDK lists today."""
    pinned = envs("LIGHTNING_MACHINE")
    if pinned:
        return pinned
    gpus = [m for m in Machine if not m.is_cpu() and (m.accelerator_count or 0) == 1]
    if not gpus:
        raise WakeError("Lightning SDK lists no single-GPU machine")
    gpus.sort(key=lambda m: m.cost if isinstance(m.cost, (int, float)) else float("inf"))   # stable: SDK order on ties
    return gpus[0]


def wake_lightning(ctx: Ctx, acct: str) -> bool:
    """Start (creating once) a Studio on a GPU machine and launch the ephemeral runner inside it."""
    if ":" not in acct:
        raise WakeError("LIGHTNING_API_KEYS entry must look like user_id:api_key")
    uid, key = acct.split(":", 1)
    pip_install("lightning-sdk")
    os.environ["LIGHTNING_USER_ID"], os.environ["LIGHTNING_API_KEY"] = uid, key
    from lightning_sdk import Machine, Status, Studio
    name, ts = envs("LIGHTNING_STUDIO_NAME") or "microflow-gpu-runner", envs("LIGHTNING_TEAMSPACE") or None
    try:
        studio = Studio(name=name, teamspace=ts)
    except Exception:
        studio = Studio.create(name=name, teamspace=ts)
    machine = _lightning_machine(Machine)
    log(f"lightning: starting studio '{name}' on {machine}")
    if studio.status != Status.Running:
        studio.start(machine)
    work = Path(tempfile.mkdtemp(prefix="mf-lightning-"))
    (work / "runner.env.json").write_text(json.dumps(ctx.runner_env("lightning")))
    studio.upload_file(str(CONNECT_SCRIPT), "mf/connect_gpu_runner.py", progress_bar=False)
    studio.upload_file(str(work / "runner.env.json"), "mf/runner.env.json", progress_bar=False)
    shutil.rmtree(work, ignore_errors=True)
    launcher = ("cd mf && env $(python3 -c \"import json;print(' '.join(f'{k}={v}' for k,v in "
                "json.load(open('runner.env.json')).items()))\") "
                "nohup python3 connect_gpu_runner.py --ephemeral --platform lightning > runner.log 2>&1 &")
    studio.run_and_detach(launcher)
    return True


def _json_http(method: str, url: str, headers: dict, body: dict | None = None) -> object:
    data = json.dumps(body).encode() if body is not None else None
    h = {"User-Agent": "microflow-gpu-wake", **headers, **({"Content-Type": "application/json"} if data else {})}
    with urllib.request.urlopen(urllib.request.Request(url, data=data, method=method, headers=h), timeout=30) as r:
        raw = r.read().decode() or "null"
    return json.loads(raw)


def wake_saturn(ctx: Ctx, token: str) -> bool:
    """Start a pre-configured Saturn resource (UNVERIFIED endpoints - see docs). Its start script joins the pool."""
    base = (envs("SATURN_BASE_URL") or "https://app.community.saturnenterprise.io").rstrip("/")
    hdr = {"Authorization": f"token {token}"}
    res = _json_http("GET", f"{base}/api/jupyter_servers", hdr)
    items = res if isinstance(res, list) else next((v for v in (res or {}).values() if isinstance(v, list)), [])
    want = envs("SATURN_RESOURCE_NAME")
    items = [i for i in items if isinstance(i, dict) and (not want or want in str(i.get("name", "")))]
    if not items:
        raise WakeError("no Saturn resource found (set SATURN_RESOURCE_NAME)")
    _json_http("POST", f"{base}/api/jupyter_servers/{items[0]['id']}/start", hdr)
    return True


def wake_paperspace(ctx: Ctx, key: str) -> bool:
    """Start a pre-configured Paperspace notebook (UNVERIFIED endpoint - see docs)."""
    nid = envs("PAPERSPACE_NOTEBOOK_ID")
    if not nid:
        raise WakeError("set the PAPERSPACE_NOTEBOOK_ID variable (the notebook that runs the runner)")
    _json_http("POST", "https://api.paperspace.io/notebooks/v2/startNotebook", {"x-api-key": key}, {"notebookId": nid})
    return True


def wake_custom(ctx: Ctx, url: str) -> bool:
    """POST everything a future provider needs to start a runner; any 2xx counts as 'woken'."""
    body = {"event": "wake_gpu_runner", "repo": ctx.repo, "run_id": ctx.run_id, "runner_label": ctx.run_label,
            "env": ctx.runner_env("custom"),
            "command": "python3 connect_gpu_runner.py --ephemeral   # env above must be exported first"}
    hdr = {"Authorization": envs("CUSTOM_GPU_WAKE_AUTH")} if envs("CUSTOM_GPU_WAKE_AUTH") else {}
    _json_http("POST", url, hdr, body)
    return True



def _colab_oauth_token(client_id: str, client_secret: str, refresh_token: str) -> str:
    """Exchange a Google OAuth 2.0 refresh token for a short-lived access token."""
    body = urllib.parse.urlencode({
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }).encode()
    req = urllib.request.Request(
        "https://oauth2.googleapis.com/token",
        data=body,
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": "microflow-gpu-wake"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.loads(r.read().decode() or "{}")
    tok = data.get("access_token")
    if not tok:
        raise WakeError(f"colab oauth: missing access_token ({data.get('error', 'unknown')})")
    return str(tok)


def _colab_http_json(method: str, url: str, headers: dict, body: dict | None = None, timeout: int = 60) -> tuple[object, dict]:
    """JSON HTTP helper that includes the response error body in WakeError for debugging."""
    data = json.dumps(body).encode() if body is not None else None
    h = {"User-Agent": "microflow-gpu-wake", **headers, **({"Content-Type": "application/json"} if data else {})}
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
            resp_hdrs = {k.lower(): v for k, v in r.headers.items()}
    except urllib.error.HTTPError as e:
        err_body = ""
        try:
            err_body = e.read().decode("utf-8", "replace")[:500]
        except Exception:
            pass
        raise WakeError(f"{method} {url} -> HTTP {e.code}: {' '.join(err_body.split())}") from e
    for line in raw.splitlines():
        if line.startswith("data:"):
            chunk = line[5:].strip()
            if chunk and chunk != "[DONE]":
                return json.loads(chunk), resp_hdrs
    return (json.loads(raw) if raw.strip() else {}), resp_hdrs


def _colab_mcp_execute(access_token: str, runtime_name: str, code: str, timeout: int = 120) -> dict:
    """Run Python code on a Colab runtime via Google's official hosted MCP endpoint."""
    url = "https://colaboratory.googleapis.com/mcp"
    base_hdr = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/json, text/event-stream",
    }
    # Step 1: MCP initialize (grab Mcp-Session-Id if server issues one)
    _, init_hdrs = _colab_http_json("POST", url, base_hdr, {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "microflow-gpu-wake", "version": "1.0.0"},
        },
    })
    sess_id = init_hdrs.get("mcp-session-id")
    call_hdr = {**base_hdr, **({"Mcp-Session-Id": sess_id} if sess_id else {})}
    # Step 2: execute_code using the exact official schema (target = "runtime", NOT "parent")
    res, _ = _colab_http_json("POST", url, call_hdr, {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": "execute_code", "arguments": {"runtime": runtime_name, "code": code}},
    }, timeout=timeout)
    return res if isinstance(res, dict) else {}


def _colab_pick_spec(access_token: str, preferred_accel: str = "") -> dict:
    """Pick an eligible GPU runtimeSpec key without hardcoding GPU model names.

    Google's /v1beta/runtimespecs API returns {variant, accelerator, shape, eligible}
    with no VRAM/TFLOPS fields. So by default we keep every eligible accelerator
    (including any future GPU names), rank purely by memory shape capability
    (HIGHMEM before STANDARD), and let engine/render/hardware.py measure real VRAM
    after boot. COLAB_ACCELERATOR remains an optional explicit user pin.
    """
    hdr = {"Authorization": f"Bearer {access_token}"}
    res, _ = _colab_http_json("GET", "https://colaboratory.googleapis.com/v1beta/runtimespecs", hdr)
    specs = res.get("runtimeSpecs") if isinstance(res, dict) else []
    gpu_specs = [
        s for s in (specs or [])
        if isinstance(s, dict)
        and s.get("eligible")
        and isinstance(s.get("key"), dict)
        and str(s["key"].get("accelerator") or "").upper() not in ("", "NONE")
    ]
    if not gpu_specs:
        raise WakeError("colab: no eligible GPU runtime specs available right now")
    want = (preferred_accel or "").strip().upper()
    if want:
        for s in gpu_specs:
            if str(s["key"].get("accelerator") or "").upper() == want:
                return s["key"]
    def _shape_score(spec: dict) -> int:
        shape = str(spec["key"].get("shape") or "").upper()
        if "HIGHMEM" in shape or "HIGH_MEM" in shape:
            return 2
        if "STANDARD" in shape:
            return 1
        return 0
    best = max(enumerate(gpu_specs), key=lambda pair: (_shape_score(pair[1]), -pair[0]))[1]
    return best["key"]


def wake_colab_api(ctx: Ctx, _creds: str) -> bool:
    """Provision a Colab GPU runtime via the official Google Colab API and launch connect_gpu_runner.py."""
    client_id = envs("COLAB_CLIENT_ID")
    client_secret = envs("COLAB_CLIENT_SECRET")
    refresh_token = envs("COLAB_REFRESH_TOKEN")
    if not (client_id and client_secret and refresh_token):
        raise WakeError("colab api: set COLAB_CLIENT_ID, COLAB_CLIENT_SECRET, and COLAB_REFRESH_TOKEN")

    access_token = _colab_oauth_token(client_id, client_secret, refresh_token)
    hdr = {"Authorization": f"Bearer {access_token}"}
    want_accel = envs("COLAB_ACCELERATOR")
    spec_key = _colab_pick_spec(access_token, want_accel)
    runtime_id = f"microflow-gpu-{ctx.run_id}"[:63].rstrip("-")
    log(f"colab api: creating runtime {runtime_id} (accelerator={spec_key.get('accelerator')})")

    op, _ = _colab_http_json(
        "POST",
        f"https://colaboratory.googleapis.com/v1beta/runtimes?runtimeId={urllib.parse.quote(runtime_id)}",
        hdr,
        {"runtimeSpec": spec_key},
    )
    log(f"colab api: create operation received (done={bool(isinstance(op, dict) and op.get('done'))})")
    runtime_name = f"runtimes/{runtime_id}"
    if isinstance(op, dict) and op.get("name") and not op.get("done"):
        op_name = op["name"]
        deadline = time.time() + 180
        while time.time() < deadline:
            cur, _ = _colab_http_json("GET", f"https://colaboratory.googleapis.com/v1beta/{op_name}", hdr)
            if isinstance(cur, dict) and cur.get("done"):
                if cur.get("error"):
                    raise WakeError(f"colab api: create failed ({cur['error']})")
                resp = cur.get("response") or {}
                if isinstance(resp, dict) and resp.get("name"):
                    runtime_name = resp["name"]
                break
            time.sleep(5)
        else:
            raise WakeError("colab api: timed out waiting for runtime assignment")
    elif isinstance(op, dict) and op.get("error"):
        raise WakeError(f"colab api: create error ({op['error']})")

    # Build self-contained bootstrap script (no PAT leaked unless already present in runner_env)
    renv = ctx.runner_env("colab")
    runner_code = Path(__file__).with_name('connect_gpu_runner.py').read_text('utf-8')
    bootstrap = (
        "import os, subprocess, sys\n"
        f"env = os.environ.copy()\n"
        f"env.update({json.dumps(renv)})\n"
        f"open('/tmp/connect_gpu_runner.py', 'w').write({json.dumps(runner_code)})\n"
        "logf = open('/tmp/microflow-runner.log', 'w')\n"
        "p = subprocess.Popen([sys.executable, '/tmp/connect_gpu_runner.py'], "
        "env=env, stdout=logf, stderr=subprocess.STDOUT, start_new_session=True)\n"
        "print('microflow colab runner pid:', p.pid)\n"
    )
    log(f"colab api: runtime ready ({runtime_name}), executing runner bootstrap via MCP ...")
    res = _colab_mcp_execute(access_token, runtime_name, bootstrap)
    if isinstance(res, dict) and res.get("error"):
        raise WakeError(f"colab mcp execute failed: {res['error']}")
    log(f"colab api: runtime {runtime_name} launched runner bootstrap")
    return True


def check_colab(ctx: Ctx, _acct: str) -> bool:
    """Colab cannot be started through an API; an open notebook shows up as an online runner (already checked)."""
    n = sum(1 for r in ctx.runners() if r.get("status") == "online" and "gpu-colab" in labels_of(r))
    log(f"colab: {n} online runner(s) - nothing to wake remotely, open the notebook to join the pool")
    return False


def _scrub(text: str, ctx: Ctx) -> str:
    for t in (ctx._tokens or ()):
        text = text.replace(t, "***")
    return " ".join(text.split())


@dataclass
class Provider:
    name: str
    tier: int
    accounts: list[str]
    wake: Callable[[Ctx, str], bool]
    labelled: bool = True        # runner carries our per-run label (False = pre-configured resource)
    poll_s: int = 120            # how long this provider normally needs until its runner registers


def build_providers() -> list[Provider]:
    hf = split_keys(envs("HF_TOKENS"), envs("HF_TOKEN"))
    if hf and not envs("HF_SPACE_HARDWARE"):
        # Free Hugging Face Spaces are CPU-only: waking one just registers a runner WITHOUT a GPU.
        log("::notice::Hugging Face skipped - free Spaces have no GPU. Set repo variable HF_SPACE_HARDWARE "
            "(e.g. a paid/granted GPU flavour) to use it.")
        hf = []
    p = [
        Provider("modal", 1, split_keys(envs("MODAL_TOKENS")), wake_modal, poll_s=240),
        Provider("colab", 1, (["oauth"] if (envs("COLAB_CLIENT_ID") and envs("COLAB_CLIENT_SECRET") and envs("COLAB_REFRESH_TOKEN")) else []), wake_colab_api, poll_s=360),
        Provider("huggingface", 1, hf, wake_huggingface, poll_s=420),
        # Kaggle queues + boots a GPU VM: 3-6 minutes is normal, 120 s always gave up too early
        Provider("kaggle", 2, split_keys(envs("KAGGLE_KEYS")), wake_kaggle, poll_s=480),
        Provider("lightning", 2, split_keys(envs("LIGHTNING_API_KEYS")), wake_lightning, poll_s=300),
        Provider("saturn", 3, split_keys(envs("SATURN_API_TOKENS")), wake_saturn, labelled=False, poll_s=300),
        Provider("colab", 3, ["-"], check_colab, labelled=False),
        Provider("paperspace", 3, split_keys(envs("PAPERSPACE_API_KEYS")), wake_paperspace, labelled=False, poll_s=300),
        Provider("custom", 3, split_keys(envs("CUSTOM_GPU_WAKE_WEBHOOKS")), wake_custom, poll_s=300),
    ]
    return sorted((x for x in p if x.accounts), key=lambda x: x.tier)   # stable: keeps order inside a tier


def rotated(accounts: list[str], offset: int) -> list[tuple[int, str]]:
    n = len(accounts)
    return [((offset + i) % n, accounts[(offset + i) % n]) for i in range(n)]


def poll(ctx: Ctx, labelled: bool, seconds: int) -> dict | None:
    """Wait for the woken runner. Labelled wakes match only OUR run label (never steal another run's runner)."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            for r in online_gpu(ctx.runners()):
                ls = labels_of(r)
                if labelled and ctx.run_label in ls:
                    return r
                if not labelled and not r.get("busy") and not any(l.startswith("mf-") for l in ls):
                    return r
        except Exception as e:
            log(f"poll error: {e}")
        time.sleep(5)
    return None


def finish(use_gpu: bool, runs_on: object, woke: str, online: int) -> None:
    set_output("use_gpu", "true" if use_gpu else "false")
    set_output("gpu_online", str(online))
    set_output("runs_on", json.dumps(runs_on))
    set_output("woke", woke)
    summary("### GPU auto-wake\n" + (f"Woke **{woke}** -> GPU pool" if use_gpu else "No GPU came online -> **ubuntu-latest (CPU fallback)**"))


def no_gpu(reason: str) -> int:
    """GPU is mandatory by default. GPU_ALLOW_CPU_FALLBACK=1 restores the old CPU fallback."""
    if envs("GPU_ALLOW_CPU_FALLBACK") == "1":
        log(f"::warning::{reason} - falling back to the CPU runner")
        finish(False, "ubuntu-latest", "", 0)
        return 0
    log(f"::error::{reason}")
    set_output("use_gpu", "false")
    set_output("gpu_online", "0")
    set_output("runs_on", json.dumps(["self-hosted", "gpu"]))
    set_output("woke", "")
    summary(f"### GPU auto-wake\n**FAILED - no GPU available.** {reason}")
    return 1


def main() -> int:
    repo, pat = envs("GITHUB_REPOSITORY"), envs("GH_TOKEN")
    run_id = envs("GITHUB_RUN_ID") or "0"
    label = f"mf-{run_id}-{envs('GITHUB_RUN_ATTEMPT') or '1'}"
    dry = envs("GPU_WAKE_DRY_RUN") == "1"
    forced_poll = int(envs("GPU_WAKE_POLL_SECONDS") or 0)
    deadline = time.monotonic() + int(envs("GPU_WAKE_TOTAL_SECONDS") or 2400)
    ctx = Ctx(repo, pat, run_id, label, int(envs("GPU_RUNNER_IDLE_TIMEOUT") or 900))

    if not pat and not dry:
        return no_gpu("GPU_RUNNER_PAT secret is not set (needs Administration: read & write on this repo)")

    providers = build_providers()
    if not providers:
        return no_gpu("no usable GPU provider secret (add KAGGLE_KEYS / MODAL_TOKENS / LIGHTNING_API_KEYS ...)")
    offset = int(run_id) if run_id.isdigit() else 0
    plan = [(p, i, a) for p in providers for i, a in rotated(p.accounts, offset % len(p.accounts))]
    log("wake plan (priority order): " + " -> ".join(f"P{p.tier}:{p.name}#{i + 1}" for p, i, _ in plan))
    if dry:
        return 0
    max_attempts = int(envs("GPU_WAKE_MAX_ATTEMPTS") or len(plan))

    # 1. an idle GPU runner (e.g. an open Colab notebook) is free - use it
    try:
        for r in online_gpu(ctx.runners()):
            if not r.get("busy") and not any(l.startswith("mf-") for l in labels_of(r)):
                log(f"idle GPU runner '{r.get('name')}' is already online - using it")
                finish(True, ["self-hosted", "gpu"], "existing runner", 1)
                return 0
    except Exception as e:
        log(f"::warning::could not list runners ({_scrub(str(e)[:200], ctx)}) - check GPU_RUNNER_PAT permissions")

    # 2. wake in priority order; repeat the whole plan until the time budget is gone
    attempts, failed, rnd = 0, set(), 0
    while attempts < max_attempts and time.monotonic() < deadline:
        rnd += 1
        progressed = False
        for p, i, acct in plan:
            if (p.name, i) in failed:
                continue
            if attempts >= max_attempts or time.monotonic() > deadline:
                break
            who = f"{p.name} account #{i + 1} ({tag(acct)})"
            try:
                log(f"waking {who} (round {rnd}) ...")
                if not p.wake(ctx, acct):
                    continue
            except Exception as e:
                failed.add((p.name, i))           # bad key / no quota / API error: do not retry it this run
                log(f"::warning::{who} failed, rotating to the next: {_scrub(str(e)[:1600], ctx)}")
                continue
            attempts += 1
            progressed = True
            wait_s = forced_poll or p.poll_s
            log(f"{who} accepted the wake request - polling up to {wait_s}s for its runner")
            r = poll(ctx, p.labelled, wait_s)
            if r:
                log(f"runner '{r.get('name')}' is online")
                runs_on = ["self-hosted", "gpu", label] if p.labelled else ["self-hosted", "gpu"]
                finish(True, runs_on, p.name, len(online_gpu(ctx.runners())))
                return 0
            log(f"::warning::{who}: no runner registered within {wait_s}s - trying the next candidate")
        if not progressed:
            break
    return no_gpu(f"no GPU runner could be woken ({attempts} attempt(s), {len(failed)} account(s) failed)")


if __name__ == "__main__":
    sys.exit(main())

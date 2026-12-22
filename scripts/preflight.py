#!/usr/bin/env python3
"""Job 1: check secrets AND live GPU readiness BEFORE Job 2 starts. Prints names/status only, never values."""
import base64
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request

KNOWN_SECRET_ENVS = (
    "GPU_RUNNER_PAT", "MODAL_TOKENS", "KAGGLE_KEYS", "LIGHTNING_API_KEYS",
    "SATURN_API_TOKENS", "PAPERSPACE_API_KEYS", "CUSTOM_GPU_WAKE_WEBHOOKS",
    "COLAB_CLIENT_ID", "COLAB_CLIENT_SECRET", "COLAB_REFRESH_TOKEN",
    "HF_TOKENS", "HF_TOKEN", "GEMINI_API_KEY", "GOOGLE_API_KEY",
    "GROQ_API_KEY", "OPENROUTER_API_KEY", "CEREBRAS_API_KEY",
    "MISTRAL_API_KEY", "COHERE_API_KEY", "CLOUDFLARE_API_TOKEN",
    "CLOUDFLARE_ACCOUNT_ID", "NVIDIA_API_KEY", "ALL_FREE_LLM_KEY",
)
S = {k: str(v).strip() for k, v in json.loads(os.environ.get("SECRETS_JSON") or "{}").items() if str(v).strip()}
for _k in KNOWN_SECRET_ENVS:
    _v = (os.environ.get(_k) or "").strip()
    if _v and _k not in S:
        S[_k] = _v
errors = []


def status(url, headers, method="GET"):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "microflow-preflight", **headers}, method=method)
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:
        return 0


def http_json(url, headers, method="GET"):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "microflow-preflight", **headers}, method=method)
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as e:
        return e.code, {}
    except Exception:
        return 0, {}


def split_keys(value):
    return [p.strip() for p in re.split(r"[,;\n]+", value or "") if p.strip()]


def first(value):
    parts = split_keys(value)
    return parts[0] if parts else ""


def tag(secret):
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()[:4]


def check_online_gpu_runners(repo, pat):
    code, data = http_json(
        f"https://api.github.com/repos/{repo}/actions/runners",
        {"Authorization": f"Bearer {pat}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"},
    )
    if code != 200:
        print(f"GPU online runner check: HTTP {code}")
        return 0
    online = 0
    for r in data.get("runners") or []:
        labels = {str(lbl.get("name", "")).lower() for lbl in (r.get("labels") or [])}
        if r.get("status") == "online" and "gpu" in labels:
            online += 1
    print(f"GPU online self-hosted runners: {online}")
    return online


def check_kaggle_key(raw):
    if ":" in raw and not raw.startswith("KGAT_"):
        user, key = raw.split(":", 1)
        user, key = user.strip(), key.strip()
        if key.startswith("KGAT_"):
            headers = {"Authorization": f"Bearer {key}"}
            kind = "token"
        else:
            token = base64.b64encode(f"{user}:{key}".encode("utf-8")).decode("ascii")
            headers = {"Authorization": f"Basic {token}"}
            kind = "legacy"
    else:
        headers = {"Authorization": f"Bearer {raw.strip()}"}
        kind = "token"
    code = status("https://www.kaggle.com/api/v1/kernels/list?page=1&pageSize=1", headers)
    return code, kind


# 1. PAT: must be able to mint a runner registration token
repo = os.environ.get("GITHUB_REPOSITORY", "")
pat = S.get("GPU_RUNNER_PAT")
online_gpu = 0
if not pat:
    errors.append("GPU_RUNNER_PAT is missing")
else:
    code = status(
        f"https://api.github.com/repos/{repo}/actions/runners/registration-token",
        {"Authorization": f"Bearer {pat}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"},
        "POST",
    )
    print(f"GPU_RUNNER_PAT: HTTP {code}")
    if code != 201:
        errors.append("GPU_RUNNER_PAT cannot register runners (needs Administration: read & write)")
    else:
        online_gpu = check_online_gpu_runners(repo, pat)

# 2. GPU provider live validation (stops Job 1 BEFORE Job 2 if GPU cannot be used)
providers = [n for n in ("MODAL_TOKENS", "KAGGLE_KEYS", "LIGHTNING_API_KEYS", "SATURN_API_TOKENS",
                         "PAPERSPACE_API_KEYS", "CUSTOM_GPU_WAKE_WEBHOOKS") if n in S]
if os.environ.get("HF_SPACE_HARDWARE") and ("HF_TOKENS" in S or "HF_TOKEN" in S):
    providers.append("HF_TOKENS")
print("GPU providers set:", ", ".join(providers) or "none")

gpu_ready = online_gpu > 0
gpu_verified = []
gpu_failed = []
gpu_untested = []

if "KAGGLE_KEYS" in S:
    k_ok = 0
    for idx, k in enumerate(split_keys(S["KAGGLE_KEYS"]), start=1):
        code, kind = check_kaggle_key(k)
        print(f"KAGGLE_KEYS #{idx} ({tag(k)}, {kind}): HTTP {code}")
        if code == 200:
            k_ok += 1
        elif code in (401, 403):
            gpu_failed.append(f"KAGGLE_KEYS #{idx} ({tag(k)}) auth failed (HTTP {code})")
        else:
            print(f"::warning::KAGGLE_KEYS #{idx} ({tag(k)}) check returned HTTP {code}")
    if k_ok > 0:
        gpu_verified.append(f"KAGGLE_KEYS ({k_ok} valid)")
        gpu_ready = True

if "HF_TOKENS" in providers:
    hf_raw = S.get("HF_TOKENS") or S.get("HF_TOKEN") or ""
    hf_ok = 0
    for idx, tok in enumerate(split_keys(hf_raw), start=1):
        code = status("https://huggingface.co/api/whoami-v2", {"Authorization": f"Bearer {tok}"})
        print(f"HF_TOKENS #{idx} ({tag(tok)}): HTTP {code}")
        if code == 200:
            hf_ok += 1
        elif code in (401, 403):
            gpu_failed.append(f"HF_TOKENS #{idx} ({tag(tok)}) auth failed (HTTP {code})")
    if hf_ok > 0:
        gpu_verified.append(f"HF_TOKENS ({hf_ok} valid)")
        gpu_ready = True

# Live OAuth refresh check for Google Colab API (never boots a GPU)
if all(k in S for k in ("COLAB_CLIENT_ID", "COLAB_CLIENT_SECRET", "COLAB_REFRESH_TOKEN")):
    providers.append("COLAB_API")
    try:
        import urllib.parse as _up
        _body = _up.urlencode({
            "client_id": S["COLAB_CLIENT_ID"],
            "client_secret": S["COLAB_CLIENT_SECRET"],
            "refresh_token": S["COLAB_REFRESH_TOKEN"],
            "grant_type": "refresh_token",
        }).encode()
        _req = urllib.request.Request(
            "https://oauth2.googleapis.com/token",
            data=_body,
            method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": "microflow-preflight"},
        )
        with urllib.request.urlopen(_req, timeout=20) as _r:
            _code = _r.status
    except urllib.error.HTTPError as _e:
        _code = _e.code
    except Exception as _e:
        print(f"COLAB_API: network/error ({_e})")
        _code = 0
    print(f"COLAB_API: HTTP {_code}")
    if _code == 200:
        gpu_verified.append("COLAB_API (refresh token valid)")
        gpu_ready = True
    elif _code in (400, 401, 403):
        gpu_failed.append(f"COLAB_API OAuth refresh failed (HTTP {_code})")

for n in ("MODAL_TOKENS", "LIGHTNING_API_KEYS", "SATURN_API_TOKENS", "PAPERSPACE_API_KEYS", "CUSTOM_GPU_WAKE_WEBHOOKS"):
    if n in S:
        gpu_untested.append(n)
        print(f"{n}: set (presence only; not live-tested)")

if gpu_untested and not gpu_ready:
    gpu_ready = True

print("GPU check summary:",
      f"online={online_gpu}",
      f"verified={gpu_verified or 'none'}",
      f"failed={gpu_failed or 'none'}",
      f"untested={gpu_untested or 'none'}")

if not providers and online_gpu == 0:
    errors.append("no GPU provider secret and no online GPU runner")
elif not gpu_ready:
    detail = "; ".join(gpu_failed) if gpu_failed else "no working GPU provider or online GPU runner"
    errors.append(f"GPU preflight failed (stopping before Job 2): {detail}")

# 3. LLM keys: live test for the common ones, presence only for the rest
TESTS = {
    "GEMINI": ("https://generativelanguage.googleapis.com/v1beta/models", "x-goog-api-key", "{}"),
    "GOOGLE": ("https://generativelanguage.googleapis.com/v1beta/models", "x-goog-api-key", "{}"),
    "GROQ": ("https://api.groq.com/openai/v1/models", "Authorization", "Bearer {}"),
    "OPENROUTER": ("https://openrouter.ai/api/v1/key", "Authorization", "Bearer {}"),
}
usable = 0
for name, value in S.items():
    m = re.match(r"(GEMINI|GOOGLE|GROQ|OPENROUTER)(_API)?_KEYS?(_?\d+)?$", name)
    if m:
        url, header, fmt = TESTS[m.group(1)]
        code = status(url, {header: fmt.format(first(value))})
        print(f"{name}: HTTP {code}")
        usable += code == 200
    elif re.match(r"(ALL_FREE_LLM|CEREBRAS|NVIDIA|NIM|MISTRAL|COHERE|GLM|ZHIPU|CLOUDFLARE)\w*(KEY|TOKEN)", name):
        print(f"{name}: set (not tested)")
        usable += 1
if not usable:
    errors.append("no working LLM API key")

for e in errors:
    print(f"::error::{e}")
sys.exit(1 if errors else 0)

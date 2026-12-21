#!/usr/bin/env python3
"""Job 1: check secrets BEFORE any GPU is woken. Prints names only, never values."""
import json
import os
import re
import sys
import urllib.request

S = {k: str(v).strip() for k, v in json.loads(os.environ.get("SECRETS_JSON") or "{}").items() if str(v).strip()}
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


def first(value):
    return re.split(r"[,\n]", value)[0].strip()


# 1. PAT: must be able to mint a runner registration token
pat = S.get("GPU_RUNNER_PAT")
if not pat:
    errors.append("GPU_RUNNER_PAT is missing")
else:
    code = status(f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}/actions/runners/registration-token",
                  {"Authorization": f"Bearer {pat}"}, "POST")
    print(f"GPU_RUNNER_PAT: HTTP {code}")
    if code != 201:
        errors.append("GPU_RUNNER_PAT cannot register runners (needs Administration: read & write)")

# 2. GPU provider
providers = [n for n in ("MODAL_TOKENS", "KAGGLE_KEYS", "LIGHTNING_API_KEYS", "SATURN_API_TOKENS",
                         "PAPERSPACE_API_KEYS", "CUSTOM_GPU_WAKE_WEBHOOKS") if n in S]
if os.environ.get("HF_SPACE_HARDWARE") and ("HF_TOKENS" in S or "HF_TOKEN" in S):
    providers.append("HF_TOKENS")
print("GPU providers set:", ", ".join(providers) or "none")
if not providers:
    errors.append("no GPU provider secret")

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

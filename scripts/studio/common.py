"""Shared helpers: logging with secret redaction, env access, HTTP, run budget."""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

SECRET_HINTS = ("KEY", "TOKEN", "SECRET", "PASS", "CRED", "AUTH", "PRIVATE", "BUNDLE")
_secret_values: set[str] = set()
_T0 = time.time()


def env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def truthy(name: str, default: bool = False) -> bool:
    v = os.environ.get(name)
    return default if v is None or v == "" else v.strip().lower() in ("1", "true", "yes", "on")


def env_int(name: str, default: int) -> int:
    try:
        return int(env(name, str(default)))
    except ValueError:
        return default


def register_secrets_from_env() -> int:
    """Remember every secret-looking env value so log() can scrub it (values are never printed)."""
    n = 0
    for k, v in os.environ.items():
        if v and len(v) >= 8 and any(h in k.upper() for h in SECRET_HINTS):
            _secret_values.add(v)
            n += 1
    return n


def add_secret(v: str) -> None:
    if v and len(v) >= 8:
        _secret_values.add(v)


def redact(text) -> str:
    s = str(text)
    for v in sorted(_secret_values, key=len, reverse=True):
        s = s.replace(v, "***")
    # key-in-URL and bearer patterns, even for values we never registered
    s = re.sub(r"([?&](?:key|api_key|token|access_token)=)[^&\s\"']+", r"\1***", s)
    s = re.sub(r"(Bearer\s+)[A-Za-z0-9._\-]{12,}", r"\1***", s, flags=re.I)
    s = re.sub(r"\b(AIza[0-9A-Za-z_\-]{20,}|sk-[A-Za-z0-9_\-]{16,}|gsk_[A-Za-z0-9]{16,}|hf_[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,})", "***", s)
    return s


def log(stage: str, msg: str) -> None:
    print(f"[{time.time() - _T0:7.1f}s] [{stage}] {redact(msg)}", file=sys.stderr, flush=True)


class PipelineError(RuntimeError):
    pass


def http_json(url, *, method="GET", headers=None, body=None, timeout=120):
    data = None
    h = {"User-Agent": "microflow-studio/1.0", **(headers or {})}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        h.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def http_bytes(url, *, method="GET", headers=None, body=None, timeout=180) -> bytes:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    h = {"User-Agent": "microflow-studio/1.0", **(headers or {})}
    if body is not None:
        h.setdefault("Content-Type", "application/json")
    with urllib.request.urlopen(urllib.request.Request(url, data=data, method=method, headers=h), timeout=timeout) as r:
        return r.read()


def parse_json_loose(text: str):
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", str(text).strip())
    m = re.search(r"[\[{].*[\]}]", t, re.S)
    return json.loads(m.group(0) if m else t)


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")

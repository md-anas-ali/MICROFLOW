#!/usr/bin/env python3
"""Bootstrap a fresh FreeLLMAPI server on the runner (default http://localhost:8000, override: FREELLMAPI_URL / FREELLMAPI_BASE_URL).

1. Create the dashboard account (first-run /api/auth/setup, loopback only)
2. Add every provider key found in the environment / secrets
3. Read the unified API key and export it to later workflow steps
"""
import json
import os
import re
import sys
import urllib.request
import urllib.error

DEFAULT_GATEWAY = "http://localhost:8000/v1"   # one default for engine/config.py, trend_researcher.py and this script


def gateway_root() -> str:
    """Dashboard/admin API root (no /v1). FREELLMAPI_URL wins; otherwise it is derived from FREELLMAPI_BASE_URL."""
    raw = (os.environ.get("FREELLMAPI_URL") or os.environ.get("FREELLMAPI_BASE_URL")
           or os.environ.get("ENGINE_GATEWAY_URL") or DEFAULT_GATEWAY).strip().rstrip("/")
    return raw[:-3] if raw.endswith("/v1") else raw


BASE = gateway_root()
EMAIL = "runner@localhost.dev"
PASSWORD = os.environ.get("FREELLMAPI_ADMIN_PASSWORD", "runner-local-only-pass")

# secret-নামের প্রিফিক্স যেগুলো platform id এর সাথে হুবহু মেলে না
ALIASES = {"gemini": "google", "hf": "huggingface", "huggingface": "huggingface",
           "glm": "zhipu", "nim": "nvidia", "cf": "cloudflare"}
# key prefix -> platform (শুধু ALL_FREE_LLM_KEYS এ provider ছাড়া key দিলে)
PREFIX_TO_PLATFORM = [
    ("AIza", "google"), ("gsk_", "groq"), ("nvapi-", "nvidia"),
    ("sk-or-", "openrouter"), ("hf_", "huggingface"), ("csk-", "cerebras"),
]
SUFFIX_RE = re.compile(r"(_API)?_(KEYS?|TOKEN|SECRET)(_?\d+)?$|_API(_?\d+)?$|_\d+$")
SKIP = {"GITHUB_TOKEN", "GH_TOKEN", "MF_BUNDLE_KEY"}


def call(method, path, body=None, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except Exception:
            return e.code, {}


def load_secrets():
    """সব repo secret (workflow এ SECRETS_JSON হিসেবে আসে) + সাধারণ env।"""
    merged = dict(os.environ)
    try:
        merged.update(json.loads(os.environ.get("SECRETS_JSON") or "{}"))
    except json.JSONDecodeError:
        pass
    return merged


def collect_keys(platforms):
    """যে secret এর নাম কোনো FreeLLMAPI platform এর সাথে মেলে, সেটাই auto যোগ হবে।
    FreeLLMAPI এ নতুন provider এলে (সার্ভার থেকেই তালিকা আনা হয়) কোড বদলাতে হবে না;
    শুধু <PLATFORM>_API_KEY নামে secret বানান।"""
    env = load_secrets()
    out, unmatched = [], []
    for name, val in env.items():
        val = (val or "").strip()
        if not val or name in SKIP:
            continue
        if name == "ALL_FREE_LLM_KEYS":
            for part in re.split(r"[,\n;]+", val):
                part = part.strip()
                if not part:
                    continue
                if "=" in part:                      # provider=key
                    plat, key = part.split("=", 1)
                    out.append((plat.strip().lower(), key.strip()))
                else:
                    plat = next((p for pre, p in PREFIX_TO_PLATFORM if part.startswith(pre)), None)
                    if plat:
                        out.append((plat, part))
            continue
        if name.startswith("CLOUDFLARE_") and name.endswith(("ACCOUNT_ID", "API_TOKEN", "API_KEY")):
            continue                                  # নিচে আলাদাভাবে জোড়া লাগানো হয়
        if not re.search(r"(KEY|KEYS|TOKEN|SECRET)(_?\d+)?$", name):
            continue
        base = SUFFIX_RE.sub("", name).lower()
        plat = ALIASES.get(base, base)
        if plat in platforms:
            for key in re.split(r"[,\n;]+", val):
                if key.strip():
                    out.append((plat, key.strip()))
        else:
            unmatched.append(name)
    cf_id = env.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
    cf_tok = (env.get("CLOUDFLARE_API_TOKEN") or env.get("CLOUDFLARE_API_KEY") or "").strip()
    if cf_id and cf_tok and "cloudflare" in platforms:   # FreeLLMAPI চায় "account_id:token"
        out.append(("cloudflare", cf_tok if ":" in cf_tok else f"{cf_id}:{cf_tok}"))
    if unmatched:
        print("ℹ️  FreeLLMAPI তে নেই, তাই বাদ: " + ", ".join(sorted(unmatched)))
    return out


def main():
    status, resp = call("POST", "/api/auth/setup", {"email": EMAIL, "password": PASSWORD})
    if status == 409:                                # already set up -> login
        status, resp = call("POST", "/api/auth/login", {"email": EMAIL, "password": PASSWORD})
    if status not in (200, 201) or "token" not in resp:
        print(f"❌ dashboard login/setup failed: {status} {resp}")
        sys.exit(1)
    token = resp["token"]

    status, resp = call("GET", "/api/keys/providers", token=token)
    platforms = {p["platform"] for p in resp.get("providers", [])}
    print(f"FreeLLMAPI সমর্থন করে {len(platforms)} টি provider")

    added = 0
    for platform, key in collect_keys(platforms):
        status, resp = call("POST", "/api/keys", {"platform": platform, "key": key}, token)
        if status in (200, 201):
            added += 1
            print(f"✅ {platform} key added")
        else:
            print(f"⚠️  {platform} key rejected ({status}): {resp.get('error', {}).get('message', '')}")
    print(f"মোট {added} টি provider key যোগ হয়েছে।")
    if added == 0:
        print("❌ কোনো provider key নেই — অন্তত একটি secret (যেমন GROQ_API_KEY) সেট করুন।")
        sys.exit(1)

    status, resp = call("GET", "/api/settings/api-key", token=token)
    unified = resp.get("apiKey")
    if status != 200 or not unified:
        print(f"❌ unified key পাওয়া যায়নি: {status} {resp}")
        sys.exit(1)

    gh_env = os.environ.get("GITHUB_ENV")
    if gh_env:
        print(f"::add-mask::{unified}")
        with open(gh_env, "a") as f:
            f.write(f"FREELLMAPI_UNIFIED_KEY={unified}\n")
    print("✅ FreeLLMAPI ready")


if __name__ == "__main__":
    main()

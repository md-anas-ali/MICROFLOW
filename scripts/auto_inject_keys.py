import os
import re
import json
import urllib.request
from pathlib import Path

raw_secrets = []
for env_key, env_val in os.environ.items():
    if env_key == "ALL_FREE_LLM_KEYS" or env_key.endswith("_API_KEY") or env_key.endswith("_KEYS"):
        if env_val.strip():
            parts = re.split(r'[,\n;]+', env_val.strip())
            for p in parts:
                p = p.strip()
                if p:
                    if "=" not in p and env_key != "ALL_FREE_LLM_KEYS":
                        prov = env_key.replace("_API_KEY", "").replace("_KEYS", "").lower()
                        raw_secrets.append((prov, p))
                    else:
                        raw_secrets.append((None, p))

def detect_provider(explicit_prov, key_str):
    if "=" in key_str:
        p, k = key_str.split("=", 1)
        return p.strip().lower(), k.strip()
    if explicit_prov:
        return explicit_prov, key_str
    if key_str.startswith("AIza"):
        return "gemini", key_str
    elif key_str.startswith("gsk_"):
        return "groq", key_str
    elif key_str.startswith("nvapi-"):
        return "nvidia", key_str
    elif key_str.startswith("sk-or-"):
        return "openrouter", key_str
    elif key_str.startswith("hf_"):
        return "huggingface", key_str
    elif key_str.startswith("csk-"):
        return "cerebras", key_str
    elif key_str.startswith("fw_"):
        return "fireworks", key_str
    else:
        return "openai-compatible", key_str

parsed_keys = []
for prov, k in raw_secrets:
    detected_p, clean_k = detect_provider(prov, k)
    parsed_keys.append({"provider": detected_p, "key": clean_k})

print(f"✅ মোট {len(parsed_keys)} টি API Key লোড হয়েছে।")

config_dir = Path.home() / ".freellmapi"
config_dir.mkdir(parents=True, exist_ok=True)
with open(config_dir / "auto_keys.json", "w", encoding="utf-8") as f:
    json.dump(parsed_keys, f, indent=2)

api_endpoint = "http://" + "127.0.0.1" + ":31415/api/keys"

for item in parsed_keys:
    try:
        req = urllib.request.Request(
            api_endpoint,
            data=json.dumps(item).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST"
        )
        urllib.request.urlopen(req, timeout=3)
    except Exception:
        pass

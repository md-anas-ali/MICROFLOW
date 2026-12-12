import json, os, re, time, urllib.error, urllib.request, urllib.parse
def jload(p): return json.load(open(p, encoding="utf-8"))
def jsave(p, d):
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True); json.dump(d, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
def http(url, headers=None, timeout=25, data=None):
    req = urllib.request.Request(url, headers={"User-Agent": "microflow/1", **(headers or {})}, data=data)
    with urllib.request.urlopen(req, timeout=timeout) as r: return r.read()

# ---- multi-key pool: a secret may hold several keys separated by comma / semicolon / space / newline ----
_DEAD, _COOL, _STRIKES, _RR = set(), {}, {}, {}
def split_keys(raw):
    out = []
    for k in re.split(r"[,;\s]+", raw or ""):
        k = k.strip().strip("\"'")
        if k and k not in out: out.append(k)
    return out
def usable_keys(name):
    now = time.time(); ok = [k for k in split_keys(os.environ.get(name, "")) if k not in _DEAD and _COOL.get(k, 0) <= now]
    if len(ok) > 1:
        i = _RR.get(name, 0) % len(ok); _RR[name] = i + 1; ok = ok[i:] + ok[:i]
    return ok
def with_keys(name, fn):
    """fn(key) with each usable key until one works. 401/402/403/429/5xx (and Gemini 400 'API key not valid') -> next key."""
    last = None
    for key in usable_keys(name):
        try: return fn(key)
        except urllib.error.HTTPError as e:
            if e.code == 400:
                try: body = e.read(600).decode("utf-8", "replace").lower()
                except Exception: body = ""
                if "api key" in body or "api_key" in body: _DEAD.add(key); last = e; continue
                raise
            if e.code in (401, 402, 403): _DEAD.add(key)
            elif e.code == 429 or e.code >= 500:
                n = _STRIKES.get(key, 0) + 1; _STRIKES[key] = n; _COOL[key] = time.time() + min(60 * 2 ** (n - 1), 1800)
            else: raise
            last = e
    if last is not None: raise last
    raise RuntimeError("no usable key left in " + name)

import json, os, re, urllib.request, urllib.parse
def jload(p): return json.load(open(p, encoding="utf-8"))
def jsave(p, d):
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True); json.dump(d, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
def http(url, headers=None, timeout=25, data=None):
    req = urllib.request.Request(url, headers={"User-Agent": "microflow/1", **(headers or {})}, data=data)
    with urllib.request.urlopen(req, timeout=timeout) as r: return r.read()

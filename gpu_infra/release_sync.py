#!/usr/bin/env python3
"""
gpu_infra/release_sync.py
=========================
GitHub Releases as a free artifact store (stdlib only, no pip installs).

  model-cache-v1      -> downloaded Text-to-Video model weights (restored next run)
  t2v-outputs-latest  -> every generated clip / checkpoint

GitHub caps a single release asset at 2 GiB, so every file is split into chunks
below 1.9 GB (override with RELEASE_CHUNK_BYTES). A `manifest.json` asset records
file -> chunks + sha256 so `restore` can reassemble and verify.

Commands
  restore      --tag model-cache-v1 --dest DIR
  push-models  --tag model-cache-v1 --src DIR              (uploads only NEW files)
  push-outputs --tag t2v-outputs-latest --src DIR [--run-id ID]
  verify       --tag t2v-outputs-latest [--run-id ID] [--min-assets N]

Env: GITHUB_TOKEN (needs contents: write), GITHUB_REPOSITORY (owner/repo)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

API = "https://api.github.com"
UPLOAD = "https://uploads.github.com"
CHUNK = int(os.environ.get("RELEASE_CHUNK_BYTES", 1_900_000_000))   # < 1.9 GB
MANIFEST = "manifest.json"
SKIP_SUFFIX = (".lock", ".incomplete", ".tmp", ".part")
SKIP_DIRS = {".locks", ".git", "__pycache__"}


def log(m):
    print(f"[release_sync] {m}", flush=True)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


class Gh:
    def __init__(self):
        self.repo = os.environ["GITHUB_REPOSITORY"]
        self.token = os.environ["GITHUB_TOKEN"]

    def _h(self, extra=None):
        h = {"Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json",
             "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "release-sync/1.0"}
        h.update(extra or {})
        return h

    def call(self, method, url, body=None, headers=None, timeout=120, retries=4):
        data = json.dumps(body).encode() if body is not None else None
        for attempt in range(retries):
            req = urllib.request.Request(url, data=data, method=method, headers=self._h(headers))
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    txt = r.read().decode() or "null"
                    return json.loads(txt)
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    return None
                if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                    time.sleep(2 ** attempt * 3)
                    continue
                raise RuntimeError(f"{method} {url}: HTTP {e.code} {e.read().decode(errors='replace')[:300]}")
            except (urllib.error.URLError, TimeoutError):
                if attempt < retries - 1:
                    time.sleep(2 ** attempt * 3)
                    continue
                raise

    # ---- releases / assets ------------------------------------------------ #
    def release(self, tag, create=False):
        r = self.call("GET", f"{API}/repos/{self.repo}/releases/tags/{tag}")
        if r or not create:
            return r
        log(f"creating release '{tag}'")
        return self.call("POST", f"{API}/repos/{self.repo}/releases", {
            "tag_name": tag, "name": tag, "draft": False, "prerelease": False,
            "body": "Managed by gpu_infra/release_sync.py - do not edit assets by hand."})

    def assets(self, rel):
        out, page = [], 1
        while True:
            chunk = self.call("GET", f"{API}/repos/{self.repo}/releases/{rel['id']}/assets?per_page=100&page={page}")
            if not chunk:
                return out
            out += chunk
            if len(chunk) < 100:
                return out
            page += 1

    def delete_asset(self, asset_id):
        self.call("DELETE", f"{API}/repos/{self.repo}/releases/assets/{asset_id}")

    def upload(self, rel, name, path, offset, length, existing):
        if name in existing:
            self.delete_asset(existing[name]["id"])
        base_upload = (rel.get("upload_url") or f"{UPLOAD}/repos/{self.repo}/releases/{rel['id']}/assets").split("{", 1)[0]
        url = f"{base_upload}?name={urllib.request.quote(name)}"
        for attempt in range(4):
            body = _Slice(path, offset, length)
            req = urllib.request.Request(url, data=body, method="POST", headers=self._h({
                "Content-Type": "application/octet-stream", "Content-Length": str(length)}))
            try:
                with urllib.request.urlopen(req, timeout=3600) as r:
                    a = json.loads(r.read().decode())
                    body.close()
                    existing[name] = a
                    return a
            except Exception as e:
                body.close()
                log(f"upload {name} attempt {attempt + 1} failed: {e}")
                if attempt == 3:
                    raise
                time.sleep(5 * (attempt + 1))
                # asset may exist half-written; remove before retry
                cur = {a["name"]: a for a in self.assets(rel)}
                if name in cur:
                    self.delete_asset(cur[name]["id"])
                    existing.pop(name, None)

    def download(self, asset, dest_fh):
        """GitHub redirects to a pre-signed URL; the Authorization header must NOT follow."""
        opener = urllib.request.build_opener(_NoRedirect)
        req = urllib.request.Request(asset["url"], headers=self._h({"Accept": "application/octet-stream"}))
        try:
            opener.open(req, timeout=120)
            raise RuntimeError("expected redirect")
        except urllib.error.HTTPError as e:
            if e.code not in (301, 302, 303, 307, 308):
                raise
            loc = e.headers["Location"]
        with urllib.request.urlopen(urllib.request.Request(loc), timeout=3600) as r:
            while True:
                b = r.read(1 << 20)
                if not b:
                    break
                dest_fh.write(b)


class _Slice:
    """File-like view of path[offset : offset+length] for streaming one chunk upload."""

    def __init__(self, path, offset, length):
        self.f = open(path, "rb")
        self.f.seek(offset)
        self.left = length

    def read(self, n=-1):
        if self.left <= 0:
            return b""
        n = self.left if (n is None or n < 0) else min(n, self.left)
        b = self.f.read(min(n, 1 << 20))
        self.left -= len(b)
        return b

    def close(self):
        self.f.close()


# --------------------------------------------------------------------------- #
def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 22), b""):
            h.update(b)
    return h.hexdigest()


def asset_name(rel_path: str, prefix: str = "", part: int | None = None, total: int = 1) -> str:
    base = re.sub(r"[^A-Za-z0-9._-]", "_", rel_path.replace("/", "__"))[:110]
    tag = hashlib.sha1(rel_path.encode()).hexdigest()[:8]
    name = f"{prefix}{base}-{tag}"
    return name if total == 1 else f"{name}.part{part:04d}"


def iter_files(src: Path):
    for p in sorted(src.rglob("*")):
        if p.is_file() and not p.name.endswith(SKIP_SUFFIX) and not (set(p.relative_to(src).parts) & SKIP_DIRS):
            yield p


def load_manifest(gh, rel, assets):
    a = assets.get(MANIFEST)
    if not a:
        return {"files": {}}
    import io
    buf = io.BytesIO()
    gh.download(a, buf)
    return json.loads(buf.getvalue().decode())


def save_manifest(gh, rel, assets, manifest, run_prefix=""):
    tmp = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / f"{run_prefix}{MANIFEST}"
    tmp.write_text(json.dumps(manifest, indent=1))
    gh.upload(rel, f"{run_prefix}{MANIFEST}", tmp, 0, tmp.stat().st_size, assets)


def push_dir(gh, tag, src: Path, prefix="", manifest_prefix=""):
    rel = gh.release(tag, create=True)
    assets = {a["name"]: a for a in gh.assets(rel)}
    manifest = load_manifest(gh, rel, assets) if not manifest_prefix else {"files": {}}
    new = 0
    for p in iter_files(src):
        key = p.relative_to(src).as_posix()
        size = p.stat().st_size
        have = manifest["files"].get(key)
        if have and have["size"] == size and all(n in assets for n in have["parts"]):
            continue
        total = max(1, math.ceil(size / CHUNK))
        names = [asset_name(key, prefix, i, total) for i in range(total)]
        log(f"uploading {key} ({size / 1e6:.1f} MB, {total} chunk(s))")
        digest = sha256_file(p)
        for i, n in enumerate(names):
            off = i * CHUNK
            gh.upload(rel, n, p, off, min(CHUNK, size - off), assets)
        manifest["files"][key] = {"size": size, "sha256": digest, "parts": names}
        new += 1
        save_manifest(gh, rel, assets, manifest, manifest_prefix)    # checkpoint after each file
    log(f"{tag}: {new} new file(s) uploaded")
    return new


def cmd_restore(a):
    gh = Gh()
    rel = gh.release(a.tag)
    if not rel:
        log(f"release '{a.tag}' does not exist yet - nothing to restore (first run)")
        return 0
    assets = {x["name"]: x for x in gh.assets(rel)}
    if MANIFEST not in assets:
        log("no manifest - nothing to restore")
        return 0
    dest = Path(a.dest)
    manifest = load_manifest(gh, rel, assets)
    ok = 0
    skip = tuple(s.strip() for s in a.skip.split(",") if s.strip())
    for key, m in manifest["files"].items():
        if skip and key.startswith(skip):
            log(f"skip {key} (excluded)")
            continue
        out = dest / key
        if out.exists() and out.stat().st_size == m["size"]:
            ok += 1
            continue
        if not all(n in assets for n in m["parts"]):
            log(f"skip {key}: chunks missing in release")
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        log(f"restoring {key} ({m['size'] / 1e6:.1f} MB)")
        with open(out, "wb") as fh:
            for n in m["parts"]:
                gh.download(assets[n], fh)
        if sha256_file(out) != m["sha256"]:
            out.unlink()
            log(f"ERROR checksum mismatch for {key}; deleted")
            continue
        ok += 1
    log(f"restored/available: {ok}/{len(manifest['files'])} file(s)")
    return 0


def cmd_push_models(a):
    src = Path(a.src)
    if not src.exists():
        log("model dir missing; nothing to cache")
        return 0
    push_dir(Gh(), a.tag, src)
    return 0


def cmd_push_outputs(a):
    src = Path(a.src)
    if not src.exists() or not any(src.iterdir()):
        log("no outputs produced")
        return 0
    rid = a.run_id or os.environ.get("GITHUB_RUN_ID", "run")
    # per-run prefix so runs never overwrite each other; per-run manifest keeps restore simple
    push_dir(Gh(), a.tag, src, prefix=f"{rid}-", manifest_prefix=f"{rid}-")
    return 0


def cmd_verify(a):
    gh = Gh()
    rel = gh.release(a.tag)
    if not rel:
        log(f"FAIL: release '{a.tag}' not found")
        return 1
    names = [x["name"] for x in gh.assets(rel)]
    if a.run_id:
        names = [n for n in names if n.startswith(f"{a.run_id}-")]
    log(f"{a.tag}: {len(names)} matching asset(s)")
    for n in names[:20]:
        log(f"  - {n}")
    return 0 if len(names) >= a.min_assets else 1


def cmd_push_cache(a):
    """Upload a single archive file (split <1.9 GB) keyed by --cache-key, cleaning up stale chunks."""
    src = Path(a.file)
    if not src.is_file():
        log(f"cache archive missing ({src}); skipping upload")
        return 0
    gh = Gh()
    rel = gh.release(a.tag, create=True)
    assets = {x["name"]: x for x in gh.assets(rel)}
    manifest = load_manifest(gh, rel, assets)
    cur = manifest.get("files", {}).get(src.name)
    if cur and cur.get("cache_key") == a.cache_key and not a.force and all(n in assets for n in cur.get("parts", [])):
        log(f"{a.tag}: cache_key '{a.cache_key}' already saved - skipping upload")
        return 0
    size = src.stat().st_size
    total = max(1, math.ceil(size / CHUNK))
    names = [asset_name(src.name, "", i, total) for i in range(total)]
    log(f"{a.tag}: uploading {src.name} ({size / 1e6:.1f} MB, {total} chunk(s), key={a.cache_key})")
    digest = sha256_file(src)
    for i, n in enumerate(names):
        off = i * CHUNK
        gh.upload(rel, n, src, off, min(CHUNK, size - off), assets)
    # Remove any obsolete chunk assets not referenced by the new manifest
    keep = set(names) | {MANIFEST}
    for old_name, old_asset in list(assets.items()):
        if old_name not in keep:
            try:
                gh.delete_asset(old_asset["id"])
                assets.pop(old_name, None)
            except Exception as e:
                log(f"warn: could not delete stale asset {old_name}: {e}")
    manifest["files"] = {src.name: {"size": size, "sha256": digest, "parts": names, "cache_key": a.cache_key}}
    save_manifest(gh, rel, assets, manifest)
    log(f"{a.tag}: cache updated ({total} chunk(s))")
    return 0


def cmd_restore_cache(a):
    """Restore the latest archive from --tag into --dest if present and SHA-256 matches."""
    gh = Gh()
    rel = gh.release(a.tag)
    if not rel:
        log(f"cache release '{a.tag}' does not exist yet (first run)")
        return 0
    assets = {x["name"]: x for x in gh.assets(rel)}
    if MANIFEST not in assets:
        log(f"{a.tag}: no manifest - nothing to restore")
        return 0
    manifest = load_manifest(gh, rel, assets)
    dest = Path(a.dest)
    dest.mkdir(parents=True, exist_ok=True)
    for key, m in manifest.get("files", {}).items():
        if not all(n in assets for n in m["parts"]):
            log(f"{a.tag}: skip {key} (chunks missing)")
            continue
        out = dest / key
        log(f"{a.tag}: restoring {key} ({m['size'] / 1e6:.1f} MB, key={m.get('cache_key', '?')})")
        with open(out, "wb") as fh:
            for n in m["parts"]:
                gh.download(assets[n], fh)
        if sha256_file(out) != m["sha256"]:
            out.unlink(missing_ok=True)
            log(f"{a.tag}: ERROR checksum mismatch for {key}; deleted")
            continue
        (dest / ".cache_key").write_text(str(m.get("cache_key", "")))
        log(f"{a.tag}: restored {key} OK")
    return 0


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest="cmd", required=True)
    r = s.add_parser("restore"); r.add_argument("--tag", default="model-cache-v1")
    r.add_argument("--dest", default=os.environ.get("T2V_MODEL_DIR", "models")); r.add_argument("--skip", default="", help="comma list of path prefixes not to restore"); r.set_defaults(fn=cmd_restore)
    m = s.add_parser("push-models"); m.add_argument("--tag", default="model-cache-v1")
    m.add_argument("--src", default=os.environ.get("T2V_MODEL_DIR", "models")); m.set_defaults(fn=cmd_push_models)
    o = s.add_parser("push-outputs"); o.add_argument("--tag", default="t2v-outputs-latest")
    o.add_argument("--src", default=os.environ.get("T2V_OUTPUT_DIR", "outputs")); o.add_argument("--run-id")
    o.set_defaults(fn=cmd_push_outputs)
    v = s.add_parser("verify"); v.add_argument("--tag", default="t2v-outputs-latest")
    v.add_argument("--run-id"); v.add_argument("--min-assets", type=int, default=1); v.set_defaults(fn=cmd_verify)
    pc = s.add_parser("push-cache"); pc.add_argument("--tag", required=True)
    pc.add_argument("--file", required=True); pc.add_argument("--cache-key", required=True)
    pc.add_argument("--force", action="store_true"); pc.set_defaults(fn=cmd_push_cache)
    rc = s.add_parser("restore-cache"); rc.add_argument("--tag", required=True)
    rc.add_argument("--dest", required=True); rc.set_defaults(fn=cmd_restore_cache)
    a = p.parse_args()
    try:
        sys.exit(a.fn(a))
    except KeyError as e:
        sys.exit(f"missing environment variable {e}")


if __name__ == "__main__":
    main()

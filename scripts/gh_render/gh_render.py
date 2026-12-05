#!/usr/bin/python3
"""gh-render: run Python scripts on a GitHub Actions runner (7 GB RAM) and bring the outputs back.

This is the Render / MicroFlow side (stdlib only; every file is streamed, never loaded whole).

Per job:
  1. creates a temporary release tag  render-<job_id>  (non-draft, so the runner can read it)
  2. uploads manifest.json, the scripts and the input files as release assets
  3. dispatches render-video.yml (repository_dispatch, event_type render_short)
  4. streams progress to stderr: the worker's progress.json and the run's steps
  5. downloads the outputs listed in done.json straight to their paths
  6. deletes the release and its tag, also on failure (--keep skips this)

No secret is sent to GitHub. Only scripts, input files and a manifest go up, and the manifest
carries only MICROFLOW_* settings whose names do not look like secrets. GITHUB_TOKEN stays here.

Usage:
  gh-render --job-id ID --script FILE [--script FILE ...] [--input PATH|GLOB ...]
            --output GLOB [--output GLOB ...] [--timeout 1500] [--poll 8] [--keep]

Env: GITHUB_TOKEN (fine-grained: Contents read/write + Actions read; or classic "repo"),
     GITHUB_REPO   ("owner/repo").  Optional: GITHUB_API_URL, GH_WORKFLOW.
Stdout: one JSON line on success.  Exit: 0 ok, 2 bad input/config, 3 remote job failed,
        4 timeout, 5 GitHub API / transport error, 6 this host is not (or no longer) the leader.

High availability (multi-host failover): when the MicroFlow server that started this process exposes its
loopback job registry (MICROFLOW_INTERNAL_URL + MICROFLOW_INTERNAL_TOKEN, set automatically), every job is a
persistent LOGICAL job in PostgreSQL keyed by MICROFLOW_OPERATION_ID. A new host that re-runs the same node
finds the existing job and keeps watching the SAME GitHub run / downloads its output instead of dispatching a
second render. In that mode a GitHub run is cancelled ONLY on an explicit failure or this process's own
timeout, never because the host changed, and the release is deleted only after the download was confirmed in
the database. Without the registry (MICROFLOW_GH_REGISTRY=0 or standalone use) the original behaviour applies.
"""
import argparse, glob, hashlib, json, os, re, signal, sys, tempfile, time, uuid
import urllib.error, urllib.parse, urllib.request

API = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
WORKFLOW = os.environ.get("GH_WORKFLOW", "render-video.yml")
UA = "microflow-gh-render"
SECRET_HINTS = ("KEY", "TOKEN", "SECRET", "PASS", "CRED", "VAULT", "COOKIE", "AUTH", "PRIVATE")

# ---- checkpoint store -------------------------------------------------------------------------------
# Render's /tmp is wiped on every restart/deploy. After each scene the finished clip + the running
# caption/card lists are copied to ONE persistent GitHub release (tag mf-checkpoint). Before the next
# scene (and via `gh-render --restore`) anything missing from /tmp is brought back. All of it is
# best-effort: a checkpoint problem never fails a render. MICROFLOW_CKPT=0 turns it off.
CKPT_ON = os.environ.get("MICROFLOW_CKPT", "1").strip() != "0"
_CKPT_BASE = re.sub(r"[^A-Za-z0-9._-]", "", os.environ.get("MICROFLOW_CKPT_TAG", "mf-checkpoint")) or "mf-checkpoint"
# One checkpoint release PER EXECUTION (no collision between Services/videos). The execution id is the same
# after a recovery on another host, so the recovered run finds its own checkpoint. Without an execution id
# (standalone use) or with MICROFLOW_CKPT_GLOBAL=1 the old single global tag is used.
_EXEC_ID = os.environ.get("MICROFLOW_EXECUTION_ID", "").strip()
if _EXEC_ID and os.environ.get("MICROFLOW_CKPT_GLOBAL", "").strip() != "1":
    CKPT_TAG = f"{_CKPT_BASE}-{hashlib.sha1(_EXEC_ID.encode()).hexdigest()[:12]}"
else:
    CKPT_TAG = _CKPT_BASE
try:
    CKPT_MAX_AGE_H = float(os.environ.get("MICROFLOW_CKPT_MAX_AGE_H", "6"))
except ValueError:
    CKPT_MAX_AGE_H = 6.0
CKPT_RE = re.compile(r"^(clip_\d+\.mp4|srt_lines\.txt|card_lines\.txt|burn_lines\.txt|thumb_src\.jpg|scene_total)$")
CKPT_META = "checkpoint.json"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def log(*a):
    print("[gh-render]", *a, file=sys.stderr, flush=True)


def die(code, msg):
    log("ERROR:", msg)
    sys.exit(code)


def hdr(token, extra=None):
    h = {"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json",
         "X-GitHub-Api-Version": "2022-11-28", "User-Agent": UA}
    if extra:
        h.update(extra)
    return h


def call(method, path, token, body=None, raw_ok=(), retries=3):
    url = path if path.startswith("http") else API + path
    data = json.dumps(body).encode() if body is not None else None
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, data=data, method=method,
                                         headers=hdr(token, {"Content-Type": "application/json"} if data else None))
            with urllib.request.urlopen(req, timeout=60) as r:
                txt = r.read()
                return r.status, (json.loads(txt) if txt else {})
        except urllib.error.HTTPError as e:
            if e.code in raw_ok:
                return e.code, {}
            msg = e.read()[:300].decode("utf-8", "replace")
            if e.code in (401, 403, 404, 422) and "rate limit" not in msg.lower():
                die(5, f"{method} {path}: HTTP {e.code} {msg}")
            last = f"HTTP {e.code} {msg}"
        except Exception as e:  # network blip
            last = repr(e)
        time.sleep(2 * (i + 1))
    die(5, f"{method} {path} failed: {last}")


def upload_asset(upload_url, path, name, token):
    size = os.path.getsize(path)
    url = f"{upload_url}?name={urllib.parse.quote(name)}"
    last = None
    for i in range(3):
        try:
            with open(path, "rb") as fh:  # streamed; Content-Length set so urllib does not buffer
                req = urllib.request.Request(url, data=fh, method="POST", headers=hdr(token, {
                    "Content-Type": "application/octet-stream", "Content-Length": str(size)}))
                with urllib.request.urlopen(req, timeout=900) as r:
                    return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code} {e.read()[:200]!r}"
            if e.code in (401, 403, 404, 422):
                die(5, f"upload {name}: {last}")
        except Exception as e:
            last = repr(e)
        time.sleep(3 * (i + 1))
    die(5, f"upload {name} failed: {last}")


def download(asset, token, dest):
    """Stream a release asset to dest. Redirected (signed) URLs must not get our Authorization header."""
    opener = urllib.request.build_opener(NoRedirect)
    req = urllib.request.Request(asset["url"], headers=hdr(token, {"Accept": "application/octet-stream"}))
    try:
        src = opener.open(req, timeout=120)
    except urllib.error.HTTPError as e:
        if e.code not in (301, 302, 303, 307, 308):
            die(5, f"download {asset['name']}: HTTP {e.code}")
        src = urllib.request.urlopen(urllib.request.Request(
            e.headers.get("Location"), headers={"User-Agent": UA}), timeout=300)
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    tmp = dest + ".part"
    with src, open(tmp, "wb") as f:
        while True:
            chunk = src.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
    if os.path.getsize(tmp) == 0:
        os.remove(tmp)
        die(5, f"downloaded {asset['name']} is empty")
    os.replace(tmp, dest)


def json_asset(asset, token):
    fd, tmp = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    try:
        download(asset, token, tmp)
        with open(tmp, encoding="utf-8") as fh:
            return json.load(fh)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def safe_name(name):
    return re.sub(r"[^A-Za-z0-9._-]", "_", name)[:90]


def safe_env():
    """Only non-secret MICROFLOW_* settings. Paths and lock files are Render-local and are dropped."""
    out = {}
    for k, v in os.environ.items():
        u = k.upper()
        if not u.startswith("MICROFLOW_") or any(h in u for h in SECRET_HINTS):
            continue
        if u.endswith(("_PATH", "_DIR")) or "LOCK" in u or "SCRATCH" in u:
            continue
        out[k] = v
    return out


def expand(patterns):
    files = []
    for p in patterns:
        hits = sorted(glob.glob(p)) if any(c in p for c in "*?[") else [p]
        for f in hits:
            if os.path.isfile(f) and os.path.getsize(f) > 0 and os.path.abspath(f) not in files:
                files.append(os.path.abspath(f))
    return files


def find_run(repo, title, token):
    _, data = call("GET", f"/repos/{repo}/actions/workflows/{WORKFLOW}/runs?event=repository_dispatch&per_page=100",
                   token, raw_ok=(404,))
    for r in (data.get("workflow_runs") or []):
        if r.get("display_title") == title:
            return r
    return None


def show_steps(repo, run_id, token, seen):
    _, data = call("GET", f"/repos/{repo}/actions/runs/{run_id}/jobs?per_page=5", token, raw_ok=(404,))
    for j in data.get("jobs", []):
        for s in j.get("steps", []):
            key = (s.get("number"), s.get("status"), s.get("conclusion"))
            if key not in seen and s.get("status") in ("in_progress", "completed"):
                seen.add(key)
                log(f"GitHub step {s.get('number')} '{s.get('name')}': {s.get('conclusion') or 'running'}")


def ckpt_release(repo, token, create):
    st, rel = call("GET", f"/repos/{repo}/releases/tags/{CKPT_TAG}", token, raw_ok=(404,))
    if st == 200 and rel.get("id"):
        return rel
    if not create:
        return None
    _, info = call("GET", f"/repos/{repo}", token)
    _, rel = call("POST", f"/repos/{repo}/releases", token, {
        "tag_name": CKPT_TAG, "target_commitish": info.get("default_branch") or "main", "name": CKPT_TAG,
        "body": "MICROFLOW checkpoint: finished scene clips, kept so a Render restart cannot lose them. "
                "Overwritten when the next video starts.", "draft": False, "prerelease": True})
    return rel


def ckpt_clear(repo, token):
    rel = ckpt_release(repo, token, create=False)
    if not rel:
        return
    n = 0
    for x in rel.get("assets", []):
        call("DELETE", f"/repos/{repo}/releases/assets/{x['id']}", token, raw_ok=(404,), retries=2)
        n += 1
    log(f"checkpoint cleared ({n} file(s))")
    if CKPT_TAG != _CKPT_BASE:      # per-execution tag: remove the empty release too, nothing accumulates
        call("DELETE", f"/repos/{repo}/releases/{rel['id']}", token, raw_ok=(404,), retries=1)
        call("DELETE", f"/repos/{repo}/git/refs/tags/{CKPT_TAG}", token, raw_ok=(404, 422), retries=1)


def ckpt_save(repo, token, job, outputs):
    files, seen = [], set()
    for p in list(outputs) + ["/tmp/scene_total"]:
        base = os.path.basename(p)
        if base in seen or not CKPT_RE.match(base) or not os.path.isfile(p) or os.path.getsize(p) == 0:
            continue
        seen.add(base)
        files.append(p)
    if not files:
        return
    rel = ckpt_release(repo, token, create=True)
    have = {x["name"]: x for x in rel.get("assets", [])}
    upload_url = rel["upload_url"].split("{")[0]
    fd, meta = tempfile.mkstemp(suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"updated": time.time(), "job": job, "files": sorted(seen)}, fh)
    try:
        for f in files + [meta]:
            name = CKPT_META if f == meta else os.path.basename(f)
            if name in have:
                call("DELETE", f"/repos/{repo}/releases/assets/{have[name]['id']}", token, raw_ok=(404,), retries=2)
            upload_asset(upload_url, f, name, token)
    finally:
        try:
            os.remove(meta)
        except OSError:
            pass
    log(f"checkpoint saved: {', '.join(sorted(seen))}")


def ckpt_restore(repo, token):
    """Bring back every checkpointed file that is missing from /tmp. Existing files are never overwritten."""
    rel = ckpt_release(repo, token, create=False)
    if not rel:
        return 0
    assets = {x["name"]: x for x in rel.get("assets", []) if x.get("state") == "uploaded"}
    if CKPT_META in assets:
        meta = json_asset(assets[CKPT_META], token)
        age_h = (time.time() - float(meta.get("updated", 0))) / 3600.0
        if age_h > CKPT_MAX_AGE_H:
            log(f"checkpoint is {age_h:.1f} h old (limit {CKPT_MAX_AGE_H:g} h), ignored")
            return 0
    else:
        return 0
    n = 0
    for name, asset in sorted(assets.items()):
        if not CKPT_RE.match(name):
            continue
        dest = "/tmp/" + name
        if os.path.exists(dest) and os.path.getsize(dest) > 0:
            continue
        download(asset, token, dest)
        n += 1
        log(f"checkpoint restored {name}")
    return n


def ckpt_env():
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPO", "").strip()
    return token, repo, bool(token) and "/" in repo


def main():
    if "--clear" in sys.argv[1:]:          # used after the video is uploaded; never fails
        token, repo, ok = ckpt_env()
        if CKPT_ON and ok:
            try:
                ckpt_clear(repo, token)
            except (Exception, SystemExit) as e:
                log(f"checkpoint clear skipped: {e!r}")
        return
    if "--restore" in sys.argv[1:]:        # used by the Guard All Clips node; never fails
        token, repo, ok = ckpt_env()
        if CKPT_ON and ok:
            try:
                log(f"checkpoint: {ckpt_restore(repo, token)} file(s) restored")
            except (Exception, SystemExit) as e:
                log(f"checkpoint restore skipped: {e!r}")
        return
    ap = argparse.ArgumentParser(description="Run scripts on GitHub Actions and fetch the outputs.")
    ap.add_argument("--job-id", required=True)
    ap.add_argument("--script", action="append", required=True, help="Python file; run in order")
    ap.add_argument("--input", action="append", default=[], help="file or glob uploaded to the runner at the same path")
    ap.add_argument("--output", action="append", required=True, help="absolute file or glob to fetch back")
    ap.add_argument("--timeout", type=int, default=1500)
    ap.add_argument("--poll", type=int, default=8)
    ap.add_argument("--keep", action="store_true", help="do not delete the temporary release")
    a = ap.parse_args()
    reg = Registry.from_env()
    if reg is None:
        return main_legacy(a)
    return main_registry(a, reg)


def main_legacy(a):

    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPO", "").strip()
    if not token or "/" not in repo:
        die(2, "set GITHUB_TOKEN and GITHUB_REPO (owner/repo) in the Global Environment")
    job = re.sub(r"[^A-Za-z0-9_-]", "", a.job_id)[:40] or uuid.uuid4().hex[:12]
    tag = f"render-{job}"
    for s in a.script:
        if not os.path.isfile(s) or os.path.getsize(s) == 0:
            die(2, f"script not found or empty: {s}")
    _m1 = re.match(r"scene(\d+)-", job)
    if CKPT_ON and (_m1 or job.startswith("concat")):
        try:
            if _m1 and int(_m1.group(1)) == 1:
                ckpt_clear(repo, token)        # scene 1 = a new video starts
            else:
                ckpt_restore(repo, token)      # put back clips/lists that a Render restart wiped (scenes 2+ and the final concat job)
        except (Exception, SystemExit) as e:
            log(f"checkpoint step skipped: {e!r}")
    inputs = expand(a.input)
    total_mb = sum(os.path.getsize(f) for f in inputs) / 1e6
    log(f"job {job}: {len(a.script)} script(s), {len(inputs)} input file(s) ({total_mb:.1f} MB)")

    started = time.time()
    _, info = call("GET", f"/repos/{repo}", token)
    _, rel = call("POST", f"/repos/{repo}/releases", token, {
        "tag_name": tag, "target_commitish": info.get("default_branch") or "main", "name": tag,
        "body": "Temporary gh-render job. Deleted automatically when it finishes.",
        "draft": False, "prerelease": True})
    rel_id = rel["id"]
    upload_url = rel["upload_url"].split("{")[0]
    log(f"temporary release {tag} created")

    run = None
    done = None
    assets = {}
    try:
        manifest = {"job_id": job, "scripts": [], "inputs": [], "outputs": a.output, "env": safe_env()}
        for i, s in enumerate(a.script):
            asset = f"s{i:03d}_{safe_name(os.path.basename(s))}"
            upload_asset(upload_url, s, asset, token)
            manifest["scripts"].append({"asset": asset, "name": os.path.basename(s)})
        for i, f in enumerate(inputs):
            asset = f"i{i:03d}_{safe_name(os.path.basename(f))}"
            upload_asset(upload_url, f, asset, token)
            manifest["inputs"].append({"asset": asset, "dest": f})
        fd, mpath = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(manifest, fh)
        upload_asset(upload_url, mpath, "manifest.json", token)
        os.remove(mpath)
        log("uploaded; dispatching workflow")

        call("POST", f"/repos/{repo}/dispatches", token,
             {"event_type": "render_short", "client_payload": {"job_id": job}})

        deadline = started + a.timeout
        last_pu = None
        seen_steps = set()
        while time.time() < deadline:
            time.sleep(a.poll)
            _, cur = call("GET", f"/repos/{repo}/releases/tags/{tag}", token, raw_ok=(404,))
            assets = {x["name"]: x for x in cur.get("assets", []) if x.get("state") == "uploaded"}
            if "progress.json" in assets and assets["progress.json"].get("updated_at") != last_pu:
                last_pu = assets["progress.json"].get("updated_at")
                p = json_asset(assets["progress.json"], token)
                log(f"{p.get('phase')}: {p.get('detail', '')}")
            if run is None:
                run = find_run(repo, f"render {job}", token)
                if run:
                    log(f"GitHub run: {run.get('html_url')}")
            if run:
                _, r2 = call("GET", f"/repos/{repo}/actions/runs/{run['id']}", token)
                run = r2 or run
                show_steps(repo, run["id"], token, seen_steps)
                if run.get("status") == "completed" and "done.json" not in assets:
                    _, cur = call("GET", f"/repos/{repo}/releases/tags/{tag}", token, raw_ok=(404,))
                    assets = {x["name"]: x for x in cur.get("assets", []) if x.get("state") == "uploaded"}
                    if "done.json" not in assets:
                        die(3, f"GitHub run ended '{run.get('conclusion')}' without a result: {run.get('html_url')}")
            if "done.json" in assets:
                done = json_asset(assets["done.json"], token)
                break
        run_url = run.get("html_url") if run else None
        if done is None:
            die(4, f"timed out after {a.timeout}s waiting for {tag} (run: {run_url})")
        if not done.get("ok"):
            die(3, f"remote job failed: steps={done.get('steps')} run={run_url}")

        outputs = []
        for o in done.get("outputs", []):
            asset = assets.get(o["name"])
            if not asset:
                die(5, f"output {o['name']} missing from release")
            download(asset, token, o["path"])
            outputs.append(o["path"])
        log(f"downloaded {len(outputs)} output(s) in {round(time.time() - started)}s")
        if CKPT_ON:
            try:
                ckpt_save(repo, token, job, outputs)
            except (Exception, SystemExit) as e:
                log(f"checkpoint save skipped: {e!r}")
        print(json.dumps({"ok": True, "job_id": job, "outputs": outputs, "steps": done.get("steps"),
                          "seconds": round(time.time() - started), "run": run_url}), flush=True)
    finally:
        # never leave a runner busy after we gave up (timeout, failure, Ctrl-C)
        if run and done is None and run.get("status") != "completed":
            call("POST", f"/repos/{repo}/actions/runs/{run['id']}/cancel", token, raw_ok=(404, 409), retries=1)
            log("GitHub run cancelled (no result was received)")
        if not a.keep:
            call("DELETE", f"/repos/{repo}/releases/{rel_id}", token, raw_ok=(404,), retries=2)
            call("DELETE", f"/repos/{repo}/git/refs/tags/{tag}", token, raw_ok=(404, 422), retries=2)
            log("temporary release and tag deleted")



# ---- persistent job registry (multi-host high availability) ---------------------------------------------
class HostStop(BaseException):
    """SIGTERM/SIGINT: the host (Render instance) is going away. Never a reason to cancel the GitHub run."""


_STOP = [False]


def _on_stop(signum, frame):
    _STOP[0] = True
    raise HostStop()


class Registry:
    """Client of the loopback job-registry API of the MicroFlow server that started us (see internal/ghjobs)."""

    def __init__(self, url, token):
        self.url, self.token = url, token

    @classmethod
    def from_env(cls):
        url = os.environ.get("MICROFLOW_INTERNAL_URL", "").strip()
        tok = os.environ.get("MICROFLOW_INTERNAL_TOKEN", "").strip()
        if os.environ.get("MICROFLOW_GH_REGISTRY", "1").strip() == "0" or not url or not tok:
            return None
        return cls(url.rstrip("/"), tok)

    def call(self, op, body, retries=4):
        data = json.dumps(body).encode()
        last = None
        for i in range(retries):
            try:
                req = urllib.request.Request(f"{self.url}/internal/gh/{op}", data=data, method="POST", headers={
                    "Authorization": "Bearer " + self.token, "Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    return r.status, json.loads(r.read() or b"{}")
            except urllib.error.HTTPError as e:
                try:
                    payload = json.loads(e.read() or b"{}")
                except Exception:
                    payload = {}
                if e.code < 500:
                    return e.code, payload
                last = f"HTTP {e.code}"
            except Exception as e:
                last = repr(e)
            time.sleep(2 * (i + 1))
        die(5, f"job registry unreachable ({op}): {last}")

    def must(self, op, body):
        st, r = self.call(op, body)
        if st == 409 or r.get("fenced"):
            die(6, f"this host is not the active leader any more ({op}); leaving the GitHub job untouched")
        if st != 200 or not r.get("ok"):
            die(5, f"job registry refused {op}: {r.get('error') or st}")
        return r


def release_by_tag(repo, tag, token):
    st, rel = call("GET", f"/repos/{repo}/releases/tags/{tag}", token, raw_ok=(404,))
    return rel if st == 200 and rel.get("id") else None


def delete_release(repo, tag, token):
    rel = release_by_tag(repo, tag, token)
    if rel:
        call("DELETE", f"/repos/{repo}/releases/{rel['id']}", token, raw_ok=(404,), retries=2)
    call("DELETE", f"/repos/{repo}/git/refs/tags/{tag}", token, raw_ok=(404, 422), retries=2)


def ensure_release(repo, tag, token):
    """Create the job release, or adopt the one an earlier host already created (idempotent)."""
    rel = release_by_tag(repo, tag, token)
    if rel:
        log(f"release {tag} already exists, reusing it")
        return rel
    _, info = call("GET", f"/repos/{repo}", token)
    _, rel = call("POST", f"/repos/{repo}/releases", token, {
        "tag_name": tag, "target_commitish": info.get("default_branch") or "main", "name": tag,
        "body": "Temporary gh-render job. Deleted automatically after the output was downloaded.",
        "draft": False, "prerelease": True})
    return rel


def dispatch_event(repo, token, attempt):
    """Returns 'ok', 'rejected' (GitHub answered no: nothing started) or 'unknown' (no answer: may have started)."""
    body = json.dumps({"event_type": "render_short", "client_payload": {"job_id": attempt}}).encode()
    try:
        req = urllib.request.Request(f"{API}/repos/{repo}/dispatches", data=body, method="POST",
                                     headers=hdr(token, {"Content-Type": "application/json"}))
        with urllib.request.urlopen(req, timeout=60):
            return "ok", ""
    except urllib.error.HTTPError as e:
        return "rejected", f"HTTP {e.code} {e.read()[:200]!r}"
    except Exception as e:
        return "unknown", repr(e)


def asset_map(release):
    return {x["name"]: x for x in release.get("assets", []) if x.get("state") == "uploaded"}


def outputs_present(outs):
    return bool(outs) and all(os.path.isfile(o["path"]) and os.path.getsize(o["path"]) > 0 for o in outs)


def main_registry(a, reg):
    for s_ in a.script:
        if not os.path.isfile(s_) or os.path.getsize(s_) == 0:
            die(2, f"script not found or empty: {s_}")
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPO", "").strip()
    if not token or "/" not in repo:
        die(2, "set GITHUB_TOKEN and GITHUB_REPO (owner/repo) in the Global Environment")
    cli_job = re.sub(r"[^A-Za-z0-9_-]", "", a.job_id)[:40] or uuid.uuid4().hex[:12]
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        try:
            signal.signal(sig, _on_stop)
        except (ValueError, OSError):
            pass
    opid = os.environ.get("MICROFLOW_OPERATION_ID", "").strip()
    logical = ("op:" + opid) if opid else ("job:" + cli_job)
    label = cli_job.split("-")[0] or "job"
    started = time.time()
    deadline = started + a.timeout

    while True:                                   # find (or create) the persistent logical job
        st, jr = reg.call("begin", {"logical_key": logical, "label": label, "repo": repo,
                                    "execution_id": os.environ.get("MICROFLOW_EXECUTION_ID", "")})
        if st == 409:
            die(6, "this host is not the active leader; not touching GitHub")
        if st != 200 or not jr.get("ok"):
            die(5, f"job registry refused begin: {jr.get('error') or st}")
        if jr["action"] == "wait":
            if time.time() > deadline:
                die(4, f"job {jr['job_id']} is still handled by host {jr.get('host_owner')}")
            time.sleep(min(a.poll, 8))
            continue
        break
    action, job_id = jr["action"], jr["job_id"]
    job, tag = jr["attempt_id"], jr["release_tag"]
    log(f"logical job {job_id} attempt {jr.get('attempt')} state {jr.get('status')} -> {action}")
    if action == "failed":
        die(3, f"job {job_id}: {jr.get('error') or 'attempt limit reached'}")

    _m1 = re.match(r"scene(\d+)-", cli_job)
    if CKPT_ON and (_m1 or cli_job.startswith("concat")) and action in ("dispatch", "download", "done"):
        try:
            if _m1 and int(_m1.group(1)) == 1 and action == "dispatch" and jr.get("attempt", 1) == 1:
                ckpt_clear(repo, token)
            else:
                ckpt_restore(repo, token)
        except (Exception, SystemExit) as e:
            log(f"checkpoint step skipped: {e!r}")

    if action == "done":
        outs = jr.get("outputs") or []
        if outputs_present(outs):
            log("job already finished and its outputs are on disk; nothing to do")
            print(json.dumps({"ok": True, "job_id": job_id, "outputs": [o["path"] for o in outs], "recovered": "done"}), flush=True)
            return
        if not jr.get("release_deleted"):
            action = "download"
        else:
            r = reg.must("restart", {"job_id": job_id, "reason": "outputs missing on this host and release already deleted"})
            job, tag, action = r["attempt_id"], r["release_tag"], "dispatch"
            log(f"outputs lost: new attempt {r.get('attempt')} of job {job_id}")

    inputs = expand(a.input)
    run = None
    done = None
    assets = {}
    cancel_ok = False        # the ONLY switch that may cancel a GitHub run (explicit failure / own timeout)
    release_deletable = False  # set only after the registry confirmed the download (or an explicit failure)
    seen_steps = set()
    try:
        run_id = int(jr.get("run_id") or 0)
        for _round in range(3):
            if action == "verify":
                # Never dispatch blindly: look for the run (by its title) and for the release.
                found = None
                for _ in range(8):
                    found = find_run(repo, f"render {job}", token)
                    if found:
                        break
                    time.sleep(min(a.poll, 8))
                if found:
                    run = found
                    reg.must("dispatched", {"job_id": job_id, "attempt_id": job, "run_id": found["id"], "run_url": found.get("html_url", "")})
                    log(f"verified: GitHub run {found['id']} already exists for {job}; continuing to watch it")
                    action = "monitor"
                else:
                    rel = release_by_tag(repo, tag, token)
                    have = asset_map(rel) if rel else {}
                    if "done.json" in have:
                        action = "monitor"     # finished without us noticing
                    else:
                        log("no run found for this attempt: re-sending the dispatch for the SAME attempt id")
                        if not rel or "manifest.json" not in have:
                            # nothing usable on GitHub: upload everything again via the dispatch path
                            action = "dispatch"
                            continue
                        reg.must("prepare", {"job_id": job_id, "attempt_id": job, "payload": {"event_type": "render_short", "verified": True}})
                        res, detail = dispatch_event(repo, token, job)
                        if res != "ok":
                            die(5, f"repository_dispatch could not be confirmed ({res}: {detail}); recovery will verify again")
                        reg.must("dispatched", {"job_id": job_id, "attempt_id": job})
                        action = "monitor"

            if action == "dispatch":
                rel = ensure_release(repo, tag, token)
                upload_url = rel["upload_url"].split("{")[0]
                have = asset_map(rel)
                manifest = {"job_id": job, "scripts": [], "inputs": [], "outputs": a.output, "env": safe_env()}

                def up(path, name):
                    if name in have:   # an earlier host already uploaded it
                        return
                    upload_asset(upload_url, path, name, token)
                for i, s_ in enumerate(a.script):
                    asset = f"s{i:03d}_{safe_name(os.path.basename(s_))}"
                    up(s_, asset)
                    manifest["scripts"].append({"asset": asset, "name": os.path.basename(s_)})
                for i, f in enumerate(inputs):
                    asset = f"i{i:03d}_{safe_name(os.path.basename(f))}"
                    up(f, asset)
                    manifest["inputs"].append({"asset": asset, "dest": f})
                if "manifest.json" in have:
                    call("DELETE", f"/repos/{repo}/releases/assets/{have['manifest.json']['id']}", token, raw_ok=(404,), retries=2)
                fd, mpath = tempfile.mkstemp(suffix=".json")
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(manifest, fh)
                upload_asset(upload_url, mpath, "manifest.json", token)
                os.remove(mpath)
                # Atomic outbox + fencing check BEFORE the request leaves this host.
                reg.must("prepare", {"job_id": job_id, "attempt_id": job, "payload": {"event_type": "render_short"}})
                log("uploaded; dispatching workflow")
                res, detail = dispatch_event(repo, token, job)
                if res == "rejected":
                    reg.call("dispatch_rejected", {"job_id": job_id, "attempt_id": job, "reason": detail})
                    die(5, f"repository_dispatch rejected: {detail}")
                if res == "unknown":
                    log(f"dispatch answer lost ({detail}); verifying whether GitHub started a run")
                    action = "verify"
                else:
                    reg.must("dispatched", {"job_id": job_id, "attempt_id": job})
                    action = "monitor"

            if action not in ("verify", "dispatch"):
                break
        last_pu = None
        if action == "download":
            _, cur = call("GET", f"/repos/{repo}/releases/tags/{tag}", token, raw_ok=(404,))
            assets = asset_map(cur)
            if not assets:
                r = reg.must("restart", {"job_id": job_id, "reason": "release with outputs no longer exists"})
                log("release gone; started a new attempt")
                return main_registry_restart_dispatch(a, reg, dict(jr, attempt_id=r["attempt_id"], release_tag=r["release_tag"], attempt=r.get("attempt")), repo, token)
            done = {"ok": True, "outputs": jr.get("outputs") or [], "steps": None}
        else:
            while time.time() < deadline and done is None:
                time.sleep(a.poll)
                reg.call("claim", {"job_id": job_id})
                _, cur = call("GET", f"/repos/{repo}/releases/tags/{tag}", token, raw_ok=(404,))
                assets = asset_map(cur)
                prog = None
                if "progress.json" in assets and assets["progress.json"].get("updated_at") != last_pu:
                    last_pu = assets["progress.json"].get("updated_at")
                    prog = json_asset(assets["progress.json"], token)
                    log(f"{prog.get('phase')}: {prog.get('detail', '')}")
                if run is None:
                    if run_id:
                        _, run = call("GET", f"/repos/{repo}/actions/runs/{run_id}", token, raw_ok=(404,))
                        run = run or None
                    if run is None:
                        run = find_run(repo, f"render {job}", token)
                    if run:
                        log(f"GitHub run: {run.get('html_url')}")
                        reg.call("run", {"job_id": job_id, "run_id": run["id"], "run_url": run.get("html_url", ""), "progress": prog or {}})
                elif prog:
                    reg.call("run", {"job_id": job_id, "progress": prog})
                if run:
                    _, r2 = call("GET", f"/repos/{repo}/actions/runs/{run['id']}", token)
                    run = r2 or run
                    show_steps(repo, run["id"], token, seen_steps)
                    if run.get("status") == "completed" and "done.json" not in assets:
                        _, cur = call("GET", f"/repos/{repo}/releases/tags/{tag}", token, raw_ok=(404,))
                        assets = asset_map(cur)
                        if "done.json" not in assets:
                            reg.call("fail", {"job_id": job_id, "reason": f"run ended {run.get('conclusion')} without a result"})
                            release_deletable = True
                            die(3, f"GitHub run ended '{run.get('conclusion')}' without a result: {run.get('html_url')}")
                if "done.json" in assets:
                    done = json_asset(assets["done.json"], token)
            run_url = run.get("html_url") if run else None
            if done is None:
                cancel_ok = True      # our own timeout = explicit failure of this attempt
                reg.call("fail", {"job_id": job_id, "reason": f"timed out after {a.timeout}s"})
                release_deletable = True
                die(4, f"timed out after {a.timeout}s waiting for {tag} (run: {run_url})")
            if not done.get("ok"):
                reg.call("fail", {"job_id": job_id, "reason": f"remote job failed: steps={done.get('steps')}"})
                release_deletable = True
                die(3, f"remote job failed: steps={done.get('steps')} run={run_url}")
            reg.must("complete", {"job_id": job_id, "outputs": [{"name": o["name"], "path": o["path"]} for o in done.get("outputs", [])]})

        outputs = []
        for o in done.get("outputs", []):
            asset = assets.get(o["name"])
            if not asset:
                die(5, f"output {o['name']} missing from release")
            download(asset, token, o["path"])
            outputs.append(o["path"])
        reg.must("downloaded", {"job_id": job_id})   # only now may the release go away
        release_deletable = True
        log(f"downloaded {len(outputs)} output(s) in {round(time.time() - started)}s (confirmed in the registry)")
        if CKPT_ON:
            try:
                ckpt_save(repo, token, job, outputs)
            except (Exception, SystemExit) as e:
                log(f"checkpoint save skipped: {e!r}")
        print(json.dumps({"ok": True, "job_id": job_id, "attempt": jr.get("attempt"), "outputs": outputs, "steps": done.get("steps"),
                          "seconds": round(time.time() - started), "run": (run or {}).get("html_url")}), flush=True)
    finally:
        if _STOP[0]:
            log("host is stopping: the GitHub job is left running and recorded in the registry; the next host continues it")
        else:
            if cancel_ok and run and run.get("status") != "completed":
                call("POST", f"/repos/{repo}/actions/runs/{run['id']}/cancel", token, raw_ok=(404, 409), retries=1)
                log("GitHub run cancelled (explicit failure/timeout of this attempt)")
            if release_deletable and not a.keep:
                delete_release(repo, tag, token)
                reg.call("released", {"job_id": job_id})
                log("temporary release and tag deleted (after confirmation)")


def main_registry_restart_dispatch(a, reg, jr, repo, token):
    """The release of this attempt is unusable: begin again so the registry hands out a dispatchable attempt."""
    return main_registry(a, reg)


if __name__ == "__main__":
    main()

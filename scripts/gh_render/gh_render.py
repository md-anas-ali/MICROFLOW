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
        4 timeout, 5 GitHub API / transport error.
"""
import argparse, glob, json, os, re, sys, tempfile, time, uuid
import urllib.error, urllib.parse, urllib.request

API = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
WORKFLOW = os.environ.get("GH_WORKFLOW", "render-video.yml")
UA = "microflow-gh-render"
SECRET_HINTS = ("KEY", "TOKEN", "SECRET", "PASS", "CRED", "VAULT", "COOKIE", "AUTH", "PRIVATE")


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
    _, data = call("GET", f"/repos/{repo}/actions/workflows/{WORKFLOW}/runs?event=repository_dispatch&per_page=30",
                   token, raw_ok=(404,))
    for r in data.get("workflow_runs", []):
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


def main():
    ap = argparse.ArgumentParser(description="Run scripts on GitHub Actions and fetch the outputs.")
    ap.add_argument("--job-id", required=True)
    ap.add_argument("--script", action="append", required=True, help="Python file; run in order")
    ap.add_argument("--input", action="append", default=[], help="file or glob uploaded to the runner at the same path")
    ap.add_argument("--output", action="append", required=True, help="absolute file or glob to fetch back")
    ap.add_argument("--timeout", type=int, default=1500)
    ap.add_argument("--poll", type=int, default=8)
    ap.add_argument("--keep", action="store_true", help="do not delete the temporary release")
    a = ap.parse_args()

    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPO", "").strip()
    if not token or "/" not in repo:
        die(2, "set GITHUB_TOKEN and GITHUB_REPO (owner/repo) in the Global Environment")
    job = re.sub(r"[^A-Za-z0-9_-]", "", a.job_id)[:40] or uuid.uuid4().hex[:12]
    tag = f"render-{job}"
    for s in a.script:
        if not os.path.isfile(s) or os.path.getsize(s) == 0:
            die(2, f"script not found or empty: {s}")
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


if __name__ == "__main__":
    main()

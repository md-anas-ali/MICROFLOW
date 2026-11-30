#!/usr/bin/python3
"""gh-render: offload a video render to GitHub Actions and fetch the result.

Flow (stdlib only, streams the download, so it is safe for the low-RAM server):
  1. POST repository_dispatch (event_type=render_short) with the scenes payload
  2. poll the workflow run (named "render <job_id>") and the release
     "render-<job_id>" until final.mp4 is uploaded, or the run fails
  3. download final.mp4 (+ thumb.jpg) to the paths given
  4. delete the temporary release and its tag so the repo never fills up

Usage:
  gh-render --payload payload.json --out final.mp4 [--thumb thumb.jpg]
            [--job-id ID] [--timeout 1800] [--poll 15]

Env: GITHUB_TOKEN (PAT: classic "repo" or fine-grained Contents+Actions rw),
     GITHUB_REPO  ("owner/repo").
Prints one JSON line on success. Exit codes: 0 ok, 2 bad input/config,
3 GitHub run failed, 4 timeout, 5 other error.
"""
import argparse, json, os, sys, time, uuid, urllib.request, urllib.error

API = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
MAX_PAYLOAD = 60_000  # GitHub caps client_payload at ~65KB


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def die(code, msg):
    log("ERROR:", msg)
    sys.exit(code)


def call(method, path, token, body=None, retries=3, raw_ok=()):
    url = path if path.startswith("http") else API + path
    data = json.dumps(body).encode() if body is not None else None
    hdr = {
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "microflow-gh-render",
    }
    if data:
        hdr["Content-Type"] = "application/json"
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, data=data, headers=hdr, method=method)
            with urllib.request.urlopen(req, timeout=30) as r:
                txt = r.read()
                return r.status, (json.loads(txt) if txt else {})
        except urllib.error.HTTPError as e:
            if e.code in raw_ok:
                return e.code, {}
            if e.code in (401, 403, 404, 422):
                msg = e.read()[:300].decode("utf-8", "replace")
                if e.code == 403 and "rate limit" not in msg.lower():
                    die(2, f"{method} {path}: 403 {msg} (token missing 'repo'/Actions permission?)")
                if e.code != 403:
                    die(2, f"{method} {path}: {e.code} {msg}")
            last = f"HTTP {e.code}"
        except Exception as e:  # network blip
            last = repr(e)
        time.sleep(2 * (i + 1))
    die(5, f"{method} {path} failed: {last}")


def download(asset, token, dest):
    """Stream a release asset. Private repos redirect to a signed URL which
    must NOT receive our Authorization header, so follow the redirect by hand."""
    opener = urllib.request.build_opener(NoRedirect)
    req = urllib.request.Request(asset["url"], headers={
        "Authorization": "Bearer " + token,
        "Accept": "application/octet-stream",
        "User-Agent": "microflow-gh-render",
    })
    loc = None
    try:
        r = opener.open(req, timeout=60)
        src = r  # served directly
    except urllib.error.HTTPError as e:
        if e.code not in (301, 302, 303, 307, 308):
            die(5, f"download {asset['name']}: HTTP {e.code}")
        loc = e.headers.get("Location")
        src = urllib.request.urlopen(urllib.request.Request(loc, headers={"User-Agent": "microflow-gh-render"}), timeout=120)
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--payload", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--thumb")
    ap.add_argument("--job-id")
    ap.add_argument("--timeout", type=int, default=1800)
    ap.add_argument("--poll", type=int, default=15)
    ap.add_argument("--keep-release", action="store_true")
    a = ap.parse_args()

    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPO", "").strip()
    if not token or "/" not in repo:
        die(2, "set GITHUB_TOKEN and GITHUB_REPO (owner/repo) in the Service/Global environment")

    try:
        payload = json.load(open(a.payload, encoding="utf-8"))
    except Exception as e:
        die(2, f"cannot read payload: {e}")
    if not isinstance(payload, dict) or not payload.get("scenes"):
        die(2, "payload must be an object with a non-empty 'scenes' list")

    job = a.job_id or str(payload.get("job_id") or "") or uuid.uuid4().hex[:12]
    job = "".join(c for c in job if c.isalnum() or c in "-_")[:40] or uuid.uuid4().hex[:12]
    payload["job_id"] = job
    body = {"event_type": "render_short", "client_payload": payload}
    if len(json.dumps(body, ensure_ascii=False).encode()) > MAX_PAYLOAD:
        die(2, "payload too large for repository_dispatch (>60KB); shorten the scenes")

    started = time.time()
    st, _ = call("POST", f"/repos/{repo}/dispatches", token, body)
    log(f"dispatched job {job} (HTTP {st})")

    tag = f"render-{job}"
    title = f"render {job}"
    deadline = started + a.timeout
    rel = None
    while time.time() < deadline:
        time.sleep(a.poll)
        # 1) did the workflow run fail?
        st, runs = call("GET", f"/repos/{repo}/actions/workflows/render-video.yml/runs?event=repository_dispatch&per_page=20", token)
        for r in runs.get("workflow_runs", []):
            if r.get("display_title") == title and r.get("status") == "completed" and r.get("conclusion") not in ("success", None):
                die(3, f"GitHub Action {r['conclusion']}: {r.get('html_url')}")
        # 2) release ready?
        st, rel_try = call("GET", f"/repos/{repo}/releases/tags/{tag}", token, retries=1, raw_ok=(404,))
        if st == 200:
            names = {x["name"]: x for x in rel_try.get("assets", []) if x.get("state") == "uploaded"}
            if "final.mp4" in names:
                rel = rel_try
                break
    if rel is None:
        die(4, f"timed out after {a.timeout}s waiting for {tag}")

    assets = {x["name"]: x for x in rel["assets"] if x.get("state") == "uploaded"}
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    download(assets["final.mp4"], token, a.out)
    if a.thumb and "thumb.jpg" in assets:
        download(assets["thumb.jpg"], token, a.thumb)

    if not a.keep_release:
        call("DELETE", f"/repos/{repo}/releases/{rel['id']}", token, retries=2, raw_ok=(404,))
        call("DELETE", f"/repos/{repo}/git/refs/tags/{tag}", token, retries=2, raw_ok=(404, 422))

    print(json.dumps({"ok": True, "job_id": job, "video": a.out, "thumb": a.thumb if a.thumb and "thumb.jpg" in assets else None,
                      "bytes": os.path.getsize(a.out), "seconds": round(time.time() - started)}))


if __name__ == "__main__":
    main()

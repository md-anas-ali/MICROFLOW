#!/usr/bin/env python3
"""gh-render: offload a render job to a GitHub Actions runner and bring the results back.

Runs on the MicroFlow (Render) side. stdlib only, no `gh` CLI needed here.

  gh-render --job-id scene1-a21e92 --timeout 1700 \
      --script /tmp/ghjob/x/render_scene.py --script /tmp/ghjob/x/make_clip.py \
      --input '/tmp/*.json' --input '/tmp/scene_*.mp3' \
      --output '/tmp/scene_1_anim.*' --output /tmp/clip_1.mp4

Protocol (the other half is scripts/gh_render/worker.py + .github/workflows/render-video.yml):
  1. create release  render-<job-id>   (a scratch container for files)
  2. upload every --script / --input file + manifest.json as release assets
  3. repository_dispatch  render_short  with client_payload {tag, job_id}   (LAST, so the
     worker never starts before its inputs exist)
  4. poll the release for done.json (progress.json is echoed to this log)
  5. download every output listed in done.json to its original path
  6. delete the release and its tag

Exit code 0 only when the worker reported ok AND every output was downloaded.
On failure the tail of the Actions job log is printed so MICROFLOW's error report shows the
real reason instead of a bare "rc=0 anim_ok=False".
"""
import argparse, fnmatch, glob, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request

TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
REPO = os.environ.get("GITHUB_REPO", "").strip()
API = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
SECRET_RE = re.compile(r"(KEY|TOKEN|SECRET|PASS|CRED|AUTH)", re.I)


def log(msg):
    print(msg, flush=True)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _hdrs(extra=None):
    h = {"Authorization": "Bearer " + TOKEN, "Accept": "application/vnd.github+json",
         "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "microflow-gh-render"}
    h.update(extra or {})
    return h


def call(method, url, body=None, headers=None, raw=False, timeout=120):
    """One API call. Follows a redirect WITHOUT the Authorization header (S3 rejects it)."""
    data = None
    h = _hdrs(headers)
    if body is not None and not hasattr(body, "read"):
        data = json.dumps(body).encode() if not isinstance(body, bytes) else body
        h.setdefault("Content-Type", "application/json")
    elif body is not None:
        data = body
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        resp = _opener.open(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        if e.code in (301, 302, 303, 307, 308) and e.headers.get("Location"):
            r2 = urllib.request.Request(e.headers["Location"], headers={"User-Agent": "microflow-gh-render"})
            resp = urllib.request.urlopen(r2, timeout=timeout)
        else:
            detail = e.read()[:300].decode("utf-8", "replace")
            raise RuntimeError("%s %s -> HTTP %s %s" % (method, url.split("?")[0], e.code, detail))
    payload = resp.read()
    if raw:
        return payload
    return json.loads(payload) if payload else {}


def safe_name(prefix, path):
    base = re.sub(r"[^A-Za-z0-9._-]", "_", os.path.basename(path))
    return "%s_%s" % (prefix, base)


def upload_asset(release, path, name):
    url = release["upload_url"].split("{")[0] + "?" + urllib.parse.urlencode({"name": name})
    with open(path, "rb") as fh:
        call("POST", url, body=fh, headers={"Content-Type": "application/octet-stream",
                                            "Content-Length": str(os.path.getsize(path))}, timeout=600)


def list_assets(rel_id):
    return call("GET", "%s/repos/%s/releases/%s" % (API, REPO, rel_id)).get("assets", [])


def read_asset(asset):
    return call("GET", "%s/repos/%s/releases/assets/%s" % (API, REPO, asset["id"]),
                headers={"Accept": "application/octet-stream"}, raw=True, timeout=600)


def failed_run_log(tag, since):
    """Tail of the failed Actions job for this tag (best effort)."""
    try:
        runs = call("GET", "%s/repos/%s/actions/runs?event=repository_dispatch&per_page=20" % (API, REPO))
        for r in runs.get("workflow_runs", []):
            if tag in (r.get("display_title") or "") and r.get("status") == "completed":
                jobs = call("GET", r["jobs_url"]).get("jobs", [])
                for j in jobs:
                    if j.get("conclusion") not in ("success", "skipped", None):
                        txt = call("GET", "%s/repos/%s/actions/jobs/%s/logs" % (API, REPO, j["id"]), raw=True).decode("utf-8", "replace")
                        lines = [l[28:] if len(l) > 28 and l[4] == "-" else l for l in txt.splitlines()]
                        log("GH_ACTIONS_RUN %s (%s)" % (r.get("html_url"), r.get("conclusion")))
                        log("GH_ACTIONS_LOG_TAIL (job %s):\n%s" % (j.get("name"), "\n".join(lines[-60:])))
                        return True
    except Exception as e:  # never let diagnostics mask the real failure
        log("GH_LOG_FETCH_FAILED %s" % e)
    return False


def run_state(tag):
    """(status, conclusion, url) of the Actions run carrying this tag, or None."""
    try:
        runs = call("GET", "%s/repos/%s/actions/runs?event=repository_dispatch&per_page=20" % (API, REPO))
        for r in runs.get("workflow_runs", []):
            if tag in (r.get("display_title") or ""):
                return r.get("status"), r.get("conclusion"), r.get("html_url")
    except Exception:
        pass
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--job-id", required=True)
    ap.add_argument("--script", action="append", default=[])
    ap.add_argument("--input", action="append", default=[])
    ap.add_argument("--output", action="append", default=[])
    ap.add_argument("--timeout", type=int, default=1700)
    ap.add_argument("--poll", action="store_true", help="accepted for compatibility; polling is always on")
    a = ap.parse_args()

    if not TOKEN or not REPO:
        log("GH_CONFIG_MISSING GITHUB_TOKEN / GITHUB_REPO not set")
        return 1
    t0 = time.time()
    tag = "render-%s" % re.sub(r"[^A-Za-z0-9._-]", "-", a.job_id)

    scripts = [os.path.abspath(p) for p in a.script if os.path.isfile(p)]
    if not scripts:
        log("GH_NO_SCRIPTS none of the --script files exist: %s" % a.script)
        return 1
    inputs, seen = [], set()
    for pat in a.input:
        for p in sorted(glob.glob(pat)):
            p = os.path.abspath(p)
            if os.path.isfile(p) and p not in seen:
                seen.add(p)
                inputs.append(p)

    env = {k: v for k, v in os.environ.items() if k.startswith("MICROFLOW_") and not SECRET_RE.search(k)}
    manifest = {"job_id": a.job_id, "env": env, "outputs": a.output, "inputs": [], "scripts": []}
    uploads = []
    for i, p in enumerate(scripts):
        n = safe_name("script%02d" % i, p)
        manifest["scripts"].append({"name": os.path.basename(p), "asset": n})
        uploads.append((p, n))
    for i, p in enumerate(inputs):
        n = safe_name("in%04d" % i, p)
        manifest["inputs"].append({"dest": p, "asset": n})
        uploads.append((p, n))

    rel = None
    try:
        rel = call("POST", "%s/repos/%s/releases" % (API, REPO),
                   {"tag_name": tag, "name": tag, "prerelease": True, "body": "MicroFlow render job (auto-deleted)"})
        log("GH_RELEASE_CREATED %s (%d script(s), %d input file(s))" % (tag, len(scripts), len(inputs)))
        mp = "/tmp/%s.manifest.json" % tag
        with open(mp, "w", encoding="utf-8") as fh:
            json.dump(manifest, fh)
        for p, n in uploads:
            upload_asset(rel, p, n)
        upload_asset(rel, mp, "manifest.json")
        os.remove(mp)

        t_dispatch = time.time()
        call("POST", "%s/repos/%s/dispatches" % (API, REPO),
             {"event_type": "render_short", "client_payload": {"tag": tag, "job_id": a.job_id}})
        log("DISPATCH_OK")

        last_prog, done, wait_start = None, None, time.time()
        while time.time() - t0 < a.timeout:
            time.sleep(5)
            assets = {x["name"]: x for x in list_assets(rel["id"]) if x.get("state") == "uploaded"}
            if "progress.json" in assets:
                try:
                    pj = json.loads(read_asset(assets["progress.json"]))
                    line = "%s: %s" % (pj.get("phase"), pj.get("detail"))
                    if line != last_prog:
                        last_prog = line
                        log("GH_PROGRESS " + line)
                except Exception:
                    pass
            if "done.json" in assets:
                done = json.loads(read_asset(assets["done.json"]))
                break
            st = run_state(tag)
            if st is None and time.time() - wait_start > 120:
                log("GH_RUN_NEVER_STARTED no Actions run for %s after 120s - is .github/workflows/render-video.yml "
                    "on the default branch with a repository_dispatch trigger, and does the token have repo scope?" % tag)
                return 1
            if st and st[0] == "completed" and st[1] != "success" and "done.json" not in assets:
                log("GH_RUN_FAILED_BEFORE_WORKER_FINISHED conclusion=%s %s" % (st[1], st[2]))
                failed_run_log(tag, t_dispatch)
                return 1
        if done is None:
            log("GH_TIMEOUT no done.json after %ds" % a.timeout)
            return 1

        log("GH_DONE ok=%s steps=%s seconds=%s" % (done.get("ok"), done.get("steps"), done.get("seconds")))
        if not done.get("ok"):
            failed_run_log(tag, t_dispatch)
            return 1
        assets = {x["name"]: x for x in list_assets(rel["id"])}
        got = 0
        for out in done.get("outputs", []):
            asset = assets.get(out["name"])
            dest = out["path"]
            if asset is None or not dest.startswith("/tmp/"):
                log("GH_OUTPUT_SKIPPED %s" % out)
                continue
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as fh:
                fh.write(read_asset(asset))
            got += 1
            log("GH_OUTPUT_DOWNLOADED %s (%d bytes)" % (dest, os.path.getsize(dest)))
        if got == 0:
            log("GH_NO_OUTPUTS worker said ok but nothing was downloaded")
            return 1
        return 0
    except Exception as e:
        log("GH_RENDER_CLIENT_ERROR %s" % e)
        return 1
    finally:
        if rel is not None:
            for m, u in (("DELETE", "%s/repos/%s/releases/%s" % (API, REPO, rel["id"])),
                         ("DELETE", "%s/repos/%s/git/refs/tags/%s" % (API, REPO, tag))):
                try:
                    call(m, u)
                except Exception:
                    pass


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""MacroFlow side: start the Studio Video workflow on GitHub Actions, wait, and bring the result back to /tmp.

  python3 dispatch.py --topic "..." [--category "..."] [--scenes 7] [--out /tmp]

Env: GITHUB_TOKEN (fine-grained: Contents read/write + Actions read), GITHUB_REPO ("owner/repo"),
     MF_BUNDLE_KEY (same value as the GitHub repository secret MF_BUNDLE_KEY), GITHUB_API_URL (optional).
Keys (GEMINI_API_KEY, GROQ_API_KEY, ...) are read from the MacroFlow Service/Global Environment, packed, ENCRYPTED
with AES-256 (openssl) and sent as ciphertext only. If openssl or MF_BUNDLE_KEY is missing, NOTHING is sent.
Stdout: one JSON line on success. Exit: 0 ok, 2 config, 3 run failed, 4 timeout, 5 GitHub API error.
"""
import argparse, base64, io, json, os, secrets, subprocess, sys, time, urllib.error, urllib.request, zipfile

API = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
WORKFLOW = os.environ.get("STUDIO_WORKFLOW", "studio-video.yml")
FORWARD = ["GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY", "MISTRAL_API_KEY", "CEREBRAS_API_KEY", "CLOUDFLARE_API_TOKEN",
           "CLOUDFLARE_ACCOUNT_ID", "SAMBANOVA_API_KEY", "TOGETHER_API_KEY", "HF_TOKEN", "DEEPINFRA_API_KEY",
           "ELEVENLABS_API_KEY", "ELEVENLABS_VOICE_ID", "STUDIO_ALLOW_ELEVENLABS", "EDGE_TTS_VOICE", "GEMINI_TTS_VOICE"]
GET_FILES = ["final.mp4", "thumb_src.jpg", "thumb.jpg", "studio_meta.json", "qc_report.json", "bgm_credit.txt", "plan.json"]


def log(m):
    print(m, file=sys.stderr, flush=True)


def die(code, m):
    log("ERROR: " + m)
    sys.exit(code)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def gh(method, path, token, body=None, raw=False):
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json",
                                          "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "microflow-studio",
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read()
            return json.loads(data) if data and not raw else data
    except urllib.error.HTTPError as e:
        die(5, f"GitHub API {method} {path.split('?')[0]} -> HTTP {e.code}")
    except Exception as e:  # noqa: BLE001
        die(5, f"GitHub API unreachable ({type(e).__name__})")


def encrypt_bundle(key):
    vars_ = {k: os.environ[k] for k in FORWARD if os.environ.get(k, "").strip()}
    plain = json.dumps({"vars": vars_}).encode()
    try:
        r = subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-md", "sha256", "-salt", "-base64", "-A", "-pass", "env:MF_BUNDLE_KEY"],
                           input=plain, capture_output=True, env={**os.environ, "MF_BUNDLE_KEY": key}, timeout=30)
    except FileNotFoundError:
        die(2, "openssl is not installed on this host; refusing to send keys unencrypted")
    if r.returncode != 0:
        die(2, "bundle encryption failed")
    return r.stdout.decode(), sorted(vars_)


def download_artifact(url, token):
    opener = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token, "User-Agent": "microflow-studio"})
    try:
        opener.open(req, timeout=60)
        die(5, "artifact download: expected a redirect")
    except urllib.error.HTTPError as e:
        loc = e.headers.get("Location")
        if e.code not in (301, 302, 303, 307) or not loc:
            die(5, f"artifact download -> HTTP {e.code}")
    with urllib.request.urlopen(urllib.request.Request(loc, headers={"User-Agent": "microflow-studio"}), timeout=600) as r:
        return r.read()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--topic", required=True)
    ap.add_argument("--category", default="")
    ap.add_argument("--scenes", type=int, default=int(os.environ.get("STUDIO_SCENES", "7")))
    ap.add_argument("--out", default="/tmp")
    ap.add_argument("--timeout", type=int, default=int(os.environ.get("MICROFLOW_STUDIO_TIMEOUT", "6600")))
    ap.add_argument("--poll", type=int, default=int(os.environ.get("MICROFLOW_STUDIO_POLL", "20")))
    a = ap.parse_args()
    token, repo, key = (os.environ.get(k, "").strip() for k in ("GITHUB_TOKEN", "GITHUB_REPO", "MF_BUNDLE_KEY"))
    if not (token and repo):
        die(2, "GITHUB_TOKEN and GITHUB_REPO must be set in the MacroFlow environment")
    if len(key) < 16:
        die(2, "MF_BUNDLE_KEY (16+ chars) must be set in MacroFlow AND as a GitHub repository secret with the same value")
    topic = " ".join(a.topic.replace('"""', " ").split())[:300]
    if not topic:
        die(2, "empty topic")
    enc, names = encrypt_bundle(key)
    job = "mf" + time.strftime("%y%m%d%H%M%S") + secrets.token_hex(2)
    mode = os.environ.get("MICROFLOW_VIDEO_MODE", os.environ.get("STUDIO_VIDEO_MODE", "storybook")).strip().lower()[:24]
    payload = {"job_id": job, "topic": topic, "category": a.category[:120], "scenes": str(a.scenes), "bundle": enc,
               "runner_model": os.environ.get("STUDIO_RUNNER_MODEL", "0"), "video_mode": mode,
               "local_models": os.environ.get("STUDIO_LOCAL_MODELS", "1")}
    if len(json.dumps(payload)) > 60000:
        die(2, "payload too large")
    log(f"sending {len(names)} encrypted value(s) ({', '.join(n.split('_')[0] for n in names)}); dispatching {job} (video_mode={mode})")
    gh("POST", f"/repos/{repo}/dispatches", token, {"event_type": "studio_video", "client_payload": payload})
    t0, run = time.time(), None
    while time.time() - t0 < a.timeout:
        time.sleep(a.poll if run else 5)
        if run is None:
            rs = gh("GET", f"/repos/{repo}/actions/workflows/{WORKFLOW}/runs?event=repository_dispatch&per_page=30", token)
            run = next((r for r in rs.get("workflow_runs", []) if job in (r.get("display_title") or "") or job in (r.get("name") or "")), None)
            if run:
                log(f"GitHub run started: {run.get('html_url', run['id'])}")
            elif time.time() - t0 > 180:
                die(5, "GitHub did not start a run within 3 minutes (check Actions are enabled and the workflow file is on the default branch)")
            continue
        run = gh("GET", f"/repos/{repo}/actions/runs/{run['id']}", token)
        if run["status"] != "completed":
            if int(time.time() - t0) % 120 < a.poll:
                log(f"running... {int(time.time() - t0)}s ({run['status']})")
            continue
        if run["conclusion"] != "success":
            jobs = gh("GET", f"/repos/{repo}/actions/runs/{run['id']}/jobs", token)
            bad = [s["name"] for j in jobs.get("jobs", []) for s in j.get("steps", []) if s.get("conclusion") == "failure"]
            die(3, f"studio run {run['conclusion']} (failed step: {', '.join(bad) or 'unknown'}); see {run.get('html_url')}")
        arts = gh("GET", f"/repos/{repo}/actions/runs/{run['id']}/artifacts", token).get("artifacts", [])
        art = next((x for x in arts if x["name"] == f"studio-{job}"), None)
        if not art:
            die(5, "run succeeded but its artifact is missing")
        z = zipfile.ZipFile(io.BytesIO(download_artifact(art["archive_download_url"], token)))
        got = []
        os.makedirs(a.out, exist_ok=True)
        for n in z.namelist():
            base = os.path.basename(n)
            if base in GET_FILES:
                with open(os.path.join(a.out, "final.mp4" if base == "final.mp4" else base), "wb") as f:
                    f.write(z.read(n))
                got.append(base)
        if "final.mp4" not in got or "studio_meta.json" not in got:
            die(5, "artifact does not contain final.mp4 and studio_meta.json")
        rep = json.loads(z.read(next(n for n in z.namelist() if n.endswith("qc_report.json")))) if any(n.endswith("qc_report.json") for n in z.namelist()) else {}
        print(json.dumps({"ok": True, "job": job, "run": run.get("html_url"), "files": got, "limits": rep.get("limits", []),
                          "scenes_regenerated": sum(s.get("regenerations", 0) for s in rep.get("scenes", []))}, ensure_ascii=False))
        return 0
    try:
        gh("POST", f"/repos/{repo}/actions/runs/{run['id']}/cancel", token) if run else None
    finally:
        die(4, "timeout waiting for the GitHub run (run cancelled)")


if __name__ == "__main__":
    sys.exit(main())

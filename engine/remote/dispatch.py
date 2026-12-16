#!/usr/bin/env python3
"""MacroFlow side: start the video workflow on GitHub Actions, wait, and bring the result back to /tmp.

Default workflow: claude-video.yml (Claude Code + Blender/Manim/FFmpeg). Set ENGINE_WORKFLOW=video-engine.yml for the old Universal Engine.

  python3 dispatch.py --topic "..." [--category "..."] [--language bn] [--scenes 7] [--out /tmp]

Env: GITHUB_TOKEN (fine-grained: Actions read+WRITE; Contents read/write only for video-engine.yml), GITHUB_REPO ("owner/repo"),
     GITHUB_API_URL (optional), ENGINE_REF (optional branch, default = the repo default branch).
claude-video.yml reads its provider keys from the GitHub repository secrets, so no key is sent from MacroFlow.
video-engine.yml only: MF_BUNDLE_KEY (same value as the repository secret) + keys read from the MacroFlow environment,
ENCRYPTED with AES-256 (openssl) and sent as ciphertext only; if openssl or MF_BUNDLE_KEY is missing, NOTHING is sent.
Stdout: one JSON line on success. Exit: 0 ok, 2 config, 3 run failed, 4 timeout, 5 GitHub API error.
"""
import argparse, base64, io, json, os, secrets, subprocess, sys, time, urllib.error, urllib.request, zipfile

API = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
WORKFLOW = os.environ.get("ENGINE_WORKFLOW", "claude-video.yml")
CLAUDE = WORKFLOW.startswith("claude-video")   # workflow_dispatch + secrets on GitHub, no encrypted bundle
FORWARD = ["AGY_ACCOUNTS", "GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY", "MISTRAL_API_KEY", "CEREBRAS_API_KEY", "CLOUDFLARE_API_TOKEN",
           "CLOUDFLARE_ACCOUNT_ID", "SAMBANOVA_API_KEY", "TOGETHER_API_KEY", "HF_TOKEN", "DEEPINFRA_API_KEY",
           "ELEVENLABS_API_KEY", "ELEVENLABS_VOICE_ID", "ENGINE_ALLOW_ELEVENLABS", "EDGE_TTS_VOICE", "GEMINI_TTS_VOICE"]
GET_FILES = ["final.mp4", "thumb_src.jpg", "thumb.jpg", "video_meta.json", "qc_report.json", "bgm_credit.txt", "plan.json"]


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
                                          "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "microflow-engine",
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
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token, "User-Agent": "microflow-engine"})
    try:
        opener.open(req, timeout=60)
        die(5, "artifact download: expected a redirect")
    except urllib.error.HTTPError as e:
        loc = e.headers.get("Location")
        if e.code not in (301, 302, 303, 307) or not loc:
            die(5, f"artifact download -> HTTP {e.code}")
    with urllib.request.urlopen(urllib.request.Request(loc, headers={"User-Agent": "microflow-engine"}), timeout=600) as r:
        return r.read()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--topic", required=True)
    ap.add_argument("--category", default="")
    ap.add_argument("--language", default=os.environ.get("ENGINE_LANGUAGE", "bn"))
    ap.add_argument("--scenes", type=int, default=int(os.environ.get("ENGINE_SCENES", "7")))
    ap.add_argument("--out", default="/tmp")
    ap.add_argument("--timeout", type=int, default=int(os.environ.get("ENGINE_DISPATCH_TIMEOUT", "14400")))
    ap.add_argument("--poll", type=int, default=int(os.environ.get("ENGINE_DISPATCH_POLL", "20")))
    ap.add_argument("--mode", default=os.environ.get("ENGINE_MODE", "auto"))
    ap.add_argument("--style", default=os.environ.get("ENGINE_TOON_STYLE", "auto"))
    a = ap.parse_args()
    token, repo, key = (os.environ.get(k, "").strip() for k in ("GITHUB_TOKEN", "GITHUB_REPO", "MF_BUNDLE_KEY"))
    if not (token and repo):
        die(2, "GITHUB_TOKEN and GITHUB_REPO must be set in the MacroFlow environment")
    if not CLAUDE and len(key) < 16:
        die(2, "MF_BUNDLE_KEY (16+ chars) must be set in MacroFlow AND as a GitHub repository secret with the same value")
    topic = " ".join(a.topic.replace('"""', " ").split())[:300]
    if not topic:
        die(2, "empty topic")
    enc, names = ("", []) if CLAUDE else encrypt_bundle(key)
    job = "mf" + time.strftime("%y%m%d%H%M%S") + secrets.token_hex(2)
    language = a.language.strip().lower()[:12] or "bn"
    payload = {"job_id": job, "topic": topic, "category": a.category[:120], "scenes": str(a.scenes), "language": language}
    if CLAUDE:
        mode, style = a.mode.strip().lower(), a.style.strip().lower()
        payload["mode"] = mode if mode in ("2d", "2.5d", "3d") else "auto"
        styles = ("flat stickman whiteboard chalkboard paper-cutout crayon anime comic pixel watercolor neon retro "
                  "clay lowpoly toy chibi").split()
        payload["style"] = style if style in styles else "auto"
        ref = os.environ.get("ENGINE_REF", "").strip() or gh("GET", f"/repos/{repo}", token).get("default_branch", "main")
        log(f"dispatching {WORKFLOW} job {job} on {ref} (language={language})")
        gh("POST", f"/repos/{repo}/actions/workflows/{WORKFLOW}/dispatches", token, {"ref": ref, "inputs": payload})
    else:
        payload["bundle"] = enc
        if len(json.dumps(payload)) > 60000:
            die(2, "payload too large")
        log(f"sending {len(names)} encrypted value(s) ({', '.join(n.split('_')[0] for n in names)}); dispatching {job} (language={language})")
        gh("POST", f"/repos/{repo}/dispatches", token, {"event_type": "video_engine", "client_payload": payload})
    t0, run = time.time(), None
    while time.time() - t0 < a.timeout:
        time.sleep(a.poll if run else 5)
        if run is None:
            rs = gh("GET", f"/repos/{repo}/actions/workflows/{WORKFLOW}/runs?event={'workflow_dispatch' if CLAUDE else 'repository_dispatch'}&per_page=30", token)
            run = next((r for r in rs.get("workflow_runs", []) if job in (r.get("display_title") or "") or job in (r.get("name") or "")), None)
            if run:
                log(f"GitHub run started: {run.get('html_url', run['id'])}")
            elif time.time() - t0 > 180:
                die(5, f"GitHub did not start a run within 3 minutes (check Actions are enabled and {WORKFLOW} is on the branch {os.environ.get('ENGINE_REF') or 'default'}; token needs Actions: write)")
            continue
        run = gh("GET", f"/repos/{repo}/actions/runs/{run['id']}", token)
        if run["status"] != "completed":
            if int(time.time() - t0) % 120 < a.poll:
                log(f"running... {int(time.time() - t0)}s ({run['status']})")
            continue
        if run["conclusion"] != "success":
            jobs = gh("GET", f"/repos/{repo}/actions/runs/{run['id']}/jobs", token)
            bad = [s["name"] for j in jobs.get("jobs", []) for s in j.get("steps", []) if s.get("conclusion") == "failure"]
            die(3, f"engine run {run['conclusion']} (failed step: {', '.join(bad) or 'unknown'}); see {run.get('html_url')}")
        arts = gh("GET", f"/repos/{repo}/actions/runs/{run['id']}/artifacts", token).get("artifacts", [])
        art = next((x for x in arts if x["name"] == f"video-{job}"), None)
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
        if "final.mp4" not in got or "video_meta.json" not in got:
            die(5, "artifact does not contain final.mp4 and video_meta.json")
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

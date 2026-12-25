#!/usr/bin/env python3
"""Keep the Colab runtime of THIS run busy while the video job uses it, then delete it (stdlib only).

The runner on Colab is a background process, so the kernel looks idle and Colab reclaims the VM.
This runs on a GitHub-hosted runner and repeats short blocking cells until the video job is finished.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

import wake_gpu_pool as pool

CELL_SECONDS = 240          # a single execute_code call is cut off at about 300 s
VIDEO_JOB_PREFIX = "3."
MAX_SECONDS = 5 * 3600


def video_job_done() -> bool:
    repo, run_id = os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_RUN_ID"]
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/jobs?filter=latest&per_page=50",
        headers={"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}", "Accept": "application/vnd.github+json",
                 "User-Agent": "microflow-keepalive"})
    with urllib.request.urlopen(req, timeout=30) as r:
        jobs = json.load(r).get("jobs", [])
    return any(j["name"].startswith(VIDEO_JOB_PREFIX) and j["status"] == "completed" for j in jobs)


def token() -> str:
    return pool._colab_oauth_token(pool.envs("COLAB_CLIENT_ID"), pool.envs("COLAB_CLIENT_SECRET"),
                                   pool.envs("COLAB_REFRESH_TOKEN"))


def main() -> int:
    runtime_id = f"microflow-gpu-{os.environ['GITHUB_RUN_ID']}"[:63].rstrip("-")     # same id as wake_colab_api
    name = f"runtimes/{runtime_id}"
    end = time.monotonic() + MAX_SECONDS
    failures = 0
    while time.monotonic() < end and failures < 5:
        try:
            if video_job_done():
                break
            started = time.monotonic()
            res = pool._colab_mcp_execute(token(), name, f"import time; time.sleep({CELL_SECONDS})", timeout=CELL_SECONDS + 90)
            if res.get("error") or (res.get("result") or {}).get("isError"):
                raise RuntimeError(json.dumps(res)[:400])
            failures = 0
            pool.log(f"keepalive: {name} busy for {time.monotonic() - started:.0f}s")
            if time.monotonic() - started < 30:      # returned at once: do not hammer the API
                time.sleep(60)
        except Exception as e:
            failures += 1
            pool.log(f"::warning::keepalive failed ({failures}/5): {e}")
            time.sleep(30)

    if failures >= 5:
        pool.log("::error::could not keep the runtime busy; leaving it alone")
        return 1
    try:
        pool._colab_http_json("DELETE", f"https://colaboratory.googleapis.com/v1beta/{name}",
                              {"Authorization": f"Bearer {token()}"})
        pool.log(f"keepalive: deleted {name}")
    except Exception as e:
        pool.log(f"::warning::could not delete {name}: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

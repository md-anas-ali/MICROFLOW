#!/usr/bin/env python3
import os, sys, json, time, urllib.request

TOKEN = os.environ.get("GITHUB_TOKEN", "")
REPO = os.environ.get("GITHUB_REPO", "")
if not TOKEN or not REPO:
    print("Missing GITHUB_TOKEN or GITHUB_REPO")
    sys.exit(1)

url = f"https://api.github.com/repos/{REPO}/dispatches"
body = json.dumps({"event_type": "render_short", "client_payload": {}}).encode("utf-8")
req = urllib.request.Request(url, data=body, headers={"Authorization": f"Bearer {TOKEN}", "Accept": "application/vnd.github+json"})

try:
    urllib.request.urlopen(req)
    print("DISPATCH_OK")
except Exception as e:
    print(f"DISPATCH_FAILED: {e}")
    sys.exit(1)

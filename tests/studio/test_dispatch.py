"""dispatch.py against a mock GitHub API (dispatch -> run lookup -> poll -> artifact zip via redirect)."""
import io, json, os, subprocess, sys, tempfile, threading, unittest, zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
SEEN = {}

def make_zip():
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("final.mp4", b"\x00" * 3000); z.writestr("studio_meta.json", json.dumps({"__studio": True, "title": "t"}))
        z.writestr("qc_report.json", json.dumps({"limits": ["x"], "scenes": [{"regenerations": 1}]}))
    return b.getvalue()

class GH(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _j(self, o, code=200):
        b = json.dumps(o).encode(); self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        SEEN["dispatch"] = body; SEEN["auth"] = self.headers.get("Authorization"); self._j({}, 204 if False else 200)
    def do_GET(self):
        job = SEEN.get("dispatch", {}).get("client_payload", {}).get("job_id", "")
        if "/workflows/" in self.path: return self._j({"workflow_runs": [{"id": 7, "display_title": "studio " + job, "html_url": "http://gh/run/7"}]})
        if self.path.endswith("/runs/7"): return self._j({"id": 7, "status": "completed", "conclusion": "success", "html_url": "http://gh/run/7"})
        if self.path.endswith("/artifacts"): return self._j({"artifacts": [{"name": "studio-" + job, "archive_download_url": f"http://127.0.0.1:{self.server.server_port}/dl"}]})
        if self.path == "/dl":
            self.send_response(302); self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/blob"); self.end_headers(); return
        if self.path == "/blob":
            SEEN["blob_auth"] = self.headers.get("Authorization")
            z = make_zip(); self.send_response(200); self.send_header("Content-Length", str(len(z))); self.end_headers(); self.wfile.write(z); return
        self._j({}, 404)

class T(unittest.TestCase):
    def test_full_roundtrip_encrypted_and_no_token_leak_to_blob_host(self):
        s = HTTPServer(("127.0.0.1", 0), GH); threading.Thread(target=s.serve_forever, daemon=True).start()
        with tempfile.TemporaryDirectory() as d:
            env = {**os.environ, "GITHUB_API_URL": f"http://127.0.0.1:{s.server_port}", "GITHUB_TOKEN": "ghp_testtoken1234567890", "GITHUB_REPO": "o/r",
                   "MF_BUNDLE_KEY": "0123456789abcdef-key", "GROQ_API_KEY": "gsk_plainsecret_1234567", "MICROFLOW_STUDIO_POLL": "1"}
            r = subprocess.run([sys.executable, str(ROOT / "scripts/studio/dispatch.py"), "--topic", "নীল তিমি", "--out", d], capture_output=True, text=True, env=env, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            res = json.loads(r.stdout.strip().splitlines()[-1]); self.assertTrue(res["ok"]); self.assertEqual(res["scenes_regenerated"], 1)
            self.assertTrue((Path(d) / "final.mp4").exists() and (Path(d) / "studio_meta.json").exists())
            payload = SEEN["dispatch"]["client_payload"]
            self.assertNotIn("gsk_plainsecret", json.dumps(SEEN["dispatch"]))          # keys travel encrypted only
            self.assertNotIn("gsk_plainsecret", r.stdout + r.stderr); self.assertNotIn("ghp_testtoken", r.stdout + r.stderr)
            self.assertIsNone(SEEN["blob_auth"])                                       # token not forwarded to the storage host
            dec = subprocess.run(["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-md", "sha256", "-base64", "-A", "-pass", "env:K"], input=payload["bundle"].encode(),
                                 capture_output=True, env={**os.environ, "K": "0123456789abcdef-key"})
            self.assertIn("gsk_plainsecret_1234567", dec.stdout.decode())
        s.shutdown()

    def test_refuses_without_bundle_key(self):
        env = {k: v for k, v in os.environ.items() if k != "MF_BUNDLE_KEY"}; env.update(GITHUB_TOKEN="x", GITHUB_REPO="o/r")
        r = subprocess.run([sys.executable, str(ROOT / "scripts/studio/dispatch.py"), "--topic", "x"], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 2)

if __name__ == "__main__":
    unittest.main()

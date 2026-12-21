"""A tiny fake ComfyUI HTTP server for tests: accepts workflows, 'renders' them with ffmpeg / Pillow, serves the files. Records every graph it received."""
from __future__ import annotations

import json
import subprocess
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class FakeComfy:
    def __init__(self, tmp: Path, nodes: set[str] | None = None, fail_class: str = ""):
        self.tmp, self.graphs, self.freed, self.hist = tmp, [], 0, {}
        self.nodes = nodes
        self.fail_class = fail_class
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, obj=None, raw=None, code=200, ctype="application/json"):
                body = raw if raw is not None else json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path.startswith("/system_stats"):
                    return self._send({"system": {}})
                if self.path.startswith("/object_info"):
                    allnodes = outer.nodes or {"UnetLoaderGGUF", "UNETLoader", "DualCLIPLoader", "VAELoader", "CLIPTextEncode", "ConditioningZeroOut", "EmptySD3LatentImage", "KSampler",
                                              "VAEDecode", "SaveImage", "CLIPLoader", "ModelSamplingSD3", "ModelSamplingAuraFlow", "LoadImage", "Wan22ImageToVideoLatent", "CreateVideo", "SaveVideo",
                                              "WanImageToVideo", "KSamplerAdvanced", "LoraLoaderModelOnly"}
                    return self._send({n: {} for n in allnodes})
                if self.path.startswith("/history/"):
                    pid = self.path.rsplit("/", 1)[1]
                    return self._send({pid: outer.hist[pid]} if pid in outer.hist else {})
                if self.path.startswith("/view"):
                    from urllib.parse import parse_qs, urlparse
                    fn = parse_qs(urlparse(self.path).query)["filename"][0]
                    return self._send(raw=(outer.tmp / "out" / fn).read_bytes(), ctype="application/octet-stream")
                self._send({}, code=404)

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0))
                data = self.rfile.read(n)
                if self.path == "/prompt":
                    g = json.loads(data)["prompt"]
                    classes = {x["class_type"] for x in g.values()}
                    if outer.fail_class and outer.fail_class in classes:
                        return self._send({"error": "boom"}, code=400)
                    outer.graphs.append(g)
                    pid = uuid.uuid4().hex
                    (outer.tmp / "out").mkdir(exist_ok=True)
                    if "SaveVideo" in classes:
                        fn = pid + ".mp4"
                        w = next(x for x in g.values() if x["class_type"] in ("Wan22ImageToVideoLatent", "WanImageToVideo"))["inputs"]
                        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=s={w['width']//2}x{w['height']//2}:d=1.5:r=16", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                                        str(outer.tmp / "out" / fn)], check=True)
                        outer.hist[pid] = {"status": {"status_str": "success", "completed": True}, "outputs": {"12": {"images": [{"filename": fn, "subfolder": "", "type": "output"}]}}}
                    else:
                        fn = pid + ".png"
                        from PIL import Image
                        Image.effect_noise((256, 448), 60).convert("RGB").save(outer.tmp / "out" / fn)
                        outer.hist[pid] = {"status": {"status_str": "success", "completed": True}, "outputs": {"9": {"images": [{"filename": fn, "subfolder": "", "type": "output"}]}}}
                    return self._send({"prompt_id": pid})
                if self.path == "/upload/image":
                    return self._send({"name": "uploaded.png"})
                if self.path == "/free":
                    outer.freed += 1
                    return self._send({})
                self._send({}, code=404)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()

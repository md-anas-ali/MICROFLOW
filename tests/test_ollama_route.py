import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def test_router_uses_ollama_for_every_text_task(tmp_path, monkeypatch):
    seen = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _j(self, o):
            b = json.dumps(o).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            self._j({"version": "0"} if self.path == "/api/version" else {"models": [{"name": "qwen2.5:1.5b"}]})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/v1/chat/completions":
                seen.append(body)
                return self._j({"choices": [{"message": {"content": json.dumps({"verdict": "ok"})}, "finish_reason": "stop"}], "usage": {}})
            self._j({})                                              # /api/generate keep_alive=0 (unload)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("OLLAMA_HOST_URL", f"http://127.0.0.1:{srv.server_address[1]}")
    monkeypatch.setenv("LLM_BACKEND", "ollama")
    monkeypatch.setenv("OLLAMA_MODEL", "qwen2.5:1.5b")
    monkeypatch.setenv("ENGINE_LOCAL_MAX_TOKENS", "4200")
    from engine import config
    from engine.ai.local_model import OllamaModel
    from engine.ai.router import Finder
    config.set_effective_llm(None)
    r = Finder()
    local = OllamaModel(tmp_path)
    r.set_local(local.start, local.stop)
    try:
        # runner_ok=False is what director/motion/cinematic pass today: with LLM_BACKEND=ollama it must still reach Qwen
        obj, who = r.ask("route", "sys", "user", validate=lambda o: o if o.get("verdict") else (_ for _ in ()).throw(ValueError("x")),
                         max_attempts=2, max_tokens=300, repair_rounds=0, runner_ok=False)
    finally:
        r.stop_local()
        srv.shutdown()
    assert obj == {"verdict": "ok"} and seen and seen[0]["model"] == "qwen2.5:1.5b"
    assert "/no_think" not in json.dumps(seen[0])                      # Qwen2.5 has no thinking switch: no stray text in the prompt

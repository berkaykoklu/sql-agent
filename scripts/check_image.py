"""Start the Docker image with a small database and a fake model, and check it from outside. It costs nothing. Linux only.

    docker build -t sql-agent . && python3 scripts/check_image.py sql-agent
    docker build -f demo/Dockerfile -t sql-agent-demo . && python3 scripts/check_image.py sql-agent-demo --demo
"""
import json
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from base64 import b64encode
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

PORT, MODEL_PORT = 18080, 18081
KEY = "key-of-the-check"


class FakeModel(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["content-length"]))
        body = json.dumps({"id": "1", "object": "response", "created_at": 0, "model": "fake", "status": "completed", "error": None,
            "parallel_tool_calls": True, "tool_choice": "auto", "tools": [], "output": [
            {"type": "message", "id": "m", "role": "assistant", "status": "completed",
             "content": [{"type": "output_text", "text": "<sql>SELECT 42 AS n</sql>", "annotations": []}]}],
            "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2, "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
                      "output_tokens_details": {"reasoning_tokens": 0}}}).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def docker(*args: str) -> str:
    return subprocess.run(["docker", *args], check=True, capture_output=True, text=True).stdout.strip()


def request(path: str, key: str | None = None, body: dict | None = None, name: str = "demo") -> tuple[int, str]:
    r = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", json.dumps(body).encode() if body else None)
    if body:
        r.add_header("content-type", "application/json")
    if key:
        r.add_header("authorization", "Basic " + b64encode(f"{name}:{key}".encode()).decode())
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(r, timeout=30) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, ""


def check(name: str, ok: bool) -> None:
    print("ok  " if ok else "FAIL", name)
    if not ok:
        raise SystemExit(1)


def main(image: str, demo: bool) -> None:
    database = "shop" if demo else "demo"  # the demo image has its own config and database
    Thread(target=HTTPServer(("127.0.0.1", MODEL_PORT), FakeModel).serve_forever, daemon=True).start()
    files = docker("run", "--rm", "--entrypoint", "find", image, "/app", "/config", "/data", "-not", "-path", "*/.venv/*")
    expected = {"/app", "/app/.venv", "/config", "/data"}
    expected |= {f"/config/{name}" for name in ("public.json", "shop.json", "shop.sqlite")} if demo else set()
    check("the image has no other project files", set(files.split()) == expected)
    check("it does not run as root", docker("run", "--rm", "--entrypoint", "id", image, "-u") != "0")
    no_config = subprocess.run(["docker", "run", "--rm", image], check=False, capture_output=True, text=True)
    check("without a config file or a key it does not start",
          no_config.returncode != 0 and ("set the environment variable" if demo else "public.json") in no_config.stderr)
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        folder.chmod(0o755)  # the user of the container must read it
        conn = sqlite3.connect(folder / "demo.sqlite")
        conn.executescript("CREATE TABLE t (n INTEGER); INSERT INTO t VALUES (40), (2);")
        conn.close()
        (folder / "demo.json").write_text(json.dumps({"open": "all"}))
        (folder / "public.json").write_text(json.dumps({"spending_file": "/data/spending.sqlite", "roles": {"demo": {
            "key": "$DEMO_KEY", "usd_per_day": 1, "questions_per_minute": 5,
            "databases": {"demo": {"url": "sqlite:////config/demo.sqlite", "catalog": "demo.json"}}}}}))
        box = docker("run", "-d", "--network", "host", "--read-only", "--cap-drop", "ALL",
                     "--security-opt", "no-new-privileges", *([] if demo else ["-v", f"{folder}:/config:ro"]), "-v", "/data",
                     "-e", f"PORT={PORT}", "-e", f"DEMO_KEY={KEY}", "-e", "ADMIN_KEY=admin-key", "-e", "OPENAI_API_KEY=fake",
                     "-e", f"OPENAI_BASE_URL=http://127.0.0.1:{MODEL_PORT}/v1", image)
        try:
            for _ in range(60):
                try:
                    request("/")
                    break
                except OSError:
                    time.sleep(0.5)
            else:
                print(subprocess.run(["docker", "logs", box], check=False, capture_output=True, text=True).stderr)
                check("the server starts", False)
            check("it refuses a visitor without a key", request("/api/sources")[0] == 401)
            check("it refuses a wrong key", request("/api/sources", "wrong")[0] == 401)
            check("the right key opens the list", f'"{database}"' in request("/api/sources", KEY)[1])
            answer = request("/api/ask", KEY, {"session": database, "q": "what is the sum?"})[1]
            check("it answers a question", '"rows": [[42]]' in answer)
            if demo:
                check("the admin key opens the numbers", "Questions today" in request("/admin", "admin-key", name="admin")[1])
                check("the key of a visitor does not", request("/admin", KEY)[0] == 401)
            start = time.monotonic()
            docker("stop", box)
            check("it stops at once when the cloud asks", time.monotonic() - start < 5)
        finally:
            docker("rm", "-f", "-v", box)


if __name__ == "__main__":
    main(sys.argv[1], "--demo" in sys.argv)

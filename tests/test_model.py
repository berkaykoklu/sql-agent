import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from openai import DEFAULT_TIMEOUT, BadRequestError

from sqlagent.model import LUNA, ModelConfig


@pytest.fixture
def server():
    """A local server that records the headers of each request and answers 400."""
    seen: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            seen.append(str(self.headers))
            self.send_error(400)

        def log_message(self, *args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}/v1", seen
    httpd.shutdown()


def test_a_custom_server_never_gets_openai_credentials(monkeypatch, server):
    url, seen = server
    for name in ("OPENAI_API_KEY", "OPENAI_ADMIN_KEY", "OPENAI_ORG_ID", "OPENAI_PROJECT_ID"):
        monkeypatch.setenv(name, "secret")
    model = ModelConfig("local-7b", 0, 0, base_url=url)
    with pytest.raises(BadRequestError):
        model.client().chat.completions.create(**model.request, messages=[])
    assert len(seen) == 1 and "secret" not in seen[0]


def test_custom_headers_from_the_environment_block_a_custom_server(monkeypatch):
    monkeypatch.setenv("OPENAI_CUSTOM_HEADERS", "X-Token: secret")
    with pytest.raises(ValueError, match="OPENAI_CUSTOM_HEADERS"):
        ModelConfig("local-7b", 0, 0, base_url="http://localhost:9/v1").client()


def test_the_default_model_uses_the_openai_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    client = LUNA.client()
    assert client.api_key == "sk-test" and client.timeout == 60


def test_a_local_model_may_need_minutes_for_one_reply():
    assert ModelConfig("local-7b", 0, 0, base_url="http://localhost:9/v1").client().timeout == DEFAULT_TIMEOUT

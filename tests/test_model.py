import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from openai import DEFAULT_TIMEOUT, BadRequestError
from openai.types.completion_usage import CompletionUsage, PromptTokensDetails

from sqlagent.model import LUNA, ModelConfig, token_counts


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


def test_cached_input_costs_less_and_input_written_to_the_cache_costs_more():
    details = PromptTokensDetails(cached_tokens=600_000, cache_write_tokens=300_000)
    usage = CompletionUsage(prompt_tokens=1_000_000, completion_tokens=100_000, total_tokens=1_100_000, prompt_tokens_details=details)
    assert token_counts(usage) == (1_000_000, 100_000, 600_000, 300_000)
    # 100k normal at $0.10, 600k cached at $0.01, 300k written at $0.125, 100k out at $0.50, for one million each
    assert LUNA.cost(*token_counts(usage)) == pytest.approx(0.01 + 0.006 + 0.0375 + 0.05)


def test_a_server_without_a_cache_pays_the_normal_price():
    usage = CompletionUsage(prompt_tokens=1_000_000, completion_tokens=0, total_tokens=1_000_000)
    assert LUNA.cost(*token_counts(usage)) == pytest.approx(0.10)
    assert ModelConfig("local-7b", 1.0, 2.0).cost(1_000_000, 0, cached_tokens=500_000) == pytest.approx(1.0)

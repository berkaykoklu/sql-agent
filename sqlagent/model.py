import os
from dataclasses import dataclass

from openai import OpenAI


@dataclass(frozen=True)
class ModelConfig:
    name: str
    usd_per_m_input: float
    usd_per_m_output: float
    usd_per_m_cached: float | None = None  # input that the server reads from its cache; None is the normal price
    usd_per_m_written: float | None = None  # input that the server writes to its cache; None is the normal price
    reasoning_effort: str | None = None
    temperature: float | None = None
    timeout: float = 60  # seconds for one reply; the SDK would wait 10 minutes
    base_url: str | None = None  # an OpenAI-compatible server; None is the OpenAI API

    @property
    def request(self) -> dict:
        """Arguments for chat.completions.create. Not every model accepts every setting, so None leaves it out."""
        settings = {"reasoning_effort": self.reasoning_effort, "temperature": self.temperature}
        return {"model": self.name} | {k: v for k, v in settings.items() if v is not None}

    def cost(self, input_tokens: int, output_tokens: int, cached_tokens: int = 0, written_tokens: int = 0) -> float:
        """The input includes the cached and the written tokens."""
        full = self.usd_per_m_input
        cached = full if self.usd_per_m_cached is None else self.usd_per_m_cached
        written = full if self.usd_per_m_written is None else self.usd_per_m_written
        normal = input_tokens - cached_tokens - written_tokens
        return (normal * full + cached_tokens * cached + written_tokens * written + output_tokens * self.usd_per_m_output) / 1_000_000

    def client(self) -> OpenAI:
        if self.base_url is None:
            return OpenAI(max_retries=5, timeout=self.timeout)
        # the SDK adds OPENAI_* values from the environment to every request; this server must not get them
        if "OPENAI_CUSTOM_HEADERS" in os.environ:
            raise ValueError(f"unset OPENAI_CUSTOM_HEADERS: the OpenAI SDK would send it to {self.base_url}")
        return OpenAI(base_url=self.base_url, api_key="none", organization="", project="", max_retries=5)


def token_counts(usage) -> tuple[int, int, int, int]:
    """Input, output, cached and written tokens of one reply. A server without a cache sends no details."""
    details = getattr(usage, "prompt_tokens_details", None)
    return (usage.prompt_tokens, usage.completion_tokens,
            getattr(details, "cached_tokens", None) or 0, getattr(details, "cache_write_tokens", None) or 0)


# Verified 2026-12-28 on OpenAI's models and pricing pages.
LUNA = ModelConfig("gpt-6-luna", usd_per_m_input=0.10, usd_per_m_output=0.50, usd_per_m_cached=0.01, usd_per_m_written=0.125,
                   reasoning_effort="none")
# It writes the notes of a new database once (sqlagent/scan.py). Its reply can take minutes.
SOL = ModelConfig("gpt-6.2-sol", usd_per_m_input=2.00, usd_per_m_output=10.00, usd_per_m_cached=0.10, usd_per_m_written=2.50,
                  reasoning_effort="medium", timeout=600)

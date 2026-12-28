import os
from dataclasses import dataclass

from openai import OpenAI


@dataclass(frozen=True)
class ModelConfig:
    name: str
    usd_per_m_input: float
    usd_per_m_output: float
    reasoning_effort: str | None = None
    temperature: float | None = None
    base_url: str | None = None  # an OpenAI-compatible server; None is the OpenAI API

    @property
    def request(self) -> dict:
        """Arguments for chat.completions.create. Not every model accepts every setting, so None leaves it out."""
        settings = {"reasoning_effort": self.reasoning_effort, "temperature": self.temperature}
        return {"model": self.name} | {k: v for k, v in settings.items() if v is not None}

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        return (input_tokens * self.usd_per_m_input + output_tokens * self.usd_per_m_output) / 1_000_000

    def client(self) -> OpenAI:
        if self.base_url is None:
            return OpenAI(max_retries=5, timeout=60)  # a reply takes a few seconds; the SDK would wait 10 minutes
        # the SDK adds OPENAI_* values from the environment to every request; this server must not get them
        if "OPENAI_CUSTOM_HEADERS" in os.environ:
            raise ValueError(f"unset OPENAI_CUSTOM_HEADERS: the OpenAI SDK would send it to {self.base_url}")
        return OpenAI(base_url=self.base_url, api_key="none", organization="", project="", max_retries=5)


# Verified 2026-10-04 on OpenAI's models and pricing pages.
LUNA = ModelConfig("gpt-6-luna", usd_per_m_input=0.10, usd_per_m_output=0.50, reasoning_effort="none")

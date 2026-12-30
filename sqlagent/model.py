import os
from dataclasses import dataclass
from functools import cached_property
from types import SimpleNamespace as NS
from typing import Any

from openai import OpenAI, OpenAIError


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
            return ResponsesClient(max_retries=5, timeout=self.timeout)
        # the SDK adds OPENAI_* values from the environment to every request; this server must not get them
        if "OPENAI_CUSTOM_HEADERS" in os.environ:
            raise ValueError(f"unset OPENAI_CUSTOM_HEADERS: the OpenAI SDK would send it to {self.base_url}")
        return OpenAI(base_url=self.base_url, api_key="none", organization="", project="", max_retries=5)


def _items(message: dict) -> list[dict]:
    """One message of a chat as input items of the Responses API."""
    if message["role"] == "tool":
        return [{"type": "function_call_output", "call_id": message["tool_call_id"], "output": message["content"]}]
    if message.get("output"):  # the items as they came, with the sealed thoughts of the model
        return message["output"]
    said = [{"role": message["role"], "content": message["content"]}] if message.get("content") else []
    return said + [{"type": "function_call", "call_id": c["id"], **c["function"]} for c in message.get("tool_calls", [])]


class ResponsesClient(OpenAI):
    """OpenAI lets this model think between its tool calls only in the Responses API. Our code asks in the format of Chat Completions,
    because local servers know it, so this client translates each request and each reply."""

    @cached_property
    def chat(self):
        return NS(completions=NS(create=self._ask))

    def _ask(self, *, model: str, messages: list[dict], tools: list[dict] | None = None, reasoning_effort: str | None = None,
             max_completion_tokens: int | None = None, response_format: dict | None = None, **same):
        if unknown := same.keys() - {"tool_choice", "temperature"}:
            raise TypeError(f"no translation for {', '.join(sorted(unknown))}")
        if tools:
            same["tools"] = [{"type": "function", "strict": False, **t["function"]} for t in tools]
        if reasoning_effort:
            same["reasoning"] = {"effort": reasoning_effort}
        if max_completion_tokens:
            same["max_output_tokens"] = max_completion_tokens
        if response_format:
            same["text"] = {"format": response_format}
        items: Any = [i for m in messages for i in _items(m)]
        # without store=False, OpenAI keeps the question and the rows for 30 days
        reply = self.responses.create(model=model, input=items, store=False, **same)
        if reply.status == "failed":  # its message can name the account
            raise OpenAIError(f"the model failed: {reply.error.code if reply.error else 'unknown'}")
        calls = [NS(id=i.call_id, function=NS(name=i.name, arguments=i.arguments)) for i in reply.output if i.type == "function_call"]
        message = NS(content=reply.output_text, tool_calls=calls, output=[i.to_dict() for i in reply.output])
        usage = reply.usage and NS(prompt_tokens=reply.usage.input_tokens, completion_tokens=reply.usage.output_tokens,
                                   prompt_tokens_details=reply.usage.input_tokens_details)
        return NS(choices=[NS(message=message)], usage=usage)


def token_counts(usage) -> tuple[int, int, int, int]:
    """Input, output, cached and written tokens of one reply. A server without a cache sends no details."""
    details = getattr(usage, "prompt_tokens_details", None)
    return (usage.prompt_tokens, usage.completion_tokens,
            getattr(details, "cached_tokens", None) or 0, getattr(details, "cache_write_tokens", None) or 0)


# Verified 2026-12-28 on OpenAI's models and pricing pages.
LUNA = ModelConfig("gpt-6-luna", usd_per_m_input=0.10, usd_per_m_output=0.50, usd_per_m_cached=0.01, usd_per_m_written=0.125,
                   reasoning_effort="low")
# Only for a comparison in eval/run.py. Prices of 2026-12-30.
TERRA = ModelConfig("gpt-6.1-terra", usd_per_m_input=1.00, usd_per_m_output=5.00, usd_per_m_cached=0.05, usd_per_m_written=1.25,
                    reasoning_effort="low")
# It writes the notes of a new database once (sqlagent/scan.py). Its reply can take minutes.
SOL = ModelConfig("gpt-6.2-sol", usd_per_m_input=2.00, usd_per_m_output=10.00, usd_per_m_cached=0.10, usd_per_m_written=2.50,
                  reasoning_effort="medium", timeout=600)

"""Structured LLM calls to Claude.

Everything that needs a judgment call (claims check, hard-stop classification, specialist advice,
script writing) goes through the LLM protocol so tests can swap in a scripted fake.
Prompts and outputs contain PHI: never log them.
"""

from __future__ import annotations

import logging
from typing import Literal, Protocol, TypeVar

from anthropic import AsyncAnthropic
from pydantic import BaseModel

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)
Effort = Literal["low", "medium", "high", "xhigh", "max"]


class LLMError(RuntimeError):
    """The model call failed, refused, or returned output that did not match the schema."""


class LLM(Protocol):
    async def structured(
        self,
        *,
        system: str,
        user: str,
        output: type[T],
        model: str | None = None,
        effort: Effort | None = None,
        max_tokens: int = 8000,
    ) -> T: ...


class AnthropicLLM:
    def __init__(
        self,
        default_model: str,
        api_key: str | None = None,
        *,
        refusal_fallbacks: bool = True,
        client: AsyncAnthropic | None = None,
    ) -> None:
        self._client = client or AsyncAnthropic(api_key=api_key or None)
        self._default_model = default_model
        self._refusal_fallbacks = refusal_fallbacks

    async def structured(
        self,
        *,
        system: str,
        user: str,
        output: type[T],
        model: str | None = None,
        effort: Effort | None = None,
        max_tokens: int = 8000,
    ) -> T:
        kwargs: dict[str, object] = {}
        if effort:
            kwargs["output_config"] = {"effort": effort}
        if self._refusal_fallbacks:
            # Server-side refusal fallback: a declined request is retried on a fallback model.
            kwargs["betas"] = ["server-side-fallback-2026-07-01"]
            kwargs["fallbacks"] = "default"
        try:
            response = await self._client.beta.messages.parse(
                model=model or self._default_model,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_format=output,
                **kwargs,  # type: ignore[arg-type]
            )
        except Exception as exc:  # The SDK raises typed errors; callers only need one.
            log.warning("llm call failed", extra={"error_type": type(exc).__name__})
            raise LLMError(type(exc).__name__) from exc
        if response.stop_reason == "refusal":
            raise LLMError("refusal")
        if response.stop_reason == "max_tokens":
            raise LLMError("max_tokens")
        parsed = response.parsed_output
        if parsed is None:
            raise LLMError("no parsed output")
        return parsed

"""Test doubles. No test talks to Anthropic, Hoot or Synthesia."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from tools.llm import LLMError

Handler = Callable[[str, str], BaseModel] | BaseModel | Exception


@dataclass
class Call:
    output: type
    system: str
    user: str
    model: str | None


@dataclass
class ScriptedLLM:
    """Returns canned structured outputs keyed by output model class.

    A handler can be a model instance, a callable (system, user) -> instance, or an exception
    instance to raise. Unregistered output types raise LLMError, like a failed call.
    """

    handlers: dict[type, Handler] = field(default_factory=dict)
    calls: list[Call] = field(default_factory=list)

    def on(self, output: type, handler: Handler) -> ScriptedLLM:
        self.handlers[output] = handler
        return self

    async def structured(
        self,
        *,
        system: str,
        user: str,
        output: type,
        model: str | None = None,
        effort: Any = None,
        max_tokens: int = 8000,
    ) -> Any:
        self.calls.append(Call(output, system, user, model))
        handler = self.handlers.get(output)
        if handler is None:
            raise LLMError(f"no scripted response for {output.__name__}")
        if isinstance(handler, Exception):
            raise handler
        if isinstance(handler, BaseModel):
            return handler
        return handler(system, user)

    def calls_for(self, output: type) -> list[Call]:
        return [c for c in self.calls if c.output is output]

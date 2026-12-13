"""Drop-in model client that routes through the company AI gateway.

shipready rewrites `OpenAI(api_key=...)` or `Anthropic(api_key=...)` into
`gateway.client()`. The returned object answers both call styles apps use:

    client.chat.completions.create(model=..., messages=[...])   # OpenAI style
    client.messages.create(model=..., max_tokens=..., messages=[...])  # Anthropic style

so the rest of the app's code keeps working unchanged.
"""

from __future__ import annotations

import os
from types import SimpleNamespace


def _app_name() -> str:
    return os.environ.get("SHIPREADY_APP", "local-dev")


def _complete(model: str, messages: list[dict], max_tokens: int = 512):
    from ..model_gateway import ModelGateway
    return ModelGateway().complete(_app_name(), model, messages, max_tokens)


class _ChatCompletions:
    def create(self, model: str = "", messages: list | None = None, max_tokens: int = 512, **_):
        c = _complete(model, messages or [], max_tokens)
        msg = SimpleNamespace(role="assistant", content=c.text)
        return SimpleNamespace(
            model=c.model, choices=[SimpleNamespace(index=0, message=msg, finish_reason="stop")],
            usage=SimpleNamespace(prompt_tokens=c.tokens_in, completion_tokens=c.tokens_out))


class _Messages:
    def create(self, model: str = "", messages: list | None = None, max_tokens: int = 512,
               system: str | None = None, **_):
        msgs = ([{"role": "system", "content": system}] if system else []) + list(messages or [])
        c = _complete(model, msgs, max_tokens)
        return SimpleNamespace(
            model=c.model, content=[SimpleNamespace(type="text", text=c.text)],
            usage=SimpleNamespace(input_tokens=c.tokens_in, output_tokens=c.tokens_out))


class GatewayClient:
    def __init__(self, *_, **__):
        self.chat = SimpleNamespace(completions=_ChatCompletions())
        self.messages = _Messages()


def client(*args, **kwargs) -> GatewayClient:
    return GatewayClient(*args, **kwargs)


def route(prompt: str, model: str = "claude-haiku-5-5", max_tokens: int = 512) -> str:
    return _complete(model, [{"role": "user", "content": prompt}], max_tokens).text

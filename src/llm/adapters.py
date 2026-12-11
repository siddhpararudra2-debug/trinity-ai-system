"""Single provider-neutral LLM adapter.

Local, OpenAI, and Claude clients expose the same repo-internal surface:
``generate(prompt)`` / ``stream(prompt)`` / ``tool_call(request)``. This
adapter converts chat messages/system text into one rendered prompt, chooses
exactly one configured provider, and routes every call through it.

No canned responses are included. If no real provider is configured, calls
fail truthfully; production can never accidentally load a mock.
"""

from __future__ import annotations

import os
from typing import Any

from src.core.errors import CapabilityUnavailableError

PROVIDER_ENV_VARS = ("LLM_PROVIDER", "TRINITY_MODEL_PROVIDER", "MODEL_PROVIDER")
PROVIDER_ALIASES = {"claude": "anthropic", "anthropic": "anthropic", "openai": "openai", "local": "local"}


def llm_link_mark(text: str) -> str:
    """Mark LLM output with the LLM-LINK identifier."""
    marker = "LLM-LINK:"
    if text.startswith(marker):
        return text
    return f"{marker} {text}"


def unlink_mark(text: str) -> str:
    """Remove the LLM-LINK marker from text."""
    marker = "LLM-LINK:"
    if text.startswith(marker):
        return text[len(marker):].strip()
    return text


def _render_prompt(prompt: str, system: str | None = None) -> str:
    parts: list[str] = []
    if system:
        parts.append("SYSTEM INSTRUCTIONS:\n" + system)
    parts.append("USER REQUEST:\n" + prompt)
    return "\n\n".join(parts)


def _render_messages(messages: list[dict[str, str]], system: str | None = None) -> str:
    parts: list[str] = []
    if system:
        parts.append("SYSTEM INSTRUCTIONS:\n" + system)
    for message in messages:
        role = str(message.get("role", "user")).upper()
        content = str(message.get("content", ""))
        parts.append(f"{role}:\n{content}")
    return "\n\n".join(parts)


def _provider_name(explicit: str | None = None) -> str:
    raw = explicit or next((os.getenv(name) for name in PROVIDER_ENV_VARS if os.getenv(name)), None)
    if raw is None:
        try:
            from src.core.model_config import load_model_config

            configured = load_model_config().get("default_provider", "local")
            raw = str(configured or "local")
        except Exception:  # noqa: BLE001 - config discovery failure uses local provider
            raw = "local"
    normalized = str(raw).strip().lower()
    return PROVIDER_ALIASES.get(normalized, normalized)


def _build_client(provider: str | None = None, model_name: str | None = None) -> Any:
    """Construct the one client selected by config/environment."""
    selected = _provider_name(provider)
    if selected == "openai":
        from src.llm.openai_client import OpenAIClient

        return OpenAIClient(model=model_name)
    if selected == "anthropic":
        from src.llm.claude_client import ClaudeClient

        return ClaudeClient(model=model_name)
    if selected == "local":
        from src.llm.local_client import LocalClient

        endpoint = os.getenv("TRINITY_MODEL_ENDPOINT", "") or os.getenv("LLM_BASE_URL", "") or None
        return LocalClient(
            endpoint=endpoint,
            model=(
                os.getenv("TRINITY_MODEL_NAME", "")
                or os.getenv("LLM_MODEL_NAME", "")
                or model_name
                or None
            ),
        )
    raise CapabilityUnavailableError(
        f"unknown LLM provider '{selected}'; choose local, openai, or claude",
        details={"provider": selected, "supported": ["local", "openai", "claude", "anthropic"]},
    )


class LLMAdapter:
    """Provider-neutral adapter; all LLM calls go through this object."""

    def __init__(
        self,
        client: Any = None,
        mock: bool | None = None,
        model_name: str | None = None,
        provider: str | None = None,
    ):
        if mock:
            # There is intentionally no canned response. A test that needs a
            # scripted model injects `client`; it cannot enable production mock.
            raise CapabilityUnavailableError(
                "mock/canned LLM mode is test-only and not supported; inject a test client instead",
                details={"test_only": True},
            )
        self.provider = _provider_name(provider)
        self.model_name = model_name or os.getenv("LLM_MODEL_NAME", "local-model")
        self._client = client or _build_client(provider=self.provider, model_name=model_name)

    def available(self) -> bool:
        """Whether this provider is configured; reachability is call-time."""
        if hasattr(self._client, "available"):
            return bool(self._client.available())
        if self.provider == "openai":
            return bool(getattr(self._client, "api_key", "") or os.getenv("OPENAI_API_KEY"))
        if self.provider == "anthropic":
            return bool(getattr(self._client, "api_key", "") or os.getenv("ANTHROPIC_API_KEY"))
        return bool(getattr(self._client, "endpoint", "") or os.getenv("TRINITY_MODEL_ENDPOINT"))

    def generate(self, prompt: str, system: str | None = None, **kwargs: Any) -> str:
        rendered = _render_prompt(prompt, system)
        return self._client.generate(rendered, **kwargs)

    def stream(self, prompt: str, system: str | None = None, **kwargs: Any):
        rendered = _render_prompt(prompt, system)
        yield from self._client.stream(rendered, **kwargs)

    def tool_call(self, request: dict) -> dict:
        """Return a structured `{engine, operation, parameters}` tool call."""
        if hasattr(self._client, "tool_call"):
            return self._client.tool_call(request)
        return {
            "engine": request.get("engine", "cad"),
            "operation": request.get("operation", "generate"),
            "parameters": request.get("parameters", {}),
        }

    # OpenAI-style chat-completion surface retained for existing callers.
    def chat_completion(self, messages: list[dict[str, str]], **kwargs: Any) -> dict[str, Any]:
        rendered = _render_messages(messages)
        content = self._client.generate(rendered, **kwargs)
        return {"content": llm_link_mark(content), "model": self.model_name}

    def chat_completion_stream(self, messages: list[dict[str, str]], **kwargs: Any) -> Any:
        rendered = _render_messages(messages)
        yield from self._client.stream(rendered, **kwargs)


_adapter: LLMAdapter | None = None


def get_adapter() -> LLMAdapter:
    """Get the process-wide adapter, lazily initialized."""
    global _adapter
    if _adapter is None:
        _adapter = LLMAdapter()
    return _adapter


def chat(messages: list[dict[str, str]], **kwargs: Any) -> dict[str, Any]:
    return get_adapter().chat_completion(messages, **kwargs)


def chat_stream(messages: list[dict[str, str]], **kwargs: Any) -> Any:
    yield from get_adapter().chat_completion_stream(messages, **kwargs)

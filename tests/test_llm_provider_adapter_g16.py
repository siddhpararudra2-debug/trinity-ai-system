"""G16: one provider-neutral adapter, registry-checked plans, no canned output."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

import src.llm.adapters as adapters
from src.core.errors import CapabilityUnavailableError
from src.engines.math.engine import MathEngine
from src.intelligence.plan import PlanError, validate_plan
from src.llm.adapters import LLMAdapter
from src.llm.claude_client import ClaudeClient
from src.llm.local_client import LocalClient
from src.llm.openai_client import OpenAIClient


class RecordingClient:
    def __init__(self) -> None:
        self.prompts: list[str] = []
        self.streams: list[str] = []
        self.model = "recorded"

    def generate(self, prompt: str, **_kwargs: Any) -> str:
        self.prompts.append(prompt)
        return "real provider output"

    def stream(self, prompt: str, **_kwargs: Any):
        self.streams.append(prompt)
        yield "real"
        yield " output"

    def tool_call(self, request: dict) -> dict:
        return request


def _clear_provider_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (*adapters.PROVIDER_ENV_VARS, "LLM_MOCK", "TRINITY_MODEL_PROVIDER", "MODEL_PROVIDER"):
        monkeypatch.delenv(name, raising=False)


def test_everything_routes_through_adapter_and_canned_mock_is_gone(monkeypatch) -> None:
    _clear_provider_env(monkeypatch)
    client = RecordingClient()
    adapter = LLMAdapter(client=client, provider="local")
    assert adapter.generate("hello", system="rules") == "real provider output"
    assert client.prompts[-1] == "SYSTEM INSTRUCTIONS:\nrules\n\nUSER REQUEST:\nhello"
    assert "".join(adapter.stream("hello")) == "real output"
    assert adapter.chat_completion([{"role": "user", "content": "hello"}])["content"].endswith("real provider output")

    monkeypatch.setenv("LLM_MOCK", "1")
    assert adapter.generate("hello") == "real provider output"
    with pytest.raises(CapabilityUnavailableError, match="test-only"):
        LLMAdapter(client=client, mock=True)

    source_root = Path("src")
    for path in source_root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "_canned_response" not in text
        assert "_mock_response" not in text
        # Canned *production* responses are prohibited; test scripts are outside src.
        assert "I'm Trinity AI, your electronic design assistant." not in text

    routes = Path("src/api/routes.py").read_text(encoding="utf-8")
    assert "LocalClient" not in routes
    assert "get_adapter().chat" not in routes  # route uses _local_llm adapter


def test_provider_config_selects_local_openai_or_claude(monkeypatch) -> None:
    _clear_provider_env(monkeypatch)
    import src.core.model_config as model_config

    monkeypatch.setattr(model_config, "load_model_config", lambda: {"default_provider": "openai"})
    assert isinstance(adapters._build_client(), OpenAIClient)

    monkeypatch.setattr(model_config, "load_model_config", lambda: {"default_provider": "claude"})
    assert isinstance(adapters._build_client(), ClaudeClient)

    monkeypatch.setattr(model_config, "load_model_config", lambda: {"default_provider": "local"})
    assert isinstance(adapters._build_client(), LocalClient)

    monkeypatch.setattr(model_config, "load_model_config", lambda: {"default_provider": "openai"})
    monkeypatch.setenv("LLM_PROVIDER", "claude")
    assert isinstance(adapters._build_client(), ClaudeClient)

    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setattr(model_config, "load_model_config", lambda: {"default_provider": "claude"})
    assert isinstance(adapters._build_client(), OpenAIClient)


def test_unknown_provider_rejected(monkeypatch) -> None:
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("LLM_PROVIDER", "not-a-provider")
    with pytest.raises(CapabilityUnavailableError, match="unknown LLM provider"):
        adapters._build_client()


def test_validate_plan_rejects_unknown_engine_and_operation(monkeypatch) -> None:
    import src.engines.registry as registry_module

    monkeypatch.setattr(registry_module.registry, "_engines", {"math": MathEngine()})
    base = {"id": "n1", "engine": "math", "operation": "solve", "parameters": {}, "dependencies": []}

    assert validate_plan({"nodes": [base]})[0].engine == "math"

    with pytest.raises(PlanError, match="unknown engine"):
        validate_plan({"nodes": [{**base, "engine": "definitely-not-an-engine"}]})
    with pytest.raises(PlanError, match="unknown operation"):
        validate_plan({"nodes": [{**base, "operation": "definitely-not-an-operation"}]})


def test_routes_use_only_llm_adapter() -> None:
    routes = Path("src/api/routes.py").read_text(encoding="utf-8")
    assert "from src.llm.adapters import" in routes
    assert "def _local_llm() -> LLMAdapter" in routes
    # No route constructs concrete provider clients.
    assert "OpenAIClient(" not in routes
    assert "ClaudeClient(" not in routes
    assert "LocalClient(" not in routes

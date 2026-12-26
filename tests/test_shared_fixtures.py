"""Shared fixture contract tests (QA-004.1 / QA-004.2)."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

import src.core.config as config_module
from src.engines.base import BaseEngine, EngineResult
from src.engines.crosscheck.record import build_record, save_record


def test_tmp_storage_isolates_settings_from_repo_data(tmp_storage: Path) -> None:
    repo_data = (config_module.REPO_ROOT / "data").resolve()
    assert tmp_storage.resolve() != repo_data
    assert not tmp_storage.resolve().is_relative_to(repo_data)
    assert config_module.settings.storage_root == tmp_storage
    assert config_module.settings.db_path == tmp_storage / "trinity.db"

    saved_path = save_record(build_record("fixture-isolation-check"), snapshot=False)
    assert saved_path.resolve().is_relative_to(tmp_storage.resolve())
    assert not saved_path.resolve().is_relative_to(repo_data)


def test_isolated_env_clears_ambient_overrides(
    isolated_env: dict[str, str], monkeypatch: pytest.MonkeyPatch, tmp_storage: Path
) -> None:
    import os

    assert os.environ["TRINITY_STORAGE_ROOT"] == str(tmp_storage)
    assert os.environ["TRINITY_DB_PATH"] == str(tmp_storage / "trinity.db")
    assert isolated_env["TRINITY_STORAGE_ROOT"] == str(tmp_storage)
    assert "TRINITY_DEMO_DATA" not in os.environ
    assert "OPENAI_API_KEY" not in os.environ


def test_reset_registry_restores_mutations(reset_registry) -> None:
    class DummyEngine(BaseEngine):
        name = "temporary-test-engine"
        version = "0.0"
        capabilities = ("noop",)

        def execute(self, operation: str, parameters: dict) -> EngineResult:
            return EngineResult(success=True, engine=self.name, operation=operation)

    reset_registry.register(DummyEngine())
    assert reset_registry.has("temporary-test-engine")


def test_reset_registry_mutation_did_not_leak(reset_registry) -> None:
    assert not reset_registry.has("temporary-test-engine")


def test_test_client_works_for_sync_and_async_routes(test_client) -> None:
    # Async route (/api/health)
    health = test_client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    # Sync route (/api/billing/plans)
    plans = test_client.get("/api/billing/plans")
    assert plans.status_code == 200
    assert "plans" in plans.json()


@pytest.mark.anyio
async def test_async_httpx_client_works_with_isolated_app(
    isolated_env: dict[str, str], reset_registry
) -> None:
    import src.main

    transport = httpx.ASGITransport(app=src.main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
        resp = await ac.get("/api/health")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"

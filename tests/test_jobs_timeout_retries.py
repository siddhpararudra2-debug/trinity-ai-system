"""G6: real job deadlines; retries only for infrastructure failures."""

from __future__ import annotations

import time
from typing import Any

import pytest

import src.jobs.manager as manager_module
from src.core.errors import RequestValidationError
from src.engines.base import BaseEngine, EngineResult
from src.jobs.manager import JobManager


def _result(engine: str, operation: str) -> EngineResult:
    return EngineResult(success=True, engine=engine, operation=operation, result={"ok": True})


def _manager(monkeypatch: pytest.MonkeyPatch, engine: BaseEngine, *, retries: int, timeout: int = 1) -> JobManager:
    monkeypatch.setattr(manager_module, "SAFE_EXECUTION_ENABLED", True)
    monkeypatch.setattr(manager_module, "SAFE_EXECUTION_TIMEOUT_SECONDS", timeout)
    monkeypatch.setattr(manager_module, "SAFE_EXECUTION_MAX_RETRIES", retries)
    monkeypatch.setattr(manager_module.registry, "_engines", {engine.name: engine})
    instance = JobManager()
    monkeypatch.setattr(instance, "_insert_job", lambda *args, **kwargs: None)
    monkeypatch.setattr(instance, "_update_job", lambda *args, **kwargs: None)
    monkeypatch.setattr(instance, "_insert_validation", lambda *args, **kwargs: None)
    return instance


class SleepingEngine(BaseEngine):
    name = "sleeping"
    version = "test"
    capabilities: tuple[str, ...] = ()

    def __init__(self) -> None:
        self.calls = 0

    def execute(self, operation: str, parameters: dict[str, Any]) -> EngineResult:
        self.calls += 1
        time.sleep(3.0)
        return _result(self.name, operation)


class ValidationEngine(BaseEngine):
    name = "validation"
    version = "test"
    capabilities: tuple[str, ...] = ()

    def __init__(self) -> None:
        self.calls = 0

    def execute(self, operation: str, parameters: dict[str, Any]) -> EngineResult:
        self.calls += 1
        raise RequestValidationError("caller passed invalid input")


class FlakyCrashEngine(BaseEngine):
    name = "flaky"
    version = "test"
    capabilities: tuple[str, ...] = ()

    def __init__(self) -> None:
        self.calls = 0

    def execute(self, operation: str, parameters: dict[str, Any]) -> EngineResult:
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError("worker crashed")
        return _result(self.name, operation)


def test_sleeping_job_returns_timeout_at_configured_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = SleepingEngine()
    jobs = _manager(monkeypatch, engine, retries=0, timeout=1)
    started = time.monotonic()
    response = jobs.run_sync(engine.name, "sleep", {})
    elapsed = time.monotonic() - started

    assert response["success"] is False
    assert response["errors"][0]["code"] == "job_timeout"
    assert elapsed >= 0.85, elapsed
    assert elapsed < 1.8, elapsed
    assert engine.calls == 1


def test_validation_failure_runs_exactly_once_even_with_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = ValidationEngine()
    jobs = _manager(monkeypatch, engine, retries=4, timeout=1)
    response = jobs.run_sync(engine.name, "bad", {"x": "not valid"})

    assert response["success"] is False
    assert response["errors"][0]["code"] == "request_validation_error"
    assert engine.calls == 1


def test_infrastructure_crash_retries_until_success(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = FlakyCrashEngine()
    jobs = _manager(monkeypatch, engine, retries=1, timeout=1)
    response = jobs.run_sync(engine.name, "retry", {})

    assert response["success"] is True, response
    assert engine.calls == 2

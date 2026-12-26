"""G6: real job deadlines; retries only for infrastructure failures."""

from __future__ import annotations

import ctypes
import logging
import os
import time
from pathlib import Path
from typing import Any

import pytest

import src.engines.native_bridge as nb_module
import src.jobs.manager as manager_module
from src.core.errors import RequestValidationError
from src.engines.base import BaseEngine, EngineResult
from src.jobs.manager import JobManager


def _pid_is_alive(pid: int) -> bool:
    if os.name == "nt":
        k32 = ctypes.windll.kernel32
        handle = k32.OpenProcess(0x1000 | 0x00100000, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if k32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return code.value == 259
            return False
        finally:
            k32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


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


class SlowProcessEngine(BaseEngine):
    """Process-isolated test engine proving hard termination on timeout."""

    name = "slow_process"
    version = "test"
    capabilities: tuple[str, ...] = ("work",)
    process_isolated = True

    def execute(self, operation: str, parameters: dict[str, Any]) -> EngineResult:
        pid_file = parameters.get("pid_file")
        done_file = parameters.get("done_file")
        sleep_s = float(parameters.get("sleep_s", 0.0))
        if pid_file:
            Path(pid_file).write_text(str(os.getpid()), encoding="utf-8")
        if sleep_s > 0:
            time.sleep(sleep_s)
        if done_file:
            Path(done_file).write_text("completed", encoding="utf-8")
        return _result(self.name, operation)


def test_sleeping_job_returns_timeout_and_logs_orphaned_thread(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    before = manager_module.get_worker_thread_stats()["total_orphaned_threads"]
    engine = SleepingEngine()
    jobs = _manager(monkeypatch, engine, retries=0, timeout=1)
    started = time.monotonic()
    with caplog.at_level(logging.WARNING, logger="trinity.jobs"):
        response = jobs.run_sync(engine.name, "sleep", {})
    elapsed = time.monotonic() - started

    assert response["success"] is False
    assert response["errors"][0]["code"] == "job_timeout"
    assert elapsed >= 0.85, elapsed
    assert elapsed < 1.8, elapsed
    assert engine.calls == 1

    stats = manager_module.get_worker_thread_stats()
    assert stats["total_orphaned_threads"] == before + 1
    assert any(
        "worker thread orphaned" in rec.message and "active_threads=" in rec.message
        for rec in caplog.records
    )


def test_process_isolated_slow_job_terminates_child_and_recovers(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    before_orphans = manager_module.get_worker_thread_stats()["total_orphaned_threads"]
    engine = SlowProcessEngine()
    warmup_jobs = _manager(monkeypatch, engine, retries=0, timeout=10)
    warmup_done = tmp_path / "warmup.done"
    pid_file = tmp_path / "worker.pid"
    done_file = tmp_path / "worker.done"

    try:
        # Warm once so worker imports SlowProcessEngine before the 1s kill test.
        warmup = warmup_jobs.run_sync(
            engine.name, "work", {"done_file": str(warmup_done), "sleep_s": 0.0}
        )
        assert warmup["success"] is True

        jobs = _manager(monkeypatch, engine, retries=0, timeout=1)
        started = time.monotonic()
        response = jobs.run_sync(
            engine.name,
            "work",
            {
                "pid_file": str(pid_file),
                "done_file": str(done_file),
                "sleep_s": 5.0,
            },
        )
        elapsed = time.monotonic() - started

        assert response["success"] is False
        assert response["errors"][0]["code"] == "job_timeout"
        assert elapsed < 2.5, elapsed
        assert pid_file.is_file(), "child worker must have started and recorded its PID"
        child_pid = int(pid_file.read_text(encoding="utf-8"))
        assert child_pid != os.getpid()
        assert not _pid_is_alive(child_pid), "timed-out child process should be terminated"
        assert not done_file.exists(), "terminated worker must not complete its work"
        assert (
            manager_module.get_worker_thread_stats()["total_orphaned_threads"]
            == before_orphans
        )

        # Next call respawns a clean worker and completes cleanly.
        monkeypatch.setattr(manager_module, "SAFE_EXECUTION_TIMEOUT_SECONDS", 10)
        done_ok = tmp_path / "recovered.done"
        ok = warmup_jobs.run_sync(
            engine.name,
            "work",
            {"done_file": str(done_ok), "sleep_s": 0.0},
        )
        assert ok["success"] is True, ok
        assert done_ok.read_text(encoding="utf-8") == "completed"
    finally:
        manager_module.shutdown_job_workers()


def test_native_bridge_receives_active_job_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_timeouts: list[float] = []

    class FakeNativeEngine(BaseEngine):
        name = "cad"
        version = "test"
        capabilities: tuple[str, ...] = ("generate",)

        def execute(self, operation: str, parameters: dict[str, Any]) -> EngineResult:
            seen_timeouts.append(nb_module.current_job_timeout(nb_module.EXEC_TIMEOUT_S))
            return _result(self.name, operation)

    engine = FakeNativeEngine()
    jobs = _manager(monkeypatch, engine, retries=0, timeout=2)
    resp = jobs.run_sync(engine.name, "generate", {})

    assert resp["success"] is True
    assert len(seen_timeouts) == 1
    assert 0 < seen_timeouts[0] <= 2.0


def test_builtin_engine_executes_via_process_worker_when_safe_execution_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.engines.math.engine import MathEngine

    engine = MathEngine()
    jobs = _manager(monkeypatch, engine, retries=0, timeout=10)
    monkeypatch.setattr(jobs, "_isolate_processes", True)
    try:
        resp = jobs.run_sync("math", "evaluate", {"expression": "6 * 7"})
        assert resp["success"] is True, resp
        assert resp["result"]["result"] == pytest.approx(42.0)
    finally:
        manager_module.shutdown_job_workers()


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

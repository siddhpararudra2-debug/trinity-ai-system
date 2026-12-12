"""Three-state native startup: NATIVE_OK / NATIVE_MISSING / NATIVE_BROKEN.

The state is earned by a real ``--exec`` ping, never by a file check. The
critical regression these tests pin: a Trinity.exe that exists but cannot
boot must never be presented as a no-native install.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from src.core.errors import EngineExecutionError
from src.engines import native_bridge as nb
from src.engines.native_bridge import (
    NATIVE_BROKEN,
    NATIVE_MISSING,
    NATIVE_OK,
    NativeBridgeEngine,
    NativeBrokenEngine,
    NativeStatus,
    native_status,
    probe_native,
)
from src.engines.registry import bootstrap_engines, registry
from src.main import app


class _Proc:
    def __init__(self, stdout: str = "", returncode: int = 0, stderr: str = ""):
        self.stdout = stdout
        self.returncode = returncode
        self.stderr = stderr


def _exe(tmp_path) -> str:
    path = tmp_path / "Trinity.exe"
    path.write_bytes(b"MZ")
    return str(path)


@pytest.fixture(autouse=True)
def _clean_status():
    nb.reset_native_status()
    yield
    nb.reset_native_status()


@pytest.fixture
def restore_registry():
    saved = dict(registry._engines)
    yield
    registry._engines.clear()
    registry._engines.update(saved)


def test_missing_when_env_is_unset(monkeypatch):
    monkeypatch.delenv(nb.EXEC_ENV_VAR, raising=False)
    state = probe_native()
    assert state.state == NATIVE_MISSING
    assert state.exe is None


def test_ok_requires_a_real_pong(tmp_path, monkeypatch):
    exe = _exe(tmp_path)
    monkeypatch.setattr(
        nb.subprocess,
        "run",
        lambda *a, **k: _Proc(json.dumps({"pong": True, "success": True})),
    )
    state = probe_native(exe)
    assert state.state == NATIVE_OK
    assert state.exe == exe


def test_broken_when_probe_exits_nonzero(tmp_path, monkeypatch):
    exe = _exe(tmp_path)
    monkeypatch.setattr(
        nb.subprocess,
        "run",
        lambda *a, **k: _Proc(returncode=1, stderr="Qt6Core.dll was not found"),
    )
    state = probe_native(exe)
    assert state.state == NATIVE_BROKEN
    assert "Qt6Core.dll" in state.detail


def test_broken_when_probe_output_is_not_json(tmp_path, monkeypatch):
    exe = _exe(tmp_path)
    monkeypatch.setattr(nb.subprocess, "run", lambda *a, **k: _Proc("crash dump"))
    state = probe_native(exe)
    assert state.state == NATIVE_BROKEN
    assert "no valid pong" in state.detail


def test_broken_when_probe_cannot_launch(tmp_path, monkeypatch):
    exe = _exe(tmp_path)
    monkeypatch.setattr(
        nb.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError("denied"))
    )
    state = probe_native(exe)
    assert state.state == NATIVE_BROKEN
    assert "could not launch" in state.detail


def test_broken_when_probe_times_out(tmp_path, monkeypatch):
    exe = _exe(tmp_path)
    monkeypatch.setattr(
        nb.subprocess,
        "run",
        lambda *a, **k: (_ for _ in ()).throw(nb.subprocess.TimeoutExpired("x", 1)),
    )
    state = probe_native(exe, timeout_s=1)
    assert state.state == NATIVE_BROKEN
    assert "timed out" in state.detail


def test_status_is_cached_per_executable(tmp_path, monkeypatch):
    exe = _exe(tmp_path)
    calls: list[str] = []

    def fake_probe(path=None, timeout_s=nb.NATIVE_PROBE_TIMEOUT_S):
        calls.append(path)
        return NativeStatus(NATIVE_OK, path, "ping answered")

    monkeypatch.setenv(nb.EXEC_ENV_VAR, exe)
    monkeypatch.setattr(nb, "probe_native", fake_probe)
    assert native_status().state == NATIVE_OK
    assert native_status().state == NATIVE_OK
    assert calls == [exe]


def test_registry_registers_broken_engines_not_fallbacks(
    monkeypatch, restore_registry
):
    broken = NativeStatus(NATIVE_BROKEN, "C:/q/Trinity.exe", "startup probe exited 1")
    monkeypatch.setattr(nb, "native_status", lambda refresh=False: broken)

    bootstrap_engines()

    pcb = registry.get("pcb")
    assert isinstance(pcb, NativeBrokenEngine)
    assert pcb.describe()["status"] == "native_broken"
    assert pcb.capabilities == []
    with pytest.raises(EngineExecutionError, match="NATIVE_BROKEN"):
        pcb.execute("generate", {})

    # The Python fallback must not be silently serving a broken host.
    from src.engines.pcb import PcbEngine

    assert not isinstance(registry.get("pcb"), PcbEngine)
    assert isinstance(registry.get("vision"), NativeBrokenEngine)


def test_registry_uses_fallbacks_when_missing(monkeypatch, restore_registry):
    missing = NativeStatus(NATIVE_MISSING, None, "unset")
    monkeypatch.setattr(nb, "native_status", lambda refresh=False: missing)

    bootstrap_engines()

    from src.engines.pcb import PcbEngine

    assert isinstance(registry.get("pcb"), PcbEngine)
    assert not isinstance(registry.get("pcb"), NativeBrokenEngine)


def test_registry_uses_bridge_when_ok(monkeypatch, restore_registry):
    ok = NativeStatus(NATIVE_OK, "C:/q/Trinity.exe", "ping answered")
    monkeypatch.setattr(nb, "native_status", lambda refresh=False: ok)

    bootstrap_engines()

    assert isinstance(registry.get("pcb"), NativeBridgeEngine)
    assert registry.get("pcb").describe()["status"] == "bridged"


def test_health_reports_native_state(monkeypatch):
    monkeypatch.delenv(nb.EXEC_ENV_VAR, raising=False)
    nb.reset_native_status()
    with TestClient(app) as client:
        body = client.get("/api/health").json()
    assert body["status"] == "ok"
    assert body["native"]["state"] in {NATIVE_OK, NATIVE_MISSING, NATIVE_BROKEN}
    assert set(body["native"]) == {"state", "exe", "detail"}

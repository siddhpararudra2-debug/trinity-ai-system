"""Native CAD bridge: contract mapping, state behavior, and live parity.

Live native tests skip only when Trinity.exe is absent.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.core.errors import EngineExecutionError
from src.engines import native_bridge as nb
from src.engines.cad.engine import CADEngine
from src.engines.native_bridge import (
    NATIVE_BROKEN,
    NATIVE_MISSING,
    NATIVE_OK,
    NativeBridgeEngine,
    NativeBrokenEngine,
    NativeStatus,
)
from src.engines.registry import bootstrap_engines, registry
from src.main import app


ENCLOSURE_PARAMS = {
    "type": "enclosure",
    "parameters": {"length": 20, "width": 10, "height": 5, "wall_thickness": 2},
    "outputs": ["stl", "json"],
}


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
    nb.shutdown_daemon()
    nb.reset_native_status()


@pytest.fixture
def restore_registry():
    saved = dict(registry._engines)
    yield
    registry._engines.clear()
    registry._engines.update(saved)


def test_registry_uses_python_cad_when_native_missing(monkeypatch, restore_registry):
    monkeypatch.setattr(
        nb, "native_status", lambda refresh=False: NativeStatus(NATIVE_MISSING, None, "unset")
    )
    bootstrap_engines()
    cad = registry.get("cad")
    assert isinstance(cad, CADEngine)
    assert not isinstance(cad, (NativeBridgeEngine, NativeBrokenEngine))


def test_registry_registers_native_cad_only_when_ok(monkeypatch, restore_registry):
    monkeypatch.setattr(
        nb,
        "native_status",
        lambda refresh=False: NativeStatus(NATIVE_OK, "C:/q/Trinity.exe", "ping answered"),
    )
    bootstrap_engines()
    cad = registry.get("cad")
    assert isinstance(cad, NativeBridgeEngine)
    desc = cad.describe()
    assert desc["status"] == "bridged"
    assert "generate" in desc["capabilities"]
    assert "boolean" in desc["capabilities"]
    assert "describe" in desc["capabilities"]


def test_registry_broken_native_cad_fails_loudly(monkeypatch, restore_registry):
    broken = NativeStatus(NATIVE_BROKEN, "C:/q/Trinity.exe", "startup probe exited 1")
    monkeypatch.setattr(nb, "native_status", lambda refresh=False: broken)
    bootstrap_engines()
    cad = registry.get("cad")
    assert isinstance(cad, NativeBrokenEngine)
    assert cad.describe()["status"] == "native_broken"
    assert cad.capabilities == []
    with pytest.raises(EngineExecutionError) as excinfo:
        cad.execute("generate", ENCLOSURE_PARAMS)
    err = excinfo.value
    assert err.details["state"] == NATIVE_BROKEN
    assert "NATIVE_BROKEN" in str(err)
    assert "startup probe exited 1" in str(err)


def test_execute_reports_broken_native_cad_clearly(monkeypatch, restore_registry, tmp_path):
    exe = _exe(tmp_path)
    monkeypatch.setenv(nb.EXEC_ENV_VAR, exe)
    monkeypatch.setattr(
        nb.subprocess,
        "run",
        lambda *a, **k: _Proc(returncode=1, stderr="Qt6Core.dll was not found"),
    )
    nb.reset_native_status()
    bootstrap_engines()

    with TestClient(app) as client:
        resp = client.post(
            "/api/execute",
            json={"engine": "cad", "operation": "generate", "parameters": ENCLOSURE_PARAMS},
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is False
    assert body["errors"][0]["code"] == "engine_execution_error"
    msg = body["errors"][0]["message"]
    assert "NATIVE_BROKEN" in msg
    assert "Qt6Core.dll" in msg


def _native_exe_or_skip() -> str:
    exe = nb.native_exe_path()
    if not exe:
        pytest.skip("Trinity.exe not available")
    return exe


def test_native_cad_generate_matches_python_dimensions(monkeypatch, restore_registry):
    exe = _native_exe_or_skip()
    # Python reference (default/fallback path).
    py = CADEngine().execute("generate", ENCLOSURE_PARAMS)
    assert py.success is True
    py_result = py.result

    # Native bridged path.
    monkeypatch.setenv(nb.EXEC_ENV_VAR, exe)
    nb.reset_native_status()
    status = nb.native_status(refresh=True)
    if status.state != NATIVE_OK:
        pytest.skip(f"native CAD not runnable: {status.detail}")
    bootstrap_engines()
    cad = registry.get("cad")
    assert isinstance(cad, NativeBridgeEngine)

    native = cad.execute("generate", ENCLOSURE_PARAMS)
    assert native.success is True, native.errors
    nr = native.result

    # Same CAD contract/shape.
    assert nr["type"] == py_result["type"] == "enclosure"
    assert nr["bounding_box_mm"] == py_result["bounding_box_mm"]
    assert nr["triangle_count"] == py_result["triangle_count"]
    assert nr["spec"]["type"] == "enclosure"
    assert nr["spec"]["parameters"]["length"] == 20.0
    assert nr["spec"]["parameters"]["width"] == 10.0
    assert nr["spec"]["parameters"]["height"] == 5.0
    assert nr["spec"]["parameters"]["wall_thickness"] == 2.0
    # Native geometry outputs registered as artifacts.
    artifact_types = {t for _, t in native.pending_artifacts}
    assert "stl" in artifact_types
    assert "json" in artifact_types


def test_native_cad_boolean_subtract_works_through_bridge(monkeypatch, restore_registry):
    exe = _native_exe_or_skip()
    monkeypatch.setenv(nb.EXEC_ENV_VAR, exe)
    nb.reset_native_status()
    status = nb.native_status(refresh=True)
    if status.state != NATIVE_OK:
        pytest.skip(f"native CAD not runnable: {status.detail}")
    bootstrap_engines()
    cad = registry.get("cad")
    assert isinstance(cad, NativeBridgeEngine)

    result = cad.execute(
        "boolean",
        {
            "mode": "subtract",
            "a": {"type": "standoff"},
            "b": {"type": "mounting_plate"},
            "outputs": ["stl", "json"],
        },
    )
    assert result.success is True, result.errors
    r = result.result
    assert r["type"] == "boolean"
    assert r["mode"] == "subtract"
    assert r["a_type"] == "standoff"
    assert r["b_type"] == "mounting_plate"
    assert r["outcome"] == "solid"
    assert r["triangle_count"] == 554
    assert "spec" in r
    assert r["spec"]["mode"] == "subtract"
    vols = r.get("volumes") or {}
    # Native volumes (from fixture): a=355.8447, b=18399.545, result=196.651
    assert abs(float(vols.get("a", 0)) - 355.8447473574184) < 1.0
    assert abs(float(vols.get("b", 0)) - 18399.544979489016) < 1.0
    assert abs(float(vols.get("result", 0)) - 196.6510445922571) < 1.0
    artifact_types = {t for _, t in result.pending_artifacts}
    assert "stl" in artifact_types
    assert "json" in artifact_types

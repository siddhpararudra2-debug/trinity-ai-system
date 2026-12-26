"""G18: real firmware zip + STEP unavailable-without-CAD-kernel."""

from __future__ import annotations

import io
import zipfile

from fastapi.testclient import TestClient

from src.main import app


def test_firmware_export_downloads_real_zip_with_source_config_and_build_notes() -> None:
    source = "/* generated firmware source */\nint main(void) { return 0; }\n"
    build_notes = "Build with PlatformIO after reviewing SDK hooks.\n"
    pio_config = "[env:trinity]\nplatform = espressif32\nboard = esp32dev\nframework = arduino\n"
    with TestClient(app) as client:
        response = client.post(
            "/api/exports/firmware-zip",
            json={
                "project": "g18_firmware",
                "source": source,
                "config": pio_config,
                "build_notes": build_notes,
            },
        )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/zip")
    assert 'filename="g18_firmware.zip"' in response.headers["content-disposition"]

    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        names = archive.namelist()
        assert names == ["src/main.cpp", "platformio.ini", "BUILD_NOTES.md"]
        assert archive.read("src/main.cpp").decode() == source
        assert archive.read("platformio.ini").decode() == pio_config
        assert archive.read("BUILD_NOTES.md").decode() == build_notes
        assert all(info.file_size > 0 for info in archive.infolist())


def test_firmware_export_generates_real_source_when_not_supplied() -> None:
    with TestClient(app) as client:
        response = client.post("/api/exports/firmware-zip", json={"project": "generated", "mcu": "ESP32-WROOM-32"})
    assert response.status_code == 200, response.text
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        source = archive.read("src/main.cpp").decode()
        assert "int main" in source
        assert "void setup(void)" in source
        assert "void loop(void)" in source
        assert "Trinity firmware skeleton" in source
        assert archive.read("BUILD_NOTES.md")
        config = archive.read("platformio.ini").decode()
        assert "platform =" in config
        assert "board =" in config


def test_step_export_returns_unavailable_without_cad_kernel(monkeypatch) -> None:
    import src.api.routes as routes

    monkeypatch.setattr(routes, "kernel_info", lambda: {"available": False, "reason": "no cadquery"})
    with TestClient(app) as client:
        response = client.post("/api/exports/step", json={"type": "quadcopter_frame", "parameters": {}})
    assert response.status_code == 503
    text = response.text
    assert "unavailable without CAD kernel" in text


class _FakeCADBase:
    name = "cad"
    version = "test"
    capabilities = ("export",)

    def describe(self) -> dict[str, object]:
        return {
            "name": self.name,
            "version": self.version,
            "capabilities": list(self.capabilities),
        }


def test_step_export_real_when_kernel_available(monkeypatch) -> None:
    import src.api.routes as routes

    if not routes.kernel_info().get("available"):
        # No-kernel environment is covered above; synthetic route test can inject.
        class FakeCAD(_FakeCADBase):
            def execute_export(self, params):
                from src.engines.base import EngineResult
                from pathlib import Path
                import tempfile

                scratch = params.get("scratch_dir")
                work = Path(scratch) if scratch else Path(tempfile.mkdtemp(prefix="g18_step_"))
                work.mkdir(parents=True, exist_ok=True)
                step = work / "part.step"
                step.write_text("ISO-10303-21;\nEND-ISO-10303-21;\n", encoding="utf-8")
                return EngineResult(success=True, engine="cad", operation="export", pending_artifacts=[(str(step), "step")])

        monkeypatch.setattr(routes, "kernel_info", lambda: {"available": True})
        monkeypatch.setattr("src.engines.cad.engine.CADEngine", FakeCAD)
    with TestClient(app) as client:
        response = client.post("/api/exports/step", json={"type": "quadcopter_frame", "parameters": {}})
    assert response.status_code == 200, response.text
    assert response.content
    assert response.headers["content-type"].startswith("model/step")


def test_step_export_refuses_path_outside_scratch_dir(monkeypatch, tmp_path) -> None:
    import src.api.routes as routes
    from src.engines.base import EngineResult

    outside_dir = tmp_path / "protected_outside"
    outside_dir.mkdir()
    outside_step = outside_dir / "escape.step"
    outside_step.write_text("ISO-10303-21;\nEND-ISO-10303-21;\n", encoding="utf-8")
    keep_sentinel = outside_dir / "keep.txt"
    keep_sentinel.write_text("do-not-delete", encoding="utf-8")

    class EscapingCAD(_FakeCADBase):
        def execute_export(self, _params):
            return EngineResult(
                success=True,
                engine="cad",
                operation="export",
                pending_artifacts=[(str(outside_step), "step")],
            )

    monkeypatch.setattr(routes, "kernel_info", lambda: {"available": True})
    monkeypatch.setattr("src.engines.cad.engine.CADEngine", EscapingCAD)
    with TestClient(app) as client:
        response = client.post(
            "/api/exports/step",
            json={"type": "quadcopter_frame", "parameters": {}},
        )
    assert response.status_code == 500
    assert "outside" in response.text.lower()
    assert outside_dir.is_dir()
    assert keep_sentinel.is_file()
    assert outside_step.is_file()

"""Parsing stored STEP/STL attachments with the real CAD kernel.

The parser reports measured bounding boxes, sizes and solid/shell/face counts
for valid files, refuses corrupt/empty/unsupported input with a clear
RequestValidationError, and refuses CAPABILITY honestly when OpenCascade (OCP)
is not installed. It never fabricates geometry facts.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from src.artifacts.manager import artifact_manager
from src.core.errors import CapabilityUnavailableError, RequestValidationError
from src.engines.cad.engine import CADEngine
from src.engines.cad.primitives import box, write_binary_stl
from src.engines.cad.step import kernel_available, write_step

needs_kernel = pytest.mark.skipif(
    not kernel_available(), reason="needs OpenCascade (pip install cadquery)"
)


def _box_mesh():
    return box((0.0, 0.0, 0.0), (10.0, 20.0, 30.0))


def _write_valid(path: Path, suffix: str) -> None:
    mesh = _box_mesh()
    if suffix in ("step", "stp"):
        write_step(mesh, path)
    else:
        write_binary_stl(mesh, str(path))


@needs_kernel
@pytest.mark.parametrize("extension", ["step", "stp", "stl"])
def test_parse_valid_cad_returns_measured_geometry(tmp_path, extension):
    path = tmp_path / f"box.{extension}"
    _write_valid(path, extension)

    result = CADEngine().execute("parse", {"path": str(path)})

    assert result.success is True
    assert result.engine == "cad"
    assert result.operation == "parse"
    data = result.result
    expected_format = "stl" if extension == "stl" else "step"
    assert data["format"] == expected_format
    assert data["extension"] == extension
    assert data["path"] == str(path)
    assert data["artifact_id"] == ""
    assert data["size_bytes"] == path.stat().st_size
    assert data["size_mm"]["x"] == pytest.approx(10.0)
    assert data["size_mm"]["y"] == pytest.approx(20.0)
    assert data["size_mm"]["z"] == pytest.approx(30.0)
    assert data["bounding_box_mm"]["min"] == pytest.approx([-5.0, -10.0, -15.0])
    assert data["bounding_box_mm"]["max"] == pytest.approx([5.0, 10.0, 15.0])
    assert data["face_count"] == 12
    assert data["kernel"].startswith("opencascade")
    if expected_format == "step":
        assert data["solid_count"] == 1
        assert data["shell_count"] == 1
        assert "triangle_count" not in data
    else:
        assert data["solid_count"] == 0
        assert data["shell_count"] == 0
        assert data["triangle_count"] == 12


@needs_kernel
def test_parse_cad_accepts_artifact_id(tmp_path):
    path = tmp_path / "box.step"
    _write_valid(path, "step")
    ref = artifact_manager.store_file(
        path, artifact_type="upload"
    )

    result = CADEngine().execute("parse", {"artifact_id": ref.artifact_id})

    assert result.success is True
    assert result.result["artifact_id"] == ref.artifact_id
    assert result.result["size_mm"] == pytest.approx(
        {"x": 10.0, "y": 20.0, "z": 30.0}
    )


@needs_kernel
@pytest.mark.parametrize(
    ("extension", "payload", "expected_text"),
    [
        ("step", b"this is not a STEP file", "STEP"),
        ("stl", b"this is not an STL mesh", "STL"),
    ],
)
def test_parse_corrupt_cad_file_reports_clear_error(
    tmp_path, extension, payload, expected_text
):
    path = tmp_path / f"bad.{extension}"
    path.write_bytes(payload)

    with pytest.raises(RequestValidationError) as excinfo:
        CADEngine().execute("parse", {"path": str(path)})

    assert expected_text in excinfo.value.message
    assert "Failed to read" in excinfo.value.message


@pytest.mark.parametrize("extension", ["step", "stl"])
def test_parse_empty_cad_file_reports_clear_error(tmp_path, extension):
    path = tmp_path / f"empty.{extension}"
    path.write_bytes(b"")

    with pytest.raises(RequestValidationError) as excinfo:
        CADEngine().execute("parse", {"path": str(path)})

    assert "empty" in excinfo.value.message.lower()
    assert excinfo.value.details["format"] == (
        "stl" if extension == "stl" else "step"
    )


def test_parse_unsupported_cad_suffix_reports_supported_list(tmp_path):
    path = tmp_path / "bracket.iges"
    path.write_text("IGES placeholder", encoding="utf-8")

    with pytest.raises(RequestValidationError) as excinfo:
        CADEngine().execute("parse", {"path": str(path)})

    assert "Unsupported CAD file format" in excinfo.value.message
    assert excinfo.value.details["supported"] == ["step", "stp", "stl"]


def test_parse_missing_input_and_unknown_artifact_are_rejected(tmp_path):
    with pytest.raises(RequestValidationError, match="path.*artifact_id"):
        CADEngine().execute("parse", {})

    with pytest.raises(RequestValidationError, match="No artifact"):
        CADEngine().execute("parse", {"artifact_id": "not-a-real-artifact"})

    missing = tmp_path / "missing.step"
    with pytest.raises(RequestValidationError, match="does not exist"):
        CADEngine().execute("parse", {"path": str(missing)})


@pytest.mark.parametrize("extension", ["step", "stl"])
def test_parse_cad_without_kernel_refuses_honestly(tmp_path, monkeypatch, extension):
    path = tmp_path / f"box.{extension}"
    path.write_bytes(b"placeholder bytes; kernel is gated before parsing")
    monkeypatch.setattr(
        "src.engines.cad.step.kernel_info",
        lambda: {"available": False, "reason": "CAD_KERNEL_UNAVAILABLE: probe missing"},
    )

    with pytest.raises(CapabilityUnavailableError) as excinfo:
        CADEngine().execute("parse", {"path": str(path)})

    assert "CAD_KERNEL_UNAVAILABLE" in excinfo.value.message
    assert excinfo.value.details["code"] == "CAD_KERNEL_UNAVAILABLE"
    assert excinfo.value.details["format"] == extension
    assert excinfo.value.details["operation"] == "parse"

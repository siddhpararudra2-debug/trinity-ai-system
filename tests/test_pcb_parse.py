"""Parsing stored KiCad PCB, Gerber layer and Excellon drill attachments.

Covers: measured board facts for a KiCad board (outline, components, nets),
layer mapping and coordinate extents for each supported Gerber extension,
Excellon tool/hole facts, corrupt/empty/unsupported input errors, and the
Python-engine path with no native binary required.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from src.artifacts.manager import artifact_manager
from src.core.errors import RequestValidationError
from src.engines.pcb import PcbEngine
from src.engines.pcb.parse import GERBER_LAYER_MAP

FIXTURES = Path(__file__).parent / "gerber-fixtures" / "out"

KICAD_BOARD = """(kicad_pcb (version 20240108) (generator pcbnew)
  (general (thickness 1.6))
  (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))
  (net 0 "")
  (net 1 "GND")
  (net 2 "VCC")
  (footprint "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm" (layer "F.Cu")
    (at 25 20)
    (property "Reference" "U1")
    (property "Value" "ESP32")
    (pad "1" smd rect (at -1 -2) (size 1 1) (layers "F.Cu") (net 1 "GND"))
    (pad "2" smd rect (at -1 -1) (size 1 1) (layers "F.Cu") (net 2 "VCC"))
  )
  (footprint "Package_TO_SOT:TO-220" (layer "F.Cu")
    (at 10 10 90)
    (fp_text reference "U2" (at 0 0))
    (fp_text value "7805" (at 0 0))
    (pad "1" thru_hole circle (at 0 0) (size 1 1) (drill 0.8) (layers "*.Cu") (net 2 "VCC"))
  )
  (gr_rect (start 0 0) (end 40 30) (stroke (width 0.05) (type default)) (fill none) (layer "Edge.Cuts"))
)
"""


def _kicad_file(tmp_path: Path) -> Path:
    path = tmp_path / "board.kicad_pcb"
    path.write_text(KICAD_BOARD, encoding="utf-8")
    return path


def test_parse_valid_kicad_pcb_reports_outline_components_and_nets(tmp_path) -> None:
    path = _kicad_file(tmp_path)

    result = PcbEngine().execute("parse", {"path": str(path)})

    assert result.success is True
    assert result.engine == "pcb"
    assert result.operation == "parse"
    data = result.result
    assert data["format"] == "kicad_pcb"
    assert data["path"] == str(path)
    assert data["artifact_id"] == ""
    assert data["size_bytes"] == path.stat().st_size
    assert data["width_mm"] == pytest.approx(40.0)
    assert data["height_mm"] == pytest.approx(30.0)
    assert data["thickness_mm"] == pytest.approx(1.6)
    assert data["board"] == pytest.approx(
        {"width_mm": 40.0, "height_mm": 30.0, "thickness_mm": 1.6}
    )
    assert data["outline"]["min_x_mm"] == pytest.approx(0.0)
    assert data["outline"]["max_y_mm"] == pytest.approx(30.0)
    assert data["layers"] == ["F.Cu", "B.Cu", "Edge.Cuts"]
    assert data["component_count"] == 2
    u1, u2 = data["components"]
    assert u1["ref"] == "U1"
    assert u1["value"] == "ESP32"
    assert u1["part"] == "ESP32"
    assert u1["footprint"] == "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"
    assert u1["footprint_library"] == "Package_SO"
    assert u1["footprint_name"] == "SOIC-8_3.9x4.9mm_P1.27mm"
    assert u1["x_mm"] == pytest.approx(25.0)
    assert u1["y_mm"] == pytest.approx(20.0)
    assert u1["rotation_deg"] == pytest.approx(0.0)
    assert u1["nets"] == ["GND", "VCC"]
    assert u2["ref"] == "U2"
    assert u2["value"] == "7805"
    assert u2["rotation_deg"] == pytest.approx(90.0)
    assert u2["nets"] == ["VCC"]
    assert data["net_count"] == 2
    assert data["net_names"] == ["GND", "VCC"]
    assert data["nets"] == [
        {"id": 1, "name": "GND"},
        {"id": 2, "name": "VCC"},
    ]


def test_parse_kicad_pcb_accepts_curve_and_arc_outline_primitives(tmp_path) -> None:
    board = KICAD_BOARD.replace(
        '(gr_rect (start 0 0) (end 40 30) (stroke (width 0.05) (type default)) (fill none) (layer "Edge.Cuts"))',
        '(gr_line (start 0 0) (end 40 0) (layer "Edge.Cuts"))\n'
        '  (gr_arc (start 40 20) (mid 37.071068 27.071068) (end 30 30) '
        '(stroke (width 0.05) (type default)) (layer "Edge.Cuts"))\n'
        '  (gr_poly (pts (xy 0 30) (xy 0 10)) (layer "Edge.Cuts"))\n'
        '  (gr_circle (center 20 15) (end 25 15) (layer "Edge.Cuts"))',
    )
    path = tmp_path / "curves.kicad_pcb"
    path.write_text(board, encoding="utf-8")

    data = PcbEngine().execute("parse", {"path": str(path)}).result

    # The circle reaches x=25; the diagonal arc reaches y≈30 and x=40.
    assert data["outline"]["min_x_mm"] == pytest.approx(0.0)
    assert data["outline"]["min_y_mm"] == pytest.approx(0.0)
    assert data["outline"]["max_x_mm"] == pytest.approx(40.0)
    assert data["outline"]["max_y_mm"] == pytest.approx(30.0)
    assert data["width_mm"] == pytest.approx(40.0)
    assert data["height_mm"] == pytest.approx(30.0)


def test_parse_kicad_pcb_accepts_artifact_id(tmp_path) -> None:
    path = _kicad_file(tmp_path)
    ref = artifact_manager.store_file(path, artifact_type="upload")

    data = PcbEngine().execute("parse", {"artifact_id": ref.artifact_id}).result

    assert data["artifact_id"] == ref.artifact_id
    assert data["width_mm"] == pytest.approx(40.0)
    assert data["component_count"] == 2


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("(kicad_pcb (general", "unbalanced"),
        ("not-a-board", "single S-expression"),
        ("(pcb (layers))", "root must be"),
        ("(kicad_pcb)", "no Edge.Cuts"),
        (
            '(kicad_pcb (footprint "A:B" (at 0 0) (property "Value" "x") '
            '(property "Reference" "")) '
            '(gr_rect (start 0 0) (end 10 10) (layer "Edge.Cuts")))',
            "has no reference",
        ),
        (
            '(kicad_pcb (general (thickness 1.6)) (layers (0 "F.Cu" signal)))',
            "no Edge.Cuts",
        ),
        (
            '(kicad_pcb (footprint "A:B" (property "Reference" "U1")) '
            '(gr_rect (start 0 0) (end 10 10) (layer "Edge.Cuts")))',
            "has no position",
        ),
        (
            '(kicad_pcb (footprint "A:B" (at 0 0) (property "Reference" "U1")) '
            '(gr_line (start 0 0) (end 0 10) (layer "Edge.Cuts")))',
            "non-positive size",
        ),
        (
            '(kicad_pcb (footprint "A:B" (at 0 0) (property "Reference" "U1")) '
            '(gr_rect (start 0 0) (end 10 abc) (layer "Edge.Cuts")))',
            "not a number",
        ),
        (
            '(kicad_pcb (gr_drill (layer "Edge.Cuts")))',
            "unsupported Edge.Cuts primitive",
        ),
        (
            '(kicad_pcb (gr_poly (pts (xy 0 0)) (layer "Edge.Cuts")))',
            "non-positive size",
        ),
    ],
)
def test_parse_corrupt_kicad_pcb_reports_clear_error(tmp_path, text, expected) -> None:
    path = tmp_path / "bad.kicad_pcb"
    path.write_text(text, encoding="utf-8")

    with pytest.raises(RequestValidationError) as excinfo:
        PcbEngine().execute("parse", {"path": str(path)})

    assert "Failed to parse KiCad PCB" in excinfo.value.message
    assert expected in excinfo.value.message


def test_parse_kicad_pcb_rejects_non_utf8(tmp_path) -> None:
    path = tmp_path / "binary.kicad_pcb"
    path.write_bytes(b"\xff\xfe\x00\x01")

    with pytest.raises(RequestValidationError, match="not valid UTF-8"):
        PcbEngine().execute("parse", {"path": str(path)})


@pytest.mark.parametrize(
    ("extension", "expected_layer", "expected_width", "expected_height"),
    [
        ("gtl", "F.Cu", 11.6, 3.0),
        ("gbl", "B.Cu", 0.0, 1.6),
        ("gts", "F.Mask", 11.6, 0.0),
        ("gbs", "B.Mask", 0.0, 1.6),
        ("gto", "F.SilkS", 10.38, 0.8),
        ("gko", "Edge.Cuts", 40.0, 30.0),
    ],
)
def test_parse_valid_gerber_layers_from_real_fixtures(
    tmp_path, extension, expected_layer, expected_width, expected_height
) -> None:
    assert GERBER_LAYER_MAP[extension] == expected_layer
    source = next(
        (FIXTURES / "a_2layer").glob(f"*.{extension}"),
        None,
    )
    if source is None:
        pytest.skip("generated Gerber fixtures missing")
    path = tmp_path / f"layer.{extension}"
    shutil.copyfile(source, path)

    result = PcbEngine().execute("parse", {"path": str(path)})

    assert result.success is True
    data = result.result
    assert data["format"] == "gerber"
    assert data["extension"] == extension
    assert data["layer"] == expected_layer
    assert data["units"] == "mm"
    assert data["coordinate_format"]["zero_suppression"] == "L"
    assert data["coordinate_format"]["notation"] == "absolute"
    assert data["width_mm"] == pytest.approx(expected_width)
    assert data["height_mm"] == pytest.approx(expected_height)
    assert data["coordinate_count"] >= 2
    box = data["bounding_box_mm"]
    assert box["max_x"] - box["min_x"] == pytest.approx(expected_width)
    assert box["max_y"] - box["min_y"] == pytest.approx(expected_height)


def test_parse_gerber_inch_units_and_trailing_zero_suppression(tmp_path) -> None:
    path = tmp_path / "copper.gtl"
    path.write_text(
        "%FSLAX24Y24*%\n"
        "%MOIN*%\n"
        "%ADD10C,0.01*%\n"
        "D10*\n"
        "X0Y0D02*\n"
        "X10000Y5000D01*\n"
        "M02*\n",
        encoding="utf-8",
    )

    data = PcbEngine().execute("parse", {"path": str(path)}).result

    assert data["layer"] == "F.Cu"
    assert data["units"] == "inch"
    assert data["width_mm"] == pytest.approx(1.0 * 25.4)
    assert data["height_mm"] == pytest.approx(0.5 * 25.4)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("garbage without commands", "missing %FS"),
        ("%FSLAX46Y46*%\nX0Y0D02*", "missing %MO"),
        ("%MOMM*%\nX0Y0D02*", "missing %FS"),
        ("%FSLAX46*%\n%MOMM*%\nX0Y0D02*", "invalid %FS"),
        ("%FSLIX46Y46*%\n%MOMM*%\nX0Y0D02*", "incremental coordinates"),
        ("%FSLAX46Y46*%\n%MOXX*%\nX0Y0D02*", "invalid %MO"),
        ("%FSLAX46Y46*%\n%MOMM*%\nG04 only a comment*", "no coordinate geometry"),
        ("%FSLAX46Y46*%\n%MOMM*%\nY100D02*", "omitted an axis"),
        ("%FSLAX46Y46*%\n%MOMM*%\nX0Y0D02*%unterminated", "unbalanced %"),
    ],
)
def test_parse_corrupt_gerber_reports_clear_error(tmp_path, text, expected) -> None:
    path = tmp_path / "bad.gtl"
    path.write_text(text, encoding="utf-8")

    with pytest.raises(RequestValidationError) as excinfo:
        PcbEngine().execute("parse", {"path": str(path)})

    assert "Failed to parse Gerber file" in excinfo.value.message
    assert expected in excinfo.value.message


def test_parse_valid_excellon_drill_from_real_fixture(tmp_path) -> None:
    source = FIXTURES / "b_drills" / "fixture_b_drills-PTH.drl"
    if not source.is_file():
        pytest.skip("generated drill fixture missing")
    path = tmp_path / "holes.drl"
    shutil.copyfile(source, path)

    result = PcbEngine().execute("parse", {"path": str(path)})

    assert result.success is True
    data = result.result
    assert data["format"] == "drill"
    assert data["layer"] == "drill"
    assert data["extension"] == "drl"
    assert data["units"] == "mm"
    assert data["hole_count"] == 6
    assert data["tool_count"] == 2
    assert data["tools"] == [
        {"tool": "T1", "diameter_mm": pytest.approx(0.4)},
        {"tool": "T2", "diameter_mm": pytest.approx(0.9)},
    ]
    assert data["bounding_box_mm"] == pytest.approx(
        {"min_x": 8.73, "min_y": 10.0, "max_x": 27.0, "max_y": 22.0}
    )
    assert data["width_mm"] == pytest.approx(18.27)
    assert data["height_mm"] == pytest.approx(12.0)


def test_parse_excellon_inch_coordinates_convert_to_mm(tmp_path) -> None:
    path = tmp_path / "holes.drl"
    path.write_text(
        "M48\n"
        "INCH,TZ\n"
        "T1C0.0400\n"
        "%\n"
        "G90\n"
        "T1\n"
        "X010000Y020000\n"
        "X030000Y040000\n"
        "T0\n"
        "M30\n",
        encoding="utf-8",
    )

    data = PcbEngine().execute("parse", {"path": str(path)}).result

    assert data["units"] == "inch"
    assert data["tools"] == [{"tool": "T1", "diameter_mm": pytest.approx(1.016)}]
    assert data["width_mm"] == pytest.approx(2.0 * 25.4)
    assert data["height_mm"] == pytest.approx(2.0 * 25.4)


def test_parse_corrupt_excellon_reports_clear_error(tmp_path) -> None:
    path = tmp_path / "bad.drl"
    path.write_text("M48\nT1C0.4\nX1000Y1000\nM30\n", encoding="utf-8")
    with pytest.raises(RequestValidationError, match="before a METRIC/INCH"):
        PcbEngine().execute("parse", {"path": str(path)})

    path.write_text("M48\nMETRIC,TZ\nT1C0.4\n%\nT1\nM30\n", encoding="utf-8")
    with pytest.raises(RequestValidationError, match="no coordinate geometry"):
        PcbEngine().execute("parse", {"path": str(path)})

    path.write_text("garbage\n", encoding="utf-8")
    with pytest.raises(RequestValidationError, match="missing METRIC/INCH"):
        PcbEngine().execute("parse", {"path": str(path)})


@pytest.mark.parametrize("extension", ["kicad_pcb", "gtl", "drl"])
def test_parse_empty_pcb_file_reports_clear_error(tmp_path, extension) -> None:
    path = tmp_path / f"empty.{extension}"
    path.write_bytes(b"")

    with pytest.raises(RequestValidationError) as excinfo:
        PcbEngine().execute("parse", {"path": str(path)})

    assert "empty" in excinfo.value.message.lower()


def test_parse_unsupported_pcb_suffix_reports_supported_list(tmp_path) -> None:
    path = tmp_path / "board.brd"
    path.write_text("not supported", encoding="utf-8")

    with pytest.raises(RequestValidationError) as excinfo:
        PcbEngine().execute("parse", {"path": str(path)})

    assert "Unsupported PCB file format" in excinfo.value.message
    assert "kicad_pcb" in excinfo.value.details["supported"]
    assert "gtl" in excinfo.value.details["supported"]
    assert "drl" in excinfo.value.details["supported"]


def test_parse_missing_input_and_unknown_artifact_are_rejected(tmp_path) -> None:
    with pytest.raises(RequestValidationError, match="path.*artifact_id"):
        PcbEngine().execute("parse", {})

    with pytest.raises(RequestValidationError, match="No artifact"):
        PcbEngine().execute("parse", {"artifact_id": "not-a-real-artifact"})

    missing = tmp_path / "missing.kicad_pcb"
    with pytest.raises(RequestValidationError, match="does not exist"):
        PcbEngine().execute("parse", {"path": str(missing)})


def test_parse_pcb_is_pure_python_without_native_binary(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("TRINITY_NATIVE_EXEC", raising=False)
    path = _kicad_file(tmp_path)

    result = PcbEngine().execute("parse", {"path": str(path)})

    assert result.result["width_mm"] == pytest.approx(40.0)
    # No native binary or export path is touched by parse.
    assert "export" not in PcbEngine().capabilities

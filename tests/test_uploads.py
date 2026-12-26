"""Image intake: POST /api/uploads and the artifact_id the vision engine takes.

The point of these is that an upload behaves like any other artifact —
checksummed, tracked, retrievable — and that the things which should be
refused are refused at the edge with a usable message instead of becoming
a confusing failure deep inside the native process.
"""

from __future__ import annotations

import pytest

import src.core.config as config_module
from tests.pnggen import png_bytes as _png_bytes


def test_upload_returns_a_checksummed_artifact(test_client):
    response = test_client.post(
        "/api/uploads", files={"file": ("board.png", _png_bytes(), "image/png")}
    )
    assert response.status_code == 200, response.text
    ref = response.json()

    assert ref["type"] == "upload"
    assert ref["size_bytes"] == len(_png_bytes())
    assert len(ref["checksum"]) == 64
    assert ref["artifact_id"]

    # The stored file must actually be readable back through the artifact route.
    download = test_client.get(f"/api/artifacts/{ref['artifact_id']}")
    assert download.status_code == 200
    assert download.content.startswith(b"\x89PNG")


def test_upload_rejects_a_non_image_extension(test_client):
    response = test_client.post(
        "/api/uploads", files={"file": ("payload.exe", b"MZ\x90", "application/octet-stream")}
    )
    assert response.status_code == 422
    error = response.json()["errors"][0]
    assert error["code"] == "request_validation_error"
    assert "png" in error["details"]["supported"]


def test_upload_rejects_an_empty_file(test_client):
    response = test_client.post("/api/uploads", files={"file": ("empty.png", b"", "image/png")})
    assert response.status_code == 422
    assert "empty" in response.json()["errors"][0]["message"].lower()


def test_upload_rejects_a_file_over_the_limit(test_client):
    oversized = b"\x89PNG\r\n\x1a\n" + b"\x00" * (config_module.settings.max_upload_bytes + 1024)
    response = test_client.post(
        "/api/uploads", files={"file": ("huge.png", oversized, "image/png")}
    )
    assert response.status_code == 422
    assert "limit" in response.json()["errors"][0]["message"].lower()


def test_upload_does_not_trust_the_client_filename(test_client, tmp_storage):
    """A traversal attempt must not escape artifact storage.

    Stronger than merely surviving: the client filename is discarded
    entirely and the stored name is generated server-side, so there is no
    path for a crafted name to influence at all.
    """
    response = test_client.post(
        "/api/uploads",
        files={"file": ("../../escape.png", _png_bytes(), "image/png")},
    )
    assert response.status_code == 200, response.text
    stored = response.json()["path"]
    assert ".." not in stored
    assert "escape" not in stored
    assert stored.endswith("upload.png")
    assert str(tmp_storage / "artifacts") in stored


def test_upload_route_is_documented(test_client):
    spec = test_client.get("/openapi.json").json()
    assert "post" in spec["paths"].get("/api/uploads", {})


ATTACHMENT_EXTENSIONS = [
    "docx",
    "pptx",
    "md",
    "markdown",
    "txt",
    "pdf",
    "png",
    "jpg",
    "jpeg",
    "step",
    "stp",
    "iges",
    "igs",
    "stl",
    "dwg",
    "dxf",
    "3mf",
    "obj",
    "f3d",
    "scad",
    "3dm",
    "3ds",
    "sldprt",
    "sldasm",
    "kicad_pcb",
    "kicad_sch",
    "kicad_mod",
    "brd",
    "sch",
    "pcb",
    "pcbdoc",
    "schdoc",
    "gbr",
    "ger",
    "gtl",
    "gbl",
    "gts",
    "gbs",
    "gto",
    "gko",
    "drl",
    "ipc2581",
]


@pytest.mark.parametrize("extension", ATTACHMENT_EXTENSIONS)
def test_attachment_accepts_every_extension_the_chat_ui_offers(test_client, extension):
    response = test_client.post(
        "/api/uploads/attachments",
        files={"file": (f"design.{extension}", b"attachment-bytes", "application/octet-stream")},
    )
    assert response.status_code == 200, response.text
    ref = response.json()
    assert ref["type"] == "upload"
    assert ref["size_bytes"] == len(b"attachment-bytes")
    assert len(ref["checksum"]) == 64


def test_attachment_rejects_an_unknown_extension(test_client):
    response = test_client.post(
        "/api/uploads/attachments",
        files={"file": ("payload.exe", b"MZ\x90", "application/octet-stream")},
    )
    assert response.status_code == 422
    error = response.json()["errors"][0]
    assert error["code"] == "request_validation_error"
    assert "step" in error["details"]["supported"]


def test_attachment_rejects_an_empty_file(test_client):
    response = test_client.post(
        "/api/uploads/attachments", files={"file": ("empty.step", b"", "application/octet-stream")}
    )
    assert response.status_code == 422
    assert "empty" in response.json()["errors"][0]["message"].lower()


def test_attachment_rejects_a_file_over_the_limit(test_client):
    oversized = b"x" * (config_module.settings.max_upload_bytes + 1024)
    response = test_client.post(
        "/api/uploads/attachments",
        files={"file": ("huge.step", oversized, "application/octet-stream")},
    )
    assert response.status_code == 422
    assert "limit" in response.json()["errors"][0]["message"].lower()


def test_attachment_route_is_documented(test_client):
    spec = test_client.get("/openapi.json").json()
    assert "post" in spec["paths"].get("/api/uploads/attachments", {})
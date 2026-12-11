"""G13: promote, tags, corrections, review CLI, current timestamps."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from src.engines.crosscheck import library
from src.engines.crosscheck.fixtures import _record
from src.main import app

REPO_ROOT = Path(__file__).resolve().parents[1]


def _point_library(monkeypatch, tmp_path: Path) -> tuple[Path, Path]:
    library_root = tmp_path / "library"
    candidates_root = tmp_path / "candidates"
    library_root.mkdir()
    candidates_root.mkdir()
    monkeypatch.setattr(library, "LIBRARY_ROOT", library_root)
    monkeypatch.setattr(library, "CANDIDATES_ROOT", candidates_root)
    return library_root, candidates_root


def test_every_committed_library_meta_has_tags_and_matching_can_score() -> None:
    root = REPO_ROOT / "data" / "reference" / "library"
    entries = [p for p in root.iterdir() if p.is_dir() and (p / "record.json").exists()]
    assert entries
    for entry in entries:
        meta_path = entry / "meta.json"
        assert meta_path.exists(), entry
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        tags = meta.get("tags")
        assert isinstance(tags, list) and tags, entry
        assert all(isinstance(tag, str) and tag.strip() for tag in tags), entry
        assert library.matching(entry.name, [str(tags[0]).lower()]) > 0.0, entry
    assert library.matching_names(["esp32"], limit=100)


def test_correction_write_route_storage_and_next_match(monkeypatch, tmp_path: Path) -> None:
    library_root, _ = _point_library(monkeypatch, tmp_path)
    design_id = "corrected"
    record = _record(design_id)
    target = library_root / design_id
    target.mkdir()
    (target / "record.json").write_text(json.dumps(record.to_dict()), encoding="utf-8")
    (target / "meta.json").write_text(json.dumps({"design_id": design_id, "tags": ["original"]}), encoding="utf-8")

    assert library.matching_names(["field-corrected"]) == []
    with TestClient(app) as client:
        response = client.post(
            f"/api/reference/corrections/{design_id}",
            json={"tags": ["field-corrected"], "reason": "curator correction", "corrected_by": "tester"},
        )
    assert response.status_code == 200, response.text
    assert library.matching_names(["field-corrected"]) == [design_id]
    assert library.matching(design_id, ["original"]) == 0.0

    saved_meta = json.loads((target / "meta.json").read_text(encoding="utf-8"))
    assert saved_meta["tags"] == ["original"]  # original retained for audit
    assert saved_meta["corrected_tags"] == ["field-corrected"]
    assert saved_meta["user_corrections"][-1]["reason"] == "curator correction"


def test_promote_route_calls_qualify_and_rejects_failing_design(monkeypatch, tmp_path: Path) -> None:
    library_root, candidates_root = _point_library(monkeypatch, tmp_path)
    design_id = "failing"
    failing = _record(design_id)
    failing.record_id = design_id
    failing.holes = None
    candidate = candidates_root / design_id
    candidate.mkdir()
    (candidate / "record.json").write_text(json.dumps(failing.to_dict()), encoding="utf-8")
    (candidate / "meta.json").write_text(json.dumps({"tags": ["x"], "proposed_on": "2026-01-01T00:00:00Z"}), encoding="utf-8")

    called = {"qualify": False}
    real_qualify = library.qualify

    def tracking_qualify(candidate_id: str) -> bool:
        called["qualify"] = True
        return real_qualify(candidate_id)

    monkeypatch.setattr(library, "qualify", tracking_qualify)
    with TestClient(app) as client:
        response = client.post(f"/api/reference/promote/{design_id}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert called["qualify"] is True
    assert body["promoted"] is False
    assert not (library_root / design_id / "record.json").exists()


def test_review_cli_uses_qualify_and_real_directory_layout(monkeypatch, tmp_path: Path, capsys) -> None:
    library_root, candidates_root = _point_library(monkeypatch, tmp_path)
    candidate_id = "cand-good"
    record = _record(candidate_id)
    record.record_id = candidate_id
    candidate = candidates_root / candidate_id
    candidate.mkdir()
    (candidate / "record.json").write_text(json.dumps(record.to_dict()), encoding="utf-8")
    (candidate / "meta.json").write_text(json.dumps({"tags": ["cli"], "proposed_on": "2026-01-01T00:00:00Z"}), encoding="utf-8")

    import tools.reference.review as review

    argv = ["review", "list-candidates", "--path", str(candidates_root)]
    monkeypatch.setattr("sys.argv", argv)
    review.main()
    out = capsys.readouterr().out
    assert candidate_id in out
    assert ".json" not in out

    # Promote uses candidate directory records, not `<id>.json`, and calls qualify().
    called = {"qualify": False}
    real_qualify = library.qualify

    def tracking_qualify(candidate_id: str) -> bool:
        called["qualify"] = True
        return real_qualify(candidate_id)

    monkeypatch.setattr(library, "qualify", tracking_qualify)
    monkeypatch.setattr("sys.argv", ["review", "promote", candidate_id, "--path", str(tmp_path)])
    review.main()
    out = capsys.readouterr().out
    assert called["qualify"] is True
    assert (library_root / candidate_id / "record.json").exists(), out
    assert f"Promoted {candidate_id}" in out


def test_no_hardcoded_2024_dates_remain() -> None:
    source = (REPO_ROOT / "src" / "api" / "routes.py").read_text(encoding="utf-8")
    assert "2024-01-01T00:00:00Z" not in source
    cli = (REPO_ROOT / "tools" / "reference" / "review.py").read_text(encoding="utf-8")
    assert "2024" not in cli

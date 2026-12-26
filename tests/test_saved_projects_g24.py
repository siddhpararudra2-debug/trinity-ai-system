"""G24: saved projects + snapshots + restore + artifact catalog."""

from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
COMPONENT = REPO / "frontend" / "components" / "trinity" / "SavedProjects.tsx"
PROJECTS_PAGE = REPO / "frontend" / "app" / "projects" / "page.tsx"
PROJECTS_CLIENT = REPO / "frontend" / "app" / "projects" / "ProjectsClient.tsx"


def test_projects_page_has_saved_projects_snapshots_restore_and_artifacts() -> None:
    source = COMPONENT.read_text(encoding="utf-8")
    for token in (
        "Saved projects",
        "projects",
        "created_at",
        "updated_at",
        "app_version",
        "error",
        "SNAPSHOTS",
        "snapshot_id",
        "taken_at",
        "reason",
        "RESTORE",
        "snapshots/${snapshotId}/restore",
        "/snapshots",
        "Artifact catalog",
        "artifact_id",
        "type",
        "size_bytes",
        "checksum",
        "job_id",
        "created_at",
        "DOWNLOAD",
        "getArtifactUrl",
    ):
        assert token in source, token
    page = PROJECTS_PAGE.read_text(encoding="utf-8")
    assert "<ProjectsClient />" in page
    client = PROJECTS_CLIENT.read_text(encoding="utf-8")
    assert "<SavedProjects />" in client


def test_artifact_manager_list_all_returns_catalog_metadata(monkeypatch) -> None:
    import sqlite3
    from contextlib import contextmanager
    import src.artifacts.manager as artifact_module
    from src.artifacts.manager import artifact_manager

    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute(
        """CREATE TABLE artifacts (
            artifact_id TEXT, job_id TEXT, type TEXT, path TEXT,
            size_bytes INTEGER, checksum TEXT, created_at TEXT
        )"""
    )
    connection.execute(
        "INSERT INTO artifacts VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("a1", "j1", "stl", "/tmp/a.stl", 12, "checksum", "2026-12-11T00:00:00Z"),
    )

    @contextmanager
    def fake_connection():
        yield connection

    monkeypatch.setattr(artifact_module, "get_connection", fake_connection)
    rows = artifact_manager.list_all(limit=10)
    assert rows == [
        {
            "artifact_id": "a1",
            "job_id": "j1",
            "type": "stl",
            "path": "/tmp/a.stl",
            "size_bytes": 12,
            "checksum": "checksum",
            "created_at": "2026-12-11T00:00:00Z",
        }
    ]
    routes = Path("src/api/routes.py").read_text(encoding="utf-8")
    assert '@router.get("/artifacts", response_model=list[dict[str, Any]]' in routes
    assert "artifact_manager.list_all" in routes

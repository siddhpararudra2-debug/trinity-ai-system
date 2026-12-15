"""Static UI serving: chat UI at "/" and the Next.js export at "/app".

The bundle serves both from the API process so the shipped application is a
single Python process. The routes are registered at import time from the
environment, so each case needs a fresh module — importlib.reload(src.main)
with the env set (or unset) first.
"""

import importlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import src.main


@pytest.fixture
def ui_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """An out/ directory with an index.html and a chat.html next-page."""
    out = tmp_path / "out"
    (out / "_next").mkdir(parents=True)
    (out / "index.html").write_text("<html><body>INDEX</body></html>")
    (out / "chat.html").write_text("<html><body>CHAT</body></html>")
    (out / "_next" / "app.js").write_text("console.log('next')")
    # Next.js exports a real 404.html; with it present, StaticFiles
    # returns a 404 FileResponse instead of raising for unknown paths.
    (out / "404.html").write_text("<html><body>NOPE</body></html>")
    return out


@pytest.fixture
def chat_ui_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A chat-ui directory with the two servable files and private files."""
    chat = tmp_path / "chat-ui"
    (chat / "baseline").mkdir(parents=True)
    (chat / "chatbot.ui.html").write_text("<html><body>CHAT UI</body></html>")
    (chat / "chatbot.ui.js").write_text("console.log('chat')")
    (chat / "chatbot.ui.ts").write_text("// source")
    (chat / "INTEGRATION.md").write_text("# internal notes")
    (chat / "baseline" / "desktop.png").write_bytes(b"PNG")
    monkeypatch.setenv("TRINITY_CHAT_UI_DIR", str(chat))
    return chat


def _reload() -> None:
    importlib.reload(src.main)


@pytest.fixture(autouse=True)
def restore_env(monkeypatch: pytest.MonkeyPatch):
    # importlib.reload leaves the module object switched; tests that
    # import `from src.main import app` (the rest of the suite) read a
    # cached app built WITHOUT a UI mount, so restoring unset env and
    # reloading at teardown keeps neighbors untouched.
    monkeypatch.delenv("TRINITY_UI_DIR", raising=False)
    monkeypatch.delenv("TRINITY_CHAT_UI_DIR", raising=False)
    yield
    _reload()


def test_chat_ui_is_served_at_root(
    chat_ui_dir: Path, monkeypatch: pytest.MonkeyPatch
):
    _reload()
    with TestClient(src.main.app) as client:
        root = client.get("/")
        assert root.status_code == 200
        assert "CHAT UI" in root.text
        script = client.get("/chatbot.ui.js")
        assert script.status_code == 200
        assert "console.log('chat')" in script.text
        # Nothing else from chat-ui/ is exposed.
        assert client.get("/baseline/desktop.png").status_code == 404
        assert client.get("/chatbot.ui.ts").status_code == 404
        assert client.get("/INTEGRATION.md").status_code == 404


def test_next_export_is_served_under_app(
    ui_dir: Path, chat_ui_dir: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("TRINITY_UI_DIR", str(ui_dir))
    _reload()
    with TestClient(src.main.app) as client:
        assert client.get("/").status_code == 200
        root = client.get("/app/")
        assert root.status_code == 200
        assert "INDEX" in root.text
        # Next.js navigate routes: /app/chat is served from chat.html.
        chat = client.get("/app/chat")
        assert chat.status_code == 200
        assert "CHAT" in chat.text
        asset = client.get("/app/_next/app.js")
        assert asset.status_code == 200
        assert "console.log('next')" in asset.text
        # API routes keep priority over the mount.
        health = client.get("/api/health")
        assert health.status_code == 200


def test_unset_ui_dir_skips_next_mount(
    chat_ui_dir: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("TRINITY_UI_DIR", raising=False)
    _reload()
    with TestClient(src.main.app) as client:
        # No Next export: /app is unknown, chat UI and API still answer.
        assert client.get("/app").status_code == 404
        assert client.get("/").status_code == 200
        assert client.get("/api/health").status_code == 200


def test_missing_ui_dir_skips_next_mount(
    tmp_path: Path, chat_ui_dir: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("TRINITY_UI_DIR", str(tmp_path / "does-not-exist"))
    _reload()
    with TestClient(src.main.app) as client:
        assert client.get("/app").status_code == 404
        assert client.get("/").status_code == 200
        assert client.get("/api/health").status_code == 200


def test_missing_chat_ui_dir_skips_chat_routes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("TRINITY_CHAT_UI_DIR", str(tmp_path / "does-not-exist"))
    _reload()
    with TestClient(src.main.app) as client:
        assert client.get("/").status_code == 404
        assert client.get("/api/health").status_code == 200


def test_unknown_extensionless_path_falls_through_to_404(
    ui_dir: Path, chat_ui_dir: Path, monkeypatch: pytest.MonkeyPatch
):
    """Only a real exported page resolves via the .html retry; a genuinely
    unknown path still answers 404 with the Next.js not-found page."""
    monkeypatch.setenv("TRINITY_UI_DIR", str(ui_dir))
    _reload()
    with TestClient(src.main.app) as client:
        assert client.get("/app/chat").status_code == 200
        missing = client.get("/app/no-such-page")
        assert missing.status_code == 404
        assert "NOPE" in missing.text

"""Shared pytest fixtures for isolated storage, DB, env, registry, and FastAPI client."""

from __future__ import annotations

import dataclasses
import os
import shutil
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

_SESSION_STORAGE_DIR: Path | None = None


def _build_isolated_settings(config_mod, root: Path):
    db_path = root / "trinity.db"
    return dataclasses.replace(
        config_mod.settings,
        storage_root=root,
        db_path=db_path,
        projects_dir=root / "projects",
        artifacts_dir=root / "artifacts",
        jobs_dir=root / "jobs",
        cad_dir=root / "cad",
        exports_dir=root / "exports",
        temp_dir=root / "temp",
        cache_dir=root / "cache",
        embeddings_dir=root / "embeddings",
        evaluation_dir=root / "evaluation",
    )


def pytest_configure(config: pytest.Config) -> None:
    """Isolate storage root and DB path before any test module is collected."""
    global _SESSION_STORAGE_DIR
    del config
    _SESSION_STORAGE_DIR = Path(tempfile.mkdtemp(prefix="trinity_pytest_session_"))
    db_path = _SESSION_STORAGE_DIR / "trinity.db"
    os.environ["TRINITY_STORAGE_ROOT"] = str(_SESSION_STORAGE_DIR)
    os.environ["TRINITY_DB_PATH"] = str(db_path)
    if "src.core.config" in sys.modules:
        cfg = sys.modules["src.core.config"]
        iso = _build_isolated_settings(cfg, _SESSION_STORAGE_DIR)
        cfg.STORAGE_ROOT = _SESSION_STORAGE_DIR
        cfg.DB_PATH = db_path
        cfg.settings = iso
        for mod in list(sys.modules.values()):
            if getattr(mod, "__name__", "").startswith("src.") and isinstance(
                getattr(mod, "settings", None), cfg.Settings
            ):
                mod.settings = iso


def pytest_unconfigure(config: pytest.Config) -> None:
    """Remove session-level collection scratch directory on pytest exit."""
    global _SESSION_STORAGE_DIR
    del config
    if _SESSION_STORAGE_DIR is not None:
        shutil.rmtree(_SESSION_STORAGE_DIR, ignore_errors=True)
        _SESSION_STORAGE_DIR = None


import src.core.config as config_module  # noqa: E402 — env must be isolated before config import

_ISOLATED_ENV_CLEAR: tuple[str, ...] = (
    "TRINITY_DEMO_DATA",
    "TRINITY_AUTH_ENABLED",
    "TRINITY_ENV",
    "TRINITY_NATIVE_EXEC",
    "TRINITY_REQUIRE_NATIVE",
    "TRINITY_MODEL_ENDPOINT",
    "TRINITY_MODEL_NAME",
    "TRINITY_MODEL_API_KEY",
    "LLM_PROVIDER",
    "TRINITY_MODEL_PROVIDER",
    "MODEL_PROVIDER",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "LLM_MOCK",
)


def _patch_settings_across_modules(
    monkeypatch: pytest.MonkeyPatch,
    isolated_settings: config_module.Settings,
) -> None:
    """Rebind `settings` on `src.core.config` and any loaded `src.*` module."""
    monkeypatch.setattr(config_module, "STORAGE_ROOT", isolated_settings.storage_root)
    monkeypatch.setattr(config_module, "DB_PATH", isolated_settings.db_path)
    monkeypatch.setattr(config_module, "settings", isolated_settings)

    for module in list(sys.modules.values()):
        name = getattr(module, "__name__", "")
        if not name.startswith("src."):
            continue
        if isinstance(getattr(module, "settings", None), config_module.Settings):
            monkeypatch.setattr(module, "settings", isolated_settings)


@pytest.fixture()
def tmp_storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolated temporary `TRINITY_STORAGE_ROOT` and SQLite `DB_PATH` per test.

    Never writes to the repository's real ``data/`` directory.
    """
    from src.db.database import init_db

    root = tmp_path / "_trinity_storage"
    root.mkdir(parents=True, exist_ok=True)
    isolated_settings = _build_isolated_settings(config_module, root)
    db_path = isolated_settings.db_path
    _patch_settings_across_modules(monkeypatch, isolated_settings)
    monkeypatch.setenv("TRINITY_STORAGE_ROOT", str(root))
    monkeypatch.setenv("TRINITY_DB_PATH", str(db_path))
    init_db(db_path)
    return root


@pytest.fixture(autouse=True)
def _isolate_test_storage_and_demo(
    tmp_storage: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Keep every test isolated from repository ``data/`` and ambient demo mode."""
    monkeypatch.delenv("TRINITY_DEMO_DATA", raising=False)
    return tmp_storage


@pytest.fixture()
def isolated_env(
    monkeypatch: pytest.MonkeyPatch, tmp_storage: Path
) -> dict[str, str]:
    """Deterministic environment with external provider/runtime overrides cleared."""
    for name in _ISOLATED_ENV_CLEAR:
        monkeypatch.delenv(name, raising=False)
    db_path = tmp_storage / "trinity.db"
    monkeypatch.setenv("TRINITY_STORAGE_ROOT", str(tmp_storage))
    monkeypatch.setenv("TRINITY_DB_PATH", str(db_path))

    import src.engines.native_bridge as nb
    import src.jobs.manager as job_manager_module
    import src.llm.adapters as adapters_module

    nb.reset_native_status()
    if hasattr(adapters_module, "_adapter"):
        monkeypatch.setattr(adapters_module, "_adapter", None)
    monkeypatch.setattr(job_manager_module, "_user_job_counts", {})
    try:
        yield {
            "TRINITY_STORAGE_ROOT": str(tmp_storage),
            "TRINITY_DB_PATH": str(db_path),
        }
    finally:
        nb.shutdown_daemon()
        nb.reset_native_status()


@pytest.fixture()
def reset_registry():
    """Snapshot and restore ``src.engines.registry.registry._engines`` around a test."""
    import src.engines.native_bridge as nb
    from src.engines.registry import registry

    saved = dict(registry._engines)
    try:
        yield registry
    finally:
        registry._engines.clear()
        registry._engines.update(saved)
        nb.shutdown_daemon()
        nb.reset_native_status()


@pytest.fixture()
def test_client(
    isolated_env: dict[str, str], reset_registry
) -> Iterator[TestClient]:
    """FastAPI ``TestClient`` bound to isolated storage, env, and engine registry.

    Runs the FastAPI lifespan (``init_db``, schema marker, ``bootstrap_engines``)
    against ``tmp_storage`` and works for both sync and async route handlers.
    """
    import src.main

    with TestClient(src.main.app) as client:
        yield client

"""Docs/env guard: distinguish code defaults from shipped .env.dummy defaults."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_shipped_dummy_env_defaults_match_docs() -> None:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("TRINITY_ENV", "TRINITY_AUTH_ENABLED", "TRINITY_LOAD_DUMMY_ENV")
    }
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "from src.core.config import ENVIRONMENT, AUTH_ENABLED, DUMMY_ENV_LOADED; "
            "print(ENVIRONMENT, AUTH_ENABLED, DUMMY_ENV_LOADED)",
        ],
        capture_output=True,
        text=True,
        env=env,
        cwd=ROOT,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "development True True"


def test_docs_do_not_claim_auth_false_is_shipped_default_or_stale_start_port() -> None:
    api_md = (ROOT / "docs" / "API.md").read_text(encoding="utf-8")
    assert "`TRINITY_AUTH_ENABLED=false` (dev default)" not in api_md
    assert "TRINITY_AUTH_ENABLED=true" in api_md

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "TRINITY_AUTH_ENABLED=true" in readme
    assert "TRINITY_AUTH_ENABLED=false" in readme

    go_live = (ROOT / "GO_LIVE.md").read_text(encoding="utf-8")
    assert "TRINITY_AUTH_ENABLED=true" in go_live
    assert "AUTH_ENABLED=false" in go_live

    dummy = (ROOT / ".env.dummy").read_text(encoding="utf-8")
    assert "serves the frontend from localhost:3000 (start.ps1)" not in dummy
    assert "port 8000" in dummy

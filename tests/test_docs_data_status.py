"""Docs/runtime guard: demo mode is the shipped .env.dummy default; placeholder is fallback."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.engines.parts.catalog import fabs_data_status, parts_data_status
from src.verified_data import DataStatus

ROOT = Path(__file__).resolve().parents[1]


def test_shipped_demo_env_returns_demo_and_unset_falls_back_to_placeholder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dummy_env = (ROOT / ".env.dummy").read_text(encoding="utf-8")
    assert "TRINITY_DEMO_DATA=1" in dummy_env

    monkeypatch.setenv("TRINITY_DEMO_DATA", "1")
    assert parts_data_status() is DataStatus.DEMO
    assert fabs_data_status() is DataStatus.DEMO

    monkeypatch.delenv("TRINITY_DEMO_DATA", raising=False)
    if not (ROOT / "data" / "g14.json").exists():
        assert parts_data_status() is DataStatus.UNVERIFIED_PLACEHOLDER
    if not (ROOT / "data" / "g15.json").exists():
        assert fabs_data_status() is DataStatus.UNVERIFIED_PLACEHOLDER


def test_data_needed_and_gaps_document_demo_default_and_placeholder_fallback() -> None:
    for rel in ("DATA_NEEDED.md", "GAPS.md"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "TRINITY_DEMO_DATA=1" in text, rel
        assert "DEMO DATA (synthetic)" in text, rel
        assert "UNVERIFIED_PLACEHOLDER" in text, rel

    badge = (ROOT / "frontend" / "components" / "trinity" / "DataStatusBadge.tsx").read_text(
        encoding="utf-8"
    )
    assert "DEMO DATA (synthetic)" in badge
    assert "TRINITY_DEMO_DATA=1" in badge

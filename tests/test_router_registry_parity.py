"""Verify every engine advertised by the rule router is registered and dispatchable."""

from __future__ import annotations

import pytest

from src.core.errors import EngineNotFoundError
from src.engines.registry import bootstrap_engines, registry
from src.intelligence.router import _DEFAULT_OPERATION, route_prompt
from src.jobs.manager import job_manager


def test_every_router_engine_is_registered(reset_registry) -> None:
    bootstrap_engines()
    for engine_name, default_op in _DEFAULT_OPERATION.items():
        assert registry.has(engine_name), f"router engine '{engine_name}' missing from registry"
        engine = registry.get(engine_name)
        assert default_op in engine.capabilities, (
            f"default operation '{default_op}' missing from '{engine_name}' capabilities {engine.capabilities}"
        )


def test_routed_literature_executes_without_engine_not_found(
    reset_registry, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.engines.literature import LiteratureEngine
    from src.rag import RagPipeline

    pipeline = RagPipeline()
    bootstrap_engines()
    monkeypatch.setattr(registry, "_engines", {**registry._engines, "literature": LiteratureEngine(pipeline)})

    ingest_res = job_manager.run_sync(
        "literature",
        "ingest",
        {"documents": [{"id": "doc-1", "text": "Copper traces carry 2A with 10C rise.", "source": "notes.md", "page": 1}]},
    )
    assert ingest_res["success"] is True
    assert ingest_res["result"]["ingested"] == 1

    routed = route_prompt("What current do copper traces carry?", engine="literature")
    assert routed["engine"] == "literature"
    op = routed["params"]["operation"]
    params = routed["params"]["parameters"]

    res = job_manager.run_sync(routed["engine"], op, params)
    assert res["engine"] == "literature"
    assert res["operation"] == "query"
    assert res["success"] is True
    assert res["result"]["sources"][0]["source"] == "notes.md"


def test_every_router_default_engine_dispatches_via_job_manager(reset_registry) -> None:
    bootstrap_engines()
    for engine_name in _DEFAULT_OPERATION:
        routed = route_prompt("check status", engine=engine_name)
        try:
            res = job_manager.run_sync(
                routed["engine"],
                routed["params"]["operation"],
                routed["params"]["parameters"],
            )
            assert res["engine"] == engine_name
        except EngineNotFoundError as exc:
            pytest.fail(f"Router engine '{engine_name}' raised EngineNotFoundError: {exc}")

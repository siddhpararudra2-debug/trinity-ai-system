from src.router import Router
from src.engines.registry import registry


def test_failed_dag_node_propagates_specific_error(monkeypatch) -> None:
    router = Router(registry)

    def fake_execute(engine, operation, parameters):
        return {"status": "error", "result": None, "error": "TrinityError: pcb capacity exceeded"}

    monkeypatch.setattr(router, "execute_simple", fake_execute)
    out = router.execute_complex(
        [{"id": "pcb1", "engine": "pcb", "operation": "generate", "parameters": {}}],
        record_id="t40",
    )
    assert out["status"] == "partial"
    assert out["error"] == "TrinityError: pcb capacity exceeded"
    assert out["results"]["pcb1"]["error"] == "TrinityError: pcb capacity exceeded"
    assert out["results"]["pcb1"]["status"] == "failed"

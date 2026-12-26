"""Literature engine adapter exposing RagPipeline ingest/query via JobManager."""

from __future__ import annotations

from typing import Any

from src.core.errors import CapabilityUnavailableError
from src.engines.base import BaseEngine, EngineResult
from src.rag import RagPipeline
from src.rag.literature import (
    get_literature_pipeline,
    literature_ingest,
    literature_query,
)


class LiteratureEngine(BaseEngine):
    """Engine adapter for literature ingestion and RAG question answering."""

    name = "literature"
    version = "0.1"
    capabilities: tuple[str, ...] = ("ingest", "query")
    # RagPipeline stores indexed documents in process memory, so execute in-process
    # while still tracking job records and deadlines through JobManager.
    process_isolated = False

    def __init__(self, pipeline: RagPipeline | None = None) -> None:
        self._pipeline = pipeline

    def _active_pipeline(self) -> RagPipeline:
        return self._pipeline if self._pipeline is not None else get_literature_pipeline()

    def execute(self, operation: str, parameters: dict[str, Any]) -> EngineResult:
        params = dict(parameters or {})
        pipeline = self._active_pipeline()
        if operation == "ingest":
            payload = literature_ingest(params, pipeline=pipeline)
        elif operation == "query":
            payload = literature_query(params, pipeline=pipeline)
        else:
            raise CapabilityUnavailableError(
                f"Literature engine does not support operation '{operation}'",
                details={
                    "engine": self.name,
                    "operation": operation,
                    "supported": list(self.capabilities),
                },
            )
        return EngineResult(
            success=True,
            engine=self.name,
            operation=operation,
            result=payload,
        )

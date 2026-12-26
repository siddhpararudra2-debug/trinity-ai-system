"""Persistent subprocess worker for cancelable engine execution.

Reads newline-delimited JSON job requests from stdin, executes the target
engine in an isolated OS process so parent timeouts can forcibly terminate
stuck CPU/C++/blocking work, and writes one JSON response line per request
to the saved stdout protocol stream.
"""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path
from typing import Any

from src.core.errors import TrinityError
from src.engines.base import EngineResult

_ENGINE_CACHE: dict[tuple[str, str, str], Any] = {}


def _to_jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_to_jsonable(v) for v in value]
    item_fn = getattr(value, "item", None)
    if callable(item_fn):
        try:
            return _to_jsonable(item_fn())
        except Exception:  # noqa: BLE001 - fall back to str below
            pass
    return str(value)


def _resolve_engine(spec: dict[str, Any]) -> Any:
    engine_name = str(spec["engine_name"])
    module_name = str(spec["module"])
    qualname = str(spec["qualname"])
    init_args = spec.get("init_args") or []
    key = (engine_name, module_name, qualname)
    cached = _ENGINE_CACHE.get(key)
    if cached is not None:
        return cached

    mod = importlib.import_module(module_name)
    cls = getattr(mod, qualname)
    instance = cls(*init_args) if init_args else cls()
    _ENGINE_CACHE[key] = instance
    return instance


def _serialize_result(result: EngineResult) -> dict[str, Any]:
    return {
        "ok": True,
        "result": {
            "success": bool(result.success),
            "engine": str(result.engine),
            "operation": str(result.operation),
            "result": _to_jsonable(result.result),
            "artifacts": [
                {
                    "artifact_id": a.artifact_id,
                    "type": a.type,
                    "path": a.path,
                    "size_bytes": a.size_bytes,
                    "checksum": a.checksum,
                }
                for a in (result.artifacts or [])
            ],
            "pending_artifacts": [
                [str(path), str(kind)]
                for path, kind in (result.pending_artifacts or [])
            ],
            "validation": (
                {
                    "status": result.validation.status,
                    "checks": _to_jsonable(result.validation.checks),
                }
                if result.validation is not None
                else None
            ),
            "errors": _to_jsonable(result.errors or []),
        },
    }


def _serialize_error(exc: Exception) -> dict[str, Any]:
    if isinstance(exc, TrinityError):
        return {
            "ok": False,
            "error_kind": "trinity",
            "error_class": exc.__class__.__name__,
            "code": exc.code,
            "message": exc.message,
            "details": _to_jsonable(exc.details),
        }
    return {
        "ok": False,
        "error_kind": "builtin",
        "error_class": exc.__class__.__name__,
        "message": str(exc),
    }


def main() -> int:
    # Keep engine/library stdout chatter off the JSON response pipe.
    proto_out = sys.stdout
    sys.stdout = sys.stderr

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        if line == "__EXIT__":
            break
        try:
            payload = json.loads(line)
            if payload.get("ping"):
                reply: dict[str, Any] = {"pong": True}
            else:
                engine = _resolve_engine(payload["engine"])
                res = engine.execute(
                    str(payload["operation"]), dict(payload.get("parameters") or {})
                )
                reply = _serialize_result(res)
        except Exception as exc:  # noqa: BLE001 - marshal any worker failure back to parent
            reply = _serialize_error(exc)
        proto_out.write(json.dumps(reply, default=str) + "\n")
        proto_out.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

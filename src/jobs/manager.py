"""Job System (PRD §27).

V1 stays deliberately lightweight: asyncio.to_thread runs each engine
call off the event loop, sqlite tracks state, and there's no queue
broker. Every job goes queued -> running -> completed|failed.
Distributed infra (Redis/Celery) is an explicit non-goal until it's
actually required.

Safe execution (Item 10):
- SAFE_EXECUTION_ENABLED: global toggle
- SAFE_EXECUTION_TIMEOUT_SECONDS: max runtime per job
- SAFE_EXECUTION_MAX_RETRIES: max retry attempts on failure
- SAFE_EXECUTION_PER_USER_LIMIT: max concurrent jobs per user
"""

from __future__ import annotations

import atexit
import importlib
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections import deque
from concurrent.futures import Future
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.artifacts.manager import artifact_manager
from src.core import cache
from src.core.config import (
    REPO_ROOT,
    SAFE_EXECUTION_ENABLED,
    SAFE_EXECUTION_MAX_RETRIES,
    SAFE_EXECUTION_PER_USER_LIMIT,
    SAFE_EXECUTION_TIMEOUT_SECONDS,
    settings,
)
from src.core.errors import (
    ArtifactNotFoundError,
    CapabilityUnavailableError,
    EngineExecutionError,
    EngineNotFoundError,
    GeometryValidationError,
    JobNotFoundError,
    RequestValidationError,
    TrinityError,
)
from src.core.logging_config import get_logger
from src.db.database import get_connection
from src.engines.base import ArtifactRef, BaseEngine, EngineResult, ValidationResult
from src.engines.registry import registry
from src.models.schemas import JobOut

log = get_logger("jobs")

# Retry only failures that plausibly come from infrastructure, never caller
# validation, missing capabilities, or an engine's honest negative result.
INFRASTRUCTURE_ERROR_CODES = frozenset(
    {"job_timeout", "engine_crash", "worker_crash", "engine_worker_crash"}
)
NON_RETRYABLE_BUILTIN_ERRORS = (
    AttributeError,
    ImportError,
    KeyError,
    TypeError,
    ValueError,
)


class JobTimeoutError(TrinityError):
    code = "job_timeout"


def _is_infrastructure_failure(exc: Exception) -> bool:
    if isinstance(exc, TrinityError):
        return exc.code in INFRASTRUCTURE_ERROR_CODES
    if isinstance(exc, NON_RETRYABLE_BUILTIN_ERRORS):
        return False
    if isinstance(exc, (TimeoutError, ConnectionError, BrokenPipeError, OSError)):
        return True
    # Unexpected worker failures are crashes; known caller/validation errors
    # are not. Engine-raised TrinityError classes are classified above.
    return isinstance(exc, (RuntimeError, EOFError))

# Per-user job count tracking (in-memory; replace with Redis in production)
_user_job_counts: dict[str, int] = {}


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _check_user_limit(user_id: str | None = None) -> bool:
    """Check if the user has not exceeded the per-user job limit."""
    if not SAFE_EXECUTION_ENABLED:
        return True
    if user_id is None:
        return True
    current = _user_job_counts.get(user_id, 0)
    limit = SAFE_EXECUTION_PER_USER_LIMIT
    if current >= limit:
        return False
    _user_job_counts[user_id] = current + 1
    return True


def _release_user_limit(user_id: str | None = None) -> None:
    """Release a slot in the per-user job counter."""
    if not SAFE_EXECUTION_ENABLED:
        return
    if user_id is None:
        return
    current = _user_job_counts.get(user_id, 0)
    if current > 0:
        _user_job_counts[user_id] = current - 1


_orphan_lock = threading.Lock()
_orphaned_threads: set[threading.Thread] = set()
_total_orphaned_threads = 0


def get_worker_thread_stats() -> dict[str, int]:
    """Return active and cumulative orphaned worker-thread counts."""
    with _orphan_lock:
        for t in list(_orphaned_threads):
            if not t.is_alive():
                _orphaned_threads.discard(t)
        return {
            "active_threads": threading.active_count(),
            "active_orphaned_threads": len(_orphaned_threads),
            "total_orphaned_threads": _total_orphaned_threads,
        }


def _record_orphaned_thread(thread: threading.Thread) -> dict[str, int]:
    global _total_orphaned_threads
    with _orphan_lock:
        for t in list(_orphaned_threads):
            if not t.is_alive():
                _orphaned_threads.discard(t)
        if thread.is_alive():
            _orphaned_threads.add(thread)
        _total_orphaned_threads += 1
        return {
            "active_threads": threading.active_count(),
            "active_orphaned_threads": len(_orphaned_threads),
            "total_orphaned_threads": _total_orphaned_threads,
        }


def _with_timeout(
    func, timeout_seconds: int | float, user_id: str | None = None
) -> Any:
    """Run *func* with a wall-clock timeout and orphaned-thread instrumentation.

    Process-isolatable engines use the separate-process runner in
    ``run_sync`` so timeouts terminate work in the OS. Callers and
    in-memory test doubles that execute in a daemon thread still use this
    wrapper; any timeout that leaves the worker thread running is tracked
    and logged so leaks stay observable.

    Returns the function result, or raises JobTimeoutError if it exceeds
    the limit.
    """
    if not SAFE_EXECUTION_ENABLED or not timeout_seconds or timeout_seconds <= 0:
        return func()
    from src.engines import native_bridge as nb  # noqa: PLC0415

    future: Future[Any] = Future()
    done = threading.Event()
    deadline = time.monotonic() + float(timeout_seconds)

    def run_worker() -> None:
        if not future.set_running_or_notify_cancel():
            done.set()
            return
        nb._JOB_DEADLINE_LOCAL.deadline = deadline
        try:
            future.set_result(func())
        except Exception as exc:  # noqa: BLE001 - deliver worker failure to caller
            future.set_exception(exc)
        finally:
            nb._JOB_DEADLINE_LOCAL.deadline = None
            done.set()
            with _orphan_lock:
                _orphaned_threads.discard(threading.current_thread())

    thread = threading.Thread(target=run_worker, name="trinity-job", daemon=True)
    thread.start()
    try:
        result = future.result(timeout=timeout_seconds)
    except TimeoutError as exc:
        future.cancel()
        if thread.is_alive() and not done.is_set():
            stats = _record_orphaned_thread(thread)
            log.warning(
                "worker thread orphaned after job timeout (timeout=%ss, active_threads=%d, active_orphaned_threads=%d, total_orphaned_threads=%d)",
                timeout_seconds,
                stats["active_threads"],
                stats["active_orphaned_threads"],
                stats["total_orphaned_threads"],
                extra={"ctx": {"user_id": user_id, "timeout_seconds": timeout_seconds, **stats}},
            )
        raise JobTimeoutError(f"Job timed out after {timeout_seconds}s") from exc
    except Exception:
        future.cancel()
        raise
    return result


class EngineWorkerCrashError(TrinityError):
    code = "engine_worker_crash"


_TRINITY_ERROR_CLASSES: dict[str, type[TrinityError]] = {
    "TrinityError": TrinityError,
    "RequestValidationError": RequestValidationError,
    "EngineNotFoundError": EngineNotFoundError,
    "EngineExecutionError": EngineExecutionError,
    "GeometryValidationError": GeometryValidationError,
    "JobNotFoundError": JobNotFoundError,
    "ArtifactNotFoundError": ArtifactNotFoundError,
    "CapabilityUnavailableError": CapabilityUnavailableError,
    "JobTimeoutError": JobTimeoutError,
}

_BUILTIN_ERROR_CLASSES: dict[str, type[Exception]] = {
    "AttributeError": AttributeError,
    "ImportError": ImportError,
    "KeyError": KeyError,
    "TypeError": TypeError,
    "ValueError": ValueError,
    "RuntimeError": RuntimeError,
    "TimeoutError": TimeoutError,
    "OSError": OSError,
}

_WORKER_EOF = object()
_WORKER_BOOT_TIMEOUT_S = 15.0
_MAX_IDLE_WORKERS = 4


def _worker_env_key() -> tuple[str, str, str, str]:
    return (
        os.environ.get("TRINITY_STORAGE_ROOT", ""),
        str(settings.storage_root),
        os.environ.get("TRINITY_DB_PATH", ""),
        str(settings.db_path),
    )


def _build_worker_env() -> dict[str, str]:
    env = dict(os.environ)
    env["TRINITY_STORAGE_ROOT"] = os.environ.get(
        "TRINITY_STORAGE_ROOT", str(settings.storage_root)
    )
    env["TRINITY_DB_PATH"] = os.environ.get("TRINITY_DB_PATH", str(settings.db_path))
    env["PYTHONUNBUFFERED"] = "1"
    repo_str = str(REPO_ROOT)
    existing_pp = env.get("PYTHONPATH", "")
    parts = [p for p in existing_pp.split(os.pathsep) if p] if existing_pp else []
    if repo_str not in parts:
        parts.insert(0, repo_str)
    env["PYTHONPATH"] = os.pathsep.join(parts)
    return env


def _deserialize_error(reply: dict[str, Any]) -> Exception:
    kind = reply.get("error_kind")
    cls_name = str(reply.get("error_class", ""))
    message = str(reply.get("message", "Engine worker failed"))
    if kind == "trinity":
        details = reply.get("details")
        cls = _TRINITY_ERROR_CLASSES.get(cls_name)
        if cls is not None:
            return cls(message, details=details if isinstance(details, dict) else None)
        err = TrinityError(message, details=details if isinstance(details, dict) else None)
        code = reply.get("code")
        if isinstance(code, str) and code:
            err.code = code
        return err
    exc_cls = _BUILTIN_ERROR_CLASSES.get(cls_name, EngineExecutionError)
    if exc_cls is EngineExecutionError:
        return EngineExecutionError(message)
    return exc_cls(message)


def _deserialize_result(payload: dict[str, Any]) -> EngineResult:
    artifacts = [
        ArtifactRef(
            artifact_id=str(a["artifact_id"]),
            type=str(a["type"]),
            path=str(a["path"]),
            size_bytes=int(a["size_bytes"]),
            checksum=str(a["checksum"]),
        )
        for a in (payload.get("artifacts") or [])
    ]
    pending = [
        (str(pair[0]), str(pair[1]))
        for pair in (payload.get("pending_artifacts") or [])
        if isinstance(pair, (list, tuple)) and len(pair) == 2
    ]
    raw_val = payload.get("validation")
    validation = (
        ValidationResult(
            status=str(raw_val["status"]),
            checks=dict(raw_val.get("checks") or {}),
        )
        if isinstance(raw_val, dict)
        else None
    )
    return EngineResult(
        success=bool(payload.get("success", False)),
        engine=str(payload.get("engine", "")),
        operation=str(payload.get("operation", "")),
        result=dict(payload.get("result") or {}),
        artifacts=artifacts,
        pending_artifacts=pending,
        validation=validation,
        errors=list(payload.get("errors") or []),
    )


class _EngineProcessWorker:
    """Single isolated child Python process executing engine requests."""

    def __init__(self, env_key: tuple[str, str, str, str]) -> None:
        self.env_key = env_key
        self._stderr_path = ""
        self._stderr_fh = None
        self._proc: subprocess.Popen[bytes] | None = None
        self._lines: queue.Queue[Any] = queue.Queue()
        self._reader_thread: threading.Thread | None = None
        self._spawn()

    def is_alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def pid(self) -> int:
        return self._proc.pid if self._proc is not None else 0

    def _spawn(self) -> None:
        fd, stderr_path = tempfile.mkstemp(prefix="trinity_job_worker_", suffix=".log")
        os.close(fd)
        self._stderr_path = stderr_path
        self._stderr_fh = open(stderr_path, "wb")
        try:
            proc = subprocess.Popen(
                [sys.executable, "-m", "src.jobs.worker"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=self._stderr_fh,
                cwd=str(REPO_ROOT),
                env=_build_worker_env(),
                shell=False,
            )
        except OSError as exc:
            self._close_stderr()
            raise EngineWorkerCrashError(
                f"Failed to launch job worker process: {exc}"
            ) from exc

        self._proc = proc
        self._lines = queue.Queue()
        self._reader_thread = threading.Thread(
            target=self._drain_stdout,
            args=(proc, self._lines),
            daemon=True,
            name=f"trinity-worker-reader-{proc.pid}",
        )
        self._reader_thread.start()
        self._handshake()

    @staticmethod
    def _drain_stdout(proc: subprocess.Popen[bytes], out: queue.Queue[Any]) -> None:
        stdout = proc.stdout
        try:
            if stdout is not None:
                for raw in iter(stdout.readline, b""):
                    out.put(raw.decode("utf-8", errors="replace").rstrip("\r\n"))
        except (OSError, ValueError):
            pass
        finally:
            out.put(_WORKER_EOF)

    def _close_stderr(self) -> None:
        fh, self._stderr_fh = self._stderr_fh, None
        if fh is not None:
            try:
                fh.close()
            except OSError:
                pass
        path, self._stderr_path = self._stderr_path, ""
        if path:
            try:
                os.unlink(path)
            except OSError:
                pass

    def _read_stderr_tail(self) -> str:
        if not self._stderr_path:
            return ""
        try:
            return Path(self._stderr_path).read_text(encoding="utf-8", errors="replace")[-1500:]
        except OSError:
            return ""

    def _handshake(self) -> None:
        try:
            self._write_line({"ping": True})
            line = self._read_line(_WORKER_BOOT_TIMEOUT_S)
            obj = json.loads(line)
        except Exception as exc:
            self.kill()
            raise EngineWorkerCrashError(
                f"Job worker handshake failed: {exc}"
            ) from exc
        if not isinstance(obj, dict) or obj.get("pong") is not True:
            self.kill()
            raise EngineWorkerCrashError("Job worker failed boot handshake")

    def _write_line(self, payload: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise EngineWorkerCrashError("Job worker stdin unavailable")
        try:
            proc.stdin.write((json.dumps(payload, default=str) + "\n").encode("utf-8"))
            proc.stdin.flush()
        except (OSError, ValueError) as exc:
            tail = self._read_stderr_tail()
            self.kill()
            raise EngineWorkerCrashError(
                f"Job worker pipe write failed: {exc}",
                details={"stderr_tail": tail},
            ) from exc

    def _read_line(self, timeout_s: float) -> str:
        deadline = time.monotonic() + timeout_s
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("worker response deadline exceeded")
            try:
                item = self._lines.get(timeout=min(remaining, 0.25))
            except queue.Empty:
                continue
            if item is _WORKER_EOF:
                tail = self._read_stderr_tail()
                self.kill()
                raise EngineWorkerCrashError(
                    "Job worker exited unexpectedly",
                    details={"stderr_tail": tail},
                )
            return str(item)

    def execute(
        self,
        engine_spec: dict[str, Any],
        operation: str,
        parameters: dict[str, Any],
        timeout_seconds: float,
    ) -> EngineResult:
        self._write_line(
            {
                "engine": engine_spec,
                "operation": operation,
                "parameters": parameters,
            }
        )
        try:
            raw = self._read_line(timeout_seconds)
        except TimeoutError as exc:
            self.kill()
            raise JobTimeoutError(f"Job timed out after {timeout_seconds}s") from exc

        try:
            reply = json.loads(raw)
        except json.JSONDecodeError as exc:
            tail = self._read_stderr_tail()
            self.kill()
            raise EngineWorkerCrashError(
                "Job worker returned invalid JSON",
                details={"raw": raw[:300], "stderr_tail": tail},
            ) from exc

        if not isinstance(reply, dict):
            self.kill()
            raise EngineWorkerCrashError("Job worker returned non-object payload")

        if not reply.get("ok"):
            raise _deserialize_error(reply)
        return _deserialize_result(reply["result"])

    def kill(self) -> None:
        proc, self._proc = self._proc, None
        reader, self._reader_thread = self._reader_thread, None
        try:
            if proc is not None:
                # Terminate the OS process BEFORE closing pipes; on Windows
                # BufferedReader.close() blocks on the reader thread's
                # active readline() lock until EOF/process death.
                if proc.poll() is None:
                    proc.kill()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
                for pipe in (proc.stdin, proc.stdout):
                    if pipe is not None:
                        try:
                            pipe.close()
                        except OSError:
                            pass
        except (OSError, ValueError):
            pass
        finally:
            if reader is not None and reader.is_alive():
                reader.join(timeout=1.0)
            self._close_stderr()

    def shutdown(self) -> None:
        proc = self._proc
        if proc is not None and proc.poll() is None and proc.stdin is not None:
            try:
                proc.stdin.write(b"__EXIT__\n")
                proc.stdin.flush()
                proc.wait(timeout=2)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                pass
        self.kill()


_worker_pool_lock = threading.Lock()
_worker_pool: deque[_EngineProcessWorker] = deque()


def shutdown_job_workers() -> None:
    """Terminate all idle pooled job worker processes cleanly."""
    with _worker_pool_lock:
        workers = list(_worker_pool)
        _worker_pool.clear()
    for worker in workers:
        worker.shutdown()


atexit.register(shutdown_job_workers)


def _checkout_worker() -> _EngineProcessWorker:
    env_key = _worker_env_key()
    stale: list[_EngineProcessWorker] = []
    chosen: _EngineProcessWorker | None = None
    with _worker_pool_lock:
        while _worker_pool:
            candidate = _worker_pool.popleft()
            if candidate.is_alive() and candidate.env_key == env_key:
                chosen = candidate
                break
            stale.append(candidate)
    for w in stale:
        w.shutdown()
    if chosen is not None:
        return chosen
    return _EngineProcessWorker(env_key)


def _return_worker(worker: _EngineProcessWorker) -> None:
    if not worker.is_alive() or worker.env_key != _worker_env_key():
        worker.shutdown()
        return
    with _worker_pool_lock:
        if len(_worker_pool) < _MAX_IDLE_WORKERS:
            _worker_pool.append(worker)
            return
    worker.shutdown()


def _should_run_in_worker_process(
    engine: Any, *, isolate_processes: bool = False
) -> bool:
    explicit = getattr(engine, "process_isolated", None)
    if explicit is not None:
        return bool(explicit)
    if not isolate_processes:
        return False
    cls = type(engine)
    mod = getattr(cls, "__module__", "")
    if not mod.startswith("src.engines."):
        return False
    # NativeBridgeEngine / NativeBrokenEngine manage external children directly
    # (Trinity.exe --daemon / --exec) and inherit active job timeouts via thread
    # locals; avoid double-hopping through a Python worker process.
    if cls.__name__ in ("NativeBridgeEngine", "NativeBrokenEngine"):
        return False
    # Instance-level monkeypatched execute() in tests stays in-process.
    if "execute" in getattr(engine, "__dict__", {}):
        return False
    try:
        imported = importlib.import_module(mod)
        resolved = getattr(imported, cls.__name__, None)
    except Exception:  # noqa: BLE001 - treat unimportable objects as in-process
        return False
    return resolved is cls


def _engine_worker_spec(engine: Any) -> dict[str, Any]:
    cls = type(engine)
    init_args: list[Any] = []
    if cls.__name__ == "ScaffoldEngine":
        init_args = [engine.name, list(engine.capabilities)]
    return {
        "engine_name": engine.name,
        "module": cls.__module__,
        "qualname": cls.__name__,
        "init_args": init_args,
    }


def _run_engine_with_timeout(
    engine: BaseEngine,
    operation: str,
    parameters: dict[str, Any],
    timeout_seconds: int | float,
    user_id: str | None = None,
    *,
    isolate_processes: bool = False,
) -> EngineResult:
    if SAFE_EXECUTION_ENABLED and timeout_seconds and timeout_seconds > 0:
        if _should_run_in_worker_process(
            engine, isolate_processes=isolate_processes
        ):
            worker = _checkout_worker()
            healthy = False
            try:
                result = worker.execute(
                    _engine_worker_spec(engine),
                    operation,
                    parameters,
                    float(timeout_seconds),
                )
                healthy = True
                return result
            finally:
                if healthy:
                    _return_worker(worker)
                else:
                    worker.kill()
    return _with_timeout(
        lambda: engine.execute(operation, parameters),
        timeout_seconds,
        user_id,
    )


class JobManager:
    _isolate_processes: bool = False
    def _insert_job(
        self, job_id: str, engine: str, operation: str, request: dict[str, Any]
    ) -> None:
        now = _now()
        with get_connection() as conn:
            conn.execute(
                """INSERT INTO jobs
                       (job_id, engine, operation, status, progress, request, result, error, created_at, updated_at)
                   VALUES (?, ?, ?, 'queued', 0.0, ?, NULL, NULL, ?, ?)""",
                (job_id, engine, operation, json.dumps(request), now, now),
            )
            conn.commit()

    def _update_job(self, job_id: str, **fields: Any) -> None:
        fields["updated_at"] = _now()
        set_clause = ", ".join(f"{k} = ?" for k in fields)
        values = list(fields.values()) + [job_id]
        with get_connection() as conn:
            conn.execute(f"UPDATE jobs SET {set_clause} WHERE job_id = ?", values)
            conn.commit()

    def _insert_validation(
        self, job_id: str, engine: str, status: str, checks: dict[str, Any]
    ) -> None:
        with get_connection() as conn:
            conn.execute(
                """INSERT INTO validations (validation_id, job_id, engine, status, checks, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (str(uuid.uuid4()), job_id, engine, status, json.dumps(checks), _now()),
            )
            conn.commit()

    def run_sync(
        self, engine_name: str, operation: str, parameters: dict[str, Any]
    ) -> dict[str, Any]:
        """Execute an engine call as a tracked job and return the ToolResponse dict.

        Synchronous by design: V1 engine calls are fast (seconds), so a
        job is really "one traceable unit of work" rather than a
        long-running background task. The same job row still gives us
        status history, timing, and a stable job_id for artifact lookups.

        Safe execution (Item 10): enforces timeout, retry, and per-user limits.
        """

        job_id = str(uuid.uuid4())
        user_id = parameters.get("user_id")

        self._insert_job(job_id, engine_name, operation, parameters)
        self._update_job(job_id, status="running", progress=0.1)
        log.info(
            "job started",
            extra={
                "ctx": {"job_id": job_id, "engine": engine_name, "operation": operation}
            },
        )

        # Unknown engines must surface as HTTP 404, not a 200 failed job:
        # resolve the engine BEFORE the safe-execution retry loop and
        # re-raise registry errors exactly like the V1 contract does.
        try:
            engine = registry.get(engine_name)
        except TrinityError as exc:
            self._update_job(
                job_id, status="failed", progress=1.0, error=json.dumps(exc.to_dict())
            )
            raise

        return self._execute_tracked_job(
            job_id, engine, engine_name, operation, parameters, user_id
        )

    def run_instance_sync(
        self, engine: BaseEngine, operation: str, parameters: dict[str, Any]
    ) -> dict[str, Any]:
        """Execute an explicit BaseEngine instance as a tracked job.

        Used when an engine operation (such as Python-only PDF/CAD/PCB
        attachment parsing) is explicitly dispatched as a fallback when the
        active registry bridge does not advertise that capability.
        """
        job_id = str(uuid.uuid4())
        user_id = parameters.get("user_id")
        self._insert_job(job_id, engine.name, operation, parameters)
        self._update_job(job_id, status="running", progress=0.1)
        log.info(
            "job started",
            extra={
                "ctx": {"job_id": job_id, "engine": engine.name, "operation": operation}
            },
        )
        return self._execute_tracked_job(
            job_id, engine, engine.name, operation, parameters, user_id
        )

    def _execute_tracked_job(
        self,
        job_id: str,
        engine: BaseEngine,
        engine_name: str,
        operation: str,
        parameters: dict[str, Any],
        user_id: str | None,
    ) -> dict[str, Any]:

        # Safe execution (Item 10): enforce the per-user concurrent-job limit
        # exactly once, before any attempt runs.
        if not _check_user_limit(user_id):
            err = TrinityError(
                code="user_job_limit_exceeded",
                message=(
                    f"User {user_id} has exceeded the job limit of "
                    f"{SAFE_EXECUTION_PER_USER_LIMIT} concurrent jobs"
                ),
            )
            self._update_job(
                job_id,
                status="failed",
                progress=1.0,
                error=json.dumps(err.to_dict()),
            )
            return {
                "success": False,
                "engine": engine_name,
                "operation": operation,
                "result": {},
                "artifacts": [],
                "validation": None,
                "errors": [err.to_dict()],
                "job_id": job_id,
            }

        # Only known pure operations are cacheable. CAD artifacts deliberately
        # are not reused because each artifact must preserve job provenance.
        deterministic = engine_name == "math" or (
            engine_name == "cad" and operation == "validate"
        )
        key = cache.cache_key(engine_name, operation, parameters)
        if deterministic and (cached := cache.get(key)) is not None:
            cached = {
                **cached,
                "job_id": job_id,
                "result": {**cached.get("result", {}), "cache_hit": True},
            }
            self._update_job(
                job_id,
                status="completed",
                progress=1.0,
                result=json.dumps(cached["result"]),
            )
            return cached

        try:
            # Execute with timeout and retry logic (Item 10)
            max_retries = SAFE_EXECUTION_MAX_RETRIES
            timeout = SAFE_EXECUTION_TIMEOUT_SECONDS

            for attempt in range(max_retries + 1):
                try:
                    result = _run_engine_with_timeout(
                        engine,
                        operation,
                        parameters,
                        timeout,
                        user_id,
                        isolate_processes=self._isolate_processes,
                    )
                    # Success - persist and return
                    stored_artifacts = []
                    for temp_path_str, artifact_type in result.pending_artifacts:
                        ref = artifact_manager.store_file(
                            Path(temp_path_str), artifact_type=artifact_type, job_id=job_id
                        )
                        stored_artifacts.append(ref)
                    result.artifacts.extend(stored_artifacts)

                    if result.pending_artifacts:
                        scratch_dir = Path(result.pending_artifacts[0][0]).parent
                        shutil.rmtree(scratch_dir, ignore_errors=True)

                    if result.validation is not None:
                        self._insert_validation(
                            job_id,
                            engine_name,
                            result.validation.status,
                            result.validation.checks,
                        )

                    response = {
                        "success": result.success,
                        "engine": result.engine,
                        "operation": result.operation,
                        "result": result.result,
                        "artifacts": [
                            {
                                "artifact_id": a.artifact_id,
                                "type": a.type,
                                "path": a.path,
                                "size_bytes": a.size_bytes,
                                "checksum": a.checksum,
                            }
                            for a in result.artifacts
                        ],
                        "validation": (
                            {
                                "status": result.validation.status,
                                "checks": result.validation.checks,
                            }
                            if result.validation
                            else None
                        ),
                        "errors": result.errors,
                        "job_id": job_id,
                    }

                    self._update_job(
                        job_id,
                        status="completed" if result.success else "failed",
                        progress=1.0,
                        result=json.dumps(response["result"]),
                    )
                    if deterministic and response["success"]:
                        cache.put(key, engine_name, operation, response)
                    log.info(
                        "job finished",
                        extra={"ctx": {"job_id": job_id, "success": result.success}},
                    )
                    return response

                except TrinityError as exc:
                    if attempt < max_retries and _is_infrastructure_failure(exc):
                        # Retry infrastructure failures (timeout/crash), never
                        # caller validation or honest capability refusals.
                        continue
                    # Final failure
                    self._update_job(
                        job_id,
                        status="failed",
                        progress=1.0,
                        error=json.dumps(exc.to_dict()),
                    )
                    return {
                        "success": False,
                        "engine": engine_name,
                        "operation": operation,
                        "result": {},
                        "artifacts": [],
                        "validation": None,
                        "errors": [exc.to_dict()],
                        "job_id": job_id,
                    }
                except Exception as exc:  # noqa: BLE001 — intentional catch-all: mark failed, never stuck running
                    if attempt < max_retries and _is_infrastructure_failure(exc):
                        continue
                    err = {"code": "engine_execution_error", "message": str(exc), "details": {}}
                    self._update_job(
                        job_id, status="failed", progress=1.0, error=json.dumps(err)
                    )
                    return {
                        "success": False,
                        "engine": engine_name,
                        "operation": operation,
                        "result": {},
                        "artifacts": [],
                        "validation": None,
                        "errors": [err],
                        "job_id": job_id,
                    }

            # Should not reach here, but just in case
            self._update_job(
                job_id, status="failed", progress=1.0, error=json.dumps({"code": "max_retries_exceeded"})
            )
            return {
                "success": False,
                "engine": engine_name,
                "operation": operation,
                "result": {},
                "artifacts": [],
                "validation": None,
                "errors": [{"code": "max_retries_exceeded", "message": "Max retries exceeded"}],
                "job_id": job_id,
            }

        finally:
            _release_user_limit(user_id)

    def _execute_engine(
        self, engine_name: str, operation: str, parameters: dict[str, Any]
    ) -> Any:
        """Execute a single engine call. Meant to be called within a timeout."""
        engine = registry.get(engine_name)
        return engine.execute(operation, parameters)

    def get(self, job_id: str) -> JobOut:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
        if row is None:
            raise JobNotFoundError(f"No job with id '{job_id}'")
        return JobOut(
            job_id=row["job_id"],
            engine=row["engine"],
            operation=row["operation"],
            status=row["status"],
            progress=row["progress"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            result=json.loads(row["result"]) if row["result"] else None,
            error=json.loads(row["error"]) if row["error"] else None,
        )

    def list_recent(self, limit: int = 50) -> list[JobOut]:
        with get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [
            JobOut(
                job_id=r["job_id"],
                engine=r["engine"],
                operation=r["operation"],
                status=r["status"],
                progress=r["progress"],
                created_at=r["created_at"],
                updated_at=r["updated_at"],
                result=json.loads(r["result"]) if r["result"] else None,
                error=json.loads(r["error"]) if r["error"] else None,
            )
            for r in rows
        ]


job_manager = JobManager()
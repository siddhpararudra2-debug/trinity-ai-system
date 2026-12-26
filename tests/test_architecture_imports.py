"""Architectural import guards (QA-017 / #72): no HTTP cycles or cross-package privates."""

from __future__ import annotations

import ast
from pathlib import Path

SRC_ROOT = Path(__file__).resolve().parents[1] / "src"

_NON_HTTP_PACKAGES = frozenset(
    {
        "agents",
        "artifacts",
        "core",
        "db",
        "embeddings",
        "engines",
        "intelligence",
        "jobs",
        "llm",
        "models",
        "rag",
        "utils",
        "workflows",
    }
)


def _iter_src_files() -> list[Path]:
    return sorted(SRC_ROOT.rglob("*.py"))


def test_non_http_packages_never_import_src_api() -> None:
    violations: list[str] = []
    for path in _iter_src_files():
        rel = path.relative_to(SRC_ROOT)
        pkg = rel.parts[0] if len(rel.parts) > 1 else ""
        if pkg not in _NON_HTTP_PACKAGES:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "src.api" or alias.name.startswith("src.api."):
                        violations.append(f"{rel.as_posix()}:{node.lineno}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                if node.module == "src.api" or node.module.startswith("src.api."):
                    names = ", ".join(a.name for a in node.names)
                    violations.append(
                        f"{rel.as_posix()}:{node.lineno}: from {node.module} import {names}"
                    )
    assert not violations, f"Non-HTTP modules must not import src.api: {violations}"


def test_no_cross_package_private_symbol_imports() -> None:
    violations: list[str] = []
    for path in _iter_src_files():
        rel = path.relative_to(SRC_ROOT)
        pkg = rel.parts[0] if len(rel.parts) > 1 else ""
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("src."):
                target_pkg = node.module.split(".")[1]
                if target_pkg != pkg:
                    private_names = [a.name for a in node.names if a.name.startswith("_")]
                    if private_names:
                        violations.append(
                            f"{rel.as_posix()}:{node.lineno}: from {node.module} import {private_names}"
                        )
    assert not violations, f"Cross-package private symbol imports found: {violations}"


def test_extracted_helpers_have_public_imports() -> None:
    from src.agents.loop import extract_first_json_object
    from src.engines.crosscheck.fix import apply_fix_workflow
    from src.rag.literature import literature_ingest, literature_query

    assert extract_first_json_object('lead {"a": 1} tail') == '{"a": 1}'
    assert callable(apply_fix_workflow)
    assert callable(literature_ingest)
    assert callable(literature_query)

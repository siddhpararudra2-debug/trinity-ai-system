"""QA-005.2: fail when runtime env vars and .env.example/.env.dummy drift."""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Standard runtime/OS env vars that are not Trinity application knobs.
_IGNORED_RUNTIME_VARS: frozenset[str] = frozenset({"NODE_ENV", "PATH", "Path"})

# Known dead keys in .env.dummy tracked under issue #103 (QA-015.1);
# removed once #103 resolves/wires/deletes them.
_PENDING_ISSUE_103_KEYS: frozenset[str] = frozenset(
    {
        "LLM_API_KEY",
        "LLM_INTEGRATION_MD",
        "REF_DESIGN_LIBRARY_PATH",
        "REF_DESIGN_INR_PRICING_ENABLED",
        "REF_DESIGN_FABS_AVAILABILITY",
    }
)

_DYNAMIC_SRC_ENV_VARS: frozenset[str] = frozenset(
    {
        "LLM_PROVIDER",
        "TRINITY_MODEL_PROVIDER",
        "MODEL_PROVIDER",
        "TRINITY_NATIVE_EXEC",
        "TRINITY_NATIVE_DAEMON",
        "TRINITY_MODEL_ENDPOINT",
        "TRINITY_MODEL_NAME",
        "TRINITY_DEMO_DATA",
        "TRINITY_UPDATE_REPO",
    }
)


def _extract_python_env_vars(dirs: tuple[Path, ...]) -> set[str]:
    found: set[str] = set()
    for base in dirs:
        for path in base.rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    attr = node.func.attr
                    owner = node.func.value
                    is_getenv = (
                        attr == "getenv"
                        and isinstance(owner, ast.Name)
                        and owner.id == "os"
                    )
                    is_env_get = (
                        attr == "get"
                        and isinstance(owner, ast.Attribute)
                        and owner.attr == "environ"
                        and isinstance(owner.value, ast.Name)
                        and owner.value.id == "os"
                    )
                    if (is_getenv or is_env_get) and node.args:
                        arg = node.args[0]
                        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                            found.add(arg.value)
                elif isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute):
                    owner = node.value
                    if (
                        owner.attr == "environ"
                        and isinstance(owner.value, ast.Name)
                        and owner.value.id == "os"
                        and isinstance(node.slice, ast.Constant)
                        and isinstance(node.slice.value, str)
                    ):
                        found.add(node.slice.value)
    return found


def _extract_frontend_app_env_vars() -> set[str]:
    found: set[str] = set()
    fe = ROOT / "frontend"
    roots = [fe / "app", fe / "components", fe / "lib", fe / "next.config.ts"]
    files: list[Path] = []
    for item in roots:
        if item.is_file():
            files.append(item)
        elif item.is_dir():
            files.extend(p for p in item.rglob("*") if p.suffix in (".ts", ".tsx"))
    for path in files:
        text = path.read_text(encoding="utf-8")
        found.update(re.findall(r"process\.env\.([A-Z][A-Z0-9_]+)", text))
    return found


def _extract_launcher_and_tool_env_vars() -> set[str]:
    found = _extract_python_env_vars((ROOT / "tools", ROOT / "packaging"))
    desktop_text = (ROOT / "desktop.py").read_text(encoding="utf-8")
    found.update(re.findall(r'os\.(?:getenv|environ\.get)\(\s*["\']([A-Z0-9_]+)["\']', desktop_text))
    ps_text = (ROOT / "start.ps1").read_text(encoding="utf-8")
    found.update(re.findall(r"\$env:([A-Z][A-Z0-9_]+)", ps_text))
    return found


def _parse_template_keys(path: Path) -> set[str]:
    text = path.read_text(encoding="utf-8")
    return set(re.findall(r"^(?:#\s*)?([A-Z][A-Z0-9_]+)=", text, flags=re.MULTILINE))


def test_every_src_and_frontend_env_var_is_documented_in_templates() -> None:
    runtime_vars = (
        _extract_python_env_vars((ROOT / "src",))
        | _DYNAMIC_SRC_ENV_VARS
        | _extract_frontend_app_env_vars()
    ) - _IGNORED_RUNTIME_VARS

    example_keys = _parse_template_keys(ROOT / ".env.example")
    dummy_keys = _parse_template_keys(ROOT / ".env.dummy")

    missing_in_example = sorted(runtime_vars - example_keys)
    missing_in_dummy = sorted(runtime_vars - dummy_keys)
    assert not missing_in_example, f"Undocumented in .env.example: {missing_in_example}"
    assert not missing_in_dummy, f"Undocumented in .env.dummy: {missing_in_dummy}"


def test_templates_contain_no_dead_or_unreferenced_keys() -> None:
    known_code_vars = (
        _extract_python_env_vars((ROOT / "src",))
        | _DYNAMIC_SRC_ENV_VARS
        | _extract_frontend_app_env_vars()
        | _extract_launcher_and_tool_env_vars()
    ) - _IGNORED_RUNTIME_VARS

    example_keys = _parse_template_keys(ROOT / ".env.example")
    dummy_keys = _parse_template_keys(ROOT / ".env.dummy")

    dead_in_example = sorted(example_keys - known_code_vars)
    dead_in_dummy = sorted((dummy_keys - _PENDING_ISSUE_103_KEYS) - known_code_vars)
    assert not dead_in_example, f"Unused keys in .env.example: {dead_in_example}"
    assert not dead_in_dummy, f"Unused keys in .env.dummy: {dead_in_dummy}"
    assert example_keys == (dummy_keys - _PENDING_ISSUE_103_KEYS)


def test_production_required_secrets_marked_in_env_example() -> None:
    example_text = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert "Required in production" in example_text
    for required in (
        "TRINITY_JWT_SECRET",
        "TRINITY_SECRET_KEY",
        "RAZORPAY_KEY_SECRET",
        "RAZORPAY_WEBHOOK_SECRET",
    ):
        assert f"{required}=" in example_text

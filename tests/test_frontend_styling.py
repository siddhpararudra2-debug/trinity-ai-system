"""Guards ensuring frontend components do not use undefined Tailwind utilities.

Issue #52 replaces uncompiled Tailwind classes in DagRunPanel and AgentPanel
with semantic classes defined in `frontend/app/globals.css`. Unused
`frontend/components/ui/*` scaffolds tracked under issue #89 remain exempted
here until that issue is resolved.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
FRONTEND_DIR = REPO_ROOT / "frontend"

# Dead UI scaffolds resolved separately under issue #89.
_PENDING_ISSUE_89_FILES = {
    "frontend/components/ui/card.tsx",
    "frontend/components/ui/scroll-area.tsx",
}

_TAILWIND_UTILITY_RE = re.compile(
    r"^(?:"
    r"flex|flex-\d+|flex-col|flex-wrap|grid|grid-cols-.*|items-.*|justify-.*|"
    r"gap-.*|space-[xy]-.*|p-\d.*|px-.*|py-.*|pt-.*|pb-.*|pl-.*|pr-.*|"
    r"m-\d.*|mx-.*|my-.*|mt-.*|mb-.*|ml-.*|mr-.*|w-.*|h-.*|min-[wh]-.*|max-[wh]-.*|"
    r"text-(?:xs|sm|base|lg|xl|\dxl|\[.*\]|zinc-.*|sky-.*|emerald-.*|rose-.*|red-.*|amber-.*|white|black|neutral-.*|slate-.*)|"
    r"bg-(?:zinc-.*|sky-.*|emerald-.*|rose-.*|red-.*|amber-.*|neutral-.*|slate-.*|transparent)|"
    r"border(?:-.*)?|rounded(?:-.*)?|font-(?:mono|sans|semibold|bold|medium)|"
    r"tracking-.*|leading-.*|opacity-.*|shadow(?:-.*)?|ring(?:-.*)?|"
    r"stroke-(?:zinc|emerald|rose|dasharray)-.*|"
    r"hover:.*|focus:.*|disabled:.*|placeholder:.*|col-span-.*|"
    r"overflow-.*|whitespace-.*|cursor-.*|select-.*|transition.*|block|inline-flex|hidden|relative|absolute"
    r")$"
)


def _defined_css_classes() -> set[str]:
    classes: set[str] = set()
    for css in FRONTEND_DIR.rglob("*.css"):
        if any(part in css.parts for part in ("node_modules", ".next", "out")):
            continue
        classes.update(re.findall(r"\.([a-zA-Z_-][a-zA-Z0-9_-]*)", css.read_text(encoding="utf-8")))
    return classes


def _iter_frontend_ts_files() -> list[Path]:
    files = list(FRONTEND_DIR.rglob("*.tsx")) + list(FRONTEND_DIR.rglob("*.ts"))
    return sorted(
        p
        for p in files
        if not any(part in p.parts for part in ("node_modules", ".next", "out"))
    )


def _has_tailwind_toolchain() -> bool:
    pkg = json.loads((FRONTEND_DIR / "package.json").read_text(encoding="utf-8"))
    deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
    return any("tailwind" in name for name in deps)


def test_no_unresolved_tailwind_utility_classes() -> None:
    if _has_tailwind_toolchain():
        return
    defined = _defined_css_classes()
    unresolved: dict[str, list[str]] = {}
    for path in _iter_frontend_ts_files():
        rel = path.relative_to(REPO_ROOT).as_posix()
        if rel in _PENDING_ISSUE_89_FILES:
            continue
        text = path.read_text(encoding="utf-8")
        hits: set[str] = set()
        for match in re.finditer(r'className\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', text):
            val = match.group(1) or match.group(2) or ""
            for tok in val.split():
                if tok not in defined and _TAILWIND_UTILITY_RE.match(tok):
                    hits.add(tok)
        for match in re.finditer(r"className\s*=\s*\{([^}]+)\}", text):
            for s in re.findall(r"[\"']([^\"']+)[\"']", match.group(1)):
                for tok in s.split():
                    if tok not in defined and _TAILWIND_UTILITY_RE.match(tok):
                        hits.add(tok)
        if hits:
            unresolved[rel] = sorted(hits)
    assert not unresolved, f"Unresolved Tailwind utility classes found: {unresolved}"


def test_panel_semantic_classes_defined_in_globals_css() -> None:
    defined = _defined_css_classes()
    required = {
        "agent-panel",
        "agent-header",
        "agent-title",
        "agent-role-select",
        "agent-controls",
        "agent-prompt-input",
        "agent-run-btn",
        "agent-status",
        "agent-error",
        "agent-refusal",
        "agent-refusal-message",
        "agent-summary",
        "agent-stream",
        "agent-step",
        "agent-artifact",
        "dag-panel",
        "dag-header",
        "dag-title",
        "dag-actions",
        "dag-add-btn",
        "dag-run-btn",
        "dag-error",
        "dag-empty",
        "dag-planner",
        "dag-planner-row",
        "dag-plan-input",
        "dag-plan-btn",
        "dag-plan-status",
        "dag-plan-label",
        "dag-plan-stream",
        "dag-list",
        "dag-item",
        "dag-node-card",
        "dag-status-completed",
        "dag-status-failed",
        "dag-status-queued",
        "dag-node-info",
        "dag-node-id",
        "dag-node-meta",
        "dag-edit-btn",
        "dag-remove-btn",
        "dag-node-error",
        "dag-artifact",
        "dag-editor",
        "dag-dep-chip",
        "is-active",
        "dag-params-input",
        "dag-params-error",
        "dag-thread-section",
        "dag-thread-btn",
        "dag-thread-path",
        "dag-cancel-btn",
        "dag-save-btn",
        "dag-remove-error",
        "dag-edge--neutral",
        "dag-edge--blocked",
        "dag-edge--ok",
        "dag-edge--fail",
    }
    missing = sorted(required - defined)
    assert not missing, f"Missing CSS classes in frontend styles: {missing}"


def test_panel_helpers_return_defined_classes() -> None:
    defined = _defined_css_classes()
    dag_text = (FRONTEND_DIR / "components" / "trinity" / "DagRunPanel.tsx").read_text(
        encoding="utf-8"
    )
    assert "STATUS_STYLES" in dag_text
    assert "dag-status-completed" in dag_text
    assert "dag-edge--ok" in dag_text
    for tok in ("dag-status-completed", "dag-status-failed", "dag-status-queued"):
        assert tok in defined

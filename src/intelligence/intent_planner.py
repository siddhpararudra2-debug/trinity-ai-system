"""LLM integration seam for prompt intent routing and workflow planning.

The shipped build is fully deterministic: ``llm_parse_intent_and_plan``
delegates to the rule-based router and fixed-template planner and makes no
model or external API call. A later LLM integration replaces that single
function body (marked ``LLM INTEGRATION POINT``) while keeping the structured
``{intent, plan}`` contract unchanged. See ``docs/LLM_INTEGRATION.md``.
"""

from __future__ import annotations

from typing import Any

from src.intelligence.router import route_prompt
from src.intelligence.workflow_planner import plan_workflow


def llm_parse_intent_and_plan(
    prompt: str,
    *,
    mode: str | None = None,
    engine: str | None = None,
) -> dict[str, Any]:
    """Parse a prompt into structured intent and an executable workflow plan.

    LLM INTEGRATION POINT: this is the single seam a future model-backed
    implementation replaces. The shipped implementation delegates to the
    deterministic rule-based ``route_prompt`` and fixed-template
    ``plan_workflow`` — no LLM, external API, or fabricated output is used.

    Return contract::

        {
            "intent": {"engine": str, "params": {"operation": str, "parameters": dict}},
            "plan": {"template": str, "steps": [{"id", "engine", "operation",
                                                  "parameters", "depends_on",
                                                  "status"}, ...]},
        }

    A replacement must return the same shape with validated engine names,
    operations and structured engine parameters; raw model text is never sent
    to an engine.
    """
    # LLM INTEGRATION POINT — replace these two deterministic calls with a
    # model-backed proposal validated against the typed engine contracts.
    # Keep the return shape {"intent": {engine, params}, "plan": {template, steps}}.
    intent = route_prompt(prompt, mode=mode, engine=engine)
    plan = plan_workflow(intent)
    return {
        "intent": intent,
        "plan": plan,
    }

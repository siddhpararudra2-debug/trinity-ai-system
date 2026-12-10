"""G7: compare against the saved baseline before replacing it."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.eval import plans, run


def test_edited_better_baseline_is_flagged_and_new_results_are_saved_after_comparison(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys,
) -> None:
    results_path = tmp_path / "results.json"
    results_path.write_text(
        json.dumps(
            [
                {
                    "id": "eval-001",
                    "domain": "math",
                    "verdict": "PASS",
                    "detail": "baseline edited to look better than reality",
                }
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(run, "EVAL_RESULTS_PATH", str(results_path))
    monkeypatch.setattr(run, "EVAL_SAVE_SCORES", True)
    monkeypatch.setattr(run, "EVAL_FLAG_REGRESSIONS", True)
    monkeypatch.setattr(
        run,
        "load_prompts",
        lambda _path: [
            {"id": "eval-001", "domain": "math", "prompt": "Solve x=1", "source": "test"}
        ],
    )
    monkeypatch.setattr(
        plans,
        "run_plan",
        lambda _record: {
            "id": "eval-001",
            "domain": "math",
            "verdict": "FAIL",
            "detail": "actual run failed",
        },
    )

    exit_code = run.main([])
    output = capsys.readouterr().out

    assert exit_code == 1
    assert "REGRESSION" in output
    assert "eval-001 changed from PASS to FAIL" in output
    saved = json.loads(results_path.read_text(encoding="utf-8"))
    assert saved[0]["verdict"] == "FAIL"
    assert saved[0]["detail"] == "actual run failed"

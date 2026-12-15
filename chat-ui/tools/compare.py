"""Compare baseline and integrated chat UI screenshots.

Usage:
    python chat-ui/tools/compare.py

Stable screenshots hide the video and freeze motion, so any remaining pixel
difference is caused by markup/CSS changes. A JSON report is written next to
the images and per-image diff PNGs are written to chat-ui/diff/.
"""

from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageChops

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BASELINE = ROOT / "baseline"
INTEGRATED = ROOT / "integrated"
DIFF = ROOT / "diff"


def main() -> int:
    DIFF.mkdir(exist_ok=True)
    report: dict[str, dict[str, object]] = {}
    for baseline_path in sorted(BASELINE.glob("*-stable.png")):
        integrated_path = INTEGRATED / baseline_path.name
        assert integrated_path.exists(), f"missing integrated screenshot: {integrated_path}"
        baseline = Image.open(baseline_path).convert("RGB")
        integrated = Image.open(integrated_path).convert("RGB")
        assert baseline.size == integrated.size, (
            f"{baseline_path.name}: {baseline.size} != {integrated.size}"
        )
        diff = ImageChops.difference(baseline, integrated)
        bbox = diff.getbbox()
        total = baseline.size[0] * baseline.size[1]
        colors = diff.getcolors(maxcolors=total) or []
        changed = sum(count for count, color in colors if color != (0, 0, 0))
        report[baseline_path.name] = {
            "changed_pixels": changed,
            "total_pixels": total,
            "changed_percent": round(changed / total * 100, 4),
            "diff_bbox": list(bbox) if bbox else None,
        }
        if bbox:
            diff.save(DIFF / baseline_path.name)
    (ROOT / "comparison.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

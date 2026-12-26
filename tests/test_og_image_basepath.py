from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_og_image_url_includes_basepath() -> None:
    layout = (ROOT / "frontend" / "app" / "layout.tsx").read_text(encoding="utf-8")
    assert "/app/og-image.png" in layout
    # Both openGraph and twitter images use the basePath-aware constant.
    assert layout.count("ogImageUrl") >= 3
    assert (ROOT / "frontend" / "public" / "og-image.png").is_file()

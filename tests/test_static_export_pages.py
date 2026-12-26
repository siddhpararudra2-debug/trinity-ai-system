"""QA-025.2 smoke guard: /app/projects and /app/trust must fetch at runtime.

Static export runs before the backend starts, so any build-time server fetch
would freeze a backend-failure notice into out/. These pages must be thin
server wrappers (metadata only) around client components using TRINITY_API_URL.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend" / "app"


def test_projects_and_trust_are_runtime_client_pages() -> None:
    for page, client, endpoint in [
        ("projects", "ProjectsClient.tsx", "/cad/catalog"),
        ("trust", "TrustClient.tsx", "/trust"),
    ]:
        page_src = (FRONTEND / page / "page.tsx").read_text(encoding="utf-8")
        client_src = (FRONTEND / page / client).read_text(encoding="utf-8")
        # No build-time server fetch or server-only API origin in either file.
        assert "TRINITY_SERVER_API_URL" not in page_src
        assert "TRINITY_SERVER_API_URL" not in client_src
        assert "no-store" not in page_src
        assert "'use client'" in client_src
        assert "TRINITY_API_URL" in client_src
        assert endpoint in client_src
        # No hardcoded backend origin leaks into user-visible copy.
        assert "127.0.0.1:8000" not in client_src
        assert "could not be read from" not in client_src

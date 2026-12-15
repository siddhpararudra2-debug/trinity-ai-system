#!/usr/bin/env python3
"""Entry point for the PyInstaller-bundled Trinity API.

The API is the whole product: it serves the chat UI at "/" and the Next.js
static export under "/app". The launcher sets TRINITY_CHAT_UI_DIR /
TRINITY_UI_DIR / TRINITY_NATIVE_EXEC / TRINITY_STORAGE_ROOT before starting
this. When the env is absent, this resolves the portable layout relative to
the bundled executable so a directly-started api/trinity-api.exe still
serves both UIs.

Imports src.main only after the layout is configured: src.main reads the
UI directories at import time.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import uvicorn


def _bundle_root() -> Path:
    if getattr(sys, "frozen", False):
        # onedir layout: <bundle>/api/trinity-api.exe
        return Path(sys.executable).resolve().parent.parent
    return Path(__file__).resolve().parent.parent


def _set_ui_defaults() -> None:
    root = _bundle_root()
    if not os.getenv("TRINITY_CHAT_UI_DIR"):
        candidates = [root / "chat-ui"]
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "chat-ui")
        for candidate in candidates:
            if (candidate / "chatbot.ui.html").is_file():
                os.environ["TRINITY_CHAT_UI_DIR"] = str(candidate)
                break
    if not os.getenv("TRINITY_UI_DIR") and (root / "web").is_dir():
        os.environ["TRINITY_UI_DIR"] = str(root / "web")


_set_ui_defaults()

import src.main  # noqa: E402  (layout env must be set before this import)


def main() -> None:
    host = os.getenv("TRINITY_API_HOST", "127.0.0.1")
    port = int(os.getenv("TRINITY_API_PORT", "8000"))
    uvicorn.run(
        src.main.app,
        host=host,
        port=port,
        log_level="info",
    )


if __name__ == "__main__":
    raise SystemExit(main())

"""End-to-end smoke check for a packaged Trinity distribution.

Run against a distribution directory:
  windows: native/ + api/ + web/ + chat-ui/  (Trinity.exe daemon included)
  linux:   api/ + web/ + chat-ui/            (M16 - no native daemon)

Starts the bundled trinity-api binary with the layout's environment, then
asserts, in order:
  1. /api/health answers (the process is genuinely up)
  2. / serves the chat UI and /chatbot.ui.js is readable
  3. /app/ serves the Next export, /app/projects works, and every exported
     page + asset loads through the /app mount
  4. an engine execution answers -- through the bundled native bridge on
     Windows, through the Python math engine on Linux
  5. (linux) a native-only capability refuses with the honest
     capability_unavailable reason inside the frozen bundle -- absence
     must be stated, never papered over
  6. the OpenCascade kernel works IN THE BUNDLE: the catalog reports
     step as available and a real STEP export produces OCCT stats
     (M11 - the bundle without a working kernel fails the smoke)
  7. the updater route answers with the availability shape (M13 -
     offline is fine: available:false with a reason)

Exit code 0 only when every step really answered -- the same rule the
desktop startup probe follows.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REQUIRED_DIRS_BY_PLATFORM = {
    "windows": ("native", "api", "web", "chat-ui"),
    "linux": ("api", "web", "chat-ui"),
}


def _get(url: str, timeout: float = 5.0) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("dist", help="path to the assembled distribution directory")
    parser.add_argument("--port", type=int, default=8241)
    parser.add_argument(
        "--platform", choices=sorted(REQUIRED_DIRS_BY_PLATFORM), default="windows",
        help="which bundle layout this is (default: windows, unchanged)")
    args = parser.parse_args()

    dist = Path(args.dist).resolve()
    required = REQUIRED_DIRS_BY_PLATFORM[args.platform]
    missing = [d for d in required if not (dist / d).is_dir()]
    if missing:
        print(f"FAIL: distribution missing: {missing}", file=sys.stderr)
        return 1
    api_name = "trinity-api.exe" if args.platform == "windows" else "trinity-api"
    api_bin = dist / "api" / api_name
    if not api_bin.is_file():
        print(f"FAIL: {api_bin} not found", file=sys.stderr)
        return 1
    for name in ("chatbot.ui.html", "chatbot.ui.js"):
        if not (dist / "chat-ui" / name).is_file():
            print(f"FAIL: chat-ui/{name} not found", file=sys.stderr)
            return 1
    if args.platform == "windows":
        launcher = dist / "Trinity.bat"
        if not launcher.is_file():
            print("FAIL: Trinity.bat launcher not found", file=sys.stderr)
            return 1
        text = launcher.read_text(encoding="utf-8", errors="replace")
        if "TRINITY_CHAT_UI_DIR=%HERE%chat-ui" not in text:
            print("FAIL: launcher does not point at chat-ui/", file=sys.stderr)
            return 1
        if "http://127.0.0.1:%TRINITY_API_PORT%/" not in text:
            print("FAIL: launcher does not open the chat UI at /", file=sys.stderr)
            return 1
    else:
        launcher = dist / "trinity.sh"
        if not launcher.is_file():
            print("FAIL: trinity.sh launcher not found", file=sys.stderr)
            return 1
        text = launcher.read_text(encoding="utf-8", errors="replace")
        if 'TRINITY_CHAT_UI_DIR="$HERE/chat-ui"' not in text:
            print("FAIL: launcher does not point at chat-ui/", file=sys.stderr)
            return 1
        if "http://127.0.0.1:$TRINITY_API_PORT/" not in text:
            print("FAIL: launcher does not report the chat UI at /", file=sys.stderr)
            return 1

    env = os.environ.copy()
    env["TRINITY_API_PORT"] = str(args.port)
    env["TRINITY_UI_DIR"] = str(dist / "web")
    env["TRINITY_CHAT_UI_DIR"] = str(dist / "chat-ui")
    env["TRINITY_STORAGE_ROOT"] = str(dist.parent / "smoke-data" / dist.name)
    # User data lives NEXT TO nothing the installer owns: keep the
    # package read-only by putting storage in the smoke scratch space
    # (the real launcher uses %LOCALAPPDATA% on Windows and
    # ~/.local/share on Linux).
    if args.platform == "windows":
        env["TRINITY_NATIVE_EXEC"] = str(dist / "native" / "Trinity.exe")
        env["TRINITY_QT_BIN"] = str(dist / "native")
    # Linux: deliberately no TRINITY_NATIVE_EXEC -- Python fallbacks may
    # serve supported operations, while native-only operations must refuse
    # honestly; that refusal is what step 5 below proves.

    # The API's own log is the only evidence when the frozen process dies
    # at startup (it used to go to DEVNULL). Keep it next to the smoke
    # data and print its tail when the health poll times out.
    api_log_path = dist.parent / "smoke-data" / f"{dist.name}-api.log"
    api_log_path.parent.mkdir(parents=True, exist_ok=True)
    api_log = api_log_path.open("w", encoding="utf-8", errors="replace")

    proc = subprocess.Popen(
        [str(api_bin)],
        stdout=api_log,
        stderr=subprocess.STDOUT,
        env=env,
    )
    findings: list[str] = []
    try:
        base = f"http://127.0.0.1:{args.port}"
        healthy = False
        for _ in range(90):
            time.sleep(0.5)
            try:
                body = json.loads(urllib.request.urlopen(
                    f"{base}/api/health", timeout=2).read())
                healthy = body.get("status") == "ok"
                break
            except Exception:  # noqa: BLE001 - polling until responsive
                continue
        if not healthy:
            print("FAIL: /api/health never answered", file=sys.stderr)
            api_log.flush()
            tail = api_log_path.read_text(
                encoding="utf-8", errors="replace").splitlines()[-40:]
            if tail:
                print("--- bundled api log (tail) ---", file=sys.stderr)
                for line in tail:
                    print(line, file=sys.stderr)
            return 1
        findings.append("health ok")

        code, page = _get(f"{base}/")
        if code != 200 or "chatbot.ui.js" not in page:
            print(f"FAIL: / did not serve the chat UI ({code}, {len(page)} bytes)", file=sys.stderr)
            return 1
        code, script = _get(f"{base}/chatbot.ui.js")
        if code != 200 or "API_BASE" not in script:
            print(f"FAIL: /chatbot.ui.js served {code} ({len(script)} bytes)", file=sys.stderr)
            return 1
        findings.append("chat UI served")

        code, page = _get(f"{base}/app/")
        if code != 200 or "Trinity" not in page:
            print(f"FAIL: /app/ served {code} ({len(page)} bytes)", file=sys.stderr)
            return 1
        code, page = _get(f"{base}/app/projects")
        if code != 200 or "Trinity" not in page:
            print(f"FAIL: /app/projects served {code} ({len(page)} bytes)", file=sys.stderr)
            return 1
        findings.append("workspace served")

        # Every page the Next export produced, plus every /app asset the
        # home page references. A stale export that only works at /app/
        # must not pass as a shipped workspace.
        web = dist / "web"
        pages = 0
        for html in sorted(web.rglob("*.html")):
            relative = html.relative_to(web).as_posix()
            if relative in {"404.html", "_not-found.html"}:
                continue
            route = "/app/" if relative == "index.html" else "/app/" + relative[: -len(".html")]
            code, body = _get(base + route)
            if code != 200 or "Trinity" not in body:
                print(f"FAIL: {route} served {code} ({len(body)} bytes)", file=sys.stderr)
                return 1
            pages += 1
        assets = {
            match
            for match in re.findall(r'(?:src|href)="(/app/[^"#]+)"', page)
            if not match.endswith(".html")
        }
        for asset in sorted(assets):
            code, _ = _get(base + asset)
            if code != 200:
                print(f"FAIL: asset {asset} served {code}", file=sys.stderr)
                return 1
        findings.append(f"{pages} workspace pages + {len(assets)} assets ok")

        if args.platform == "windows":
            body = json.dumps({
                "engine": "research", "operation": "search",
                "parameters": {"query": "package smoke probe"},
            }).encode()
        else:
            # Linux: the probe answers through the Python math engine —
            # the native bridge is absent from this bundle by design.
            body = json.dumps({
                "engine": "math", "operation": "evaluate",
                "parameters": {"expression": "2+3"},
            }).encode()
        req = urllib.request.Request(
            f"{base}/api/execute", data=body,
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            out = json.loads(resp.read())
        if resp.status != 200 or not out.get("success"):
            print(f"FAIL: engine probe refused: {out.get('errors')}", file=sys.stderr)
            return 1
        findings.append("engine probe ok")

        # --- M16 (linux): absence must be stated, never papered over ----
        # Python fallbacks are intentionally available for PCB validation
        # and other supported operations. Probe a vision operation that is
        # explicitly native-only instead, and require its honest
        # capability_unavailable refusal inside the frozen bundle.
        if args.platform == "linux":
            body = json.dumps({
                "engine": "vision", "operation": "geometry_extract",
                "parameters": {},
            }).encode()
            req = urllib.request.Request(
                f"{base}/api/execute", data=body,
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                out = json.loads(resp.read())
            codes = [e.get("code") for e in (out.get("errors") or [])]
            if out.get("success") or "capability_unavailable" not in codes:
                print(f"FAIL: linux bundle must refuse native-only "
                      f"engines honestly: {out}", file=sys.stderr)
                return 1
            findings.append("native-only refusal honest")

        # --- M11: the bundled OpenCascade kernel must genuinely work ------
        # The catalog is pure registry read; `step` flips to available only
        # when OCP imports inside the frozen bundle.
        with urllib.request.urlopen(f"{base}/api/cad/catalog", timeout=30) as resp:
            catalog = json.loads(resp.read())
        step_avail = (catalog.get("outputs") or {}).get("step", {})
        if not step_avail.get("available"):
            print(f"FAIL: catalog does not report step available "
                  f"(kernel missing in bundle): {step_avail}", file=sys.stderr)
            return 1
        findings.append("kernel catalog ok")

        body = json.dumps({
            "engine": "cad", "operation": "generate",
            "parameters": {"outputs": ["step"]},
        }).encode()
        req = urllib.request.Request(
            f"{base}/api/execute", data=body,
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=180) as resp:
            out = json.loads(resp.read())
        step_stats = (out.get("result") or {}).get("step") or {}
        if resp.status != 200 or not out.get("success") or not step_stats.get("volume_mm3"):
            print(f"FAIL: bundled STEP export refused or empty: "
                  f"{out.get('errors') or step_stats}", file=sys.stderr)
            return 1
        findings.append(
            "step export ok (volume_mm3={:.1f}, kernel={})".format(
                step_stats["volume_mm3"], step_stats.get("kernel", "?")))

        # --- M13: the updater route must answer, and honestly -----------
        # Offline runner: 'available': False with a reason is fine - the
        # route must EXIST and respond with the availability shape.
        code, body = _get(f"{base}/api/update/check", timeout=30)
        if code != 200 or '"available"' not in body:
            print(f"FAIL: /api/update/check answered {code}: "
                  f"{body[:120]}", file=sys.stderr)
            return 1
        findings.append("update route ok")
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        api_log.close()

    print("SMOKE OK:", "; ".join(findings))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

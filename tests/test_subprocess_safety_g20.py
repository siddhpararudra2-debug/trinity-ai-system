"""G20: timeout, per-job cwd, scrubbed env, output size for toolchains."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from src.engines.firmware import (
    _MAX_TOOLCHAIN_OUTPUT_CHARS,
    _cap_output,
    _clean_toolchain_env,
    _run_gcc_syntax,
    _run_platformio,
)


def test_platformio_subprocess_uses_per_job_cwd_clean_env_timeout_and_capped_output(monkeypatch, tmp_path) -> None:
    captured: dict = {}

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        captured.update(kwargs)
        return subprocess.CompletedProcess(argv, 0, stdout="x" * (_MAX_TOOLCHAIN_OUTPUT_CHARS + 500), stderr="")

    monkeypatch.setenv("OPENAI_API_KEY", "secret-should-not-pass")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret-should-not-pass")
    monkeypatch.setenv("TRINITY_JWT_SECRET", "secret-should-not-pass")
    monkeypatch.setenv("GITHUB_TOKEN", "secret-should-not-pass")
    monkeypatch.setattr("src.engines.firmware.subprocess.run", fake_run)

    returncode, output = _run_platformio(
        {"name": "pio", "kind": "platformio", "argv": ["pio"]},
        "int main(void) { return 0; }",
        {},
    )
    assert returncode == 0
    assert captured["timeout"] == pytest.approx(600.0) or captured["timeout"] > 0
    project = Path(captured["cwd"])
    assert project.name.startswith("trinity_fw_pio_")
    assert captured["cwd"] == project
    project_dir = Path(captured["argv"][captured["argv"].index("--project-dir") + 1])
    assert project_dir == project
    assert project_dir.name.startswith("trinity_fw_pio_")
    assert captured["check"] is False
    assert captured["env"]["TEMP"].startswith(str(project))
    assert captured["env"]["TMP"].startswith(str(project))
    assert captured["env"]["HOME"].startswith(str(project))
    assert captured["env"]["USERPROFILE"].startswith(str(project))
    assert captured["env"]["XDG_CACHE_HOME"].startswith(str(project))
    assert "PATH" in captured["env"]
    assert "OPENAI_API_KEY" not in captured["env"]
    assert "ANTHROPIC_API_KEY" not in captured["env"]
    assert "TRINITY_JWT_SECRET" not in captured["env"]
    assert "GITHUB_TOKEN" not in captured["env"]
    assert len(output) <= _MAX_TOOLCHAIN_OUTPUT_CHARS + 100
    assert "truncated" in output


def test_gcc_subprocess_is_also_limited_cwd_scrubbed_and_timed(monkeypatch) -> None:
    captured: dict = {}

    def fake_run(argv, **kwargs):
        captured.update(kwargs)
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="x" * (_MAX_TOOLCHAIN_OUTPUT_CHARS + 100))

    monkeypatch.setattr("src.engines.firmware.subprocess.run", fake_run)
    returncode, output = _run_gcc_syntax({"name": "gcc", "kind": "gcc_syntax", "argv": ["gcc"]}, "int main(void){}")
    assert returncode == 0
    assert captured["timeout"] > 0
    assert Path(captured["cwd"]).name.startswith("trinity_fw_gcc_")
    assert "OPENAI_API_KEY" not in captured["env"]
    assert len(output) <= _MAX_TOOLCHAIN_OUTPUT_CHARS + 100
    assert "truncated" in output


def test_clean_toolchain_env_removes_secrets_and_points_caches_inside_job(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setenv("TRINITY_MODEL_API_KEY", "x")
    monkeypatch.setenv("PATH", os.environ.get("PATH", ""))
    env = _clean_toolchain_env(tmp_path)
    assert env["PATH"]
    assert not ({"OPENAI_API_KEY", "TRINITY_MODEL_API_KEY", "ANTHROPIC_API_KEY", "GITHUB_TOKEN"} & set(env))
    for key in ("HOME", "USERPROFILE", "TEMP", "TMP", "XDG_CACHE_HOME"):
        assert Path(env[key]).is_relative_to(tmp_path)


def test_cap_output_keeps_bounded_tail_with_truncation_marker() -> None:
    output = "a" * (_MAX_TOOLCHAIN_OUTPUT_CHARS + 1000) + "END"
    capped = _cap_output(output)
    assert len(capped) <= _MAX_TOOLCHAIN_OUTPUT_CHARS + 100
    assert capped.endswith("END")
    assert "truncated" in capped


def test_hanging_build_is_killed_on_time_and_files_stay_in_job_directory(monkeypatch, tmp_path: Path) -> None:
    script = tmp_path / "hanging_pio.py"
    script.write_text(
        "import os,sys,time,pathlib\n"
        "args=sys.argv\n"
        "project=pathlib.Path(args[args.index('--project-dir')+1])\n"
        "print('CWD', os.getcwd(), flush=True)\n"
        "print('PROJECT', project, flush=True)\n"
        "print('CWD_INSIDE', os.getcwd() == str(project), flush=True)\n"
        "(project / 'started').write_text('yes')\n"
        "time.sleep(30)\n"
        "(project / 'finished').write_text('no')\n",
        encoding="utf-8",
    )
    monkeypatch.setattr("src.engines.firmware._TOOLCHAIN_TIMEOUT_S", 0.25)
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        _run_platformio(
            {"name": "hanging-pio", "kind": "platformio", "argv": [sys.executable, str(script)]},
            "int main(void) { return 0; }",
            {},
        )
    elapsed = time.monotonic() - started
    assert elapsed < 5.0, elapsed
    # The external `pio` process receives no working-directory escape; its
    # scratch root is a fresh tempfile.mkdtemp job directory. No files are
    # created in the caller's current directory or supplied tmp_path.
    assert not (Path.cwd() / "started").exists()
    assert not (tmp_path / "started").exists()
    assert not (tmp_path / "finished").exists()

"""G19: pio_platform + pio_board cannot inject extra PlatformIO content."""

from __future__ import annotations

from typing import Any

import pytest

from src.engines.firmware import FirmwareError, _pio_value, _run_platformio

BAD_VALUES = [
    "esp32dev\n[env:evil]",
    "esp32dev\r\nplatform=x",
    "esp32dev=",
    "esp32dev=x",
    "esp32dev\nplatform=x",
    "esp32dev extra",
    "esp32dev;platform=x",
    "esp32dev[evil]",
    "esp32dev#comment",
    "esp32dev=",
    "",
]


@pytest.mark.parametrize("value", BAD_VALUES)
def test_pio_platform_and_board_reject_newlines_equals_and_unsafe_characters(value: str) -> None:
    for name in ("pio_platform", "pio_board"):
        with pytest.raises(FirmwareError, match=name):
            _pio_value(value, name)


def test_safe_values_accepted() -> None:
    assert _pio_value("espressif32", "pio_platform") == "espressif32"
    assert _pio_value("espressif32@6.9.0", "pio_platform") == "espressif32@6.9.0"
    assert _pio_value("esp32dev", "pio_board") == "esp32dev"
    assert _pio_value("nucleo_f429zi", "pio_board") == "nucleo_f429zi"
    assert _pio_value("esp32-s3-devkitc-1", "pio_board") == "esp32-s3-devkitc-1"


@pytest.mark.parametrize("key", ["pio_platform", "pio_board"])
@pytest.mark.parametrize("value", ["esp32dev\n[env:evil]\nplatform=x", "esp32dev=", "x\r\nplatform=x"])
def test_run_platformio_rejects_injection_before_spawning_or_writing_extra_sections(
    monkeypatch, key: str, value: str
) -> None:
    called = False

    def fake_run(*_args, **_kwargs):
        nonlocal called
        called = True
        raise AssertionError("subprocess must not run for invalid PlatformIO value")

    monkeypatch.setattr("src.engines.firmware.subprocess.run", fake_run)
    params: dict[str, Any] = {"pio_platform": "espressif32", "pio_board": "esp32dev", key: value}
    with pytest.raises(FirmwareError) as refused:
        _run_platformio({"name": "pio", "kind": "platformio", "argv": ["pio"]}, "int main(void){return 0;}", params)
    message = str(refused.value)
    assert key in message
    assert "newline" in message or "'='" in message or "=" in message
    assert "allowed" in message.lower() or "rejected" in message.lower()
    assert called is False

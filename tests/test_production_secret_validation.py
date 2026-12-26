import os
import subprocess
import sys

import pytest

from src.core.config import validate_production_secrets

REAL = {
    "jwt_secret": "x" * 48,
    "razorpay_key_secret": "real-rzp-secret",
    "razorpay_webhook_secret": "whsec_real",
    "trinity_secret_key": "y" * 48,
}


def test_production_missing_secrets_fail_fast_with_names() -> None:
    with pytest.raises(ValueError) as exc:
        validate_production_secrets(
            "production",
            jwt_secret="",
            razorpay_key_secret="",
            razorpay_webhook_secret="",
            trinity_secret_key="",
        )
    msg = str(exc.value)
    for name in ("TRINITY_JWT_SECRET", "RAZORPAY_KEY_SECRET", "RAZORPAY_WEBHOOK_SECRET", "TRINITY_SECRET_KEY"):
        assert name in msg


def test_production_dummy_secrets_rejected() -> None:
    with pytest.raises(ValueError):
        validate_production_secrets(
            "production",
            jwt_secret="jwt-dummy-secret-key-minimum-32-chars",
            razorpay_key_secret="rzp_test_secret_dummy",
            razorpay_webhook_secret="whsec_dummy",
            trinity_secret_key="change-this-to-a-secure-random-value",
        )


def test_production_short_jwt_rejected() -> None:
    with pytest.raises(ValueError, match="TRINITY_JWT_SECRET"):
        validate_production_secrets("production", **{**REAL, "jwt_secret": "short"})


def test_production_real_secrets_pass() -> None:
    validate_production_secrets("production", **REAL)  # no raise


def test_development_and_tests_unaffected() -> None:
    # Dev fallback behaviour: empty/dummy values are fine outside production.
    validate_production_secrets("development", jwt_secret="", razorpay_key_secret="", razorpay_webhook_secret="", trinity_secret_key="")


def test_dummy_env_not_loaded_under_explicit_production() -> None:
    env = {k: v for k, v in os.environ.items() if k not in ("TRINITY_LOAD_DUMMY_ENV",)}
    env["TRINITY_ENV"] = "production"
    env.pop("TRINITY_JWT_SECRET", None)
    out = subprocess.run(
        [sys.executable, "-c", "from src.core.config import JWT_SECRET, DUMMY_ENV_LOADED; print(repr(JWT_SECRET), DUMMY_ENV_LOADED)"],
        capture_output=True, text=True, env=env, cwd=os.getcwd(), timeout=120,
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().startswith("''"), out.stdout
    assert "False" in out.stdout

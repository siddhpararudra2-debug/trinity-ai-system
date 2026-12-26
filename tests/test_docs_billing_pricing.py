"""Docs/config guard: GO_LIVE.md billing pricing must match config.py and .env.dummy."""

from __future__ import annotations

from pathlib import Path

from src.api.billing import _plan_catalog
from src.core.config import (
    RAZORPAY_CGST_RATE,
    RAZORPAY_GST_RATE,
    RAZORPAY_PLAN_ANNUAL_DAYS,
    RAZORPAY_PLAN_ANNUAL_PRICE_INR,
    RAZORPAY_PLAN_MONTHLY_DAYS,
    RAZORPAY_PLAN_MONTHLY_PRICE_INR,
    RAZORPAY_PLAN_TRIAL_DAYS,
    RAZORPAY_PLAN_TRIAL_PRICE_INR,
    RAZORPAY_SGST_RATE,
)

ROOT = Path(__file__).resolve().parents[1]


def test_go_live_pricing_matches_config_and_billing_catalog() -> None:
    go_live = (ROOT / "GO_LIVE.md").read_text(encoding="utf-8")

    # Stale prices/quotas must not reappear.
    for stale in ("₹299", "₹3299", "1 job", "5 jobs", "10 jobs"):
        assert stale not in go_live, f"stale billing copy {stale!r} in GO_LIVE.md"

    # Authoritative prices, periods, and GST split from config.py.
    assert f"₹{RAZORPAY_PLAN_TRIAL_PRICE_INR}" in go_live
    assert f"{RAZORPAY_PLAN_TRIAL_DAYS} days" in go_live
    assert f"₹{RAZORPAY_PLAN_MONTHLY_PRICE_INR}" in go_live
    assert f"{RAZORPAY_PLAN_MONTHLY_DAYS} days" in go_live
    assert f"₹{RAZORPAY_PLAN_ANNUAL_PRICE_INR}" in go_live
    assert f"{RAZORPAY_PLAN_ANNUAL_DAYS} days" in go_live
    assert f"{RAZORPAY_GST_RATE}% GST" in go_live
    assert f"{RAZORPAY_CGST_RATE}% CGST" in go_live
    assert f"{RAZORPAY_SGST_RATE}% SGST" in go_live

    catalog = _plan_catalog()
    prices = {entry["name"]: (entry["price_inr"], entry["period_days"]) for entry in catalog.values()}
    assert prices["Trial"] == (RAZORPAY_PLAN_TRIAL_PRICE_INR, RAZORPAY_PLAN_TRIAL_DAYS)
    assert prices["Pro monthly"] == (RAZORPAY_PLAN_MONTHLY_PRICE_INR, RAZORPAY_PLAN_MONTHLY_DAYS)
    assert prices["Pro annual"] == (RAZORPAY_PLAN_ANNUAL_PRICE_INR, RAZORPAY_PLAN_ANNUAL_DAYS)

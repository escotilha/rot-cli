"""Tests for the calculator: rate-table prefix matching, fail-loud row
filtering, and the annualized HTML renderer's computed figures."""
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "rot"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import rot_report  # noqa: E402
import rot_annual_html  # noqa: E402


CFG = rot_report.load_config()
RATES = CFG["api_rates_per_mtok"]


# ── rate_for: exact, prefix, synthetic, unknown ──

def test_rate_exact_match():
    assert rot_report.rate_for(CFG, "claude-fable-5")["input"] == 10.0
    assert rot_report.rate_for(CFG, "claude-opus-4-8")["input"] == 5.0
    assert rot_report.rate_for(CFG, "claude-sonnet-5")["input"] == 3.0


def test_rate_prefix_match_dated_ids():
    # dated snapshot IDs must hit the family row, not the default
    assert rot_report.rate_for(CFG, "claude-opus-4-8-20260115") is RATES["claude-opus-4-8"]
    assert rot_report.rate_for(CFG, "claude-haiku-4-5-20251001") is RATES["claude-haiku-4-5"]
    # longest prefix wins: sonnet-4-6-dated → sonnet-4-6, not bare sonnet
    assert rot_report.rate_for(CFG, "claude-sonnet-4-6-20251114") is RATES["claude-sonnet-4-6"]


def test_rate_synthetic_is_free():
    r = rot_report.rate_for(CFG, "<synthetic>")
    assert all(v == 0.0 for v in r.values())


def test_rate_unknown_falls_to_default():
    assert rot_report.rate_for(CFG, "gpt-9-mega") is RATES["default"]


# ── load_rows: unparseable ended_at is excluded when a cutoff is set ──

def test_load_rows_skips_undated_rows_under_cutoff(tmp_path, monkeypatch, capsys):
    ledger = tmp_path / "ledger.jsonl"
    now = dt.datetime.now(dt.timezone.utc)
    rows = [
        {"session_id": "good", "ended_at": now.isoformat()},
        {"session_id": "bad", "ended_at": "not-a-date"},
        {"session_id": "none", "ended_at": None},
    ]
    ledger.write_text("".join(json.dumps(r) + "\n" for r in rows))
    monkeypatch.setenv("ROT_LEDGER", str(ledger))

    got = rot_report.load_rows(since=now - dt.timedelta(days=1))
    assert [r["session_id"] for r in got] == ["good"]
    assert "skipped 2" in capsys.readouterr().err

    # without a cutoff nothing is filtered, undated rows included
    got_all = rot_report.load_rows()
    assert len(got_all) == 3


# ── annual HTML: figures computed from inputs, nothing hardcoded ──

def _annualized(value_lo, value_hi, rot_lo, rot_hi, cost=2400.0, seat=200.0):
    return {
        "measured_month": {"time_value_usd": 1, "hours_saved": 1, "sessions": 15},
        "seats": 1,
        "seat_monthly_usd": seat,
        "annual_cost_usd": cost,
        "scenarios": [
            {"activity": "50% sustained", "factor": 6.0,
             "annual_value_usd": value_lo, "annual_hours": 10, "annual_cost_usd": cost,
             "rot": rot_lo},
            {"activity": "70% sustained", "factor": 8.4,
             "annual_value_usd": value_hi, "annual_hours": 14, "annual_cost_usd": cost,
             "rot": rot_hi},
            {"activity": "peak run-rate", "factor": 12.0,
             "annual_value_usd": value_hi * 2, "annual_hours": 20, "annual_cost_usd": cost,
             "rot": rot_hi * 2},
        ],
    }


def test_annual_html_computes_rot_band():
    tuned = _annualized(120000, 168000, 50.0, 70.0)
    cons = _annualized(60000, 84000, 25.0, 35.0)
    out = rot_annual_html.render(tuned, cons)
    assert "a 25–35× return" in out
    assert "147" not in out  # the old hardcoded band must be gone


def test_annual_html_uses_seat_price_from_input():
    tuned = _annualized(1000, 2000, 5.0, 10.0, cost=6000.0, seat=500.0)
    cons = _annualized(500, 1000, 2.0, 4.0, cost=6000.0, seat=500.0)
    out = rot_annual_html.render(tuned, cons)
    assert "$500/mo seat" in out
    assert "$200" not in out

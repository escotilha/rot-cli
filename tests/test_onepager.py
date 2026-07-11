"""Tests for `rot onepager`: rendering, escaping, and the no-input path."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from rot import onepager, seed_demo  # noqa: E402


def _rep(flat=True, business=0.0):
    rep = {
        "period": "since 30d",
        "sessions": 42,
        "grounded": {
            "time_value_usd": 74253.57, "hours_saved": 742.5,
            "ai_hours_spent": 509.7, "compute_cost_usd_notional": 22931.79,
            "token_time_rot": 3.2,
        },
        "full_business": {
            "business_inputs_usd": {"cost_savings": business},
            "business_total_usd": business,
            "implementation_cost_usd": 0, "operating_cost_usd": 0,
            "full_rot": 5.0, "annotated": "assumption-driven",
        },
        "by_task": {"ship": {"sessions": 10, "compute_usd": 100.0,
                             "time_value_usd": 24000.0, "rot": 4.1}},
        "assumptions": {
            "hourly_rate_usd": 100,
            "task_counterfactual_multiplier": {"ship": 3.0, "general": 2.0},
            "compute_basis": "notional API-equivalent",
        },
    }
    if flat:
        rep["flat_plan"] = {
            "plan": "Claude Code Max", "monthly_usd": 200.0, "seats": 1,
            "months_in_window": 0.96, "cash_cost_usd": 191.42,
            "flat_plan_rot": 387.9, "full_flat_rot": 387.9,
            "basis": "real cash",
        }
    return rep


def test_render_flat_plan_hero_and_kpis():
    doc = onepager.render(_rep())
    assert "388×" in doc
    assert "$191" in doc            # cash cost in the narrative
    assert "$74.3K" in doc          # compact tile value
    assert "742 h" in doc           # hours tile (banker's rounding of 742.5)
    assert "SUPPLIED INPUTS" not in doc  # no business section without inputs


def test_render_notional_hero_without_flat_plan():
    doc = onepager.render(_rep(flat=False))
    assert "3.2×" in doc
    assert "AI compute (notional)" in doc


def test_render_business_section_when_supplied():
    doc = onepager.render(_rep(business=40000.0))
    assert "SUPPLIED INPUTS — NOT MEASURED" in doc
    assert "Cost Savings" in doc
    assert "5.0×" in doc


def test_render_escapes_user_strings():
    doc = onepager.render(_rep(), title="<script>x</script>",
                          prepared_for="<b>Board</b>")
    assert "<script>x</script>" not in doc
    assert "&lt;script&gt;" in doc
    assert "<b>Board</b>" not in doc


def test_usd_compact_contract():
    assert onepager.usd_compact(1284) == "$1,284"
    assert onepager.usd_compact(12900) == "$12.9K"
    assert onepager.usd_compact(4_200_000) == "$4.2M"


def test_main_no_input_end_to_end(tmp_path, monkeypatch):
    ledger = tmp_path / "ledger.jsonl"
    monkeypatch.setenv("ROT_LEDGER", str(ledger))
    assert seed_demo.main([]) == 0
    out = tmp_path / "onepager.html"
    rc = onepager.main(["--no-input", "--since", "90d", "--flat-cost", "200",
                        "--out", str(out), "--title", "Demo ROT"])
    assert rc == 0
    doc = out.read_text()
    assert "Demo ROT" in doc
    assert "GROUNDED" in doc


def test_main_no_rows_fails_loud(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ROT_LEDGER", str(tmp_path / "empty.jsonl"))
    rc = onepager.main(["--no-input", "--out", str(tmp_path / "x.html")])
    assert rc == 1
    assert "no ledger rows" in capsys.readouterr().err

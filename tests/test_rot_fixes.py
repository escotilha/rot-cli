"""Regression tests for the two HIGH-severity bugs found in the cto-swarm review.

Run: cd rot-cli && python -m pytest tests/ -q
(No pytest config yet — these are the first tests in the project.)
"""
import argparse
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "rot"))

import rot_report  # noqa: E402
from rot_html import render  # noqa: E402


# ── HIGH bug 1: parse_since() silently returned None on invalid input, causing
#    load_rows to apply no date filter and report ALL-time data. It must now reject. ──

@pytest.mark.parametrize("value", ["30d", "12h", "2w", "2026-01-01"])
def test_parse_since_valid_returns_datetime(value):
    import datetime as dt
    assert isinstance(rot_report.parse_since(value), dt.datetime)


def test_parse_since_empty_returns_none():
    assert rot_report.parse_since("") is None


@pytest.mark.parametrize("value", ["30x", "garbage", "5y", "abc", "10"])
def test_parse_since_invalid_raises(value):
    # The bug was a silent `return None`; the fix raises so the CLI fails loudly.
    with pytest.raises(argparse.ArgumentTypeError):
        rot_report.parse_since(value)


# ── HIGH/security bug 2: project names + task labels + title were interpolated into
#    the HTML report unescaped (project name = cwd basename → injectable). ──

def _min_report(by_task=None, by_project=None):
    return {
        "period": "since 30d",
        "sessions": 1,
        "grounded": {
            "token_time_rot": 5.0, "time_value_usd": 100,
            "compute_cost_usd_notional": 20, "hours_saved": 2, "ai_hours_spent": 1,
        },
        "by_task": by_task or {},
        "by_project": by_project or {},
        "assumptions": {"hourly_rate_usd": 150, "task_counterfactual_multiplier": {"general": 1.0}},
    }


def test_html_escapes_task_name():
    rep = _min_report(by_task={"<script>alert(1)</script>": {"sessions": 1, "time_value_usd": 10, "rot": 5}})
    out = render(rep, "ROT")
    assert "<script>alert(1)</script>" not in out
    assert "&lt;script&gt;" in out


def test_html_escapes_project_name():
    rep = _min_report(by_project={"<img src=x onerror=alert(2)>": {"sessions": 1, "time_value_usd": 10, "rot": 5}})
    out = render(rep, "ROT")
    assert "<img src=x onerror" not in out


def test_html_escapes_title():
    out = render(_min_report(), "<b>pwn</b>")
    assert "<b>pwn</b>" not in out
    assert "&lt;b&gt;pwn" in out

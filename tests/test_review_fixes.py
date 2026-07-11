"""Regression tests for the findings of the PR #2 independent review:
demo ledger protection, subagent-path guard, config-value hardening,
per-seat price fallback, data-quality surfacing, doctor resilience."""
import datetime as dt
import json
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "rot"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import rot_collect  # noqa: E402
import rot_report  # noqa: E402
import rot_annual_html  # noqa: E402
import seed_demo  # noqa: E402


# ── `rot demo` must never destroy a real ledger ──

def test_demo_refuses_real_ledger(tmp_path, monkeypatch, capsys):
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text(json.dumps({"session_id": "real-1", "ended_at": "x"}) + "\n")
    monkeypatch.setenv("ROT_LEDGER", str(ledger))
    assert seed_demo.main([]) == 2
    assert "refusing to overwrite" in capsys.readouterr().err
    assert "real-1" in ledger.read_text()  # untouched


def test_demo_overwrites_demo_ledger_and_honors_force(tmp_path, monkeypatch):
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text(json.dumps({"session_id": "demo-000"}) + "\n")
    monkeypatch.setenv("ROT_LEDGER", str(ledger))
    assert seed_demo.main([]) == 0  # demo-over-demo is fine
    ledger.write_text(json.dumps({"session_id": "real-1"}) + "\n")
    assert seed_demo.main(["--force"]) == 0  # explicit override works
    assert "demo-000" in ledger.read_text()


def test_demo_help_does_not_write(tmp_path, monkeypatch):
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text(json.dumps({"session_id": "real-1"}) + "\n")
    monkeypatch.setenv("ROT_LEDGER", str(ledger))
    with pytest.raises(SystemExit):
        seed_demo.main(["--help"])
    assert "real-1" in ledger.read_text()


# ── collect() refuses subagent transcripts (would clobber the parent row) ──

def test_collect_rejects_subagent_path(tmp_path):
    sub = tmp_path / "sess-1" / "subagents" / "agent-x.jsonl"
    sub.parent.mkdir(parents=True)
    sub.write_text(json.dumps({"type": "assistant", "sessionId": "sess-1",
                               "message": {"model": "claude-haiku-4-5",
                                           "usage": {"input_tokens": 1}}}) + "\n")
    with pytest.raises(ValueError, match="subagent transcript"):
        rot_collect.collect(str(sub), "", "")
    assert rot_collect.main(["--transcript", str(sub), "--stdout"]) == 2


# ── config-value hardening: bad values degrade, never kill collection ──

def _one_entry_transcript(tmp_path):
    p = tmp_path / "s.jsonl"
    t0 = dt.datetime(2026, 7, 1, tzinfo=dt.timezone.utc)
    p.write_text("".join(json.dumps(e) + "\n" for e in [
        {"type": "user", "timestamp": t0.isoformat(),
         "message": {"content": "fix the bug error crash"}},
        {"type": "assistant", "timestamp": (t0 + dt.timedelta(seconds=90)).isoformat(),
         "message": {"model": "claude-haiku-4-5",
                     "usage": {"input_tokens": 1, "output_tokens": 1}, "content": []}},
    ]))
    return str(p)


def test_non_string_task_pattern_does_not_crash(tmp_path, monkeypatch):
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({"task_patterns": [["debug", 123], ["bad"]]}))
    monkeypatch.setenv("ROT_CONFIG", str(cfg))
    row = rot_collect.collect(_one_entry_transcript(tmp_path), "", "")
    assert row["task_type"] == "debug"  # fell back to built-in patterns


def test_string_idle_cap_does_not_crash(tmp_path, monkeypatch):
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({"max_idle_gap_seconds": "45"}))
    monkeypatch.setenv("ROT_CONFIG", str(cfg))
    row = rot_collect.collect(_one_entry_transcript(tmp_path), "", "")
    assert row["wall_seconds"] == 45.0  # numeric string coerced, 90s gap capped

    cfg.write_text(json.dumps({"max_idle_gap_seconds": [1800]}))
    row = rot_collect.collect(_one_entry_transcript(tmp_path), "", "")
    assert row["wall_seconds"] == 90.0  # garbage type → built-in default


# ── data-quality surfaced in the report object, not just stderr ──

def test_skipped_rows_land_in_report_json(tmp_path, monkeypatch):
    now = dt.datetime.now(dt.timezone.utc)
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text("".join(json.dumps(r) + "\n" for r in [
        {"session_id": "good", "ended_at": now.isoformat(), "wall_seconds": 60,
         "task_type": "general", "project": "p", "tokens_by_model": {}},
        {"session_id": "bad", "ended_at": "not-a-date"},
    ]))
    monkeypatch.setenv("ROT_LEDGER", str(ledger))
    stats = {}
    rows = rot_report.load_rows(since=now - dt.timedelta(days=1), stats=stats)
    assert len(rows) == 1
    assert stats["skipped_undated"] == 1


# ── annual HTML: per-seat fallback divides the all-seats cost by seats ──

def test_annual_html_per_seat_fallback_with_multiple_seats():
    doc = {
        "measured_month": {"time_value_usd": 1, "hours_saved": 1, "sessions": 5},
        "seats": 5,
        "annual_cost_usd": 12000.0,  # 5 seats × $200/mo × 12 — no seat_monthly_usd
        "scenarios": [
            {"activity": "50% sustained", "annual_value_usd": 100, "rot": 1.0},
            {"activity": "70% sustained", "annual_value_usd": 200, "rot": 2.0},
        ],
    }
    out = rot_annual_html.render(doc, doc)
    assert "$200/mo seat" in out
    assert "$1,000/mo seat" not in out


# ── doctor: diagnoses a broken rate table instead of crashing on it ──

def test_doctor_survives_config_without_default_rate(tmp_path, monkeypatch, capsys):
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({"hourly_rate_usd": 100,
                               "api_rates_per_mtok": {"claude-haiku-4-5": {
                                   "input": 1, "output": 5,
                                   "cache_write": 1.25, "cache_read": 0.1}}}))
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text(json.dumps({
        "session_id": "s", "ended_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "tokens_by_model": {"some-unknown-model": {"in": 1, "out": 1}}}) + "\n")
    monkeypatch.setenv("ROT_CONFIG", str(cfg))
    monkeypatch.setenv("ROT_LEDGER", str(ledger))

    from rot.doctor import doctor
    rc = doctor([])
    out = capsys.readouterr().out
    assert rc == 0  # warnings, not a crash
    assert "rate table can't price" in out


# ── direct script execution still works (no-install contract) ──

def test_cli_direct_script_execution(tmp_path):
    repo = os.path.join(os.path.dirname(__file__), "..")
    env = {**os.environ, "ROT_LEDGER": str(tmp_path / "l.jsonl")}
    r = subprocess.run([sys.executable, os.path.join(repo, "rot", "cli.py"), "version"],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0
    assert r.stdout.startswith("rot ")

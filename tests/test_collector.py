"""Tests for the collector: subagent aggregation, classification hygiene,
config-driven idle cap, ledger dedup/rewrite."""
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "rot"))

import rot_collect  # noqa: E402

T0 = dt.datetime(2026, 7, 1, 12, 0, 0, tzinfo=dt.timezone.utc)


def _ts(sec):
    return (T0 + dt.timedelta(seconds=sec)).isoformat()


def _write_jsonl(path, entries):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as fh:
        for e in entries:
            fh.write(json.dumps(e) + "\n")


def _usage(inp, out, cc=0, cr=0):
    return {"input_tokens": inp, "output_tokens": out,
            "cache_creation_input_tokens": cc, "cache_read_input_tokens": cr}


def make_session(tmp_path, with_subagents=True):
    """Main transcript (2 assistant turns, fable) + one subagent file (haiku)."""
    session = "11111111-2222-3333-4444-555555555555"
    main = tmp_path / f"{session}.jsonl"
    _write_jsonl(main, [
        {"type": "user", "timestamp": _ts(0), "sessionId": session,
         "cwd": "/home/dev/webapp",
         "message": {"content": "implement the feature and build the module"}},
        {"type": "assistant", "timestamp": _ts(60),
         "message": {"model": "claude-fable-5",
                     "usage": _usage(100, 200, 300, 400), "content": []}},
        {"type": "assistant", "timestamp": _ts(120),
         "message": {"model": "claude-fable-5",
                     "usage": _usage(10, 20, 30, 40), "content": []}},
    ])
    if with_subagents:
        sub = tmp_path / session / "subagents" / "agent-abc123.jsonl"
        _write_jsonl(sub, [
            # Subagent prompt is full of debug keywords — must NOT flip the
            # session's task_type, and must not count as a user prompt.
            {"type": "user", "isSidechain": True, "timestamp": _ts(30),
             "sessionId": session,
             "message": {"content": "debug the error broken crash regression bug"}},
            {"type": "assistant", "isSidechain": True, "timestamp": _ts(7200),
             "message": {"model": "claude-haiku-4-5",
                         "usage": _usage(1000, 2000, 3000, 4000), "content": []}},
        ])
    return str(main)


def test_subagent_tokens_are_counted(tmp_path):
    row = rot_collect.collect(make_session(tmp_path), "", "")
    assert row["tokens_by_model"]["claude-fable-5"]["in"] == 110
    assert row["tokens_by_model"]["claude-fable-5"]["out"] == 220
    assert row["tokens_by_model"]["claude-haiku-4-5"] == {
        "in": 1000, "out": 2000, "cache_create": 3000, "cache_read": 4000}
    assert row["subagent_files"] == 1


def test_subagent_prompts_and_timestamps_do_not_leak(tmp_path):
    row = rot_collect.collect(make_session(tmp_path), "", "")
    # classification follows the human's prompt (ship), not the subagent's (debug)
    assert row["task_type"] == "ship"
    assert row["user_prompts"] == 1
    # active time from the main timeline only (0..120s), not the subagent's 2h mark
    assert row["wall_seconds"] == 120.0
    assert row["span_seconds"] == 120.0


def test_no_subagents_dir_is_fine(tmp_path):
    row = rot_collect.collect(make_session(tmp_path, with_subagents=False), "", "")
    assert row["subagent_files"] == 0
    assert "claude-haiku-4-5" not in row["tokens_by_model"]


def test_synthetic_model_is_skipped(tmp_path):
    session = "sess-synth"
    main = tmp_path / f"{session}.jsonl"
    _write_jsonl(main, [
        {"type": "assistant", "timestamp": _ts(0),
         "message": {"model": "<synthetic>", "usage": _usage(5, 5), "content": []}},
        {"type": "assistant", "timestamp": _ts(10),
         "message": {"model": "claude-opus-4-8", "usage": _usage(7, 9), "content": []}},
    ])
    row = rot_collect.collect(str(main), "", "")
    assert "<synthetic>" not in row["tokens_by_model"]
    assert row["tokens_by_model"]["claude-opus-4-8"]["in"] == 7


def test_meta_and_markup_do_not_pollute_classification(tmp_path):
    session = "sess-meta"
    main = tmp_path / f"{session}.jsonl"
    _write_jsonl(main, [
        {"type": "user", "isMeta": True, "timestamp": _ts(0),
         "message": {"content": "debug error broken crash"}},
        {"type": "user", "timestamp": _ts(5),
         "message": {"content":
                     "<system-reminder>debug the error crash bug</system-reminder>"
                     "please research and investigate and compare and evaluate this"}},
    ])
    row = rot_collect.collect(str(main), "", "")
    assert row["task_type"] == "research"
    assert row["user_prompts"] == 1


def test_idle_cap_comes_from_config(tmp_path, monkeypatch):
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({"max_idle_gap_seconds": 30}))
    monkeypatch.setenv("ROT_CONFIG", str(cfg))
    session = "sess-idle"
    main = tmp_path / f"{session}.jsonl"
    _write_jsonl(main, [
        {"type": "user", "timestamp": _ts(0), "message": {"content": "hi"}},
        {"type": "assistant", "timestamp": _ts(600),
         "message": {"model": "claude-haiku-4-5", "usage": _usage(1, 1), "content": []}},
    ])
    row = rot_collect.collect(str(main), "", "")
    assert row["wall_seconds"] == 30.0  # 600s gap capped at the config's 30s


def test_classify_counts_not_first_match():
    # one stray "error" vs three ship-keywords: majority wins
    text = "there was an error once. implement the feature, build it, ship it"
    assert rot_collect.classify_task(text) == "ship"


def test_append_row_rewrites_same_session(tmp_path, monkeypatch):
    monkeypatch.setenv("ROT_LEDGER", str(tmp_path / "ledger.jsonl"))
    row = {"session_id": "s1", "ended_at": _ts(0), "wall_seconds": 1}
    rot_collect.append_row(dict(row))
    rot_collect.append_row({**row, "wall_seconds": 99})
    with open(tmp_path / "ledger.jsonl") as fh:
        rows = [json.loads(ln) for ln in fh]
    assert len(rows) == 1
    assert rows[0]["wall_seconds"] == 99

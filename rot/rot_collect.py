#!/usr/bin/env python3
"""ROT collector — parse one session transcript into a single ledger row.

Reads a Claude Code transcript .jsonl, extracts grounded measurements
(tokens by model, wall-clock, task-type, skills used, project) and appends
ONE row to the ROT ledger. Pure measurement — no business inputs, no $ here.

This is the "monitor" half of ROT (Return on Tokens). The calculator
(rot_report.py) turns these rows into the ROT breakdown.

Usage:
    rot_collect.py --transcript <path> [--session-id ID] [--cwd DIR]
    rot_collect.py --transcript <path> --stdout   # print row, don't append

Fails silent on any error so it can never block the SessionEnd hook.
"""
import argparse
import datetime as dt
import glob
import json
import os
import re
import sys

LEDGER = os.environ.get("ROT_LEDGER", os.path.expanduser("~/.rot/ledger.jsonl"))

# Task-type classifier — keyword heuristics over the user's prompts.
# Order matters: first match wins. Tune to your own work mix.
TASK_PATTERNS = [
    ("debug",    r"\b(debug|bug|broken|error|500|failing|why (is|does|won)|root ?cause|stack ?trace|traceback|regression|crash)\b"),
    ("review",   r"\b(review|audit|/cto|/full-review|/code-review|security review|pr #|pull request)\b"),
    ("research", r"\b(research|investigate|deep.dive|compare|evaluate|/deep-research|/last30days|what (is|are)|how does|explain)\b"),
    ("ship",     r"\b(ship|build|implement|feature|add (a |an |the )?\w+|create (a |an )|/ship|scaffold|write (the |a )?\w+ (function|component|module|endpoint|test))\b"),
    ("ops",      r"\b(deploy|migrate|migration|alembic|kubectl|infra|ci/cd|pipeline|launchd|cron|hook|/schedule)\b"),
    ("docs",     r"\b(document|readme|/manual|write docs|skill|/meditate|memory|consolidat)\b"),
]
DEFAULT_TASK = "general"


def classify_task(prompts_text: str) -> str:
    t = prompts_text.lower()
    for label, pat in TASK_PATTERNS:
        if re.search(pat, t):
            return label
    return DEFAULT_TASK


def parse_iso(ts: str):
    if not ts:
        return None
    try:
        return dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except Exception:
        return None


# Inter-message gaps longer than this are treated as idle (you walked away),
# not active work. Each gap contributes at most this many seconds to the
# active-time estimate, so a session left open overnight doesn't claim hours.
IDLE_GAP_CAP_SECONDS = 1800  # 30 min — matches rot_config max_idle_gap_seconds


def collect(transcript_path: str, session_id: str, cwd: str) -> dict:
    with open(transcript_path) as fh:
        lines = fh.readlines()

    # Token tallies per model. We sum input + output + cache-creation as the
    # "cost-bearing" tokens (cache reads are ~10% rate, tracked separately).
    by_model = {}  # model -> {in, out, cache_create, cache_read}
    first_ts = None
    last_ts = None
    timestamps = []  # ordered event times, for active-time estimation
    user_prompts = []
    skills = set()
    assistant_turns = 0
    project_cwd = cwd

    for ln in lines:
        try:
            d = json.loads(ln)
        except Exception:
            continue

        ts = parse_iso(d.get("timestamp"))
        if ts:
            timestamps.append(ts)
            if first_ts is None or ts < first_ts:
                first_ts = ts
            if last_ts is None or ts > last_ts:
                last_ts = ts

        if not session_id and d.get("sessionId"):
            session_id = d["sessionId"]
        if d.get("cwd"):
            project_cwd = d["cwd"]

        dtype = d.get("type")
        msg = d.get("message", {}) if isinstance(d.get("message"), dict) else {}

        if dtype == "user":
            # user content can be string or list of blocks
            content = msg.get("content")
            if isinstance(content, str):
                user_prompts.append(content)
            elif isinstance(content, list):
                for b in content:
                    if isinstance(b, dict) and b.get("type") == "text":
                        user_prompts.append(b.get("text", ""))

        if dtype == "assistant":
            usage = msg.get("usage") or {}
            if usage:
                assistant_turns += 1
                model = msg.get("model", "unknown")
                m = by_model.setdefault(
                    model, {"in": 0, "out": 0, "cache_create": 0, "cache_read": 0}
                )
                m["in"] += usage.get("input_tokens", 0)
                m["out"] += usage.get("output_tokens", 0)
                m["cache_create"] += usage.get("cache_creation_input_tokens", 0)
                m["cache_read"] += usage.get("cache_read_input_tokens", 0)
            # Skill invocations show up as tool_use blocks named "Skill"
            content = msg.get("content")
            if isinstance(content, list):
                for b in content:
                    if isinstance(b, dict) and b.get("type") == "tool_use":
                        name = b.get("name", "")
                        if name == "Skill":
                            sk = (b.get("input") or {}).get("skill")
                            if sk:
                                skills.add(sk)

    # Active time = sum of inter-event gaps, each capped at the idle threshold.
    # This is the honest denominator for time-value: a 2-day-idle session
    # collapses to its real active minutes, not its calendar span.
    timestamps.sort()
    active_seconds = 0.0
    for a, b in zip(timestamps, timestamps[1:]):
        gap = (b - a).total_seconds()
        active_seconds += min(max(gap, 0.0), IDLE_GAP_CAP_SECONDS)

    span_seconds = 0.0
    if first_ts and last_ts:
        span_seconds = max(0.0, (last_ts - first_ts).total_seconds())

    task_type = classify_task("\n".join(user_prompts))
    project = detect_project(project_cwd)

    row = {
        "session_id": session_id or "unknown",
        "ended_at": (last_ts or dt.datetime.now(dt.timezone.utc)).isoformat(),
        "started_at": first_ts.isoformat() if first_ts else None,
        "wall_seconds": round(active_seconds, 1),
        "span_seconds": round(span_seconds, 1),
        "task_type": task_type,
        "project": project,
        "cwd": project_cwd,
        "assistant_turns": assistant_turns,
        "user_prompts": len(user_prompts),
        "skills_used": sorted(skills),
        "tokens_by_model": by_model,
    }
    return row


def detect_project(cwd: str) -> str:
    """Derive a project label from the working directory.

    By default this is just the basename of the cwd. To group multiple
    directories under one project name, set ROT_PROJECT_MAP to a JSON object
    of {"substring": "Label"} pairs — first matching substring wins. Example:
        export ROT_PROJECT_MAP='{"api": "Backend", "web": "Frontend"}'
    """
    if not cwd:
        return "unknown"
    c = cwd.lower()
    raw_map = os.environ.get("ROT_PROJECT_MAP")
    if raw_map:
        try:
            for substr, label in json.loads(raw_map).items():
                if substr.lower() in c:
                    return label
        except Exception:
            pass
    return os.path.basename(cwd.rstrip("/"))


def append_row(row: dict):
    os.makedirs(os.path.dirname(LEDGER), exist_ok=True)
    # Dedup: if this session_id already has a row from the same ended_at, skip.
    # (SessionEnd can fire more than once; keep the ledger clean.)
    if os.path.exists(LEDGER):
        try:
            with open(LEDGER) as fh:
                for ln in fh:
                    try:
                        ex = json.loads(ln)
                    except Exception:
                        continue
                    if ex.get("session_id") == row["session_id"]:
                        # Update-in-place semantics: rewrite this session's row.
                        return _rewrite_session(row)
        except Exception:
            pass
    with open(LEDGER, "a") as fh:
        fh.write(json.dumps(row) + "\n")


def _rewrite_session(row: dict):
    """Replace any existing row for this session_id with the new one."""
    rows = []
    with open(LEDGER) as fh:
        for ln in fh:
            try:
                ex = json.loads(ln)
            except Exception:
                continue
            if ex.get("session_id") != row["session_id"]:
                rows.append(ex)
    rows.append(row)
    tmp = LEDGER + ".tmp"
    with open(tmp, "w") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
    os.replace(tmp, LEDGER)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--transcript", required=True)
    ap.add_argument("--session-id", default="")
    ap.add_argument("--cwd", default="")
    ap.add_argument("--stdout", action="store_true", help="print row, don't append")
    args = ap.parse_args()

    if not os.path.exists(args.transcript):
        return 0
    try:
        row = collect(args.transcript, args.session_id, args.cwd)
    except Exception as e:
        # fail silent — never block the hook
        sys.stderr.write(f"rot_collect: {e}\n")
        return 0

    if args.stdout:
        print(json.dumps(row, indent=2))
    else:
        append_row(row)
    return 0


if __name__ == "__main__":
    sys.exit(main())

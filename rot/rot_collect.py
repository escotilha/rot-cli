#!/usr/bin/env python3
"""ROT collector — parse one session transcript into a single ledger row.

Reads a Claude Code transcript .jsonl, extracts grounded measurements
(tokens by model, wall-clock, task-type, skills used, project) and appends
ONE row to the ROT ledger. Pure measurement — no business inputs, no $ here.

Subagent transcripts (the `<session-id>/subagents/agent-*.jsonl` files that
Agent-tool / workflow fan-outs write next to the main transcript) are folded
into the same row: their tokens are real compute cost and routinely exceed
the main transcript's. Their prompts and timestamps are NOT counted — task
classification follows the human's prompts, and active time follows the
human's timeline (subagents run concurrently).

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
from contextlib import contextmanager

try:
    import fcntl
except ImportError:  # non-POSIX platform — locking degrades to best-effort
    fcntl = None


def ledger_path():
    return os.environ.get("ROT_LEDGER", os.path.expanduser("~/.rot/ledger.jsonl"))


def config_path():
    return os.environ.get(
        "ROT_CONFIG", os.path.join(os.path.dirname(__file__), "rot_config.json")
    )


def load_config():
    """Best-effort config load — the collector must never die on a bad config."""
    try:
        with open(config_path()) as fh:
            return json.load(fh)
    except Exception:
        return {}


# Task-type classifier — keyword heuristics over the user's prompts.
# The label with the MOST matches wins; earlier entries win ties.
# Overridable via "task_patterns" in rot_config.json ([["label", "regex"], ...]).
TASK_PATTERNS = [
    ("debug",    r"\b(debug|bug|broken|error|500|failing|why (is|does|won)|root ?cause|stack ?trace|traceback|regression|crash)\b"),
    ("review",   r"\b(review|audit|/cto|/full-review|/code-review|security review|pr #|pull request)\b"),
    ("research", r"\b(research|investigate|deep.dive|compare|evaluate|/deep-research|/last30days|what (is|are)|how does|explain)\b"),
    ("ship",     r"\b(ship|build|implement|feature|add (a |an |the )?\w+|create (a |an )|/ship|scaffold|write (the |a )?\w+ (function|component|module|endpoint|test))\b"),
    ("ops",      r"\b(deploy|migrate|migration|alembic|kubectl|infra|ci/cd|pipeline|launchd|cron|hook|/schedule)\b"),
    ("docs",     r"\b(document|readme|/manual|write docs|skill|/meditate|memory|consolidat)\b"),
]
DEFAULT_TASK = "general"

# Harness-injected markup inside user messages — reminders, slash-command
# echoes, command output. Not the human's words; strip before classification.
_INJECTED_MARKUP = re.compile(
    r"<system-reminder>.*?</system-reminder>"
    r"|<command-name>.*?</command-name>"
    r"|<command-message>.*?</command-message>"
    r"|<command-args>.*?</command-args>"
    r"|<local-command-stdout>.*?</local-command-stdout>",
    re.S,
)


def _task_patterns(cfg):
    pats = cfg.get("task_patterns")
    if isinstance(pats, list):
        cleaned = [(p[0], p[1]) for p in pats
                   if isinstance(p, (list, tuple)) and len(p) == 2
                   and isinstance(p[0], str) and isinstance(p[1], str)]
        if cleaned:
            return cleaned
    return TASK_PATTERNS


def classify_task(prompts_text: str, patterns=None) -> str:
    t = _INJECTED_MARKUP.sub(" ", prompts_text).lower()
    best_label, best_count = DEFAULT_TASK, 0
    for label, pat in (patterns or TASK_PATTERNS):
        # TypeError covers non-string config-supplied patterns; a bad entry
        # must never kill collection (the SessionEnd hook is fail-silent).
        try:
            n = len(re.findall(pat, t))
        except (re.error, TypeError):
            continue
        if n > best_count:
            best_label, best_count = label, n
    return best_label


def parse_iso(ts: str):
    if not ts:
        return None
    try:
        return dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except Exception:
        return None


# Inter-message gaps longer than this are treated as idle (you walked away),
# not active work. Fallback when rot_config.json is missing or lacks
# max_idle_gap_seconds — the config value wins when present.
IDLE_GAP_CAP_SECONDS = 1800  # 30 min


def _iter_jsonl(path):
    with open(path) as fh:
        for ln in fh:
            try:
                yield json.loads(ln)
            except Exception:
                continue


def _add_usage(by_model, msg):
    """Fold one assistant message's usage into the per-model tally.

    Returns True if usage was counted. `<synthetic>` entries are error
    placeholders the harness writes on failed turns — no real tokens.
    """
    usage = msg.get("usage") or {}
    if not usage:
        return False
    model = msg.get("model", "unknown")
    if model == "<synthetic>":
        return False
    m = by_model.setdefault(
        model, {"in": 0, "out": 0, "cache_create": 0, "cache_read": 0}
    )
    m["in"] += usage.get("input_tokens", 0)
    m["out"] += usage.get("output_tokens", 0)
    m["cache_create"] += usage.get("cache_creation_input_tokens", 0)
    m["cache_read"] += usage.get("cache_read_input_tokens", 0)
    return True


def _collect_skills(skills, msg):
    """Skill invocations show up as tool_use blocks named "Skill"."""
    content = msg.get("content")
    if isinstance(content, list):
        for b in content:
            if isinstance(b, dict) and b.get("type") == "tool_use":
                if b.get("name") == "Skill":
                    sk = (b.get("input") or {}).get("skill")
                    if sk:
                        skills.add(sk)


def subagent_transcripts(transcript_path: str):
    """Sibling subagent transcripts for a main session transcript.

    A session at <dir>/<id>.jsonl keeps its Agent-tool / workflow subagent
    transcripts under <dir>/<id>/subagents/agent-*.jsonl.
    """
    if not transcript_path.endswith(".jsonl"):
        return []
    base = transcript_path[: -len(".jsonl")]
    return sorted(glob.glob(os.path.join(base, "subagents", "*.jsonl")))


def collect(transcript_path: str, session_id: str, cwd: str) -> dict:
    # A subagent transcript shares its PARENT's sessionId — collecting it
    # standalone would overwrite the parent session's ledger row with a
    # fragment. Enforce the invariant here, not just in the callers.
    norm = os.path.normpath(os.path.abspath(transcript_path))
    if f"{os.sep}subagents{os.sep}" in norm:
        raise ValueError(
            f"{transcript_path} is a subagent transcript; collect the parent "
            f"session's .jsonl instead — subagents are folded in automatically")

    cfg = load_config()
    try:
        idle_cap = float(cfg.get("max_idle_gap_seconds", IDLE_GAP_CAP_SECONDS))
    except (TypeError, ValueError):
        idle_cap = IDLE_GAP_CAP_SECONDS
    patterns = _task_patterns(cfg)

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

    for d in _iter_jsonl(transcript_path):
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
            # Only the human's own prompts feed classification — skip harness
            # meta entries and sidechain (subagent) prompts.
            if d.get("isMeta") or d.get("isSidechain"):
                continue
            # user content can be string or list of blocks
            content = msg.get("content")
            if isinstance(content, str):
                user_prompts.append(content)
            elif isinstance(content, list):
                for b in content:
                    if isinstance(b, dict) and b.get("type") == "text":
                        user_prompts.append(b.get("text", ""))

        if dtype == "assistant":
            if _add_usage(by_model, msg):
                assistant_turns += 1
            _collect_skills(skills, msg)

    # Subagent transcripts: tokens (and skills) count — they're real compute.
    # Their prompts and timestamps don't: classification follows the human's
    # asks, and active time follows the human's timeline (subagents run in
    # parallel with the main session, so adding their events would double-count
    # wall-clock and inflate the time-value numerator).
    subagent_files = 0
    for sub_path in subagent_transcripts(transcript_path):
        counted = False
        for d in _iter_jsonl(sub_path):
            if d.get("type") != "assistant":
                continue
            msg = d.get("message", {}) if isinstance(d.get("message"), dict) else {}
            if _add_usage(by_model, msg):
                counted = True
            _collect_skills(skills, msg)
        if counted:
            subagent_files += 1

    # Active time = sum of inter-event gaps, each capped at the idle threshold.
    # This is the honest denominator for time-value: a 2-day-idle session
    # collapses to its real active minutes, not its calendar span.
    timestamps.sort()
    active_seconds = 0.0
    for a, b in zip(timestamps, timestamps[1:]):
        gap = (b - a).total_seconds()
        active_seconds += min(max(gap, 0.0), idle_cap)

    span_seconds = 0.0
    if first_ts and last_ts:
        span_seconds = max(0.0, (last_ts - first_ts).total_seconds())

    task_type = classify_task("\n".join(user_prompts), patterns)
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
        "subagent_files": subagent_files,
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


@contextmanager
def _ledger_lock():
    """Serialize ledger writes across concurrent SessionEnd hooks."""
    if fcntl is None:
        yield
        return
    lock_file = ledger_path() + ".lock"
    with open(lock_file, "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lk, fcntl.LOCK_UN)


def append_row(row: dict):
    ledger = ledger_path()
    os.makedirs(os.path.dirname(ledger) or ".", exist_ok=True)
    with _ledger_lock():
        # Dedup: if this session_id already has a row, rewrite it in place.
        # (SessionEnd can fire more than once; keep the ledger clean.)
        if os.path.exists(ledger):
            try:
                with open(ledger) as fh:
                    for ln in fh:
                        try:
                            ex = json.loads(ln)
                        except Exception:
                            continue
                        if ex.get("session_id") == row["session_id"]:
                            return _rewrite_session(row)
            except Exception:
                pass
        with open(ledger, "a") as fh:
            fh.write(json.dumps(row) + "\n")


def _rewrite_session(row: dict):
    """Replace any existing row for this session_id with the new one.

    Caller holds the ledger lock.
    """
    ledger = ledger_path()
    rows = []
    with open(ledger) as fh:
        for ln in fh:
            try:
                ex = json.loads(ln)
            except Exception:
                continue
            if ex.get("session_id") != row["session_id"]:
                rows.append(ex)
    rows.append(row)
    tmp = ledger + ".tmp"
    with open(tmp, "w") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
    os.replace(tmp, ledger)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--transcript", required=True)
    ap.add_argument("--session-id", default="")
    ap.add_argument("--cwd", default="")
    ap.add_argument("--stdout", action="store_true", help="print row, don't append")
    args = ap.parse_args(argv)

    if not os.path.exists(args.transcript):
        return 0
    try:
        row = collect(args.transcript, args.session_id, args.cwd)
    except ValueError as e:
        # explicit misuse (e.g. a subagent transcript) — fail loud; the
        # SessionEnd hook never passes such paths, so this can't block it
        sys.stderr.write(f"rot_collect: {e}\n")
        return 2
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

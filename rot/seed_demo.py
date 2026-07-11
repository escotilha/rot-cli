#!/usr/bin/env python3
"""Generate a SYNTHETIC demo ledger so the examples are reproducible by anyone
without real session data. All numbers here are fabricated for illustration.

Usage:  ROT_LEDGER=/tmp/demo-ledger.jsonl python3 seed_demo.py
"""
import datetime as dt
import json
import os

# Synthetic sessions — a plausible month of mixed work.
# (task_type, active_minutes, project, model, [in, out, cache_create, cache_read])
SESSIONS = [
    ("debug",   95,  "api-service",  "claude-opus-4-6",   [18000, 42000, 480000, 5200000]),
    ("debug",   62,  "api-service",  "claude-opus-4-6",   [12000, 28000, 310000, 3100000]),
    ("ship",    48,  "web-app",      "claude-opus-4-6",   [9000,  31000, 260000, 1900000]),
    ("ship",    73,  "web-app",      "claude-opus-4-6",   [14000, 44000, 390000, 2600000]),
    ("research",40,  "data-pipeline","claude-sonnet-4-6", [22000, 18000, 95000,  410000]),
    ("research",55,  "data-pipeline","claude-sonnet-4-6", [26000, 21000, 110000, 520000]),
    ("review",  38,  "api-service",  "claude-sonnet-4-6", [31000, 12000, 140000, 880000]),
    ("review",  44,  "web-app",      "claude-sonnet-4-6", [29000, 14000, 130000, 760000]),
    ("ops",     21,  "infra",        "claude-haiku-4-5",  [8000,  4000,  40000,  210000]),
    ("docs",    18,  "web-app",      "claude-haiku-4-5",  [6000,  9000,  35000,  120000]),
    ("general", 12,  "misc",         "claude-haiku-4-5",  [3000,  2000,  18000,  90000]),
    ("general", 9,   "misc",         "claude-haiku-4-5",  [2500,  1800,  15000,  72000]),
    ("debug",   110, "data-pipeline","claude-opus-4-6",   [21000, 51000, 540000, 6100000]),
    ("ship",    66,  "api-service",  "claude-opus-4-6",   [13000, 39000, 350000, 2400000]),
    ("research",33,  "web-app",      "claude-sonnet-4-6", [19000, 15000, 80000,  360000]),
]

# Anchor the synthetic month relative to "now" so the README demo
# (`rot report --since 90d`) keeps returning data instead of silently aging out.
BASE = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=20)).replace(
    hour=9, minute=0, second=0, microsecond=0
)


def _existing_real_rows(ledger):
    """Rows in an existing ledger that are NOT demo rows (session_id demo-*)."""
    real = 0
    try:
        with open(ledger) as fh:
            for ln in fh:
                try:
                    r = json.loads(ln)
                except Exception:
                    real += 1  # unknown content still counts as not-ours
                    continue
                if not str(r.get("session_id", "")).startswith("demo-"):
                    real += 1
    except OSError:
        return 0
    return real


def main(argv=None):
    import argparse
    import sys
    ap = argparse.ArgumentParser(
        prog="rot demo",
        description="Seed a SYNTHETIC demo ledger (all figures fabricated). "
                    "Refuses to overwrite a ledger holding real sessions.")
    ap.add_argument("--force", action="store_true",
                    help="overwrite even if the ledger holds real (non-demo) rows")
    args = ap.parse_args(argv)

    ledger = os.environ.get("ROT_LEDGER", os.path.expanduser("~/.rot/ledger.jsonl"))
    # Never silently destroy real measurement history — the whole point of the
    # tool is accumulating it. Demo-over-demo is fine; demo-over-real is not.
    if os.path.exists(ledger) and not args.force:
        real = _existing_real_rows(ledger)
        if real:
            sys.stderr.write(
                f"rot demo: refusing to overwrite {ledger} — it holds {real} "
                f"real session row(s).\n"
                f"Point the demo at a scratch path instead:\n"
                f"    ROT_LEDGER=/tmp/demo.jsonl rot demo\n"
                f"(or pass --force to overwrite anyway)\n")
            return 2

    os.makedirs(os.path.dirname(ledger) or ".", exist_ok=True)
    rows = []
    day = BASE
    for i, (task, mins, proj, model, toks) in enumerate(SESSIONS):
        start = day + dt.timedelta(days=i % 12, hours=(i * 3) % 8)
        end = start + dt.timedelta(minutes=mins)
        rows.append({
            "session_id": f"demo-{i:03d}",
            "ended_at": end.isoformat(),
            "started_at": start.isoformat(),
            "wall_seconds": mins * 60.0,
            "span_seconds": mins * 60.0,
            "task_type": task,
            "project": proj,
            "cwd": f"/home/dev/code/{proj}",
            "assistant_turns": max(8, mins // 2),
            "user_prompts": max(2, mins // 15),
            "skills_used": [],
            "tokens_by_model": {model: {
                "in": toks[0], "out": toks[1],
                "cache_create": toks[2], "cache_read": toks[3]}},
        })
    with open(ledger, "w") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
    print(f"Wrote {len(rows)} synthetic demo sessions → {ledger}")
    print("All figures are fabricated for illustration.")
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())

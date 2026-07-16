#!/usr/bin/env python3
"""rot doctor — verify the install end to end.

Checks (✓ pass · ! warning · ✗ hard failure):
  - Python version and jq availability (jq is only needed by the shell hook)
  - config parses
  - SessionEnd hook wired into Claude Code settings
  - ledger exists, row count, freshness
  - every model seen in the ledger has a rate-table row (not the default)

Exits 1 only on hard failures (broken config, unsupported Python); warnings
are informational so this can run in CI right after `rot demo`.
"""
import argparse
import datetime as dt
import json
import os
import shutil
import sys


def _check(lines, status, msg):
    lines.append(f"  {status} {msg}")
    print(lines[-1])


def doctor(argv=None):
    from . import rot_collect, rot_report

    ap = argparse.ArgumentParser(prog="rot doctor")
    ap.parse_args(argv)

    lines = []
    hard_fail = False
    print("rot doctor")

    # Python
    v = sys.version_info
    if v >= (3, 11):
        _check(lines, "✓", f"python {v.major}.{v.minor}")
    else:
        _check(lines, "✗", f"python {v.major}.{v.minor} — rot needs 3.11+")
        hard_fail = True

    # jq — only the SessionEnd shell hook needs it
    if shutil.which("jq"):
        _check(lines, "✓", "jq found (used by the SessionEnd hook)")
    else:
        _check(lines, "!", "jq not found — the SessionEnd hook needs it (brew install jq)")

    # Config
    cfg = None
    try:
        cfg = rot_report.load_config()
        _check(lines, "✓", f"config parses: {rot_report.config_path()}")
    except Exception as e:
        _check(lines, "✗", f"config failed to load ({rot_report.config_path()}): {e}")
        hard_fail = True

    # Hook wired?
    wired = False
    for settings in ("~/.claude/settings.json", "~/.claude/settings.local.json"):
        try:
            with open(os.path.expanduser(settings)) as fh:
                if "hook-collect.sh" in fh.read():
                    wired = True
                    break
        except OSError:
            continue
    if wired:
        _check(lines, "✓", "SessionEnd hook wired in Claude Code settings")
    else:
        hook = os.path.join(os.path.dirname(os.path.abspath(rot_collect.__file__)),
                            "hook-collect.sh")
        _check(lines, "!", "SessionEnd hook not found in ~/.claude/settings.json — "
                           "new sessions won't be collected. Wire this script "
                           f"(see README → Install): {hook}")

    # Ledger
    ledger = rot_collect.ledger_path()
    rows = []
    if os.path.exists(ledger):
        with open(ledger) as fh:
            for ln in fh:
                try:
                    rows.append(json.loads(ln))
                except Exception:
                    continue
        newest = None
        for r in rows:
            ts = r.get("ended_at")
            try:
                t = dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
            except Exception:
                continue
            if newest is None or t > newest:
                newest = t
        age = ""
        if newest:
            days = (dt.datetime.now(dt.timezone.utc) - newest).days
            age = f", newest row {days}d old" if days else ", newest row today"
        _check(lines, "✓", f"ledger: {len(rows)} rows at {ledger}{age}")
    else:
        _check(lines, "!", f"no ledger at {ledger} — run `rot backfill` "
                           "(or `rot demo` for synthetic data)")

    # Rate coverage — models priced at 'default' are silently mis-priced.
    # A doctor must diagnose a broken rate table, not crash on it (a custom
    # ROT_CONFIG may lack api_rates_per_mtok or its 'default' row entirely).
    if cfg and rows:
        try:
            rates = cfg.get("api_rates_per_mtok", {})
            default = rates.get("default")
            models = sorted({m for r in rows for m in r.get("tokens_by_model", {})})
            uncovered = [m for m in models
                         if m != "<synthetic>" and rot_report.rate_for(cfg, m) is default]
            if uncovered:
                _check(lines, "!", "models priced at the DEFAULT rate (add rows to "
                                   f"api_rates_per_mtok): {', '.join(uncovered)}")
            elif models:
                _check(lines, "✓", f"all {len(models)} ledger model(s) covered by the rate table")
        except Exception as e:
            _check(lines, "!", "rate table can't price this ledger "
                               f"(api_rates_per_mtok needs a 'default' row): {e!r}")

    print("rot doctor: " + ("HARD FAILURES — see ✗ above" if hard_fail else "ok"))
    return 1 if hard_fail else 0


if __name__ == "__main__":
    # Direct script execution has no package context — bootstrap it so
    # `python3 rot/doctor.py` works the same as the installed `rot doctor`.
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from rot.doctor import doctor as _doctor
    sys.exit(_doctor())

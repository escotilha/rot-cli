#!/usr/bin/env python3
"""rot — Return on Tokens CLI entry point.

Subcommands dispatch to the single-purpose modules, which all remain directly
runnable as scripts (python3 rot/rot_report.py ...) for backward compatibility.
"""
import argparse
import os
import sys

USAGE = """\
rot — Return on Tokens: measure the economic value of AI coding work

usage: rot <command> [options]

commands:
  report       ROT breakdown from the ledger        (rot report --since 30d)
  backfill     seed the ledger from existing Claude Code transcripts
  collect      parse one transcript into a ledger row
  html         render a report JSON to self-contained HTML
  annualize    project one measured month to a year (clearly labeled)
  annual-html  render annualized projections to HTML
  onepager     ASK for rate/plan/business inputs, render a print-ready one-pager
  demo         seed a synthetic ledger for a reproducible demo
  doctor       check the install: hook wired, ledger growing, rates covered
  version      print version

environment:
  ROT_LEDGER        ledger path        (default ~/.rot/ledger.jsonl)
  ROT_CONFIG        config path        (default <package>/rot_config.json)
  ROT_TRANSCRIPTS   transcripts root   (default ~/.claude/projects)
  ROT_PROJECT_MAP   JSON {"substring": "Project"} cwd→project grouping

run `rot <command> --help` for command options.
"""


def _backfill(argv):
    """Seed the ledger from existing Claude Code transcripts.

    Walks the transcripts root, skipping subagents/ directories — those files
    share the parent's sessionId, so collecting them standalone would overwrite
    the parent session's row. rot_collect folds them into the parent instead.
    """
    from . import rot_collect

    ap = argparse.ArgumentParser(prog="rot backfill")
    ap.add_argument("--days", type=int, default=None,
                    help="only transcripts modified in the last N days (default: all)")
    ap.add_argument("--root", default=os.environ.get(
        "ROT_TRANSCRIPTS", os.path.expanduser("~/.claude/projects")))
    args = ap.parse_args(argv)

    import time
    cutoff = time.time() - args.days * 86400 if args.days else None

    count = 0
    for dirpath, dirnames, filenames in os.walk(args.root):
        # Never treat subagent transcripts as sessions of their own.
        if "subagents" in dirnames:
            dirnames.remove("subagents")
        for fn in sorted(filenames):
            if not fn.endswith(".jsonl"):
                continue
            path = os.path.join(dirpath, fn)
            try:
                if cutoff and os.path.getmtime(path) < cutoff:
                    continue
            except OSError:
                continue
            # Fallback cwd from the project-dir slug; the transcript's own cwd
            # entries override this inside collect() when present (the slug is
            # lossy — every '-' becomes '/').
            slug = os.path.basename(os.path.dirname(path))
            cwd = "/" + slug.lstrip("-").replace("-", "/") if slug.startswith("-") else slug
            try:
                row = rot_collect.collect(path, "", cwd)
                rot_collect.append_row(row)
                count += 1
            except Exception:
                continue
    print(f"ROT backfill: processed {count} transcripts → {rot_collect.ledger_path()}")
    return 0


COMMANDS = {}


def main(argv=None):
    argv = list(sys.argv[1:]) if argv is None else list(argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(USAGE)
        return 0
    cmd, rest = argv[0], argv[1:]

    if cmd in ("version", "-V", "--version"):
        from . import __version__
        print(f"rot {__version__}")
        return 0
    if cmd == "report":
        from . import rot_report
        return rot_report.main(rest) or 0
    if cmd == "collect":
        from . import rot_collect
        return rot_collect.main(rest) or 0
    if cmd == "html":
        from . import rot_html
        return rot_html.main(rest) or 0
    if cmd == "annualize":
        from . import rot_annualize
        return rot_annualize.main(rest) or 0
    if cmd == "annual-html":
        from . import rot_annual_html
        return rot_annual_html.main(rest) or 0
    if cmd == "onepager":
        from . import onepager
        return onepager.main(rest) or 0
    if cmd == "demo":
        from . import seed_demo
        return seed_demo.main(rest) or 0
    if cmd == "backfill":
        return _backfill(rest)
    if cmd == "doctor":
        from .doctor import doctor
        return doctor(rest)

    sys.stderr.write(f"rot: unknown command {cmd!r}\n\n{USAGE}")
    return 2


if __name__ == "__main__":
    # Direct script execution has no package context — bootstrap it so
    # `python3 rot/cli.py ...` works the same as the installed `rot`.
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from rot.cli import main as _main
    sys.exit(_main())

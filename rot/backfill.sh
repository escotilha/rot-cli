#!/bin/bash
# Seed the ROT ledger from existing Claude Code transcripts.
# Idempotent — rot_collect.py rewrites each session's row in place.
# Prefer `rot backfill` (the Python CLI) — this script is kept for
# no-install usage and does the same thing.
#
# Usage: backfill.sh [--days N]   (default: all transcripts)

set -uo pipefail
DAYS=""
[ "${1:-}" = "--days" ] && DAYS="$2"

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY=$(command -v python3 || echo /usr/bin/python3)
PROJ_ROOT="${ROT_TRANSCRIPTS:-$HOME/.claude/projects}"

count=0
# Skip subagent transcripts: they share the parent's sessionId, so collecting
# them standalone would overwrite the parent session's ledger row. The
# collector folds them into the parent session instead.
find_args=(-name "*.jsonl" -type f -not -path "*/subagents/*")
[ -n "$DAYS" ] && find_args+=(-mtime "-${DAYS}")

while IFS= read -r f; do
  slug=$(basename "$(dirname "$f")")
  cwd=$(echo "$slug" | sed 's:^-:/:; s:-:/:g')
  "$PY" "$DIR/rot_collect.py" --transcript "$f" --cwd "$cwd" >/dev/null 2>&1 && count=$((count+1))
done < <(find "$PROJ_ROOT" "${find_args[@]}" 2>/dev/null)

echo "ROT backfill: processed $count transcripts → ${ROT_LEDGER:-$HOME/.rot/ledger.jsonl}"

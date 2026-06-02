#!/bin/bash
# Seed the ROT ledger from existing Claude Code transcripts.
# Idempotent — rot_collect.py rewrites each session's row in place.
#
# Usage: backfill.sh [--days N]   (default: all transcripts)

set -uo pipefail
DAYS=""
[ "${1:-}" = "--days" ] && DAYS="$2"

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY=$(command -v python3 || echo /usr/bin/python3)
PROJ_ROOT="${ROT_TRANSCRIPTS:-$HOME/.claude/projects}"

count=0
find_args=(-name "*.jsonl" -type f)
[ -n "$DAYS" ] && find_args+=(-mtime "-${DAYS}")

while IFS= read -r f; do
  slug=$(basename "$(dirname "$f")")
  cwd=$(echo "$slug" | sed 's:^-:/:; s:-:/:g')
  "$PY" "$DIR/rot_collect.py" --transcript "$f" --cwd "$cwd" >/dev/null 2>&1 && count=$((count+1))
done < <(find "$PROJ_ROOT" "${find_args[@]}" 2>/dev/null)

echo "ROT backfill: processed $count transcripts → ${ROT_LEDGER:-$HOME/.rot/ledger.jsonl}"

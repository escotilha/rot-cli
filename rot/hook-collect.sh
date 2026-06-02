#!/bin/bash
# ROT collector hook — appends one row to the ROT ledger at SessionEnd.
# Wire this into your Claude Code settings.json SessionEnd hook chain.
# Fails silent: never blocks the session.
#
#   "SessionEnd": [{ "hooks": [
#     { "type": "command", "command": "/abs/path/to/rot/hook-collect.sh" }
#   ]}]

INPUT=$(cat 2>/dev/null || echo '{}')

TRANSCRIPT=$(echo "$INPUT" | jq -r '.transcript_path // empty' 2>/dev/null)
SESSION_ID=$(echo "$INPUT" | jq -r '.session_id // empty' 2>/dev/null)
CWD=$(echo "$INPUT" | jq -r '.cwd // empty' 2>/dev/null)

# Fall back to the most recent transcript for this cwd if the payload omits it.
if [ -z "$TRANSCRIPT" ] || [ ! -f "$TRANSCRIPT" ]; then
  if [ -n "$CWD" ]; then
    SLUG=$(echo "$CWD" | sed 's:/:-:g')
    DIR="$HOME/.claude/projects/$SLUG"
    [ -d "$DIR" ] && TRANSCRIPT=$(ls -t "$DIR"/*.jsonl 2>/dev/null | head -1)
  fi
fi

[ -z "$TRANSCRIPT" ] && exit 0
[ ! -f "$TRANSCRIPT" ] && exit 0

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY=$(command -v python3 || echo /usr/bin/python3)
"$PY" "$DIR/rot_collect.py" \
  --transcript "$TRANSCRIPT" \
  --session-id "$SESSION_ID" \
  --cwd "$CWD" >/dev/null 2>&1 || true

exit 0

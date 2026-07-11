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

# Fall back if the payload omits the transcript path: prefer the file named
# after this session (concurrent-session safe), else the most recent one.
if [ -z "$TRANSCRIPT" ] || [ ! -f "$TRANSCRIPT" ]; then
  if [ -n "$CWD" ]; then
    SLUG=$(echo "$CWD" | sed 's:[/.]:-:g')
    DIR="$HOME/.claude/projects/$SLUG"
    if [ -n "$SESSION_ID" ] && [ -f "$DIR/$SESSION_ID.jsonl" ]; then
      TRANSCRIPT="$DIR/$SESSION_ID.jsonl"
    elif [ -d "$DIR" ]; then
      TRANSCRIPT=$(ls -t "$DIR"/*.jsonl 2>/dev/null | head -1)
    fi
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

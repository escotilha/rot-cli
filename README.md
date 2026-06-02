# ROT — Return on Tokens

Measure the economic value your AI coding work creates per dollar of compute — from real session telemetry, not vibes.

```
        Economic Value Created
ROT  =  ────────────────────────
        Total AI Deployment Cost
```

ROT instruments your [Claude Code](https://claude.com/claude-code) sessions and reports **how much engineering time the AI gave back, priced against what it cost.** It is built around one discipline: **it never invents the value.** It separates what it can measure from session logs from what you have to supply yourself, and labels each.

## Two numbers, never conflated

| Metric | What it captures | Source |
| --- | --- | --- |
| **Token/Time ROT** | Recovered engineering time ÷ compute cost | **Measured** from session logs |
| **Full-business ROT** | Adds cost savings, revenue, risk reduction | Business inputs **you supply** — flagged as assumptions |

The numerator term ROT *can* ground is time: `active session time × a per-task "how long would this take me solo" multiplier × your $/hr`. The business-outcome terms live in no log, so they're solicited via flags, never fabricated.

## Install

Requires Python 3.8+ and `jq`. No dependencies beyond the standard library.

```bash
git clone https://github.com/escotilha/rot-cli.git
cd rot-cli
```

Wire the collector into your Claude Code `settings.json` so every session is logged automatically:

```json
{
  "hooks": {
    "SessionEnd": [
      { "hooks": [{ "type": "command", "command": "/abs/path/to/rot-cli/rot/hook-collect.sh" }] }
    ]
  }
}
```

That's the whole install — the hook appends one row per session to `~/.rot/ledger.jsonl` (override with `ROT_LEDGER`).

## Try it now (synthetic demo)

No session history yet? Seed a fake ledger and run a report:

```bash
ROT_LEDGER=/tmp/demo.jsonl python3 rot/seed_demo.py
ROT_LEDGER=/tmp/demo.jsonl python3 rot/rot_report.py --since 90d
```

(All demo numbers are fabricated for illustration — see `examples/`.)

## Use it

```bash
# Seed from your existing Claude Code transcripts (one-time)
./rot/backfill.sh

# Standard report
python3 rot/rot_report.py --since 30d

# Scope to a project / get JSON
python3 rot/rot_report.py --since 30d --project web-app --json

# REAL CASH: if you're on a flat plan, price against the actual fee
python3 rot/rot_report.py --since 30d --flat-cost 200 --months 1

# Fold in substantiated business outcomes (Full-business ROT)
python3 rot/rot_report.py --since 30d --cost-savings 40000 --risk-reduction 15000

# Render a shareable HTML report
python3 rot/rot_report.py --since 90d --json | python3 rot/rot_html.py --out /tmp/rot.html

# Annualized projection (clearly labeled as projection)
python3 rot/rot_report.py --since 30d --flat-cost 200 --months 1 --json | python3 rot/rot_annualize.py
```

## How it stays honest

- **Active time, not calendar time.** Idle gaps between turns are capped (default 30 min), so a session left open overnight doesn't claim hours it didn't work.
- **Grounded denominator.** Compute cost = actual token counts × public API rates. On a flat plan, `--flat-cost` swaps in the real subscription fee instead.
- **Every assumption is in `rot/rot_config.json`** and printed in every report — `$/hr` and the per-task counterfactual multipliers. Tune them to your reality; the defaults are deliberately conservative.
- **Projection ≠ measurement.** The annualizer extrapolates one measured window forward and says so on every line.

## Configuration

Edit `rot/rot_config.json` (or point `ROT_CONFIG` elsewhere). The two levers that move the number most:

1. `hourly_rate_usd` — your loaded $/hr.
2. `task_counterfactual_multiplier` — per task type, how many solo hours the work would take as a multiple of measured AI active time.

Group directories into named projects with `ROT_PROJECT_MAP='{"api":"Backend","web":"Frontend"}'`.

## What's measured vs. assumed

**Measured:** tokens per model, active session time, task type (keyword-classified from your prompts), project. **Assumed (and labeled):** your $/hr, the counterfactual multipliers, and any business-outcome dollars you pass in. The tool's whole value is keeping that line bright.

## License

MIT — see [LICENSE](LICENSE).

#!/usr/bin/env python3
"""ROT annualized PROJECTION — extrapolate one measured month to a year.

This is explicitly a projection, NOT a measurement. It takes a measured-window
ROT report (JSON) and projects it forward under stated activity assumptions.
It refuses to pretend the projection is grounded data.

Usage:
    rot_report.py --since 30d --flat-cost 200 --months 1 --json \
      | rot_annualize.py [--seat-monthly 200] [--seats 1]

Prints a band (50% / 70% / peak activity) so the reader picks the assumption.
"""
import argparse
import json
import sys

ACTIVITY = [("50% sustained", 6.0), ("70% sustained", 8.4), ("peak run-rate", 12.0)]


def main(argv=None):
    ap = argparse.ArgumentParser(prog="rot annualize")
    ap.add_argument("--in", dest="infile", default=None)
    ap.add_argument("--seat-monthly", type=float, default=200.0)
    ap.add_argument("--seats", type=int, default=1)
    ap.add_argument("--hourly", type=float, default=None,
                    help="override $/hr label only (value already baked into input)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    raw = open(args.infile).read() if args.infile else sys.stdin.read()
    rep = json.loads(raw)
    month_value = rep["grounded"]["time_value_usd"]
    month_hours = rep["grounded"]["hours_saved"]
    annual_cost = args.seat_monthly * 12 * args.seats

    scenarios = []
    for label, factor in ACTIVITY:
        annual_value = month_value * factor * args.seats
        scenarios.append({
            "activity": label,
            "factor": factor,
            "annual_value_usd": round(annual_value, 2),
            "annual_hours": round(month_hours * factor * args.seats, 1),
            "annual_cost_usd": round(annual_cost, 2),
            "rot": round(annual_value / max(annual_cost, 1e-9), 1),
        })

    disclaimer = "PROJECTION, not measurement — extrapolated from one measured month"
    if args.seats > 1:
        disclaimer += (f"; assumes each of {args.seats} seats produces what the "
                       f"one measured operator did")
    result = {
        "DISCLAIMER": disclaimer,
        "measured_month": {
            "time_value_usd": month_value,
            "hours_saved": month_hours,
            "sessions": rep.get("sessions"),
        },
        "seats": args.seats,
        "seat_monthly_usd": args.seat_monthly,
        "annual_cost_usd": annual_cost,
        "scenarios": scenarios,
    }

    if args.json:
        print(json.dumps(result, indent=2))
        return 0

    print("=" * 64)
    print("  ROT — ANNUALIZED PROJECTION  (NOT a measurement)")
    print("=" * 64)
    print(f"  Base: one measured month — ${month_value:,.0f} "
          f"({month_hours:,.0f} h, {rep.get('sessions','?')} sessions)")
    print(f"  Cost: ${args.seat_monthly:.0f}/mo × 12 × {args.seats} seat(s) = ${annual_cost:,.0f}/yr")
    print("  " + "-" * 60)
    print(f"    {'activity':<18}{'annual value':>16}{'annual hrs':>13}{'ROT':>9}")
    for s in scenarios:
        print(f"    {s['activity']:<18}${s['annual_value_usd']:>14,.0f}"
              f"{s['annual_hours']:>12,.0f}h{s['rot']:>8,.0f}x")
    print("  " + "-" * 60)
    print("  ⚠ The measured month was high-activity. Multi-month usage is NOT")
    print("    measured (transcript history >30d not retained). Pick the activity")
    print("    assumption you believe; the conservative band is the planning number.")
    print("=" * 64)
    return 0


if __name__ == "__main__":
    sys.exit(main())

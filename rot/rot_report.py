#!/usr/bin/env python3
"""ROT calculator — turn the ledger into a Return-on-Tokens breakdown.

Measurement boundary (the whole point of this tool being honest):

  GROUNDED (from logs):
    - Compute cost (denominator): tokens x notional API rates
    - Time Value Created (numerator): wall-clock x task counterfactual x $/hr
  SOLICITED (must be passed in, never invented):
    - Cost savings, new revenue, risk reduction, enterprise-value uplift
    - Implementation + operating cost (denominator additions)

Emits TWO numbers, never conflated:
    - Token/Time ROT  = TimeValue / ComputeCost           (fully grounded)
    - Full ROT        = (TimeValue + business inputs) / (ComputeCost + costs)
                        (annotated as assumption-driven)

Usage:
    rot_report.py [--since 30d|YYYY-MM-DD] [--project NAME] [--json]
                  [--cost-savings N] [--new-revenue N] [--risk-reduction N]
                  [--ev-uplift N]
"""
import argparse
import datetime as dt
import json
import os
import sys

def ledger_path():
    return os.environ.get("ROT_LEDGER", os.path.expanduser("~/.rot/ledger.jsonl"))


def config_path():
    return os.environ.get(
        "ROT_CONFIG", os.path.join(os.path.dirname(__file__), "rot_config.json")
    )


def load_config():
    with open(config_path()) as fh:
        return json.load(fh)


# `<synthetic>` is the harness's error-placeholder pseudo-model — no real tokens.
_ZERO_RATE = {"input": 0.0, "output": 0.0, "cache_write": 0.0, "cache_read": 0.0}


def rate_for(cfg, model):
    """Rate table lookup: exact match, then longest prefix, then default.

    Prefix matching keeps dated model IDs (claude-opus-4-8-20260115) on the
    right row instead of silently falling to the default (opus-tier) rate.
    """
    rates = cfg["api_rates_per_mtok"]
    if model in rates:
        return rates[model]
    if model == "<synthetic>":
        return _ZERO_RATE
    best = None
    for key in rates:
        if key.startswith("_") or key == "default":
            continue
        if model.startswith(key) and (best is None or len(key) > len(best)):
            best = key
    return rates[best] if best else rates["default"]


def parse_since(since: str):
    """Parse a --since value into a UTC cutoff datetime.

    Accepts a relative window (e.g. "30d", "12h", "2w") or an ISO date/datetime.
    Raises argparse.ArgumentTypeError on any unparseable input so a typo like
    "30x" or "garbage" fails loudly at the CLI instead of silently returning all
    rows for all time (which is what an unfiltered None cutoff would produce).
    """
    if not since:
        return None
    now = dt.datetime.now(dt.timezone.utc)
    units = {"d": "days", "h": "hours", "w": "weeks"}
    suffix = since[-1]
    if suffix in units:
        try:
            n = int(since[:-1])
        except ValueError:
            raise argparse.ArgumentTypeError(
                f"invalid --since window {since!r}: expected an integer before "
                f"'{suffix}' (e.g. 30{suffix})"
            )
        return now - dt.timedelta(**{units[suffix]: n})
    try:
        d = dt.datetime.fromisoformat(since)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"invalid --since value {since!r}: expected a relative window "
            f"(30d, 12h, 2w) or an ISO date (YYYY-MM-DD)"
        )
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d


def load_rows(since=None, project=None, stats=None):
    """Load ledger rows. `stats`, if given, receives data-quality counters
    (currently: skipped_undated) so callers can surface them IN the report,
    not just on stderr — stderr is invisible in the documented piped usage."""
    ledger = ledger_path()
    if not os.path.exists(ledger):
        return []
    rows = []
    skipped = 0
    # `since` may already be a parsed datetime (main() validates --since eagerly
    # and passes the cutoff), a raw string (programmatic callers), or None.
    cutoff = since if isinstance(since, dt.datetime) else (parse_since(since) if since else None)
    with open(ledger) as fh:
        for ln in fh:
            try:
                r = json.loads(ln)
            except Exception:
                continue
            if cutoff:
                ended = r.get("ended_at")
                try:
                    e = dt.datetime.fromisoformat(ended.replace("Z", "+00:00"))
                except Exception:
                    # A row that can't be dated can't honor the date filter —
                    # exclude it loudly rather than silently including it.
                    skipped += 1
                    continue
                if e < cutoff:
                    continue
            if project and r.get("project", "").lower() != project.lower():
                continue
            rows.append(r)
    if skipped:
        sys.stderr.write(
            f"rot_report: skipped {skipped} ledger row(s) with unparseable ended_at "
            f"(excluded from the --since filtered report)\n"
        )
    if stats is not None:
        stats["skipped_undated"] = skipped
    return rows


def derive_months(rows):
    """Months spanned by the rows' first→last session (for flat-plan cash cost)."""
    spans = []
    for r in rows:
        for key in ("started_at", "ended_at"):
            ts = r.get(key)
            if ts:
                try:
                    spans.append(dt.datetime.fromisoformat(ts.replace("Z", "+00:00")))
                except Exception:
                    pass
    if spans:
        days = max((max(spans) - min(spans)).total_seconds() / 86400.0, 1.0)
    else:
        days = 30
    return days / 30.4375


def compute_cost_usd(cfg, tokens_by_model):
    """Notional API-equivalent compute cost for one session's tokens."""
    total = 0.0
    for model, t in tokens_by_model.items():
        r = rate_for(cfg, model)
        total += (
            t.get("in", 0) * r["input"]
            + t.get("out", 0) * r["output"]
            + t.get("cache_create", 0) * r["cache_write"]
            + t.get("cache_read", 0) * r["cache_read"]
        ) / 1_000_000.0
    return total


def time_value_usd(cfg, wall_seconds, task_type):
    """Grounded time-value: counterfactual hours saved x $/hr.

    hours_saved = active_hours * (multiplier - 1)
    (multiplier is total human-hours / AI-hours; we subtract the AI-hour
    you still spent, so the SAVINGS is multiplier-1.)
    """
    mult = cfg["task_counterfactual_multiplier"].get(
        task_type, cfg["task_counterfactual_multiplier"]["general"]
    )
    cap = cfg.get("time_value_cap_multiplier", 8.0)
    mult = min(mult, cap)
    ai_hours = wall_seconds / 3600.0
    hours_saved = ai_hours * (mult - 1.0)
    return hours_saved * cfg["hourly_rate_usd"], hours_saved, mult


def aggregate(cfg, rows):
    agg = {
        "sessions": 0,
        "compute_cost_usd": 0.0,
        "time_value_usd": 0.0,
        "hours_saved": 0.0,
        "ai_hours": 0.0,
        "tokens_in": 0,
        "tokens_out": 0,
        "tokens_cache_create": 0,
        "tokens_cache_read": 0,
        "by_task": {},
        "by_project": {},
        "by_model_cost": {},
        "skills": {},
    }
    for r in rows:
        agg["sessions"] += 1
        cc = compute_cost_usd(cfg, r.get("tokens_by_model", {}))
        tv, hs, mult = time_value_usd(
            cfg, r.get("wall_seconds", 0.0), r.get("task_type", "general")
        )
        agg["compute_cost_usd"] += cc
        agg["time_value_usd"] += tv
        agg["hours_saved"] += hs
        agg["ai_hours"] += r.get("wall_seconds", 0.0) / 3600.0

        for model, t in r.get("tokens_by_model", {}).items():
            agg["tokens_in"] += t.get("in", 0)
            agg["tokens_out"] += t.get("out", 0)
            agg["tokens_cache_create"] += t.get("cache_create", 0)
            agg["tokens_cache_read"] += t.get("cache_read", 0)
            agg["by_model_cost"][model] = agg["by_model_cost"].get(model, 0.0) + \
                compute_cost_usd(cfg, {model: t})

        tt = r.get("task_type", "general")
        bt = agg["by_task"].setdefault(tt, {"sessions": 0, "compute": 0.0, "time_value": 0.0})
        bt["sessions"] += 1
        bt["compute"] += cc
        bt["time_value"] += tv

        pj = r.get("project", "unknown")
        bp = agg["by_project"].setdefault(pj, {"sessions": 0, "compute": 0.0, "time_value": 0.0})
        bp["sessions"] += 1
        bp["compute"] += cc
        bp["time_value"] += tv

        for sk in r.get("skills_used", []):
            agg["skills"][sk] = agg["skills"].get(sk, 0) + 1

    return agg


def build_report(cfg, agg, business, period_label, flat_plan=None):
    compute = agg["compute_cost_usd"]
    op_cost = cfg.get("operating_cost_usd_per_month", 0) or 0
    impl_cost = cfg.get("implementation_cost_usd", 0) or 0

    # Grounded
    token_time_numerator = agg["time_value_usd"]
    token_time_denominator = max(compute, 1e-9)
    token_time_rot = token_time_numerator / token_time_denominator

    # Full business (solicited terms folded in)
    biz_total = sum(business.values())
    full_numerator = agg["time_value_usd"] + biz_total
    full_denominator = max(compute + op_cost + impl_cost, 1e-9)
    full_rot = full_numerator / full_denominator

    # Flat-plan ROT — the REAL CASH denominator. On a flat subscription you pay
    # a fixed monthly fee no matter how many tokens you burn, so the honest
    # cash-cost is (monthly_fee x months_in_window), not the notional API price.
    flat_block = None
    if flat_plan:
        monthly = flat_plan["monthly_usd"]
        months = max(flat_plan["months"], 1e-9)
        seats = flat_plan.get("seats", 1)
        cash_cost = monthly * months * seats
        flat_block = {
            "plan": flat_plan["label"],
            "monthly_usd": monthly,
            "seats": seats,
            "months_in_window": round(months, 2),
            "cash_cost_usd": round(cash_cost, 2),
            "flat_plan_rot": round(agg["time_value_usd"] / max(cash_cost, 1e-9), 1),
            "full_flat_rot": round((agg["time_value_usd"] + biz_total) / max(cash_cost, 1e-9), 1),
            "basis": "real cash outlay — fixed subscription fee for the window",
        }

    return {
        "period": period_label,
        "sessions": agg["sessions"],
        "grounded": {
            "time_value_usd": round(agg["time_value_usd"], 2),
            "hours_saved": round(agg["hours_saved"], 1),
            "ai_hours_spent": round(agg["ai_hours"], 1),
            "compute_cost_usd_notional": round(compute, 2),
            "token_time_rot": round(token_time_rot, 1),
        },
        "full_business": {
            "business_inputs_usd": {k: round(v, 2) for k, v in business.items()},
            "business_total_usd": round(biz_total, 2),
            "implementation_cost_usd": impl_cost,
            "operating_cost_usd": op_cost,
            "full_rot": round(full_rot, 1),
            "annotated": "assumption-driven; business inputs solicited, not measured",
        },
        "flat_plan": flat_block,
        "tokens": {
            "input": agg["tokens_in"],
            "output": agg["tokens_out"],
            "cache_create": agg["tokens_cache_create"],
            "cache_read": agg["tokens_cache_read"],
        },
        "by_task": {
            k: {"sessions": v["sessions"],
                "compute_usd": round(v["compute"], 2),
                "time_value_usd": round(v["time_value"], 2),
                "rot": round(v["time_value"] / max(v["compute"], 1e-9), 1)}
            for k, v in sorted(agg["by_task"].items(), key=lambda x: -x[1]["time_value"])
        },
        "by_project": {
            k: {"sessions": v["sessions"],
                "compute_usd": round(v["compute"], 2),
                "time_value_usd": round(v["time_value"], 2),
                "rot": round(v["time_value"] / max(v["compute"], 1e-9), 1)}
            for k, v in sorted(agg["by_project"].items(), key=lambda x: -x[1]["time_value"])
        },
        "by_model_cost_usd": {k: round(v, 2) for k, v in
                              sorted(agg["by_model_cost"].items(), key=lambda x: -x[1])},
        "top_skills": dict(sorted(agg["skills"].items(), key=lambda x: -x[1])[:10]),
        "assumptions": {
            "hourly_rate_usd": cfg["hourly_rate_usd"],
            "task_counterfactual_multiplier": {
                k: v for k, v in cfg["task_counterfactual_multiplier"].items()
                if not k.startswith("_")
            },
            "compute_basis": "notional API-equivalent (priced at public API rates; on a flat plan this is not cash outlay — use --flat-cost for real cash)",
        },
    }


def render_text(rep):
    g = rep["grounded"]
    fb = rep["full_business"]
    out = []
    out.append("=" * 64)
    out.append(f"  ROT — Return on Tokens   ·   {rep['period']}   ·   {rep['sessions']} sessions")
    out.append("=" * 64)
    dq = rep.get("data_quality")
    if dq:
        out.append(f"  ⚠ {dq['skipped_undated_rows']} undated ledger row(s) excluded — {dq['note']}")
    out.append("")
    out.append("  GROUNDED (measured from session logs)")
    out.append("  " + "-" * 60)
    out.append(f"    Time Value Created     ${g['time_value_usd']:>12,.2f}")
    out.append(f"      hours saved          {g['hours_saved']:>12,.1f} h   (AI-hours spent: {g['ai_hours_spent']:.1f} h)")
    out.append(f"    Compute Cost (notional)${g['compute_cost_usd_notional']:>12,.2f}   ← what it'd cost on metered API")
    out.append("")
    out.append(f"    ►  Token/Time ROT      {g['token_time_rot']:>11,.1f}x   (Time Value ÷ Compute Cost)")
    out.append("")
    fp = rep.get("flat_plan")
    if fp:
        out.append(f"  FLAT-PLAN ROT (REAL CASH — {fp['plan']})")
        out.append("  " + "-" * 60)
        seatstr = f"{fp['seats']} seat × " if fp['seats'] != 1 else ""
        out.append(f"    Cash cost              ${fp['cash_cost_usd']:>12,.2f}   ({seatstr}${fp['monthly_usd']:.0f}/mo × {fp['months_in_window']} mo)")
        out.append(f"    Time Value Created     ${g['time_value_usd']:>12,.2f}")
        out.append("")
        out.append(f"    ►  Flat-Plan ROT       {fp['flat_plan_rot']:>11,.1f}x   ← actual return on the subscription you pay for")
        if fp['full_flat_rot'] != fp['flat_plan_rot']:
            out.append(f"    ►  + business inputs   {fp['full_flat_rot']:>11,.1f}x")
        out.append("")
    if fb["business_total_usd"] > 0 or fb["implementation_cost_usd"] or fb["operating_cost_usd"]:
        out.append("  FULL BUSINESS ROT (includes solicited inputs — assumption-driven)")
        out.append("  " + "-" * 60)
        for k, v in fb["business_inputs_usd"].items():
            if v:
                out.append(f"    + {k.replace('_',' ').title():<22}${v:>12,.2f}")
        out.append(f"    + implementation cost   ${fb['implementation_cost_usd']:>11,.2f}")
        out.append(f"    + operating cost        ${fb['operating_cost_usd']:>11,.2f}")
        out.append(f"    ►  Full ROT            {fb['full_rot']:>11,.1f}x   ⚠ {fb['annotated']}")
        out.append("")
    out.append("  BY TASK TYPE")
    out.append("  " + "-" * 60)
    out.append(f"    {'task':<10}{'sess':>5}{'compute$':>12}{'timevalue$':>14}{'ROT':>8}")
    for k, v in rep["by_task"].items():
        out.append(f"    {k:<10}{v['sessions']:>5}{v['compute_usd']:>12,.2f}{v['time_value_usd']:>14,.2f}{v['rot']:>7,.1f}x")
    out.append("")
    if len(rep["by_project"]) > 1:
        out.append("  BY PROJECT")
        out.append("  " + "-" * 60)
        for k, v in rep["by_project"].items():
            out.append(f"    {k:<16}{v['sessions']:>4} sess   ${v['time_value_usd']:>11,.2f} time-value   {v['rot']:.1f}x")
        out.append("")
    out.append(f"  ASSUMPTIONS (edit {config_path()} to change)")
    out.append("  " + "-" * 60)
    a = rep["assumptions"]
    out.append(f"    $/hr: ${a['hourly_rate_usd']}   ·   compute: {a['compute_basis']}")
    out.append(f"    counterfactual multipliers: {a['task_counterfactual_multiplier']}")
    out.append("=" * 64)
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="rot report")
    ap.add_argument("--since", default="30d",
                    help="window (30d, 12h, 2w) or ISO date (YYYY-MM-DD); "
                         "invalid values are rejected instead of silently returning all data")
    ap.add_argument("--project", default=None)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--cost-savings", type=float, default=0.0)
    ap.add_argument("--new-revenue", type=float, default=0.0)
    ap.add_argument("--risk-reduction", type=float, default=0.0)
    ap.add_argument("--ev-uplift", type=float, default=0.0)
    ap.add_argument("--flat-cost", type=float, default=None,
                    help="monthly subscription fee in USD — switches denominator to REAL CASH "
                         "(fee x months-in-window). e.g. --flat-cost 200 for one Max seat.")
    ap.add_argument("--seats", type=int, default=1, help="number of flat-plan seats")
    ap.add_argument("--flat-label", default="Claude Code Max", help="plan label for the report")
    ap.add_argument("--months", type=float, default=None,
                    help="override months-in-window (default: derived from data span)")
    args = ap.parse_args(argv)

    # Validate --since eagerly so a typo (e.g. "30x", "garbage") fails loudly here
    # instead of silently parsing to None and reporting all-time data.
    try:
        cutoff = parse_since(args.since)
    except argparse.ArgumentTypeError as exc:
        ap.error(f"argument --since: {exc}")

    cfg = load_config()
    stats = {}
    rows = load_rows(since=cutoff, project=args.project, stats=stats)
    if not rows:
        msg = {"error": "no ledger rows yet",
               "ledger": ledger_path(),
               "hint": "the SessionEnd collector populates this as you work; "
                       "run `rot backfill` to seed from existing transcripts, or `rot demo` for a synthetic demo"}
        print(json.dumps(msg, indent=2) if args.json else f"No ROT data yet.\n{msg['hint']}")
        return 0

    agg = aggregate(cfg, rows)
    business = {
        "cost_savings": args.cost_savings,
        "new_revenue": args.new_revenue,
        "risk_reduction": args.risk_reduction,
        "ev_uplift": args.ev_uplift,
    }
    period = f"since {args.since}" + (f" · {args.project}" if args.project else "")

    flat_plan = None
    if args.flat_cost is not None:
        if args.months is not None:
            months = args.months
        else:
            # Derive months from the actual data span (first → last session).
            months = derive_months(rows)
        flat_plan = {
            "monthly_usd": args.flat_cost,
            "months": months,
            "seats": args.seats,
            "label": args.flat_label,
        }

    rep = build_report(cfg, agg, business, period, flat_plan=flat_plan)
    if stats.get("skipped_undated"):
        rep["data_quality"] = {
            "skipped_undated_rows": stats["skipped_undated"],
            "note": "rows without a parseable ended_at cannot honor --since "
                    "and were excluded from every figure in this report",
        }

    if args.json:
        print(json.dumps(rep, indent=2))
    else:
        print(render_text(rep))
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""rot onepager — a shareable, print-ready ROT one-pager.

Run interactively it ASKS for the inputs the ledger can't know — your loaded
hourly rate, the plan you actually pay for, and any substantiated business
outcomes — with Enter-to-accept defaults. Every measured figure comes from the
ledger; every solicited figure is labeled as an assumption on the page itself.

Non-interactive: pass flags and/or --no-input (piped stdin implies it).

Usage:
    rot onepager                       # interactive wizard
    rot onepager --no-input --flat-cost 200 --out /tmp/rot.html
"""
import argparse
import datetime as dt
import html
import os
import subprocess
import sys

try:  # package import (rot onepager) or direct script execution
    from . import rot_report
except ImportError:  # pragma: no cover - script mode
    import rot_report


# ── formatting ──

def usd_compact(x):
    """$1,284 / $12.9K / $4.2M — the stat-tile auto-compact contract."""
    n = abs(x)
    if n >= 1_000_000:
        return f"${x / 1_000_000:,.1f}M"
    if n >= 10_000:
        return f"${x / 1_000:,.1f}K"
    return f"${x:,.0f}"


def usd_full(x):
    return f"${x:,.0f}"


# ── the wizard ──

def _ask(label, default, cast=str):
    """One question, Enter accepts the default, unparseable input keeps it."""
    try:
        raw = input(f"  {label} [{default}]: ").strip()
    except EOFError:
        return default
    if not raw:
        return default
    try:
        return cast(raw)
    except (ValueError, TypeError):
        print(f"    couldn't parse {raw!r} — using {default}")
        return default


def _yes(label, default=True):
    d = "Y/n" if default else "y/N"
    try:
        raw = input(f"  {label} [{d}]: ").strip().lower()
    except EOFError:
        return default
    if not raw:
        return default
    return raw.startswith("y")


# ── rendering ──

CSS = """
  :root {
    --ink: #111827; --ink-2: #4b5563; --muted: #6b7280;
    --hairline: #e5e7eb; --panel: #f8fafc; --surface: #ffffff;
    --accent: #1e40af; --assume-bg: #fef3c7; --assume-ink: #92400e;
    --grounded-bg: #dbeafe; --grounded-ink: #1e40af;
  }
  * { margin: 0; padding: 0; box-sizing: border-box; }
  body {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto,
                 Helvetica, Arial, sans-serif;
    color: var(--ink); background: var(--surface);
    max-width: 7.6in; margin: 0 auto; padding: 40px 24px;
    line-height: 1.45; font-size: 13px;
  }
  header { display: flex; justify-content: space-between; align-items: flex-end;
           border-bottom: 2px solid var(--ink); padding-bottom: 12px; }
  .wordmark { font-size: 11px; font-weight: 600; letter-spacing: .12em;
              text-transform: uppercase; color: var(--accent); }
  h1 { font-size: 22px; font-weight: 700; letter-spacing: -0.01em; margin-top: 2px; }
  .meta { color: var(--muted); font-size: 11.5px; text-align: right; }
  .badge { display: inline-block; padding: 1px 7px; border-radius: 3px;
           font-size: 10px; font-weight: 600; letter-spacing: .04em; }
  .badge-grounded { background: var(--grounded-bg); color: var(--grounded-ink); }
  .badge-assume { background: var(--assume-bg); color: var(--assume-ink); }

  .hero { display: flex; align-items: baseline; gap: 20px;
          padding: 22px 0 18px; border-bottom: 1px solid var(--hairline); }
  .hero .big { font-size: 56px; font-weight: 700; letter-spacing: -0.02em;
               color: var(--accent); line-height: 1; white-space: nowrap; }
  .hero .narrative { font-size: 14.5px; color: var(--ink-2); max-width: 30em; }
  .hero .narrative strong { color: var(--ink); }

  .kpis { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px;
          padding: 16px 0; border-bottom: 1px solid var(--hairline); }
  .kpi .v { font-size: 21px; font-weight: 600; }
  .kpi .l { font-size: 10.5px; color: var(--muted); text-transform: uppercase;
            letter-spacing: .05em; margin-top: 2px; }

  .cols { display: grid; grid-template-columns: 1.15fr 1fr; gap: 26px;
          padding: 18px 0; }
  h2 { font-size: 11px; font-weight: 600; letter-spacing: .08em;
       text-transform: uppercase; color: var(--ink-2); margin-bottom: 8px; }
  table { border-collapse: collapse; width: 100%; }
  th { font-size: 10.5px; color: var(--muted); text-transform: uppercase;
       letter-spacing: .04em; font-weight: 600; text-align: left;
       border-bottom: 1px solid var(--hairline); padding: 4px 8px 4px 0; }
  td { padding: 5px 8px 5px 0; border-bottom: 1px solid var(--hairline);
       font-size: 12.5px; }
  td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; padding-right: 0; }
  tr:last-child td { border-bottom: none; }

  .method { list-style: none; }
  .method li { padding-left: 14px; position: relative; margin-bottom: 7px;
               font-size: 12px; color: var(--ink-2); }
  .method li::before { content: ""; position: absolute; left: 0; top: 7px;
                       width: 5px; height: 5px; border-radius: 50%;
                       background: var(--accent); }
  .method strong { color: var(--ink); }

  .business { background: var(--panel); border: 1px solid var(--hairline);
              border-radius: 6px; padding: 14px 16px; margin-bottom: 16px; }
  .business .row { display: flex; justify-content: space-between;
                   font-size: 12.5px; padding: 2px 0; color: var(--ink-2); }
  .business .row.total { border-top: 1px solid var(--hairline); margin-top: 6px;
                         padding-top: 6px; font-weight: 600; color: var(--ink); }
  .business .row .amt { font-variant-numeric: tabular-nums; }

  .assumptions { font-size: 10.5px; color: var(--muted); background: var(--panel);
                 border-radius: 6px; padding: 10px 14px; }
  .note { font-size: 11px; color: var(--assume-ink); background: var(--assume-bg);
          border-radius: 4px; padding: 6px 10px; margin-top: 10px; }
  footer { margin-top: 14px; padding-top: 10px; border-top: 1px solid var(--hairline);
           font-size: 10px; color: var(--muted);
           display: flex; justify-content: space-between; }

  @page { size: letter; margin: 12mm; }
  @media print {
    body { padding: 0; max-width: none; font-size: 12px; }
    .hero .big { font-size: 48px; }
  }
"""


def _fmt_window(period):
    # "since 30d" → "Last 30 days"; leave anything else as-is
    p = period.replace("since ", "")
    if p.endswith("d") and p[:-1].isdigit():
        return f"Last {p[:-1]} days"
    if p.endswith("w") and p[:-1].isdigit():
        return f"Last {p[:-1]} weeks"
    return f"Since {p}"


def render(rep, title="Return on Tokens", prepared_for="", today=None):
    g = rep["grounded"]
    fp = rep.get("flat_plan")
    fb = rep.get("full_business", {})
    today = today or dt.date.today().isoformat()
    window = _fmt_window(rep["period"])
    esc = lambda s: html.escape(str(s), quote=True)

    out = [f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>{esc(title)}</title>
<style>{CSS}</style>
</head>
<body>
<header>
  <div>
    <div class="wordmark">Return on Tokens</div>
    <h1>{esc(title)}</h1>
  </div>
  <div class="meta">
    {esc(window)} · {rep["sessions"]} sessions<br>
    {"Prepared for " + esc(prepared_for) + " · " if prepared_for else ""}{esc(today)}<br>
    <span class="badge badge-grounded">GROUNDED — measured from session logs</span>
  </div>
</header>"""]

    # Hero — one figure per view: the real-cash multiple when a plan is given,
    # else the notional token/time multiple.
    if fp:
        hero_val = f'{fp["flat_plan_rot"]:,.0f}×'
        seatstr = f'{fp["seats"]} × ' if fp["seats"] != 1 else ""
        narrative = (f'A <strong>{usd_full(fp["cash_cost_usd"])}</strong> '
                     f'{esc(fp["plan"])} subscription ({seatstr}'
                     f'${fp["monthly_usd"]:,.0f}/mo × {fp["months_in_window"]:.1f} mo) '
                     f'returned <strong>{usd_full(g["time_value_usd"])}</strong> '
                     f'of recovered engineering time.')
    else:
        hero_val = f'{g["token_time_rot"]:,.1f}×'
        narrative = (f'Every <strong>$1</strong> of AI compute (notional, at public '
                     f'API rates) returned '
                     f'<strong>${g["token_time_rot"]:,.2f}</strong> of recovered '
                     f'engineering time.')
    out.append(f"""
<section class="hero">
  <div class="big">{hero_val}</div>
  <div class="narrative">{narrative}</div>
</section>""")

    # KPI tiles
    kpis = [
        (f'{g["hours_saved"]:,.0f} h', "Engineering time recovered"),
        (usd_compact(g["time_value_usd"]), "Value of recovered time"),
    ]
    if fp:
        kpis.append((usd_compact(fp["cash_cost_usd"]), "AI cost (real cash)"))
    else:
        kpis.append((usd_compact(g["compute_cost_usd_notional"]), "AI compute (notional)"))
    kpis.append((f'{g["ai_hours_spent"]:,.0f} h', "Active AI-assisted hours"))
    out.append('<section class="kpis">')
    for v, l in kpis:
        out.append(f'  <div class="kpi"><div class="v">{v}</div><div class="l">{esc(l)}</div></div>')
    out.append('</section>')

    # Two columns: value concentration + methodology
    out.append('<section class="cols"><div>')
    out.append('<h2>Where the value concentrates</h2>')
    out.append('<table><tr><th>Work type</th><th class="num">Sessions</th>'
               '<th class="num">Value created</th><th class="num">ROT</th></tr>')
    for k, v in list(rep["by_task"].items())[:6]:
        out.append(f'<tr><td>{esc(k)}</td><td class="num">{v["sessions"]}</td>'
                   f'<td class="num">{usd_full(v["time_value_usd"])}</td>'
                   f'<td class="num">{v["rot"]:,.1f}×</td></tr>')
    out.append('</table>')
    if fp:
        out.append(f'<p style="font-size:11px;color:var(--muted);margin-top:8px">'
                   f'The same token volume at metered API rates would cost '
                   f'{usd_full(g["compute_cost_usd_notional"])} '
                   f'({g["token_time_rot"]:,.1f}× on the notional basis) — the flat '
                   f'plan is itself a compute saving before productivity is counted.</p>')
    out.append('</div><div>')
    out.append('<h2>How this is measured</h2><ul class="method">')
    out.append('<li><strong>Grounded, per session.</strong> Every figure traces to a '
               'per-session ledger built from actual token counts and timestamps — '
               'including subagent and workflow fan-out compute.</li>')
    out.append('<li><strong>Idle-honest time.</strong> Only active work counts: gaps '
               'over 30 minutes are treated as idle, so an open session claims no '
               'phantom hours.</li>')
    out.append('<li><strong>Conservative counterfactuals.</strong> Recovered time = '
               'active hours × a stated per-task "how long solo" multiplier, minus '
               'the AI-assisted hour actually spent.</li>')
    out.append('<li><strong>Assumptions are printed, not hidden.</strong> The rate '
               'and multipliers appear below; business outcomes are only included '
               'when supplied, and are labeled.</li>')
    out.append('</ul></div></section>')

    # Full-business section (only when inputs were supplied)
    if fb and fb.get("business_total_usd", 0) > 0:
        out.append(f'<section class="business">'
                   f'<h2>Full-business ROT '
                   f'<span class="badge badge-assume">SUPPLIED INPUTS — NOT MEASURED</span></h2>')
        for k, v in fb["business_inputs_usd"].items():
            if v:
                out.append(f'<div class="row"><span>{esc(k.replace("_", " ").title())}</span>'
                           f'<span class="amt">{usd_full(v)}</span></div>')
        out.append(f'<div class="row total"><span>Full-business ROT '
                   f'(time value + inputs ÷ all costs)</span>'
                   f'<span class="amt">{fb["full_rot"]:,.1f}×</span></div>')
        out.append('</section>')

    # Assumptions strip
    a = rep["assumptions"]
    mults = ", ".join(f"{k} {v}×" for k, v in a["task_counterfactual_multiplier"].items())
    out.append(f'<section class="assumptions"><strong>Stated assumptions</strong> — '
               f'operator rate ${a["hourly_rate_usd"]}/hr · per-task counterfactual '
               f'multipliers: {esc(mults)} · compute basis: {esc(a["compute_basis"])}'
               f'</section>')

    dq = rep.get("data_quality")
    if dq:
        out.append(f'<div class="note">⚠ {dq["skipped_undated_rows"]} undated ledger '
                   f'row(s) excluded — {esc(dq["note"])}.</div>')

    out.append(f"""
<footer>
  <span>Generated by rot-cli · github.com/escotilha/rot-cli</span>
  <span>Figures trace to a per-session ledger · {esc(today)}</span>
</footer>
</body>
</html>""")
    return "\n".join(out)


# ── the command ──

def main(argv=None):
    ap = argparse.ArgumentParser(prog="rot onepager", description=__doc__)
    ap.add_argument("--since", default="30d")
    ap.add_argument("--project", default=None)
    ap.add_argument("--hourly-rate", type=float, default=None,
                    help="loaded $/hr (default: rot_config.json)")
    ap.add_argument("--flat-cost", type=float, default=None,
                    help="monthly subscription USD (0 = metered/notional only)")
    ap.add_argument("--seats", type=int, default=1)
    ap.add_argument("--flat-label", default="Claude Code Max")
    ap.add_argument("--months", type=float, default=None)
    ap.add_argument("--cost-savings", type=float, default=0.0)
    ap.add_argument("--new-revenue", type=float, default=0.0)
    ap.add_argument("--risk-reduction", type=float, default=0.0)
    ap.add_argument("--title", default="Return on Tokens")
    ap.add_argument("--prepared-for", default="")
    ap.add_argument("--out", default=None,
                    help="output path (default /tmp/rot-onepager-<date>.html)")
    ap.add_argument("--open", dest="open_after", action="store_true",
                    help="open the result in the default browser")
    ap.add_argument("--no-input", action="store_true",
                    help="never prompt; use flags/defaults (implied by piped stdin)")
    args = ap.parse_args(argv)

    interactive = sys.stdin.isatty() and not args.no_input
    cfg = rot_report.load_config()

    hourly = args.hourly_rate if args.hourly_rate is not None else cfg["hourly_rate_usd"]
    flat = args.flat_cost if args.flat_cost is not None else 200.0
    seats = args.seats
    savings, revenue, risk = args.cost_savings, args.new_revenue, args.risk_reduction
    title, prepared_for = args.title, args.prepared_for
    since = args.since
    default_out = f"/tmp/rot-onepager-{dt.date.today().isoformat()}.html"
    out_path = args.out or default_out
    open_after = args.open_after

    if interactive:
        print("rot onepager — measured figures come from the ledger; these are the")
        print("inputs it can't know. Enter accepts the [default].\n")
        since = _ask("Reporting window (30d, 90d, YYYY-MM-DD)", since)
        hourly = _ask("Your loaded hourly rate, USD", hourly, float)
        flat = _ask("Flat subscription, USD/month (0 = metered API pricing)", flat, float)
        if flat:
            seats = _ask("Seats on the plan", seats, int)
        print("  Substantiated business outcomes to fold in (0 = skip):")
        savings = _ask("  · cost savings, USD", savings, float)
        revenue = _ask("  · new revenue, USD", revenue, float)
        risk = _ask("  · risk reduction, USD", risk, float)
        title = _ask("Report title", title)
        prepared_for = _ask("Prepared for (blank = omit)", prepared_for or "")
        out_path = _ask("Output path", out_path)

    try:
        cutoff = rot_report.parse_since(since)
    except argparse.ArgumentTypeError as exc:
        ap.error(f"argument --since: {exc}")

    cfg = dict(cfg)
    cfg["hourly_rate_usd"] = hourly

    stats = {}
    rows = rot_report.load_rows(since=cutoff, project=args.project, stats=stats)
    if not rows:
        sys.stderr.write("rot onepager: no ledger rows in the window — run "
                         "`rot backfill` first (or widen --since)\n")
        return 1

    agg = rot_report.aggregate(cfg, rows)
    business = {"cost_savings": savings, "new_revenue": revenue,
                "risk_reduction": risk, "ev_uplift": 0.0}
    period = f"since {since}" + (f" · {args.project}" if args.project else "")

    flat_plan = None
    if flat:
        months = args.months if args.months is not None else rot_report.derive_months(rows)
        flat_plan = {"monthly_usd": flat, "months": months,
                     "seats": seats, "label": args.flat_label}

    rep = rot_report.build_report(cfg, agg, business, period, flat_plan=flat_plan)
    if stats.get("skipped_undated"):
        rep["data_quality"] = {
            "skipped_undated_rows": stats["skipped_undated"],
            "note": "rows without a parseable ended_at cannot honor the window "
                    "filter and were excluded from every figure",
        }

    doc = render(rep, title=title, prepared_for=prepared_for)
    with open(out_path, "w") as fh:
        fh.write(doc)
    print(out_path)

    if interactive and not open_after:
        open_after = _yes("Open it in your browser?")
    if open_after:
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        try:
            subprocess.run([opener, out_path], check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from rot.onepager import main as _main
    sys.exit(_main())

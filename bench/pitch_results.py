#!/usr/bin/env python
"""Pitch results: latency sweeps, robustness statistics and slide figures.

    python bench/pitch_results.py sweep        # backtests -> output/pitch/sweep.json        (~10 min)
    python bench/pitch_results.py robust       # block / bootstrap / placebo -> robust.json
    python bench/pitch_results.py figures [--latency output/pitch/latency.json]
                                               # PNGs + summary.md in output/pitch/

latency.json (optional, from measured races) maps implementation -> round-trip latency in µs,
e.g. {"C++ (WSL loopback)": 47.1, "Python (WSL loopback)": 180.0}. Implementations are marked on
the speed-to-money figure at their measured latency. Same windows/calibration as bench_models.py.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(__file__))
import bench_models as bm  # noqa: E402
from hftmodel import combined, metrics  # noqa: E402

OUT = "output/pitch"
LATS = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000]
MODELS = ["1 AS baseline", "3 AS+CST+gate", "6 penny, joins queues (control)", "5 penny, first-in-queue only",
          "7b penny first-only + flow defend"]
SHORT = {"1 AS baseline": "Avellaneda-Stoikov", "3 AS+CST+gate": "A-S + CST skew + gate",
         "6 penny, joins queues (control)": "Penny, joins queue", "5 penny, first-in-queue only": "Penny, first in line",
         "7b penny first-only + flow defend": "Penny + flow defence"}
# validated categorical order (dataviz reference palette, slots 1-5); the hero model gets slot 1
COLOR = {"7b penny first-only + flow defend": "#2a78d6", "5 penny, first-in-queue only": "#eb6834",
         "6 penny, joins queues (control)": "#1baf7a", "3 AS+CST+gate": "#eda100", "1 AS baseline": "#e87ba4"}
REBATE = -0.002
INK, INK2, MUTED, SURFACE, GRID = "#0b0b0b", "#52514e", "#898781", "#fcfcfb", "#e6e5e0"


def setup(ticker, data="data/lobster"):
    day = bm.load(argparse.Namespace(synthetic=False, data=data, ticker=ticker))
    wc, wv, wt = bm.windows(day, False)
    cal, val, test = day.slice_time(*wc), day.slice_time(*wv), day.slice_time(*wt)
    c = bm.calibrate(cal)
    return c, val, test, bm.models(c, wt[1], 0.5, 0.5)


def prepare(spec, val, test, c, fee):
    """(test day, ext) for a model; overlays are selected on the validation window at 50 µs."""
    if not spec["overlay"]:
        return test, None, None
    p = bm.select_overlay(spec, val, None, c["sigma"], fee, 50, {})
    d, ext = combined.build(test, p)
    return d, ext, p


# ------------------------------------------------------------------ sweep
def cmd_sweep(a):
    out = {"lats_us": LATS, "rebate": REBATE, "tickers": {}}
    for T in a.tickers:
        c, val, test, reg = setup(T)
        out["tickers"][T] = {}
        for fee in (0.0, REBATE):
            key = "rebate" if fee else "gross"
            res = {}
            for name in MODELS:
                spec = reg[name]
                d, ext, p = prepare(spec, val, test, c, fee)
                rows = []
                for L in LATS:
                    s = bm.summ(bm.run_model(spec, d, L, c["sigma"], fee, ext), d)
                    rows.append(s)
                res[name] = {"overlay": p.as_dict() if p else None, "rows": rows}
                print(f"{T} {key:6s} {name:36s} " + " ".join(f"{r['pnl_$']:7.0f}" for r in rows), flush=True)
            out["tickers"][T][key] = res
    os.makedirs(OUT, exist_ok=True)
    for T in a.tickers:     # one file per ticker so tickers can run in parallel
        with open(os.path.join(OUT, f"sweep_{T}.json"), "w") as f:
            json.dump({**out, "tickers": {T: out["tickers"][T]}}, f, indent=1)


def load_sweep():
    import glob
    out = None
    for p in sorted(glob.glob(os.path.join(OUT, "sweep_*.json"))):
        d = json.load(open(p))
        if out is None:
            out = d
        else:
            out["tickers"].update(d["tickers"])
    return out


# ------------------------------------------------------------------ robustness
def block_pnl(res, block_s):
    """PnL (mark to mid, gross of fees) per block of block_s seconds, from 1 s equity records."""
    eq = metrics.equity_curve(res)
    eq = np.where(np.isnan(eq), np.nan, eq)
    ok = ~np.isnan(eq)
    eq = np.interp(np.arange(len(eq)), np.flatnonzero(ok), eq[ok])      # carry over gaps
    edges = np.arange(0, len(eq), block_s)
    return np.diff(np.r_[eq[edges], eq[-1]])


def markout_t(res, day, h=1.0):
    """Mean 1 s markout per fill (ticks) with a t-stat from its per-fill standard error."""
    f = res.fills
    if len(f["t"]) < 3:
        return None
    from hftmodel.lobster import DUMMY_ASK, DUMMY_BID
    valid = (day.bid_px[:, 0] != DUMMY_BID) & (day.ask_px[:, 0] != DUMMY_ASK)
    ts, mid = day.ts[valid], 0.5 * (day.bid_px[valid, 0] + day.ask_px[valid, 0])
    j = np.clip(np.searchsorted(ts, f["t"] + int(h * 1e9), side="right") - 1, 0, len(mid) - 1)
    x = f["side"] * (mid[j] - f["px"]) / day.tick
    return {"mean_ticks": round(float(x.mean()), 3), "t": round(float(x.mean() / (x.std(ddof=1) / np.sqrt(len(x)))), 2),
            "n_fills": int(len(x))}


def cmd_robust(a):
    rng = np.random.default_rng(0)
    out = {"latency_us": a.lat, "block_min": a.block_min, "tickers": {}}
    for T in a.tickers:
        c, val, test, reg = setup(T)
        r = {}
        for name in ["1 AS baseline", "5 penny, first-in-queue only", "7b penny first-only + flow defend"]:
            spec = reg[name]
            d, ext, p = prepare(spec, val, test, c, 0.0)
            res = bm.run_model(spec, d, a.lat, c["sigma"], 0.0, ext)
            blocks = block_pnl(res, int(a.block_min * 60))
            boot = rng.choice(blocks, size=(a.boot, len(blocks)), replace=True).sum(axis=1)
            fills_per_block = np.histogram((res.fills["t"] - d.ts[0]) / 1e9, bins=np.r_[np.arange(0, len(blocks)) * a.block_min * 60, 1e9])[0]
            entry = {"pnl_liquidated_$": round(res.pnl_liquidated, 2), "pnl_mtm_$": round(res.pnl_mtm, 2),
                     "fills": int(len(res.fills["t"])), "blocks_$": [round(float(b), 2) for b in blocks],
                     "fills_per_block": fills_per_block.tolist(),
                     "blocks_positive": int((blocks > 0).sum()), "blocks_negative": int((blocks < 0).sum()),
                     "n_blocks": int(len(blocks)),
                     "bootstrap_ci95_$": [round(float(np.percentile(boot, 2.5)), 2), round(float(np.percentile(boot, 97.5)), 2)],
                     "p_bootstrap_le_0": round(float((boot <= 0).mean()), 4),
                     "markout_1s": markout_t(res, d)}
            # same rule on the selection window (in-sample for the overlay, out-of-sample for everything else)
            dv, ev, _ = (val, None, None) if not spec["overlay"] else (*combined.build(val, p), None)
            entry["validation_window_pnl_$"] = round(bm.run_model(spec, dv, a.lat, c["sigma"], 0.0, ev).pnl_liquidated, 2)
            if spec["overlay"]:
                plc = bm.run_model(spec, d, a.lat, c["sigma"], 0.0, combined.merge_ext(-ext, np.zeros_like(ext)))
                entry["placebo_wrong_side"] = {"pnl_liquidated_$": round(plc.pnl_liquidated, 2),
                                               "fills": int(len(plc.fills["t"])), "markout_1s": markout_t(plc, d)}
                # random-timing placebo: the same amount of pulling, at shuffled times (block-shifted)
                shifts = []
                for k in range(a.shuffles):
                    sh = np.roll(ext, int(rng.integers(len(ext) // 10, len(ext) * 9 // 10)))
                    shifts.append(bm.run_model(spec, d, a.lat, c["sigma"], 0.0, sh).pnl_liquidated)
                entry["placebo_shifted_signal"] = {"pnl_$_each": [round(x, 2) for x in shifts],
                                                   "share_beating_real": round(float(np.mean(np.array(shifts) >= res.pnl_liquidated)), 3)}
                entry["overlay"] = p.as_dict()
                entry["pct_time_pulling"] = round(100 * float(np.mean(ext != 0)), 1)
            r[name] = entry
            print(T, name, json.dumps({k: v for k, v in entry.items() if k not in ("blocks_$", "fills_per_block")}), flush=True)
        out["tickers"][T] = r
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "robust.json"), "w") as f:
        json.dump(out, f, indent=1)


# ------------------------------------------------------------------ figures
def style(plt):
    plt.rcParams.update({"axes.spines.top": False, "axes.spines.right": False, "axes.grid": True,
                         "grid.color": GRID, "grid.linewidth": 0.6, "axes.edgecolor": "#b9b8b2",
                         "axes.labelcolor": INK2, "xtick.color": MUTED, "ytick.color": MUTED,
                         "text.color": INK, "figure.facecolor": SURFACE, "axes.facecolor": SURFACE,
                         "font.size": 10, "axes.titlesize": 11, "axes.titleweight": "bold", "lines.linewidth": 2})


def label_ends(ax, xs, series, fmt="{}"):
    """Direct labels at the right end of each line, nudged apart so they never overlap."""
    ends = sorted(((ys[-1], name) for name, ys in series.items()), key=lambda t: t[0])
    lo, hi = ax.get_ylim()
    gap = (hi - lo) * 0.055
    placed = []
    for y, name in ends:
        if placed and y - placed[-1] < gap:
            y = placed[-1] + gap
        placed.append(y)
        ax.annotate(fmt.format(SHORT[name]), (xs[-1], y), xytext=(6, 0), textcoords="offset points",
                    va="center", fontsize=9, color=INK2)
        ax.plot([xs[-1]], [series[name][-1]], "o", ms=4, color=COLOR[name], zorder=4)


def latency_axis(ax):
    ax.set_xscale("log")
    ticks = [1, 10, 100, 1000, 10000]
    ax.set_xticks(ticks)
    ax.set_xticklabels(["1 µs", "10 µs", "100 µs", "1 ms", "10 ms"])
    ax.set_xlabel("round-trip latency (market data in → order at exchange)")


def cmd_figures(a):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    style(plt)
    sw = load_sweep()
    rb = json.load(open(os.path.join(OUT, "robust.json"))) if os.path.exists(os.path.join(OUT, "robust.json")) else None
    lat_meas = json.load(open(a.latency)) if a.latency and os.path.exists(a.latency) else {}
    # keys starting with "_" are notes, not points on the curve (e.g. the FPGA engine time in ns)
    fpga_engine_ns = lat_meas.get("_fpga_engine_ns")
    lat_meas = {k: v for k, v in lat_meas.items() if not k.startswith("_")}
    xs = sw["lats_us"]
    tick_list = [t for t in ("INTC", "MSFT") if t in sw["tickers"]]
    figs = []

    # 1. PnL vs latency, gross and with rebate -----------------------------------------------
    for key, title in (("gross", "no rebate"), ("rebate", "with $0.002/share maker rebate")):
        fig, axes = plt.subplots(1, len(tick_list), figsize=(6.2 * len(tick_list), 4.6), sharey=True)
        axes = np.atleast_1d(axes)
        for ax, T in zip(axes, tick_list):
            series = {m: [r["pnl_$"] for r in sw["tickers"][T][key][m]["rows"]] for m in MODELS}
            for m in MODELS:
                ax.plot(xs, series[m], color=COLOR[m], lw=2.6 if m.startswith("7b") else 1.8, zorder=3 if m.startswith("7b") else 2)
            ax.axhline(0, color=INK2, lw=0.9)
            latency_axis(ax)
            ax.set_title(f"{T}", loc="left")
            ax.set_xlim(xs[0] * 0.8, xs[-1] * 1.25)
            label_ends(ax, xs, series)
        axes[0].set_ylabel("PnL, test window 13:15–15:55 ($)")
        fig.suptitle(f"PnL vs latency, {title}: being first only pays when you're fast", x=0.01, ha="left",
                     fontsize=13, fontweight="bold")
        fig.tight_layout(rect=(0, 0, 0.9, 0.95))
        p = os.path.join(OUT, f"fig1_pnl_vs_latency_{key}.png")
        fig.savefig(p, dpi=160, facecolor=SURFACE)
        figs.append(p)

    # 2. first-in-line share vs latency (penny models) ----------------------------------------
    fig, axes = plt.subplots(1, len(tick_list), figsize=(6.2 * len(tick_list), 4.2), sharey=True)
    axes = np.atleast_1d(axes)
    pm = ["5 penny, first-in-queue only", "7b penny first-only + flow defend", "6 penny, joins queues (control)"]
    for ax, T in zip(axes, tick_list):
        series = {m: [r["pct_first_in_queue"] for r in sw["tickers"][T]["gross"][m]["rows"]] for m in pm}
        for m in pm:
            ax.plot(xs, series[m], color=COLOR[m], lw=2.6 if m.startswith("7b") else 1.8)
        latency_axis(ax)
        ax.set_ylim(0, 105)
        ax.set_xlim(xs[0] * 0.8, xs[-1] * 1.25)
        ax.set_title(T, loc="left")
        label_ends(ax, xs, series)
    axes[0].set_ylabel("fills where we were first in line (%)")
    fig.suptitle("Queue position is decided in microseconds", x=0.01, ha="left", fontsize=13, fontweight="bold")
    fig.tight_layout(rect=(0, 0, 0.9, 0.94))
    p = os.path.join(OUT, "fig2_first_in_line_vs_latency.png")
    fig.savefig(p, dpi=160, facecolor=SURFACE)
    figs.append(p)

    # 3. speed -> money: the chosen model's curve with measured implementations marked ---------
    hero = "7b penny first-only + flow defend"
    fig, axes = plt.subplots(1, len(tick_list), figsize=(6.2 * len(tick_list), 4.6), sharey=True)
    axes = np.atleast_1d(axes)
    for ax, T in zip(axes, tick_list):
        g = [r["pnl_$"] for r in sw["tickers"][T]["gross"][hero]["rows"]]
        rr = [r["pnl_$"] for r in sw["tickers"][T]["rebate"][hero]["rows"]]
        ax.plot(xs, rr, color=COLOR[hero], lw=1.6, ls=(0, (4, 3)))
        ax.plot(xs, g, color=COLOR[hero], lw=2.6)
        ax.annotate("with rebate", (xs[0], rr[0]), xytext=(4, 8), textcoords="offset points", fontsize=9, color=INK2)
        ax.annotate("no rebate", (xs[0], g[0]), xytext=(4, 8), textcoords="offset points", fontsize=9, color=INK2)
        ax.axhline(0, color=INK2, lw=0.9)
        latency_axis(ax)
        ax.set_xlim(xs[0] * 0.8, xs[-1] * 1.25)
        ax.set_title(f"{T}: {SHORT[hero]}", loc="left")
        ax.margins(y=0.15)
        for k, (impl, us) in enumerate(sorted(lat_meas.items(), key=lambda t: t[1])):
            yv = float(np.interp(np.log(us), np.log(xs), g))
            ax.axvline(us, color=MUTED, lw=0.8, ls=(0, (2, 2)), zorder=1)
            ax.plot([us], [yv], "o", ms=8, color=COLOR[hero], markeredgecolor=SURFACE, markeredgewidth=2, zorder=5)
            right = us >= 300  # far-right points: label to the left so it stays inside the axes
            money = f"{'+' if yv >= 0 else '−'}${abs(yv):.0f}"
            ax.annotate(f"{impl}: {us:g} µs → {money}", (us, yv), xytext=(8, 12) if right else (6, -22 - 20 * k),
                        textcoords="offset points", fontsize=8.5, color=INK, zorder=6,
                        bbox=dict(boxstyle="square,pad=0.15", fc=SURFACE, ec="none"))
        if fpga_engine_ns:
            ax.annotate(f"← FPGA decision alone: {fpga_engine_ns:g} ns (off the left edge)",
                        (0.01, 0.03), xycoords="axes fraction", fontsize=8.5, color=INK2)
    axes[0].set_ylabel("PnL, test window ($)")
    fig.suptitle("Where our implementations land on the latency curve", x=0.01, ha="left", fontsize=13, fontweight="bold")
    fig.tight_layout(rect=(0, 0, 1, 0.94))
    p = os.path.join(OUT, "fig3_speed_to_money.png")
    fig.savefig(p, dpi=160, facecolor=SURFACE)
    figs.append(p)

    # 4. robustness: cumulative PnL by block, hero vs penny alone ------------------------------
    if rb:
        fig, axes = plt.subplots(1, len(tick_list), figsize=(6.2 * len(tick_list), 4.2), sharey=True)
        axes = np.atleast_1d(axes)
        for ax, T in zip(axes, tick_list):
            for m in ["1 AS baseline", "5 penny, first-in-queue only", hero]:
                e = rb["tickers"][T][m]
                b = np.cumsum(e["blocks_$"])
                t = np.arange(1, len(b) + 1) * rb["block_min"]
                ax.plot(np.r_[0, t], np.r_[0, b], color=COLOR[m], lw=2.6 if m == hero else 1.8, drawstyle="default")
                ax.annotate(SHORT[m], (t[-1], b[-1]), xytext=(6, 0), textcoords="offset points", va="center",
                            fontsize=9, color=INK2)
            ax.axhline(0, color=INK2, lw=0.9)
            ax.set_xlabel("minutes into test window (13:15 →)")
            ax.set_title(T, loc="left")
            ax.set_xlim(0, t[-1] * 1.3)
            ax.set_xticks(np.arange(0, t[-1] + 1, 40))
        axes[0].set_ylabel("cumulative PnL, marked to mid ($)")
        fig.suptitle(f"Out-of-sample PnL through the afternoon ({rb['latency_us']:g} µs)", x=0.01, ha="left",
                     fontsize=13, fontweight="bold")
        fig.tight_layout(rect=(0, 0, 1, 0.94))
        p = os.path.join(OUT, "fig4_cumulative_pnl.png")
        fig.savefig(p, dpi=160, facecolor=SURFACE)
        figs.append(p)

    write_summary(sw, rb, lat_meas, fpga_engine_ns)
    print("\n".join(figs))


def write_summary(sw, rb, lat_meas, fpga_engine_ns=None):
    xs = sw["lats_us"]
    L = []
    L.append("# Pitch results\n")
    L.append("Data: LOBSTER free sample, 2012-06-21. Calibration 09:35–10:35, overlay selection 10:35–13:15, "
             "**test 13:15–15:55 (all numbers below are test-window, out of sample)**. 100-share quotes.\n")
    for key, title in (("gross", "No rebate"), ("rebate", f"With ${-sw['rebate']:.3f}/share maker rebate")):
        L.append(f"\n## PnL by latency: {title}\n")
        show = [1, 10, 50, 100, 1000, 5000]
        for T in sw["tickers"]:
            L.append(f"\n**{T}**\n\n| model | " + " | ".join(f"{x:g} µs" for x in show) + " |\n|---|" + "---|" * len(show))
            for m in MODELS:
                rows = sw["tickers"][T][key][m]["rows"]
                L.append(f"| {SHORT[m]} | " + " | ".join(f"{rows[xs.index(x)]['pnl_$']:+.0f}" for x in show) + " |")
    if rb:
        L.append(f"\n## Robustness at {rb['latency_us']:g} µs ({rb['block_min']:g}-minute blocks)\n")
        L.append("| ticker | model | PnL $ | fills | blocks +/− | bootstrap 95% CI $ | P(boot ≤ 0) | 1 s markout (t) | wrong-side placebo $ | shifted-signal placebos beating real |")
        L.append("|---|---|---|---|---|---|---|---|---|---|")
        for T, r in rb["tickers"].items():
            for m, e in r.items():
                mk = e["markout_1s"]
                pl = e.get("placebo_wrong_side")
                sh = e.get("placebo_shifted_signal")
                L.append(f"| {T} | {SHORT[m]} | {e['pnl_liquidated_$']:+.0f} | {e['fills']} | {e['blocks_positive']}/{e['blocks_negative']} | "
                         f"{e['bootstrap_ci95_$'][0]:+.0f} to {e['bootstrap_ci95_$'][1]:+.0f} | {e['p_bootstrap_le_0']:.3f} | "
                         f"{mk['mean_ticks']:+.2f} ({mk['t']:+.1f}) | {pl['pnl_liquidated_$']:+.0f} | "
                         + (f"{sh['share_beating_real'] * 100:.0f}% of {len(sh['pnl_$_each'])}" if sh else "–") + " |"
                         if pl else
                         f"| {T} | {SHORT[m]} | {e['pnl_liquidated_$']:+.0f} | {e['fills']} | {e['blocks_positive']}/{e['blocks_negative']} | "
                         f"{e['bootstrap_ci95_$'][0]:+.0f} to {e['bootstrap_ci95_$'][1]:+.0f} | {e['p_bootstrap_le_0']:.3f} | "
                         f"{mk['mean_ticks']:+.2f} ({mk['t']:+.1f}) | – | – |")
    if lat_meas:
        L.append("\n## Measured implementation latencies (round trip as seen by the exchange)\n")
        for k, v in sorted(lat_meas.items(), key=lambda t: t[1]):
            L.append(f"- {k}: {v:g} µs")
        if fpga_engine_ns:
            L.append(f"- FPGA decision alone (fabric, no I/O): {fpga_engine_ns:g} ns")
    with open(os.path.join(OUT, "summary.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    s = sp.add_parser("sweep")
    s.add_argument("--tickers", nargs="+", default=["INTC", "MSFT", "AAPL"])
    r = sp.add_parser("robust")
    r.add_argument("--tickers", nargs="+", default=["INTC", "MSFT"])
    r.add_argument("--lat", type=float, default=50)
    r.add_argument("--block-min", type=float, default=10)
    r.add_argument("--boot", type=int, default=20000)
    r.add_argument("--shuffles", type=int, default=20)
    f = sp.add_parser("figures")
    f.add_argument("--latency", default=os.path.join(OUT, "latency.json"))
    a = ap.parse_args()
    {"sweep": cmd_sweep, "robust": cmd_robust, "figures": cmd_figures}[a.cmd](a)


if __name__ == "__main__":
    main()

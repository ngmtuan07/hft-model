#!/usr/bin/env python3
"""Who was fastest, and why: turns one race's outputs into a results table and plots.

    cpu-stoikov/model/.venv/bin/python matching-engine/analysis/compare.py output/race_local

Reads <run>/summary.json (exchange-judged results) and <run>/timing.csv (self-reported stage timings
joined with the exchange-measured reaction; written by `exchange run --timing-log`). Writes:
    <run>/results.md          the three-level comparison, ready to paste into slides / the report
    <run>/latency_cdf.png     exchange-measured reaction time per contestant (log x)
    <run>/breakdown.png       where the time goes: network | in | compute | out, at the median
    <run>/compute_hist.png    compute time per update (the FPGA should be one spike)

Level 1 (the verdict) uses the exchange's clock only. Levels 2-3 explain it.
"""
from __future__ import annotations

import json
import math
import os
import sys

import numpy as np
import pandas as pd


def win_ci(wins: int, n: int) -> tuple[float, float, float]:
    """Win share and its 95% Wilson confidence interval, in % (stays sensible at 0% and 100%)."""
    if n == 0:
        return 0.0, 0.0, 0.0
    z = 1.96
    p = wins / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return 100 * p, 100 * max(0.0, centre - h), 100 * min(1.0, centre + h)


def us(ns: float) -> str:
    return f"{ns / 1e3:.2f} µs" if ns >= 1000 else f"{ns:.0f} ns"


def main() -> int:
    run = sys.argv[1] if len(sys.argv) > 1 else "output/race_local"
    with open(os.path.join(run, "summary.json")) as f:
        summ = json.load(f)
    cs = summ["contestants"]
    tpath = os.path.join(run, "timing.csv")
    tim = pd.read_csv(tpath) if os.path.exists(tpath) else pd.DataFrame()
    out = []

    # ---- level 1: the verdict (exchange clock) ----------------------------------------------------
    out.append(f"# Race results: {os.path.basename(os.path.abspath(run))}\n")
    out.append(f"{summ['wall_s']:.0f} s wall, {summ['history_messages']:,} historical messages, "
               f"{summ['stale_quotes_posted']:,} stale quotes posted ({summ['stale_quotes_taken']:,} taken).\n")
    out.append("## 1. Who won (exchange clock)\n")
    out.append("| contestant | stale quotes won | share (95% CI) | quote races won | fills | fills/s | first-in-line fills |")
    out.append("|---|---|---|---|---|---|---|")
    taken = max(summ["stale_quotes_taken"], 1)
    verdict = []
    for c in cs:
        p, lo, hi = win_ci(c["snipe_wins"], summ["stale_quotes_taken"])
        out.append(f"| {c['name']} | {c['snipe_wins']:,} / {taken:,} | {p:.1f}% ({lo:.1f}–{hi:.1f}%) | "
                   f"{c['wins']:,} / {c['races']:,} | {c['fills']:,} | {c['fills_per_s']:.2f} | {c['first_in_line_fills']:,} |")
        if lo > 50:
            verdict.append(c["name"])
    out.append("")
    if len(cs) == 2:
        out.append(f"**Verdict:** {verdict[0]} is faster (its 95% CI is entirely above 50%)." if verdict else
                   "**Verdict:** no significant difference (the CI includes 50%). Run longer or the two are equally fast.")
        out.append("")

    # ---- level 2: reaction latency (exchange clock) -----------------------------------------------
    out.append("## 2. Reaction time, measured by the exchange\n")
    out.append("Exchange sent the update → order arrived. Includes both network legs and everything on the contestant.\n")
    out.append("| contestant | kind | n | p50 | p99 | p99.9 | jitter (p99.9 − p50) |")
    out.append("|---|---|---|---|---|---|---|")
    for c in cs:
        out.append(f"| {c['name']} | stale quote | {c['snipe_tries']:,} | {us(c['snipe_p50_ns'])} | {us(c['snipe_p99_ns'])} | "
                   f"{us(c['snipe_p999_ns'])} | {us(c['snipe_p999_ns'] - c['snipe_p50_ns'])} |")
        out.append(f"| {c['name']} | quote | {c['reactions']:,} | {us(c['lat_p50_ns'])} | {us(c['lat_p99_ns'])} | "
                   f"{us(c['lat_p999_ns'])} | {us(c['lat_p999_ns'] - c['lat_p50_ns'])} |")
    out.append("")

    # ---- level 3: where the time goes (self-reported) ---------------------------------------------
    stages = ["network_ns", "in_ns", "compute_ns", "out_ns"]
    labels = {"network_ns": "network + exchange", "in_ns": "in (rx → input ready)", "compute_ns": "compute (model)",
              "out_ns": "out (→ handed to kernel)"}
    if not tim.empty:
        v = tim[tim["valid"] == 1]
        out.append("## 3. Where the time goes (self-reported, joined with the exchange's measurement)\n")
        out.append(f"{len(v):,} joined reports, {int((tim['valid'] == 0).sum())} invalid (contestant total > exchange-measured).\n")
        out.append("| contestant | kind | " + " | ".join(f"{labels[s]} p50 / p99" for s in stages) + " |")
        out.append("|---|---|" + "---|" * len(stages))
        for (name, kind), g in v.groupby(["name", "kind"]):
            cells = [f"{us(g[s].median())} / {us(g[s].quantile(0.99))}" for s in stages]
            out.append(f"| {name} | {kind} | " + " | ".join(cells) + " |")
        cyc = v[v["compute_cycles"] > 0]
        if len(cyc):
            out.append("")
            for name, g in cyc.groupby("name"):
                out.append(f"- {name}: engine compute {g['compute_cycles'].min()}–{g['compute_cycles'].max()} cycles "
                           f"at {g['clk_khz'].iloc[0] / 1e3:.3f} MHz (hardware cycle counter).")
        out.append("")
        out.append("Per-call compute on the CPU is limited by the clock read (~20–40 ns); the bulk-timed figure from "
                   "`make -C cpu-stoikov check` is the CPU's true compute cost per update.\n")

        try:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
            names = list(v["name"].unique())
            # latency CDF from the joined reactions (exchange clock)
            fig, ax = plt.subplots(figsize=(7, 4))
            for name in names:
                x = np.sort(v[v["name"] == name]["exch_reaction_ns"].to_numpy() / 1e3)
                ax.plot(x, np.arange(1, len(x) + 1) / len(x), label=name)
            ax.set_xscale("log"); ax.set_xlabel("reaction time, exchange clock (µs)"); ax.set_ylabel("fraction of reactions")
            ax.grid(alpha=.3); ax.legend(); fig.tight_layout(); fig.savefig(os.path.join(run, "latency_cdf.png"), dpi=150)
            # stacked breakdown at the median
            fig, ax = plt.subplots(figsize=(7, 1.2 + 0.6 * len(names)))
            for i, name in enumerate(names):
                g = v[v["name"] == name]
                left = 0.0
                for s in stages:
                    w = g[s].median() / 1e3
                    ax.barh(i, w, left=left, label=labels[s] if i == 0 else None)
                    left += w
            ax.set_yticks(range(len(names)), names); ax.set_xlabel("µs (median of each stage)")
            ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.35), ncol=4, fontsize=8, frameon=False)
            fig.tight_layout(); fig.savefig(os.path.join(run, "breakdown.png"), dpi=150)
            # compute histogram
            fig, ax = plt.subplots(figsize=(7, 4))
            for name in names:
                ax.hist(v[v["name"] == name]["compute_ns"], bins=60, alpha=.6, label=name)
            ax.set_xlabel("compute time per update (ns)"); ax.set_ylabel("updates"); ax.legend(); fig.tight_layout()
            fig.savefig(os.path.join(run, "compute_hist.png"), dpi=150)
            out.append("Plots: `latency_cdf.png`, `breakdown.png`, `compute_hist.png`.\n")
        except ImportError:
            out.append("(matplotlib not installed: no plots)\n")

    text = "\n".join(out)
    with open(os.path.join(run, "results.md"), "w") as f:
        f.write(text + "\n")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

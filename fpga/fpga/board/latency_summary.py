#!/usr/bin/env python3
"""Summarises per-message latency CSVs from `board_contestant --latency-bench` (no networking involved).

    python fpga/board/latency_summary.py fpga.csv arm_sw.csv laptop_sw.csv --out output/latency
    python fpga/board/latency_summary.py fpga.csv --label fpga=KV260 --md fpga/reports/latency_table.md

One CSV per engine/machine (e.g. the KV260 fabric, the KV260 ARM in software, Laptop 2 in software).
Writes <out>/latency.md (table), engine_cycles.png (the fabric's per-message engine latency: one spike if the
latency is fixed) and roundtrip_cdf.png (write -> answer on the host clock, every engine on one plot).
"""
from __future__ import annotations

import argparse
import os

import numpy as np
import pandas as pd


def fmt_ns(v: float) -> str:
    if v != v:  # NaN
        return "–"
    return f"{v:.1f} ns" if v < 1000 else f"{v / 1e3:.2f} µs"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("csv", nargs="+")
    ap.add_argument("--label", action="append", default=[], help="file=label (default: the engine column + file name)")
    ap.add_argument("--out", default="output/latency")
    ap.add_argument("--md", help="also write the table to this file (e.g. for fpga/reports/)")
    a = ap.parse_args()
    labels = dict(x.split("=", 1) for x in a.label)
    os.makedirs(a.out, exist_ok=True)

    rows, frames = [], {}
    for path in a.csv:
        d = pd.read_csv(path)
        base = os.path.splitext(os.path.basename(path))[0]
        name = labels.get(path, labels.get(base, f"{d['engine'].iloc[0]} ({base})"))
        frames[name] = d
        rt = d["roundtrip_ns"].astype(float)
        ec = d["engine_cycles"].dropna().astype(float)
        en = d["engine_ns"].dropna().astype(float)
        rows.append({
            "engine": name,
            "messages": len(d),
            "bit_exact": f"{int(d['bit_exact'].sum()):,} / {len(d):,}",
            "burst": int(d["burst"].iloc[0]),
            "engine cycles min/p50/p99/max": "–" if ec.empty else
                f"{ec.min():.0f} / {ec.quantile(.5):.0f} / {ec.quantile(.99):.0f} / {ec.max():.0f}",
            "engine jitter (max-min)": "–" if ec.empty else f"{ec.max() - ec.min():.0f} cycles",
            "engine p50": fmt_ns(en.quantile(.5)) if not en.empty else "–",
            "round trip p50": fmt_ns(rt.quantile(.5)),
            "round trip p99": fmt_ns(rt.quantile(.99)),
            "round trip p99.9": fmt_ns(rt.quantile(.999)),
            "round trip max": fmt_ns(rt.max()),
        })
    t = pd.DataFrame(rows)
    lines = ["# Per-message latency, no networking", "",
             "Golden INTC vectors straight into each engine (`board_contestant --latency-bench`). *Engine* = fabric-only "
             "cycles from the cycle counter; *round trip* = packet written -> answer read on the host clock (for the "
             "fabric this includes crossing between the ARM and the PL; for software it is the call itself, limited by "
             "the clock's resolution).", "",
             "| " + " | ".join(t.columns) + " |", "|" + "---|" * len(t.columns)]
    lines += ["| " + " | ".join(str(v) for v in r) + " |" for r in t.itertuples(index=False)]
    md = "\n".join(lines) + "\n"
    with open(os.path.join(a.out, "latency.md"), "w") as f:
        f.write(md)
    if a.md:
        with open(a.md, "w") as f:
            f.write(md)
    print(md)

    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("(matplotlib not installed: no plots)")
        return 0
    with_cycles = {n: d for n, d in frames.items() if d["engine_cycles"].notna().any()}
    if with_cycles:
        fig, ax = plt.subplots(figsize=(7, 3.5))
        for n, d in with_cycles.items():
            c = d["engine_cycles"].dropna().astype(int)
            ax.hist(c, bins=np.arange(c.min() - 0.5, c.max() + 1.5), alpha=.7, label=n)
        ax.set_xlabel("engine latency per message (fabric cycles)"); ax.set_ylabel("messages"); ax.legend()
        fig.tight_layout(); fig.savefig(os.path.join(a.out, "engine_cycles.png"), dpi=150)
    fig, ax = plt.subplots(figsize=(7, 4))
    for n, d in frames.items():
        x = np.sort(np.maximum(d["roundtrip_ns"].astype(float).to_numpy(), 1.0))
        ax.plot(x, np.arange(1, len(x) + 1) / len(x), label=n)
    ax.set_xscale("log"); ax.set_xlabel("round trip per message (ns, host clock)"); ax.set_ylabel("fraction of messages")
    ax.grid(alpha=.3); ax.legend(); fig.tight_layout(); fig.savefig(os.path.join(a.out, "roundtrip_cdf.png"), dpi=150)
    print(f"plots in {a.out}/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

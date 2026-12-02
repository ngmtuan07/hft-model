#!/usr/bin/env python3
"""Combines benchmark runs (matching-engine/scripts/bench.sh) into mean +/- sd tables and the sweep plot.

    python matching-engine/analysis/aggregate.py output/bench/C0-local
    python matching-engine/analysis/aggregate.py output/bench                      # every configuration
    python matching-engine/analysis/aggregate.py output/bench/C2-sweep --mark "fpga=output/bench/C3-cpu-vs-fpga:fpga"
    python matching-engine/analysis/aggregate.py output/bench/C2-sweep --mark "fpga=0.31"

Reads every run folder (one with summary.json, not under warmup/) below the given folder. Writes, next to it:
    runs.csv        one row per run x contestant (everything below, per run)
    summary.csv/md  per configuration x contestant: mean +/- sd across runs of the stale-quote win share,
                    reaction p50/p99/p99.9 (exchange clock) and each self-reported stage's p50; how many runs the
                    contestant won with its 95% CI above 50%
A folder whose sub-folders are d<ns> (a SWEEP) also gets sweep.png/sweep.md: the delayed contestant's win share
against the handicap, pooled over runs, with a 95% CI band. --mark LABEL=SHARE (or LABEL=CONFIG_DIR:CONTESTANT)
draws a measured share on it and reads off the equivalent handicap: "the FPGA wins like a CPU that is N us slower".
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys

import numpy as np
import pandas as pd


def wilson(w: float, n: float, z: float = 1.96) -> tuple[float, float]:
    if n <= 0:
        return 0.0, 1.0
    p = w / n
    c = (p + z * z / (2 * n)) / (1 + z * z / n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, c - h), min(1.0, c + h)


def find_runs(root: str) -> list[str]:
    out = []
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x != "warmup")
        if "summary.json" in files:
            out.append(d)
    return sorted(out)


def load(root: str) -> pd.DataFrame:
    rows = []
    for d in find_runs(root):
        s = json.load(open(os.path.join(d, "summary.json")))
        meta = json.load(open(os.path.join(d, "meta.json"))) if os.path.exists(os.path.join(d, "meta.json")) else {}
        rel = os.path.relpath(d, root)
        parts = rel.split(os.sep)
        # layout: [<sweep point d...>/]w<HHMMSS>/run<k>
        window = next((p for p in parts if p.startswith("w") and p[1:].isdigit()), meta.get("window", ""))
        sweep = meta.get("sweep_ns")
        config = meta.get("config") or os.path.basename(os.path.abspath(root))
        if sweep is not None:
            config = f"{config}/d{sweep}"
        taken = s.get("stale_quotes_taken", 0)
        for c in s["contestants"]:
            t = c.get("timing", {})
            lo, hi = wilson(c["snipe_wins"], taken)
            rows.append({
                "config": config, "sweep_ns": sweep, "window": window, "run": parts[-1], "dir": d,
                "contestant": c["name"], "stale_taken": taken, "stale_won": c["snipe_wins"],
                "share": c["snipe_wins"] / taken if taken else float("nan"), "share_ci_lo": lo, "share_ci_hi": hi,
                "quote_races_won": c["wins"], "quote_races": c["races"], "fills": c["fills"], "fills_per_s": c["fills_per_s"],
                "snipe_p50_ns": c["snipe_p50_ns"], "snipe_p99_ns": c["snipe_p99_ns"], "snipe_p999_ns": c["snipe_p999_ns"],
                "quote_p50_ns": c["lat_p50_ns"], "quote_p99_ns": c["lat_p99_ns"],
                "network_p50_ns": t.get("network_ns", {}).get("p50"), "in_p50_ns": t.get("in_ns", {}).get("p50"),
                "compute_p50_ns": t.get("compute_ns", {}).get("p50"), "out_p50_ns": t.get("out_ns", {}).get("p50"),
                "timing_invalid": t.get("invalid"), "compute_cycles_min": t.get("compute_cycles_min"),
                "compute_cycles_max": t.get("compute_cycles_max"),
                "a_delay_ns": meta.get("contestants", {}).get("A", {}).get("delay_ns"),
                "b_delay_ns": meta.get("contestants", {}).get("B", {}).get("delay_ns"),
                "git": meta.get("git"),
            })
    return pd.DataFrame(rows)


def us(v: float) -> str:
    if v != v:
        return "–"
    return f"{v / 1e3:.1f}" if v >= 1e4 else f"{v / 1e3:.2f}"


def summarise(df: pd.DataFrame) -> pd.DataFrame:
    out = []
    for (cfg, name), g in df.groupby(["config", "contestant"], sort=True):
        def ms(col: str, f=us) -> str:
            v = g[col].astype(float).dropna()
            if v.empty:
                return "–"
            return f"{f(v.mean())} ± {f(v.std(ddof=1)) if len(v) > 1 else f(0.0)}"
        pooled_w, pooled_n = g["stale_won"].sum(), g["stale_taken"].sum()
        lo, hi = wilson(pooled_w, pooled_n)
        out.append({
            "config": cfg, "contestant": name, "runs": len(g),
            "stale-quote share % (mean ± sd)": ms("share", lambda x: f"{100 * x:.1f}"),
            "pooled share % [95% CI]": f"{100 * pooled_w / max(pooled_n, 1):.1f} [{100 * lo:.1f}, {100 * hi:.1f}]",
            "runs won (CI > 50%)": f"{int((g['share_ci_lo'] > 0.5).sum())} / {len(g)}",
            "fills/s": ms("fills_per_s", lambda x: f"{x:.1f}"),
            "reaction p50 µs": ms("snipe_p50_ns"), "p99 µs": ms("snipe_p99_ns"), "p99.9 µs": ms("snipe_p999_ns"),
            "network p50 µs": ms("network_p50_ns"), "in p50 µs": ms("in_p50_ns"),
            "compute p50 µs": ms("compute_p50_ns", lambda x: f"{x / 1e3:.3f}"), "out p50 µs": ms("out_p50_ns"),
            "engine cycles": "–" if not g["compute_cycles_max"].fillna(0).astype(float).any() else
                f"{int(g['compute_cycles_min'].min())}–{int(g['compute_cycles_max'].max())}",
            "invalid timing": int(g["timing_invalid"].fillna(0).sum()),
        })
    return pd.DataFrame(out)


def to_md(t: pd.DataFrame, title: str) -> str:
    lines = [f"# {title}", "", "| " + " | ".join(t.columns) + " |", "|" + "---|" * len(t.columns)]
    lines += ["| " + " | ".join(str(v) for v in r) + " |" for r in t.itertuples(index=False)]
    return "\n".join(lines) + "\n"


def mark_share(spec: str) -> tuple[str, float]:
    label, val = spec.split("=", 1)
    try:
        return label, float(val)
    except ValueError:
        cdir, name = val.rsplit(":", 1)
        d = load(cdir)
        g = d[d["contestant"] == name]
        if g.empty:
            sys.exit(f"--mark: no contestant {name!r} in {cdir}")
        return label, g["stale_won"].sum() / max(g["stale_taken"].sum(), 1)


def sweep(root: str, df: pd.DataFrame, marks: list[str]) -> None:
    s = df[df["sweep_ns"].notna()].copy()
    if s.empty:
        return
    # the contestant that carries the handicap: B for d >= 0, A for d < 0; plot B's share (handicap on B positive)
    names = sorted(s["contestant"].unique())
    b = next((n for n in names if (s[(s["contestant"] == n) & (s["sweep_ns"] > 0)]["share"] < 0.5).all()), names[-1])
    sb = s[s["contestant"] == b]
    pts = []
    for d, g in sb.groupby("sweep_ns"):
        w, n = g["stale_won"].sum(), g["stale_taken"].sum()
        lo, hi = wilson(w, n)
        pts.append((float(d), w / max(n, 1), lo, hi, len(g)))
    pts.sort()
    x = np.array([p[0] for p in pts]) / 1e3
    y = np.array([p[1] for p in pts])
    lines = [f"# Handicap sweep: {os.path.basename(os.path.abspath(root))}", "",
             f"Share of stale quotes won by **{b}** when it is handicapped by d µs (negative d: the other contestant is).", "",
             "| handicap µs | runs | share % | 95% CI |", "|---|---|---|---|"]
    lines += [f"| {p[0] / 1e3:g} | {p[4]} | {100 * p[1]:.1f} | {100 * p[2]:.1f}–{100 * p[3]:.1f} |" for p in pts]
    equiv = []
    for spec in marks:
        label, share = mark_share(spec)
        # first crossing of the (monotone decreasing) curve, linear interpolation between sweep points
        e = None
        for i in range(len(pts) - 1):
            y0, y1 = pts[i][1], pts[i + 1][1]
            if (y0 - share) * (y1 - share) <= 0 and y0 != y1:
                e = x[i] + (share - y0) * (x[i + 1] - x[i]) / (y1 - y0)
                break
        equiv.append((label, share, e))
        lines.append("")
        lines.append(f"**{label}** wins {100 * share:.1f}% of stale quotes: " +
                     (f"like a contestant handicapped by **{e:.1f} µs**." if e is not None else
                      "outside the swept range (extend SWEEP)."))
    with open(os.path.join(root, "sweep.md"), "w") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return
    fig, ax = plt.subplots(figsize=(7, 4))
    ax.fill_between(x, [100 * p[2] for p in pts], [100 * p[3] for p in pts], alpha=.25, label="95% CI")
    ax.plot(x, 100 * y, "o-", label=f"{b} share")
    for label, share, e in equiv:
        ax.axhline(100 * share, ls="--", lw=1, color="gray")
        ax.annotate(f"{label}: {100 * share:.0f}%" + (f" ≈ {e:.1f} µs" if e is not None else ""), (x.min(), 100 * share),
                    textcoords="offset points", xytext=(4, 4), fontsize=9)
        if e is not None:
            ax.axvline(e, ls=":", lw=1, color="gray")
    ax.axhline(50, lw=.8, color="black", alpha=.4)
    ax.set_xscale("symlog", linthresh=1)
    ax.set_xlabel("extra latency on that contestant (µs, symlog)"); ax.set_ylabel("stale quotes won (%)")
    ax.set_ylim(0, 100); ax.grid(alpha=.3); ax.legend(loc="upper right")
    fig.tight_layout(); fig.savefig(os.path.join(root, "sweep.png"), dpi=150)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("root", help="a configuration folder or output/bench")
    ap.add_argument("--mark", action="append", default=[], help="LABEL=SHARE or LABEL=CONFIG_DIR:CONTESTANT (sweep only)")
    a = ap.parse_args()
    df = load(a.root)
    if df.empty:
        print(f"no runs under {a.root}")
        return 1
    df.to_csv(os.path.join(a.root, "runs.csv"), index=False)
    t = summarise(df)
    t.to_csv(os.path.join(a.root, "summary.csv"), index=False)
    md = to_md(t, f"Benchmark summary: {os.path.basename(os.path.abspath(a.root))}")
    md += ("\nShares and latencies are mean ± sd across runs; times in µs on the exchange clock (reaction) and "
           "self-reported (stages). A contestant counts as having won a run when its 95% CI is entirely above 50%.\n")
    with open(os.path.join(a.root, "summary.md"), "w") as f:
        f.write(md)
    print(md)
    sweep(a.root, df, a.mark)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""FPGA benchmark graphs from the committed measurements in fpga/output/.

Run: python fpga/graphs/make_graphs.py
"""
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
LAT = HERE.parent / "output" / "latency"
RACE = HERE.parent / "output" / "race-reported-mailbox" / "summary.json"
# slide theme: maroon is the highlight (FPGA / mailbox), the rest recede
BLUE, ORANGE, AQUA, YELLOW = "#7f2622", "#c58b2c", "#4f6d7a", "#a8a49e"

plt.rcParams.update({
    "font.family": "serif", "font.serif": ["EB Garamond", "Garamond", "Times New Roman", "DejaVu Serif"],
    "font.size": 15, "text.color": "#1c1c1c", "axes.labelcolor": "#4a4a4a",
    "xtick.color": "#4a4a4a", "ytick.color": "#1c1c1c", "mathtext.fontset": "stix",
    "figure.facecolor": "white", "axes.facecolor": "#f2f1ef", "savefig.dpi": 200,
    "axes.spines.top": False, "axes.spines.right": False, "axes.spines.left": False,
    "axes.spines.bottom": False, "axes.grid": True, "grid.color": "white", "grid.linewidth": 1.6,
    "axes.axisbelow": True, "xtick.major.size": 0, "ytick.major.size": 0, "xtick.minor.size": 0,
    "ytick.minor.size": 0, "legend.frameon": False,
    "axes.titlelocation": "left", "axes.titlesize": 24, "axes.titleweight": "bold", "axes.titlepad": 14,
})


def fmt(ns):
    return f"{ns:.0f} ns" if ns < 1000 else f"{ns / 1000:.3g} µs"


def save(fig, name):
    fig.tight_layout()
    fig.savefig(HERE / name)
    plt.close(fig)


def roundtrip(name):
    return np.sort(pd.read_csv(LAT / f"{name}.csv").roundtrip_ns.to_numpy())


def tail(name, runs, title):
    fig, ax = plt.subplots(figsize=(12, 6))
    for run, label, color in runs:
        x = roundtrip(run)
        ax.step(x, 1 - np.arange(len(x)) / len(x), where="post", lw=2, color=color,
                label=f"{label} (median {fmt(np.median(x))})")
    ax.set(xscale="log", yscale="log", xlabel="round trip, ns (log)",
           ylabel="fraction of messages at least this slow", title=title)
    ax.legend()
    save(fig, name)


def percentiles():
    runs = [("kv260-mbox", "Fabric, mailbox"), ("kv260-mbox-burst", "Fabric, mailbox, burst 16"),
            ("kv260-pl", "Fabric, FIFO"), ("kv260-pl-burst", "Fabric, FIFO, burst 16"),
            ("kv260-arm-sw", "ARM software")]
    stats = [("p50", 50, BLUE), ("p99", 99, ORANGE), ("p99.9", 99.9, AQUA), ("max", 100, YELLOW)]
    data = [roundtrip(r) for r, _ in runs]
    fig, ax = plt.subplots(figsize=(12, 5.6))
    y = np.arange(len(runs))
    for label, q, color in stats:
        ax.scatter([np.percentile(d, q) for d in data], y, s=70, color=color,
                   edgecolor="#fcfcfb", linewidth=1.5, label=label, zorder=7 - stats.index((label, q, color)))
    for i, d in enumerate(data):
        ax.annotate(fmt(np.median(d)), (np.median(d), i), (0, 9), textcoords="offset points",
                    ha="center", fontsize=12)
    ax.set_yticks(y, [l for _, l in runs])
    ax.set_ylim(len(runs) - 0.5, -0.8)
    ax.set(xscale="log", xlabel="round trip per message, ns (log)", title="Round-trip percentiles (KV260, 100,000 messages)")
    ax.legend(ncol=4, loc="upper center", bbox_to_anchor=(0.4, -0.15))
    save(fig, "roundtrip_percentiles.png")


def stages():
    cols = [("to_fabric_cycles", "ARM → fabric", BLUE), ("engine_cycles", "engine", ORANGE),
            ("to_arm_cycles", "fabric → ARM", AQUA), ("arm_read_cycles", "ARM read", YELLOW)]
    fig, ax = plt.subplots(figsize=(12, 4.2))
    for i, (run, label) in enumerate([("kv260-mbox", "Mailbox"), ("kv260-pl", "FIFO")]):
        d = pd.read_csv(LAT / f"{run}-stages.csv")
        ns_per_cycle = 1e6 / d.clk_khz.iloc[0]
        left = 0
        for col, name, color in cols:
            w = d[col].median() * ns_per_cycle
            ax.barh(i, w, left=left, height=0.55, color=color, edgecolor="#fcfcfb",
                    linewidth=2, label=name if i == 0 else None)
            if w > 120 or col == "engine_cycles":
                ax.text(left + w / 2, i if w > 120 else i - 0.42, f"{w:.0f}" if w > 120 else f"engine {w:.0f} ns",
                        ha="center", va="center", fontsize=13,
                        color="white" if w > 120 and color in (BLUE, AQUA) else "#1c1c1c")
            left += w
    ax.set_yticks([0, 1], ["Mailbox", "FIFO"])
    ax.set_ylim(1.5, -0.7)
    ax.grid(axis="y", visible=False)
    ax.set(xlabel="ns (sum of per-stage medians)", title="Stage timing from the fabric cycle counter, one message at a time")
    ax.legend(ncol=4, loc="upper center", bbox_to_anchor=(0.5, -0.32))
    save(fig, "stage_breakdown.png")


def race():
    people = json.loads(RACE.read_text())["contestants"]
    names = {"cpu-mac": ("Mac M4 C++", AQUA), "arm-kv260": ("KV260 ARM", ORANGE), "fpga-kv260": ("KV260 FPGA", BLUE)}
    qs = ["p50", "p90", "p99", "max"]
    fig, axes = plt.subplots(1, 2, figsize=(12, 5.6))
    for j, c in enumerate(people):
        label, color = names[c["name"]]
        for ax, key in zip(axes, ["engine_ns", "network_ns"]):
            vals = [max(c["timing"][key][q], 42) if c["name"] == "cpu-mac" and key == "engine_ns"
                    else c["timing"][key][q] for q in qs]
            ax.plot(qs, vals, marker="o", ms=8, lw=2, color=color, label=label)
    axes[0].set(yscale="log", ylabel="ns (log)", title="Decision time in the live race")
    axes[1].set(yscale="log", ylabel="ns (log)", title="Network time in the same race")
    axes[0].legend()
    fig.text(0.01, 0.01, "Mac values under its 42 ns clock tick are drawn at 42 ns. Each setup has a different network path.", fontsize=12)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(HERE / "race_decision_vs_network.png")
    plt.close(fig)


if __name__ == "__main__":
    tail("roundtrip_tail.png", [("kv260-mbox", "Fabric, mailbox", BLUE), ("kv260-pl", "Fabric, FIFO", AQUA),
                                ("kv260-arm-sw", "ARM software", ORANGE)],
         "Round-trip tail, one message at a time (KV260)")
    percentiles()
    stages()
    race()
    print("wrote", *sorted(p.name for p in HERE.glob("*.png")))

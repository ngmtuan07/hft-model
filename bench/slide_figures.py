"""Slide-ready figures in the pitch deck's style (maroon + grey, Garamond, white background).

    python bench/slide_figures.py        # -> docs/pitch_results/slides/*.png (300 dpi)

No titles in the images: the slide headline carries the message. Reads output/pitch/{sweep_*.json, robust.json}
and fpga/output/race-reported-mailbox/summary.json.
"""
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
PITCH = ROOT / "output" / "pitch"
FPGA_RACE = ROOT / "fpga" / "output" / "race-reported-mailbox" / "summary.json"
OUT = ROOT / "docs" / "pitch_results" / "slides"

# deck palette (sampled from the slides)
MAROON, MAROON_L = "#881c1c", "#c58a8a"
INK, INK2, GREY, GREY_L = "#1b1b1b", "#555555", "#8f8f8f", "#c9c9c9"
CARD, GRID, WHITE = "#f4f1f0", "#e6e1df", "#ffffff"

plt.rcParams.update({
    "font.family": "serif", "font.serif": ["Garamond", "Georgia", "DejaVu Serif"],
    "font.size": 15, "text.color": INK, "axes.labelcolor": INK2, "axes.edgecolor": GREY,
    "xtick.color": INK2, "ytick.color": INK2, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.9,
    "axes.axisbelow": True, "axes.spines.top": False, "axes.spines.right": False,
    "figure.facecolor": WHITE, "axes.facecolor": WHITE, "legend.frameon": False, "text.parse_math": False,
    "axes.titlesize": 16, "axes.titlelocation": "left", "axes.titleweight": "bold",
})
SIZE = (11, 4.8)  # fits the content area of a 16:9 slide
BEST = "7b penny first-only + flow defend"
MODELS = [("1 AS baseline", "Avellaneda-Stoikov"), ("3 AS+CST+gate", "A-S + CST skew + gate"),
          ("6 penny, joins queues (control)", "Penny, joins the queue"),
          ("5 penny, first-in-queue only", "Penny, first in line only"), (BEST, "Penny + flow defence")]


def save(fig, name):
    OUT.mkdir(parents=True, exist_ok=True)
    p = OUT / f"{name}.png"
    fig.savefig(p, dpi=300, facecolor=WHITE, bbox_inches="tight", pad_inches=0.15)
    plt.close(fig)
    print(p)


def money(v):
    return f"{'+' if v >= 0 else '−'}${abs(v):.0f}"


def sweep(t):
    d = json.loads((PITCH / f"sweep_{t}.json").read_text())
    return d["lats_us"], d["tickers"][t]


def log_us_axis(ax, lo=1, hi=20000):
    ax.set_xscale("log")
    ticks = [t for t in (1, 10, 100, 1000, 10000) if lo <= t <= hi]
    ax.set_xticks(ticks, [{1: "1 µs", 10: "10 µs", 100: "100 µs", 1000: "1 ms", 10000: "10 ms"}[t] for t in ticks])
    ax.minorticks_off()


# 1. model comparison --------------------------------------------------------------------------
def fig_models():
    fig, axes = plt.subplots(1, 2, figsize=SIZE, sharey=True)
    for ax, t in zip(axes, ("INTC", "MSFT")):
        lats, d = sweep(t)
        i50 = lats.index(50)
        vals = [d["gross"][k]["rows"][i50]["pnl_$"] for k, _ in MODELS]
        cols = [MAROON if k == BEST else GREY_L for k, _ in MODELS]
        ax.barh(range(len(MODELS)), vals, color=cols, height=0.62)
        for i, v in enumerate(vals):
            ax.text(v + (8 if v >= 0 else -8), i, money(v), va="center", ha="left" if v >= 0 else "right",
                    fontsize=14, color=INK, fontweight="bold" if MODELS[i][0] == BEST else "normal")
        ax.axvline(0, color=INK2, lw=1.2)
        ax.set_title(t)
        ax.set_xlim(min(vals) - 90, max(vals) + 70)
        ax.grid(axis="y", visible=False)
        ax.set_xlabel("profit over the test afternoon ($)")
    axes[0].set_yticks(range(len(MODELS)), [lab for _, lab in MODELS])
    axes[0].invert_yaxis()
    axes[0].get_yticklabels()[-1].set_fontweight("bold")
    axes[0].get_yticklabels()[-1].set_color(MAROON)
    fig.text(0.0, -0.04, "Out-of-sample test window 13:15–15:55, 50 µs round trip, 100-share quotes, no exchange rebate. "
             "LOBSTER NASDAQ, 21 June 2012.", fontsize=11.5, color=INK2)
    fig.tight_layout()
    save(fig, "1_model_comparison")


# 2. speed -> money ---------------------------------------------------------------------------
def fig_speed_money():
    fig, ax = plt.subplots(figsize=SIZE)
    curves = {}
    for t, c, lw in (("MSFT", GREY, 2.2), ("INTC", MAROON, 2.8)):
        lats, d = sweep(t)
        g = [r["pnl_$"] for r in d["gross"][BEST]["rows"]]
        curves[t] = (lats, g)
        ax.plot(lats, g, color=c, lw=lw, marker="o", ms=5, zorder=3)
        ax.annotate(t, (lats[-1], g[-1]), xytext=(8, 0), textcoords="offset points", va="center",
                    fontsize=14, color=c, fontweight="bold")
    ax.axhline(0, color=INK2, lw=1)
    lats, g = curves["INTC"]
    impl = [("C++, tuned Linux", 2.5, (10, 16)), ("Python", 69, (10, 16)), ("FPGA board\nvia Ethernet", 705, (12, 14))]
    for lab, us, off in impl:
        y = float(np.interp(np.log(us), np.log(lats), g))
        ax.axvline(us, color=GREY, lw=1, ls=(0, (3, 3)), zorder=1)
        ax.plot([us], [y], "o", ms=11, color=MAROON, markeredgecolor=WHITE, markeredgewidth=2.5, zorder=5)
        ax.annotate(f"{lab}\n{us:g} µs → {money(y)}", (us, y), xytext=off, textcoords="offset points",
                    fontsize=13, color=INK, va="bottom",
                    bbox=dict(boxstyle="square,pad=0.2", fc=WHITE, ec="none"))
    log_us_axis(ax, 1, 20000)
    ax.set_xlim(0.8, 40000)
    ax.set_ylim(-70, 75)
    ax.set_ylabel("profit, penny + flow defence ($)")
    ax.set_xlabel("round trip: market data in → order at the exchange (log scale)")
    fig.text(0.0, -0.06, "Markers are measured round trips, placed on the INTC backtest curve. C++ tuned Linux: Docker on an "
             "M1, loopback. Python: WSL loopback.\nFPGA board: KV260 over Ethernet; its network path, not its 44 ns decision, "
             "sets the 705 µs. No rebate.", fontsize=11.5, color=INK2)
    fig.tight_layout()
    save(fig, "2_speed_to_money")


# 3. robustness --------------------------------------------------------------------------------
def fig_robust():
    rb = json.loads((PITCH / "robust.json").read_text())["tickers"]
    fig, (a1, a2) = plt.subplots(1, 2, figsize=SIZE, gridspec_kw={"width_ratios": [1.35, 1]})
    r = rb["INTC"][BEST]
    b = r["blocks_$"]
    a1.bar(range(1, len(b) + 1), b, color=[MAROON if v > 0 else GREY_L for v in b], width=0.72)
    a1.axhline(0, color=INK2, lw=1)
    a1.set_title(f"INTC: {r['blocks_positive']} of {r['n_blocks']} ten-minute blocks profitable", fontsize=15)
    a1.set_xlabel("ten-minute block, 13:15 → 15:55")
    a1.set_ylabel("profit ($)")
    a1.set_xticks([1, 4, 8, 12, 16])
    a1.grid(axis="x", visible=False)
    lo, hi = r["bootstrap_ci95_$"]
    a1.text(0.02, 0.96, f"95% CI {money(lo)} to {money(hi)} · p = {r['p_bootstrap_le_0']:.3f}",
            transform=a1.transAxes, fontsize=13, color=INK2, va="top")

    for row, t in enumerate(("INTC", "MSFT")):
        rr = rb[t][BEST]
        sh = rr["placebo_shifted_signal"]["pnl_$_each"]
        y = 1 - row
        a2.scatter(sh, [y] * len(sh), s=55, color=GREY_L, edgecolor=WHITE, lw=1.2, zorder=3)
        a2.scatter([rr["placebo_wrong_side"]["pnl_liquidated_$"]], [y], s=90, marker="X", color=GREY, zorder=4)
        a2.scatter([rr["pnl_liquidated_$"]], [y], s=150, color=MAROON, edgecolor=WHITE, lw=2, zorder=5)
        a2.text(rr["pnl_liquidated_$"], y + 0.2, money(rr["pnl_liquidated_$"]), ha="center", fontsize=13,
                color=MAROON, fontweight="bold")
    a2.axvline(0, color=INK2, lw=1)
    a2.set_yticks([1, 0], ["INTC", "MSFT"])
    a2.set_ylim(-0.6, 1.6)
    a2.set_xlabel("profit ($)")
    a2.set_title("Real signal vs placebos", fontsize=15)
    a2.grid(axis="y", visible=False)
    h = [plt.Line2D([], [], marker="o", ls="", color=MAROON, ms=10, label="real signal"),
         plt.Line2D([], [], marker="o", ls="", color=GREY_L, ms=8, label="same pulls, random times (20)"),
         plt.Line2D([], [], marker="X", ls="", color=GREY, ms=9, label="signal flipped")]
    a2.legend(handles=h, loc="center left", bbox_to_anchor=(0.0, 0.5), fontsize=11.5, ncol=1, borderaxespad=0.2)
    fig.tight_layout()
    save(fig, "3_is_the_edge_real")


# 4. cumulative PnL through the afternoon ------------------------------------------------------
def fig_cumulative():
    rb = json.loads((PITCH / "robust.json").read_text())["tickers"]["INTC"]
    fig, ax = plt.subplots(figsize=SIZE)
    series = [("1 AS baseline", "Avellaneda-Stoikov", GREY, 2), ("5 penny, first-in-queue only", "Penny, first in line",
              GREY_L, 2), (BEST, "Penny + flow defence", MAROON, 3)]
    for k, lab, c, lw in series:
        cum = np.concatenate([[0], np.cumsum(rb[k]["blocks_$"])])
        x = np.arange(len(cum))
        ax.plot(x, cum, color=c, lw=lw)
        ax.annotate(f"{lab}  {money(cum[-1])}", (x[-1], cum[-1]), xytext=(8, 0), textcoords="offset points",
                    va="center", fontsize=14, color=c if c != GREY_L else INK2,
                    fontweight="bold" if k == BEST else "normal")
    ax.axhline(0, color=INK2, lw=1)
    times = ["13:15", "14:05", "14:55", "15:45"]
    ax.set_xticks([0, 5, 10, 15], times)
    ax.set_xlim(0, 22)
    ax.set_ylabel("cumulative profit, INTC ($)")
    ax.grid(axis="x", visible=False)
    fig.text(0.0, -0.04, "Out-of-sample afternoon, 50 µs round trip, no rebate, ten-minute steps.", fontsize=11.5, color=INK2)
    fig.tight_layout()
    save(fig, "4_cumulative_pnl")


# 5. decision time ladder ----------------------------------------------------------------------
def fig_decision_ladder():
    rows = [("Python, A-S model", 12700, GREY), ("Python, penny model", 2300, GREY),
            ("numba (compiled Python), A-S", 134, GREY_L), ("FPGA fabric, A-S (KV260)", 44, MAROON),
            ("C++, A-S fixed-point", 12, INK2), ("C++, penny model", 10, INK2)]
    fig, ax = plt.subplots(figsize=SIZE)
    for i, (lab, ns, c) in enumerate(rows):
        ax.barh(i, ns, color=c, height=0.62)
        ax.text(ns * 1.18, i, f"{ns:g} ns" if ns < 1000 else f"{ns / 1000:g} µs", va="center", fontsize=14, color=INK)
    ax.set_yticks(range(len(rows)), [r[0] for r in rows])
    ax.get_yticklabels()[3].set_color(MAROON)
    ax.get_yticklabels()[3].set_fontweight("bold")
    ax.invert_yaxis()
    ax.set_xscale("log")
    ax.set_xlim(5, 1e5)
    ax.set_xticks([10, 100, 1000, 10000, 100000], ["10 ns", "100 ns", "1 µs", "10 µs", "100 µs"])
    ax.minorticks_off()
    ax.grid(axis="y", visible=False)
    ax.set_xlabel("time to compute one quote (log scale)")
    fig.text(0.0, -0.06, "C++, numba and Python: median per call in a benchmark loop. FPGA: 11 clock cycles at 250 MHz, "
             "the same on all 100,000 test updates.\nEvery version matches the Python reference model bit for bit.",
             fontsize=11.5, color=INK2)
    fig.tight_layout()
    save(fig, "5_decision_time")


# 6. FPGA determinism --------------------------------------------------------------------------
def fig_determinism():
    d = json.loads(FPGA_RACE.read_text())
    cs = {c["name"]: c["timing"]["engine_ns"] for c in d["contestants"]}
    who = [("arm-kv260", "ARM CPU on the board", GREY), ("cpu-mac", "Mac CPU (M4 Max)", INK2),
           ("fpga-kv260", "FPGA fabric", MAROON)]
    pts = [("p50", "median"), ("p90", "p90"), ("p99", "p99"), ("max", "worst")]
    fig, ax = plt.subplots(figsize=SIZE)
    x = np.arange(len(pts))
    for k, lab, c in who:
        y = [max(cs[k][p], 21) for p, _ in pts]  # the Mac's clock ticks every 41.7 ns; 0 reads as "<42"
        ax.plot(x, y, color=c, lw=3 if k.startswith("fpga") else 2.2, marker="o", ms=8)
        ax.annotate(lab, (x[-1], y[-1]), xytext=(10, 0), textcoords="offset points", va="center", fontsize=14,
                    color=c, fontweight="bold" if k.startswith("fpga") else "normal")
        for xi, (p, _) in zip(x, pts):
            v = cs[k][p]
            below = k == "cpu-mac"  # keep the Mac's labels clear of the FPGA's flat 44 ns line
            ax.annotate("<42" if v < 42 else f"{v:,.0f}", (xi, max(v, 21)), xytext=(0, -20 if below else 9),
                        textcoords="offset points", ha="center", fontsize=12, color=c)
    ax.set_yscale("log")
    ax.set_ylim(11, 4000)
    ax.set_yticks([20, 50, 100, 200, 500, 1000, 2000], ["20", "50", "100", "200", "500", "1,000", "2,000"])
    ax.minorticks_off()
    ax.set_xticks(x, [lab for _, lab in pts])
    ax.set_xlim(-0.3, len(pts) - 0.2)
    ax.set_ylabel("decision time (ns, log scale)")
    ax.grid(axis="x", visible=False)
    fig.text(0.0, -0.04, "Live 60 s race on the exchange, same A-S + CST model on all three, INTC. "
             "Percentiles over each contestant's decisions.", fontsize=11.5, color=INK2)
    fig.tight_layout()
    save(fig, "6_fpga_determinism")


# 7. where the FPGA board's time goes ----------------------------------------------------------
def fig_where_time_goes():
    d = json.loads(FPGA_RACE.read_text())
    t = {c["name"]: c["timing"] for c in d["contestants"]}["fpga-kv260"]
    rows = [("FPGA decision", t["engine_ns"]["p50"], MAROON),
            ("+ hop between ARM and FPGA", t["compute_ns"]["p50"] - t["engine_ns"]["p50"], MAROON_L),
            ("ARM sends the order (Linux)", t["out_ns"]["p50"], GREY),
            ("Ethernet link to the exchange", t["network_ns"]["p50"], GREY)]
    fig, ax = plt.subplots(figsize=SIZE)
    for i, (lab, ns, c) in enumerate(rows):
        ax.barh(i, ns, color=c, height=0.62)
        ax.text(ns * 1.2, i, f"{ns:.0f} ns" if ns < 1000 else f"{ns / 1000:.0f} µs", va="center", fontsize=14,
                color=INK)
    ax.set_yticks(range(len(rows)), [r[0] for r in rows])
    ax.invert_yaxis()
    ax.set_xscale("log")
    ax.set_xlim(10, 1e7)
    ax.set_xticks([10, 1e3, 1e5, 1e7], ["10 ns", "1 µs", "100 µs", "10 ms"])
    ax.minorticks_off()
    ax.grid(axis="y", visible=False)
    ax.set_xlabel("median time per order on the KV260 board (log scale)")
    share = t["engine_ns"]["p50"] / (t["compute_ns"]["p50"] + t["out_ns"]["p50"] + t["network_ns"]["p50"])
    fig.text(0.0, -0.06, f"The decision is {share * 100:.3f}% of the board's round trip. The board's Ethernet port is wired to the "
             "ARM, so every message crosses Linux.\nA board with networking in the fabric (e.g. a 10 Gb/s card) "
             "removes the grey bars.", fontsize=11.5, color=INK2)
    fig.tight_layout()
    save(fig, "7_fpga_where_time_goes")


if __name__ == "__main__":
    fig_models()
    fig_speed_money()
    fig_robust()
    fig_cumulative()
    fig_decision_ladder()
    fig_determinism()
    fig_where_time_goes()

"""Build a one-file PDF of every benchmark we have, for sharing in Slack.

    python bench/benchmark_report.py            # -> docs/pitch_results/benchmarks.pdf

Reads output/pitch/{sweep_*.json, robust.json, latency.json} and the race JSONs.
"""
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages

ROOT = Path(__file__).resolve().parents[1]
PITCH = ROOT / "output" / "pitch"
DOCS = ROOT / "docs" / "pitch_results"
OUT = DOCS / "benchmarks.pdf"

# dataviz palette (fixed order) + text tokens
BLUE, ORANGE, GREEN, YELLOW, PINK = "#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4"
INK, INK2, MUTED, GRID, SURF = "#1d1d1f", "#4a4a4f", "#8a8a90", "#e6e6ea", "#ffffff"

MODELS = [  # key in sweep json, label, colour
    ("1 AS baseline", "Avellaneda-Stoikov", ORANGE),
    ("3 AS+CST+gate", "A-S + CST skew + gate", YELLOW),
    ("6 penny, joins queues (control)", "Penny, joins queue", PINK),
    ("5 penny, first-in-queue only", "Penny, first in line", BLUE),
    ("7b penny first-only + flow defend", "Penny + flow defence", GREEN),
]
BEST = "7b penny first-only + flow defend"

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 10, "text.color": INK,
    "axes.edgecolor": MUTED, "axes.labelcolor": INK2, "axes.titlecolor": INK,
    "axes.titlesize": 12, "axes.titleweight": "bold", "axes.titlelocation": "left",
    "xtick.color": INK2, "ytick.color": INK2, "axes.grid": True, "grid.color": GRID,
    "grid.linewidth": 0.8, "axes.axisbelow": True, "axes.spines.top": False,
    "axes.spines.right": False, "figure.facecolor": SURF, "axes.facecolor": SURF,
    "legend.frameon": False, "text.parse_math": False,
})
PAGE = (11, 8.5)


def load():
    sweeps = {}
    for t in ("INTC", "MSFT", "AAPL"):
        p = PITCH / f"sweep_{t}.json"
        if p.exists():
            d = json.loads(p.read_text())
            sweeps[t] = (d["lats_us"], d["tickers"][t])
    robust = json.loads((PITCH / "robust.json").read_text())["tickers"]
    lat = json.loads((PITCH / "latency.json").read_text())
    races = [json.loads(p.read_text()) for p in sorted(DOCS.glob("race_py_vs_cpp_run*.json"))]
    return sweeps, robust, lat, races


def header(fig, title, sub, n):
    fig.text(0.05, 0.94, title, fontsize=18, fontweight="bold", color=INK)
    fig.text(0.05, 0.905, sub, fontsize=10.5, color=INK2)
    fig.text(0.95, 0.025, f"UMass Quant · HFT market making · {n}", fontsize=8,
             color=MUTED, ha="right")
    fig.text(0.05, 0.025, "LOBSTER NASDAQ 2012-06-21 · test window 13:15–15:55 (out of sample) · 100-share quotes",
             fontsize=8, color=MUTED)


def pnl_at(rows_lats, ticker_data, model, lat, mode="gross"):
    lats, _ = rows_lats
    return ticker_data[mode][model]["rows"][lats.index(lat)]["pnl_$"]


# ---------------------------------------------------------------- page 1
def page_summary(pdf, sweeps, robust, lat, races):
    fig = plt.figure(figsize=PAGE)
    header(fig, "Benchmarks so far: speed is the strategy",
           "Every model we built, benchmarked on real NASDAQ order-book data, plus measured implementation speed.", "1 / 6")
    r_i, r_m = robust["INTC"][BEST], robust["MSFT"][BEST]
    wins = {c["name"]: 0 for c in races[0]["contestants"]}
    total = 0
    for r in races:
        for c in r["contestants"]:
            wins[c["name"]] += c["wins"]
        total += r["contestants"][0]["races"]
    tiles = [
        ("+$43 / +$31", "Best model PnL, INTC / MSFT\npenny + flow defence, 50 µs, no rebate"),
        ("12 of 16", "INTC 10-min blocks positive\nbootstrap 95% CI +$10 to +$84, p = 0.004"),
        ("0 of 20", "random-timing placebos that beat\nthe real signal (both stocks)"),
        ("10 ns", "C++ decision kernel (penny)\nbit-exact with the Python/numba model"),
        ("1.0 µs vs 49 µs", "market data → order inside the process\nC++ vs Python"),
        (f"{wins['cpp']} of {total}", "head-to-head races won by C++\nagainst Python on the same exchange"),
    ]
    for i, (big, small) in enumerate(tiles):
        col, row = i % 3, i // 3
        x, y = 0.05 + col * 0.31, 0.62 - row * 0.27
        ax = fig.add_axes([x, y, 0.28, 0.22])
        ax.set_axis_off()
        ax.add_patch(plt.Rectangle((0, 0), 1, 1, transform=ax.transAxes, facecolor="#f4f5f8",
                                   edgecolor=GRID, linewidth=1))
        ax.text(0.07, 0.62, big, fontsize=24, fontweight="bold", color=INK, transform=ax.transAxes)
        ax.text(0.07, 0.18, small, fontsize=9.5, color=INK2, transform=ax.transAxes, linespacing=1.4)
    fig.text(0.05, 0.12,
             "What's in this file:  2 · model comparison   3 · PnL vs latency   4 · is the edge real?   "
             "5 · implementation speed   6 · C++ vs Python race",
             fontsize=10, color=INK2)
    fig.text(0.05, 0.085, "FPGA latency: numbers in from Connor, to be added to page 5 once committed.",
             fontsize=10, color=ORANGE, fontweight="bold")
    pdf.savefig(fig); plt.close(fig)


# ---------------------------------------------------------------- page 2
def page_models(pdf, sweeps):
    fig, axes = plt.subplots(1, 2, figsize=PAGE, sharey=True)
    fig.subplots_adjust(left=0.22, right=0.95, top=0.80, bottom=0.17, wspace=0.12)
    header(fig, "Model choice: only penny + flow defence makes money before rebate",
           "Test-window PnL at 50 µs latency. Light bar = no rebate, dark bar = with $0.002/share maker rebate.", "2 / 6")
    labels = [m[1] for m in MODELS]
    for ax, t in zip(axes, ("INTC", "MSFT")):
        lats, d = sweeps[t]
        y = range(len(MODELS))
        g = [pnl_at(sweeps[t], d, k, 50, "gross") for k, _, _ in MODELS]
        rb = [pnl_at(sweeps[t], d, k, 50, "rebate") for k, _, _ in MODELS]
        cols = [c for _, _, c in MODELS]
        h = 0.36
        ax.barh([i + h / 2 for i in y], g, height=h - 0.04, color=cols, alpha=0.45, label="no rebate")
        ax.barh([i - h / 2 for i in y], rb, height=h - 0.04, color=cols, label="with rebate")
        for i, (a, b) in enumerate(zip(g, rb)):
            for v, off in ((a, h / 2), (b, -h / 2)):
                ax.text(v + (6 if v >= 0 else -6), i + off, f"{v:+.0f}", va="center",
                        ha="left" if v >= 0 else "right", fontsize=8.5, color=INK)
        ax.axvline(0, color=INK2, lw=1)
        ax.set_title(t)
        ax.set_xlabel("PnL over test window ($)")
        lo = min(min(g), min(rb)); hi = max(max(g), max(rb))
        ax.set_xlim(lo - 60, hi + 50)
        ax.grid(axis="y", visible=False)
        ax.invert_yaxis()
    axes[0].set_yticks(range(len(MODELS)), labels)
    axes[0].get_yticklabels()[-1].set_fontweight("bold")
    fig.text(0.22, 0.085,
             "AAPL (19-tick spread) loses with every model: being first in line protects nothing when the spread is that wide.",
             fontsize=9, color=INK2)
    pdf.savefig(fig); plt.close(fig)


# ---------------------------------------------------------------- page 3
def page_latency(pdf, sweeps):
    fig, axes = plt.subplots(1, 3, figsize=PAGE)
    fig.subplots_adjust(left=0.07, right=0.95, top=0.80, bottom=0.25, wspace=0.3)
    header(fig, "The edge fades with latency",
           "Penny + flow defence and first-in-line share vs simulated round-trip latency (no rebate).", "3 / 6")
    for ax, t, c in ((axes[0], "INTC", BLUE), (axes[0], "MSFT", ORANGE)):
        lats, d = sweeps[t]
        ys = [r["pnl_$"] for r in d["gross"][BEST]["rows"]]
        ax.plot(lats, ys, color=c, lw=2, marker="o", ms=4)
        ax.annotate(t, (lats[-1], ys[-1]), xytext=(4, 0), textcoords="offset points",
                    color=INK, fontsize=9, va="center")
    axes[0].axhline(0, color=INK2, lw=1)
    axes[0].set_title("Penny + flow PnL ($)")
    for ax, t, c in ((axes[1], "INTC", BLUE), (axes[1], "MSFT", ORANGE)):
        lats, d = sweeps[t]
        ys = [100 * r["pct_first_in_queue"] if r["pct_first_in_queue"] <= 1 else r["pct_first_in_queue"]
              for r in d["gross"]["5 penny, first-in-queue only"]["rows"]]
        ax.plot(lats, ys, color=c, lw=2, marker="o", ms=4)
        ax.annotate(t, (lats[-1], ys[-1]), xytext=(4, 7 if t == "INTC" else -7), textcoords="offset points",
                    color=INK, fontsize=9, va="center")
    axes[1].set_title("Fills where we were first in line (%)")
    axes[1].set_ylim(0, 105)
    # all models INTC
    lats, d = sweeps["INTC"]
    for k, lab, c in MODELS:
        ys = [r["pnl_$"] for r in d["gross"][k]["rows"]]
        axes[2].plot(lats, ys, color=c, lw=2.4 if k == BEST else 1.6)
    axes[2].axhline(0, color=INK2, lw=1)
    axes[2].set_title("INTC, every model ($)")
    axes[2].legend([m[1] for m in MODELS], fontsize=8, loc="upper center", bbox_to_anchor=(0.5, -0.16), ncol=2)
    for ax in axes:
        ax.set_xscale("log")
        ax.set_xticks([1, 10, 100, 1000, 10000], ["1", "10", "100", "1k", "10k"])
        ax.minorticks_off()
        ax.set_xlabel("round-trip latency (µs, log)")
        ax.axvspan(100, 1000, color=YELLOW, alpha=0.10, lw=0)
    axes[0].text(115, axes[0].get_ylim()[1] * 0.92, "the cliff", fontsize=8.5, color=INK2)
    fig.text(0.07, 0.085,
             "Queue position is decided in microseconds: past ~100 µs we stop being first in line and the edge disappears.",
             fontsize=9, color=INK2)
    pdf.savefig(fig); plt.close(fig)


# ---------------------------------------------------------------- page 4
def page_robust(pdf, robust):
    fig = plt.figure(figsize=PAGE)
    header(fig, "Is the edge real?",
           "Penny + flow defence at 50 µs, test window split into sixteen 10-minute blocks.", "4 / 6")
    gs = fig.add_gridspec(2, 2, left=0.07, right=0.97, top=0.82, bottom=0.15, hspace=0.75, wspace=0.22)
    for col, t in enumerate(("INTC", "MSFT")):
        r = robust[t][BEST]
        ax = fig.add_subplot(gs[0, col])
        b = r["blocks_$"]
        ax.bar(range(1, len(b) + 1), b, color=[GREEN if v > 0 else ORANGE for v in b], width=0.75)
        ax.axhline(0, color=INK2, lw=1)
        lo, hi = r["bootstrap_ci95_$"]
        ax.set_title(f"{t}: {r['blocks_positive']} of {r['n_blocks']} blocks positive")
        ax.text(0.02, 0.95, f"total {r['pnl_liquidated_$']:+.0f} $ · 95% CI {lo:+.0f} to {hi:+.0f} $ · "
                f"P(≤0) = {r['p_bootstrap_le_0']:.3f}", transform=ax.transAxes, fontsize=8.5, color=INK2, va="top")
        ax.set_xlabel("10-minute block (13:15 → 15:55)")
        ax.set_ylabel("PnL ($)")
        ax.grid(axis="x", visible=False)
        ax.set_ylim(min(b) - 3, max(b) * 1.35)

        ax2 = fig.add_subplot(gs[1, col])
        shifted = r["placebo_shifted_signal"]["pnl_$_each"]
        ax2.scatter(shifted, [0] * len(shifted), s=60, color=MUTED, alpha=0.7, edgecolor=SURF, lw=1.5,
                    label="same pulling, random times (20)")
        ax2.scatter([r["placebo_wrong_side"]["pnl_liquidated_$"]], [0], s=110, color=ORANGE,
                    edgecolor=SURF, lw=2, label="signal flipped to wrong side")
        ax2.scatter([r["pnl_liquidated_$"]], [0], s=140, color=GREEN, edgecolor=SURF, lw=2,
                    label="real signal")
        ax2.axvline(0, color=INK2, lw=1)
        ax2.set_yticks([])
        ax2.set_ylim(-1, 1.2)
        ax2.set_xlabel("PnL ($)")
        m = r["markout_1s"]; pw = r["placebo_wrong_side"]["markout_1s"]
        ax2.set_title(f"{t}: real signal vs placebos\n1 s markout {m['mean_ticks']:+.2f} tick "
                      f"(t = {m['t']:.1f}) · flipped {pw['mean_ticks']:+.2f} (t = {pw['t']:.1f})", fontsize=9.5)
        ax2.grid(axis="y", visible=False)
        if col == 0:
            ax2.legend(loc="upper left", fontsize=8, ncol=3, handletextpad=0.3, columnspacing=1)
    fig.text(0.07, 0.05, "INTC is significant on its own; MSFT is borderline (p ≈ 0.08). Settings were picked on 10:35–13:15 "
             "and tested after. One day of data.", fontsize=9, color=INK2)
    pdf.savefig(fig); plt.close(fig)


# ---------------------------------------------------------------- page 5
def page_speed(pdf, lat):
    fig, ax = plt.subplots(figsize=PAGE)
    fig.subplots_adjust(left=0.36, right=0.93, top=0.80, bottom=0.14)
    header(fig, "Implementation speed: what we measured",
           "Log scale. Each bar is a measured median, from the benchmark named on the left.", "5 / 6")
    rows = [  # label, ns, colour, group
        ("Decision kernel · C++ penny", 10, GREEN),
        ("Decision kernel · C++ fixed-point A-S (FPGA golden model)", 12, GREEN),
        ("Decision kernel · C++ A-S float", 17, GREEN),
        ("Decision kernel · numba penny", 9.8, BLUE),
        ("Decision kernel · numba A-S", 134, BLUE),
        ("Decision kernel · pure Python penny", 2300, ORANGE),
        ("Decision kernel · pure Python A-S", 12700, ORANGE),
        ("Tick-to-trade in process · C++", lat.get("C++ decision only", 1.0) * 1000, GREEN),
        ("Tick-to-trade in process · Python", 49000, ORANGE),
        ("Round trip at exchange (WSL UDP) · C++", lat.get("C++ via WSL UDP", 48) * 1000, GREEN),
        ("Round trip at exchange (WSL UDP) · Python", lat.get("Python via WSL UDP", 69) * 1000, ORANGE),
        ("FPGA decision time (Connor)", None, MUTED),
    ]
    y = list(range(len(rows)))
    for i, (lab, ns, c) in enumerate(rows):
        if ns is None:
            ax.text(1.2, i, "numbers in, not committed yet: add here", va="center", fontsize=9,
                    color=MUTED, style="italic")
            continue
        ax.barh(i, ns, color=c, height=0.62)
        txt = f"{ns:.0f} ns" if ns < 1000 else f"{ns / 1000:.1f} µs"
        ax.text(ns * 1.15, i, txt, va="center", fontsize=9, color=INK)
    ax.set_yticks(y, [r[0] for r in rows], fontsize=9)
    ax.set_xscale("log")
    ax.set_xlim(1, 1e6)
    ax.set_xticks([1, 10, 100, 1e3, 1e4, 1e5, 1e6], ["1 ns", "10 ns", "100 ns", "1 µs", "10 µs", "100 µs", "1 ms"])
    ax.grid(axis="y", visible=False)
    ax.axvspan(1e5, 1e6, color=YELLOW, alpha=0.12, lw=0)
    ax.set_ylim(len(rows) - 0.4, -1.2)
    ax.text(1.1e5, -0.75, "edge dies here (p. 3)", fontsize=8.5, color=INK2, va="center")
    for yy in (6.5, 8.5, 10.5):
        ax.axhline(yy, color=GRID, lw=1)
    fig.text(0.05, 0.06, "Green = C++, blue = numba, orange = Python. Under WSL the ~40 µs network path dominates the C++ "
             "round trip, not our code;\nthe FPGA and native-Linux tuning target exactly that part.", fontsize=9, color=INK2)
    pdf.savefig(fig); plt.close(fig)


# ---------------------------------------------------------------- page 6
def page_race(pdf, races):
    fig, axes = plt.subplots(1, 2, figsize=PAGE)
    fig.subplots_adjust(left=0.08, right=0.96, top=0.78, bottom=0.2, wspace=0.3)
    header(fig, "Head to head: C++ vs Python on Lucas's exchange",
           "Same penny + flow strategy, two contestants racing for the same quotes. Two 2-minute runs on INTC replay.", "6 / 6")
    names = ["cpp", "python"]
    cols = {"cpp": GREEN, "python": ORANGE}
    labels = {"cpp": "C++", "python": "Python"}
    ax = axes[0]
    w = 0.36
    for j, n in enumerate(names):
        vals = [next(c for c in r["contestants"] if c["name"] == n)["wins"] for r in races]
        xs = [i + (j - 0.5) * w for i in range(len(races))]
        ax.bar(xs, vals, width=w - 0.04, color=cols[n], label=labels[n])
        for x, v in zip(xs, vals):
            ax.text(x, v + 0.4, str(v), ha="center", fontsize=9, color=INK)
    ax.set_xticks(range(len(races)), [f"run {i + 1}\n({r['contestants'][0]['races']} races)" for i, r in enumerate(races)])
    ax.set_title("Races won")
    ax.legend(loc="upper right")
    ax.grid(axis="x", visible=False)
    ax = axes[1]
    for j, n in enumerate(names):
        p50 = [next(c for c in r["contestants"] if c["name"] == n)["lat_p50_ns"] / 1000 for r in races]
        xs = [i + (j - 0.5) * w for i in range(len(races))]
        ax.bar(xs, p50, width=w - 0.04, color=cols[n], label=labels[n])
        for x, v in zip(xs, p50):
            ax.text(x, v + 1, f"{v:.0f} µs", ha="center", fontsize=9, color=INK)
    ax.set_xticks(range(len(races)), [f"run {i + 1}" for i in range(len(races))])
    ax.set_title("Median round trip seen by the exchange (µs)")
    ax.grid(axis="x", visible=False)
    fig.text(0.08, 0.08, "The exchange judges each race by its own clock: market-data send → order arrival. "
             "Same host, WSL loopback UDP.", fontsize=9, color=INK2)
    pdf.savefig(fig); plt.close(fig)


def main():
    sweeps, robust, lat, races = load()
    with PdfPages(OUT) as pdf:
        page_summary(pdf, sweeps, robust, lat, races)
        page_models(pdf, sweeps)
        page_latency(pdf, sweeps)
        page_robust(pdf, robust)
        page_speed(pdf, lat)
        page_race(pdf, races)
        pdf.infodict()["Title"] = "HFT market making: benchmarks"
    print(OUT)


if __name__ == "__main__":
    main()

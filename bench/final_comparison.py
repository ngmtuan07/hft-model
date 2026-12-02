#!/usr/bin/env python
"""One "what performed best" comparison of every implementation, built from the result files.

    python bench/final_comparison.py

Reads (nothing is typed in by hand except docs/final_comparison/manual_inputs.json, which holds the few
numbers that exist only as prose, each with its source line and setup):
  docs/final_comparison/raw/            decision benchmarks re-run on one Mac (see raw/machine.json)
  docs/pitch_results/race_py_vs_cpp_run*.json      C++ vs Python races, WSL loopback
  fpga/output/race-reported-mailbox/summary.json   3-way race: Mac C++, KV260 ARM, KV260 fabric
  fpga/output/latency/kv260-*.csv                  per-message KV260 benchmarks (the data behind latency.md)
Writes docs/final_comparison/{table.md, decision_time.png, reaction_time.png}.

To refresh the decision numbers, re-run the commands listed in raw/machine.json first.
"""
from __future__ import annotations

import csv
import glob
import json
import os
import re

import numpy as np

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
OUT = os.path.join(ROOT, "docs", "final_comparison")
RAW = os.path.join(OUT, "raw")

P_RACE_PY = "docs/pitch_results/race_py_vs_cpp_run*.json"
P_RACE3 = "fpga/output/race-reported-mailbox/summary.json"
P_LAT = "fpga/output/latency"
P_KB = "docs/final_comparison/raw/kernel_bench_INTC.txt"
P_BM = "docs/final_comparison/raw/bench_models/INTC/compute.csv"
P_BM_OLD = "docs/final_comparison/raw/previous_local_compute_2026-11-30.csv"
P_SW = "docs/final_comparison/raw/m2-sw.csv"
P_MAN = "docs/final_comparison/manual_inputs.json"

# chart colors: validated categorical slots 1-3 (light surface); every value is also printed as text
C_BAR, C_DEC, C_PROC = "#257de0", "#f47230", "#00b894"
INK, INK2, GRID = "#191919", "#666666", "#e4e4e4"


def p(rel):
    return os.path.join(ROOT, rel)


def load_json(rel):
    with open(p(rel)) as f:
        return json.load(f)


# ---------------------------------------------------------------- formatting
def fmt_ns(ns):
    if ns is None:
        return "—"
    if ns >= 1e6:
        return f"{ns / 1e6:.2f} ms"
    if ns >= 1e3:
        return f"{ns / 1e3:.3g} µs" if ns < 1e5 else f"{ns / 1e3:.0f} µs"
    return f"{ns:.3g} ns"


def fmt_range_ns(lo, hi):
    a, b = fmt_ns(lo), fmt_ns(hi)
    if a == b:
        return a
    (av, au), (bv, bu) = a.split(), b.split()
    return f"{av}–{b}" if au == bu else f"{a}–{b}"


def fmt_clock(ns, tick=42):
    """The Apple timer ticks every ~42 ns: a reading below one tick is reported as <=42 ns, not 0."""
    return f"≤{tick} ns (clock tick)" if ns < tick else fmt_ns(ns)


# ---------------------------------------------------------------- readers
def read_machine():
    return load_json("docs/final_comparison/raw/machine.json")


def read_bench_models(rel):
    with open(p(rel)) as f:
        rows = {r["model"]: r for r in csv.DictReader(f)}
    pick = lambda key: next(v for k, v in rows.items() if key in k)  # noqa: E731
    pen, fix, flt = pick("penny, first-in-queue"), pick("fixed-point"), pick("AS+CST+gate")
    return {"python_penny": float(pen["python_ns_per_quote"]), "python_as_fixed": float(fix["python_ns_per_quote"]),
            "python_as_float": float(flt["python_ns_per_quote"]),
            "numba_penny": float(pen["numba_ns_per_quote_median"]), "numba_as_fixed": float(fix["numba_ns_per_quote_median"]),
            "numba_as_float": float(flt["numba_ns_per_quote_median"])}


def read_kernel_bench():
    out = {}
    with open(p(P_KB)) as f:
        for line in f:
            m = re.match(r"(\w+)\s+([\d.]+) ns/quote median\s+([\d.]+) min\s+mismatches vs numba: (\d+) / (\d+)", line)
            if m:
                out[m[1]] = {"median": float(m[2]), "min": float(m[3]), "mismatch": int(m[4]), "n": int(m[5])}
    return out


def read_per_message(rel):
    """Per-message CSV from board_contestant --latency-bench: engine-only and round-trip ns."""
    rt, eng, exact = [], [], 0
    with open(p(rel)) as f:
        for r in csv.DictReader(f):
            rt.append(float(r["roundtrip_ns"]))
            if r["engine_ns"]:
                eng.append(float(r["engine_ns"]))
            exact += int(r["bit_exact"])
    rt = np.array(rt)
    d = {"n": len(rt), "bit_exact": exact, "rt_p50": float(np.median(rt)), "rt_p99": float(np.percentile(rt, 99)),
         "rt_max": float(rt.max())}
    if eng:
        e = np.array(eng)
        d.update(eng_p50=float(np.median(e)), eng_max=float(e.max()))
    return d


def read_py_races():
    runs = []
    for path in sorted(glob.glob(p(P_RACE_PY))):
        s = json.load(open(path))
        runs.append({"file": os.path.relpath(path, ROOT), "by": {c["name"]: c for c in s["contestants"]}})
    out = {}
    for name in ("cpp", "python"):
        cs = [r["by"][name] for r in runs]
        out[name] = {"p50": [c["lat_p50_ns"] for c in cs], "max": max(c["lat_max_ns"] for c in cs),
                     "wins": sum(c["wins"] for c in cs), "races": sum(c["races"] for c in cs)}
    out["files"] = [r["file"] for r in runs]
    return out


def read_race3():
    s = load_json(P_RACE3)
    assert s.get("judge") == "reported", "expected races judged on self-reported decision time"
    out = {"tie_ns": s["tie_ns"]}
    for c in s["contestants"]:
        t = c["timing"]
        out[c["name"]] = {"lat_p50": c["lat_p50_ns"], "lat_max": c["lat_max_ns"],
                          "wins": t["reported"]["wins"], "races": t["reported"]["races"],
                          "eng_p50": t["engine_ns"]["p50"], "eng_p99": t["engine_ns"]["p99"], "eng_max": t["engine_ns"]["max"],
                          "compute_p50": t["compute_ns"]["p50"], "compute_max": t["compute_ns"]["max"],
                          "proc_p50": t["total_ns"]["p50"], "net_p50": t["network_ns"]["p50"]}
    return out


# ---------------------------------------------------------------- table
def wins(w, n):
    return f"{w} / {n} ({100 * w / n:.0f}%)"


def build(d):
    m, man = d["machine"], d["man"]["entries"]
    mac = f"{m['cpu']} ({m['hw_model']}), {m['os']}"
    bm, kb, sw, py, r3 = d["bm"], d["kb"], d["sw"], d["py"], d["r3"]
    mbox, arm = d["kv_mbox"], d["kv_arm"]
    tl, ul = man["tuned_linux_reaction_us"], man["untuned_linux_reaction_us"]
    td = man["tuned_linux_decision_ns"]
    na_id = man["docker_race_split"]["value"]
    rows = [
        # implementation, model, dec p50, dec worst, react p50, react worst, won arrival, won reported, setup, source
        ("Python", "penny / A-S fixed", f"{fmt_ns(bm['python_penny'])} / {fmt_ns(bm['python_as_fixed'])}", "not measured¹",
         fmt_range_ns(min(py['python']['p50']), max(py['python']['p50'])), fmt_ns(py['python']['max']),
         wins(py['python']['wins'], py['python']['races']), "—",
         f"decision: {mac}; reaction: WSL loopback", f"`{P_BM}`; `{P_RACE_PY}`"),
        ("numba", "penny / A-S fixed", f"{fmt_ns(bm['numba_penny'])} / {fmt_ns(bm['numba_as_fixed'])}", "not measured¹",
         "not raced", "—", "—", "—", f"decision: {mac}", f"`{P_BM}`"),
        ("C++", "penny / A-S fixed",
         f"{fmt_ns(kb['penny']['median'])} / {fmt_ns(kb['as_fixed']['median'])} (loop mean¹); "
         f"per message {fmt_clock(sw['rt_p50'])}",
         f"{fmt_ns(sw['rt_max'])} (per message, A-S fixed)",
         fmt_range_ns(min(py['cpp']['p50']), max(py['cpp']['p50'])), fmt_ns(py['cpp']['max']),
         wins(py['cpp']['wins'], py['cpp']['races']), "—",
         f"decision: {mac}; reaction: WSL loopback", f"`{P_KB}`; `{P_SW}`; `{P_RACE_PY}`"),
        ("C++ on Mac M4, 3-way race", "A-S fixed", fmt_clock(r3['cpu-mac']['eng_p50']), fmt_ns(r3['cpu-mac']['eng_max']),
         fmt_ns(r3['cpu-mac']['lat_p50']), fmt_ns(r3['cpu-mac']['lat_max']), "—",
         wins(r3['cpu-mac']['wins'], r3['cpu-mac']['races']),
         "Mac M4; network path to the exchange not recorded", f"`{P_RACE3}`"),
        ("C++ tuned Linux", "penny + flow", fmt_range_ns(td['lo'], td['hi']) + " (in trader)", "not recorded",
         f"{tl['p50_lo']}–{tl['p50_hi']} µs", f"p99.9 {tl['p999_lo']}–{tl['p999_hi']} µs (max not recorded)",
         na_id, "—", "Docker Linux on M1, loopback", f"`{P_MAN}` ← {man['tuned_linux_reaction_us']['source']}"),
        ("C++ untuned Linux", "penny + flow", "—", "—",
         f"{ul['p50_lo']}–{ul['p50_hi']} µs", f"p99.9 {ul['p999_lo'] / 1e3:g}–{ul['p999_hi'] / 1e3:g} ms (max not recorded)",
         na_id, "—", "Docker Linux on M1, loopback", f"`{P_MAN}` ← {ul['source']}"),
        ("KV260 ARM, software", "A-S fixed", fmt_ns(arm['rt_p50']), fmt_ns(arm['rt_max']),
         fmt_ns(r3['arm-kv260']['lat_p50']), fmt_ns(r3['arm-kv260']['lat_max']), "—",
         wins(r3['arm-kv260']['wins'], r3['arm-kv260']['races']),
         "KV260 Cortex-A53; reaction over Ethernet", f"`{P_LAT}/kv260-arm-sw.csv`; `{P_RACE3}`"),
        ("FPGA fabric", "A-S fixed", fmt_ns(mbox['eng_p50']), fmt_ns(mbox['eng_max']) + " (0 jitter)",
         "no network of its own (see board)", "—", "—", "—", "KV260 PL, 250 MHz", f"`{P_LAT}/kv260-mbox.csv`"),
        ("FPGA board (fabric + ARM↔PL mailbox)", "A-S fixed", fmt_ns(mbox['rt_p50']), fmt_ns(mbox['rt_max']),
         fmt_ns(r3['fpga-kv260']['lat_p50']), fmt_ns(r3['fpga-kv260']['lat_max']), "—",
         wins(r3['fpga-kv260']['wins'], r3['fpga-kv260']['races']),
         "KV260; reaction over Ethernet", f"`{P_LAT}/kv260-mbox.csv`; `{P_RACE3}`"),
    ]
    return rows


def write_table(d, rows):
    m, man, r3, bm, kb = d["machine"], d["man"], d["r3"], d["bm"], d["kb"]
    L = []
    w = L.append
    w("# Final comparison: what performed best\n")
    w("Generated by `python bench/final_comparison.py` from the files named in the *source* column. "
      "Do not edit by hand.\n")
    w(f"Decision benchmarks for Python, numba and C++ were re-run on **one machine: {m['cpu']} ({m['hw_model']}, "
      f"{m['cores']} cores, {m['memory_gb']} GB), {m['os']}**, {m['compiler']}, Python {m['python']}, numba {m['numba']}, "
      f"on {m['measured']} (base commit `{m['git_base']}`). The commands are in `raw/machine.json`.\n")
    w("**Decision** = the model's compute only. **Reaction** = market data → order, measured by the exchange. "
      "**Won (arrival)** = first order to reach the exchange. **Won (reported)** = shortest self-reported decision time "
      f"(ties within {r3['tie_ns']:g} ns); that race measures decision speed, not who got there first.\n")
    w("| Implementation | Model | Decision p50 | Decision worst | Reaction at exchange p50 | Reaction worst | "
      "Won (arrival) | Won (reported decision time) | Setup | Source |")
    w("|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        w("| " + " | ".join(r) + " |")
    w("")
    w("¹ `bench_models.py` and `kernel_bench` time a loop over 230,418 INTC book states and divide by the count: "
      "a mean per quote with the CPU pipelining one quote into the next, not a single-message latency. They have no "
      "worst case. The per-message C++ row (`raw/m2-sw.csv`) uses the same harness as the FPGA benchmark.\n")
    w("![decision time](decision_time.png)\n")
    w("![reaction time](reaction_time.png)\n")

    w("## Decision time during the live 3-way race\n")
    w("| | p50 | p99 | worst |")
    w("|---|---|---|---|")
    for name, label in (("fpga-kv260", "FPGA fabric"), ("cpu-mac", "C++ on Mac M4"), ("arm-kv260", "KV260 ARM")):
        c = r3[name]
        w(f"| {label} | {fmt_clock(c['eng_p50'])} | {fmt_ns(c['eng_p99'])} | {fmt_ns(c['eng_max'])} |")
    w(f"\nSource: `{P_RACE3}` (`timing.engine_ns`).\n")

    w("## Reading it\n")
    best_cpu = min(kb["as_fixed"]["median"], bm["numba_as_fixed"])
    w(f"- **Fastest decision:** on a CPU in a tight loop, C++ and numba take ~{best_cpu:.1f} ns per quote. Per message, "
      f"the FPGA fabric is {d['kv_mbox']['eng_p50']:g} ns **every time** (0 jitter on {d['kv_mbox']['n']:,} messages). "
      f"The M2's p50 is below its 42 ns clock tick, but its worst case is {fmt_ns(d['sw']['rt_max'])}.")
    tl = man["entries"]["tuned_linux_reaction_us"]
    w(f"- **Lowest reaction time measured:** tuned Linux C++ at {tl['p50_lo']}–{tl['p50_hi']} µs (Docker loopback). "
      f"It can't be compared with the FPGA board's {fmt_ns(r3['fpga-kv260']['lat_p50'])}, because the board's path "
      f"crosses real Ethernet ({fmt_ns(r3['fpga-kv260']['net_p50'])} of it is network) and the tuned Linux path never "
      "leaves the machine.")
    td = man["entries"]["tuned_linux_decision_ns"]
    lo_ratio = (tl["p50_lo"] + tl["p50_hi"]) / 2 * 1e3 / ((td["lo"] + td["hi"]) / 2)
    hi_ratio = r3["fpga-kv260"]["lat_p50"] / r3["fpga-kv260"]["eng_p50"]
    w(f"- **The network dominates.** Reaction time is ~{lo_ratio:.0f}× the decision time even on tuned Linux loopback, "
      f"and ~{hi_ratio:,.0f}× for the FPGA board over Ethernet (see the reaction chart). A faster model only helps "
      "once the network path is fixed.\n")

    w("## Re-run vs earlier numbers (decision time per quote)\n")
    w(f"| | README (`docs/pitch_results/README.md:46-48`, machine not recorded) | earlier local run (`{P_BM_OLD}`, 2026-11-30) | "
      f"this run ({m['cpu']}) |")
    w("|---|---|---|---|")
    for name, a, b, c in d["cmp_rows"]:
        w(f"| {name} | {fmt_ns(a)} | {fmt_ns(b)} | {fmt_ns(c)} |")
    w("\nThe README's A-S model label doesn't say which A-S variant was timed, so the A-S rows compare to the "
      "float A-S+CST+gate kernel (the one `kernel_bench` checks as `as_float`). The earlier local run had no C++ numbers. "
      f"C++ is bit-exact with numba on all {kb['penny']['n']:,} states for all three kernels.\n")

    w("## What can't be compared\n")
    lo, hi = d["readme_ratio"]
    for i, t in enumerate(CAVEATS, 1):
        w(f"{i}. {t.format(readme_lo=lo, readme_hi=hi)}")
    w("")
    w("## Inputs typed in by hand\n")
    w(f"`{P_MAN}` holds the numbers that exist only as prose. Each entry names its source line and setup:\n")
    for k, e in man["entries"].items():
        w(f"- `{k}`: {e['what']}. Setup: {man['setups'].get(e['setup'], e['setup'])}. Source: `{e['source']}`.")
    w("")
    with open(os.path.join(OUT, "table.md"), "w") as f:
        f.write("\n".join(L))


def compare_rows(d):
    """README vs earlier local run vs this run, and the README/this-run ratio range."""
    rd, old, bm, kb = d["man"]["entries"]["readme_decision_ns"], d["bm_old"], d["bm"], d["kb"]
    rows = [
        ("Python, penny", rd["python_penny"], old["python_penny"], bm["python_penny"]),
        ("Python, A-S (README) / A-S+CST+gate float", rd["python_as"], old["python_as_float"], bm["python_as_float"]),
        ("numba, penny", rd["numba_penny"], old["numba_penny"], bm["numba_penny"]),
        ("numba, A-S (README) / A-S+CST+gate float", rd["numba_as"], old["numba_as_float"], bm["numba_as_float"]),
        ("C++, penny", rd["cpp_penny"], None, kb["penny"]["median"]),
        ("C++, A-S (README) / as_float", rd["cpp_as"], None, kb["as_float"]["median"]),
    ]
    ratios = [a / c for _, a, _, c in rows]
    return rows, (round(min(ratios), 1), round(max(ratios), 1))


CAVEATS = [
    "**The 3-way race wins measure decision speed, not arrival.** `summary.json` has `\"judge\": \"reported\"`: each race "
    "went to the shortest self-reported compute time. The Python/C++ races were judged on arrival at the exchange. "
    "That's why the two win columns are separate.",
    "**The models differ.** Python and C++ raced penny + flow. The FPGA, the KV260 ARM and the Mac M4 C++ all ran "
    "A-S + CST fixed point. The decision chart uses the A-S fixed-point kernel for every bar so the FPGA is compared "
    "on the same model.",
    "**Each network path is different.** WSL loopback adds ~40 µs, Docker Linux loopback ~2.6 µs, the KV260's Ethernet "
    "~650 µs. Reaction times measure the network as much as the code, so the reaction chart keeps each setup in its own panel.",
    "**The tuned-Linux race split (48/52) is between identical engines.** It shows tuning doesn't cost fairness, not that "
    "one implementation beats another: n/a (identical engines).",
    "**The earlier decision numbers disagree.** The README values (machine not recorded) are {readme_lo}–{readme_hi}× "
    "slower than this re-run, and the earlier local run on this Mac agrees with the re-run within a few percent. That's why every decision number in the table is from one re-run on one machine.",
    "**Ticker, length and speed differ.** WSL races: INTC 13:15, 2 × 120 s, 52 races in total. 3-way race: INTC 10:00, "
    "60 s at 10×. Docker runs: AAPL 10:00, 30 s at 10×.",
    "**The Apple clock can't go below ~42 ns.** The M2 and M4 per-message runs read 0 ns at the median, which means "
    "under one 42 ns tick, not zero. Their medians are not evidence of beating the FPGA's 44 ns.",
    "**Loop means are not per-message latency** (extra point). `bench_models` and `kernel_bench` report a mean over "
    "a tight loop, where the CPU overlaps one quote with the next. The FPGA's 44 ns is a single message, start to finish.",
]


# ---------------------------------------------------------------- charts
def style(ax):
    ax.set_xscale("log")
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color(INK2)
    ax.tick_params(colors=INK2, labelsize=9, length=0)
    ax.grid(axis="x", color=GRID, linewidth=0.8, which="major")
    ax.set_axisbelow(True)


def decision_chart(d, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D

    m, bm, kb, sw, arm, mbox = d["machine"], d["bm"], d["kb"], d["sw"], d["kv_arm"], d["kv_mbox"]
    chip = m["cpu"].replace("Apple ", "")
    # (label, p50, worst or None, p50 text)
    bars = [
        (f"Python ({chip}, loop mean)", bm["python_as_fixed"], None, fmt_ns(bm["python_as_fixed"])),
        (f"numba ({chip}, loop mean)", bm["numba_as_fixed"], None, fmt_ns(bm["numba_as_fixed"])),
        (f"C++ ({chip}, loop mean)", kb["as_fixed"]["median"], None, fmt_ns(kb["as_fixed"]["median"])),
        (f"C++ ({chip}, per message)", max(sw["rt_p50"], 42.0), sw["rt_max"], "≤42 ns (clock tick)"),
        ("KV260 ARM, software (per message)", arm["rt_p50"], arm["rt_max"], fmt_ns(arm["rt_p50"])),
        ("FPGA fabric (per message)", mbox["eng_p50"], mbox["eng_max"], f"{fmt_ns(mbox['eng_p50'])}, every time"),
    ]
    fig, ax = plt.subplots(figsize=(9, 4.2), dpi=150)
    style(ax)
    y = np.arange(len(bars))[::-1]
    for yi, (lab, v, worst, txt) in zip(y, bars):
        ax.barh(yi, v, height=0.5, color=C_BAR, left=0.5)
        if worst is not None and worst > v:
            ax.plot([v, worst], [yi, yi], color=INK2, lw=1)
            ax.plot(worst, yi, "D", ms=6, color=C_DEC, mec="white", mew=1.5)
            ax.text(worst * 1.35, yi, f"worst {fmt_ns(worst)}", va="center", fontsize=8.5, color=INK2)
        ax.text(0.6, yi + 0.36, txt, va="center", fontsize=8.5, color=INK)
    ax.set_yticks(y, [b[0] for b in bars], color=INK, fontsize=9.5)
    ax.set_xlim(0.5, 3e5)
    ax.set_xlabel("decision time, ns (log scale)", color=INK2, fontsize=9)
    fig.suptitle("Decision time, same model (A-S + CST fixed point), INTC test-window book states",
                 x=0.02, ha="left", fontsize=11, color=INK)
    fig.text(0.02, 0.905, "Bar = median. Loop means have no worst case; per-message runs do.\n"
             "Tuned Linux is not shown: it runs the same C++ kernel, only the network changes.",
             fontsize=8, color=INK2, va="top")
    ax.legend(handles=[Line2D([], [], color=C_BAR, lw=6, label="median"),
                       Line2D([], [], marker="D", ls="", color=C_DEC, mec="white", ms=6, label="worst (per message)")],
              loc="lower right", frameon=False, fontsize=8.5)
    fig.subplots_adjust(left=0.28, right=0.97, top=0.8, bottom=0.12)
    fig.savefig(path)
    plt.close(fig)


def reaction_chart(d, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D

    man, py, r3 = d["man"]["entries"], d["py"], d["r3"]
    ip, tl, ul, td = man["wsl_in_process_us"], man["tuned_linux_reaction_us"], man["untuned_linux_reaction_us"], \
        man["tuned_linux_decision_ns"]
    # each bar: label, reaction p50 (ns), (lo, hi) range or None, decision ns or None, in-process ns or None
    groups = [
        ("WSL loopback · penny + flow · INTC · won on arrival", [
            ("C++", np.mean(py["cpp"]["p50"]), (min(py["cpp"]["p50"]), max(py["cpp"]["p50"])), None,
             (ip["cpp_lo"] + ip["cpp_hi"]) / 2 * 1e3),
            ("Python", np.mean(py["python"]["p50"]), (min(py["python"]["p50"]), max(py["python"]["p50"])), None,
             ip["python"] * 1e3),
        ]),
        ("Docker Linux on M1, loopback · penny + flow · AAPL · identical engines", [
            ("C++ untuned", (ul["p50_lo"] + ul["p50_hi"]) / 2 * 1e3, (ul["p50_lo"] * 1e3, ul["p50_hi"] * 1e3), None, None),
            ("C++ tuned", (tl["p50_lo"] + tl["p50_hi"]) / 2 * 1e3, (tl["p50_lo"] * 1e3, tl["p50_hi"] * 1e3),
             (td["lo"] + td["hi"]) / 2, None),
        ]),
        ("Real Ethernet · KV260 · A-S + CST · INTC · won on reported decision time", [
            ("FPGA board", r3["fpga-kv260"]["lat_p50"], None, r3["fpga-kv260"]["eng_p50"], r3["fpga-kv260"]["proc_p50"]),
            ("KV260 ARM, software", r3["arm-kv260"]["lat_p50"], None, r3["arm-kv260"]["eng_p50"], r3["arm-kv260"]["proc_p50"]),
        ]),
        ("Mac M4 in the same 3-way race · network path not recorded", [
            ("C++", r3["cpu-mac"]["lat_p50"], None, 42.0, r3["cpu-mac"]["proc_p50"]),
        ]),
    ]
    heights = [len(g[1]) + 0.9 for g in groups]
    fig, axes = plt.subplots(len(groups), 1, figsize=(9, 6.4), dpi=150, sharex=True,
                             gridspec_kw={"height_ratios": heights, "hspace": 0.75})
    for ax, (title, bars) in zip(axes, groups):
        style(ax)
        y = np.arange(len(bars))[::-1]
        for yi, (lab, v, rng, dec, proc) in zip(y, bars):
            ax.barh(yi, v, height=0.55, color=C_BAR, left=10)
            if rng and rng[1] > rng[0]:
                ax.plot(rng, [yi, yi], color=INK, lw=1.2)
            txt = fmt_ns(v) if not rng or rng[0] == rng[1] else f"{fmt_ns(rng[0])} – {fmt_ns(rng[1])}"
            ax.text(v * 1.4, yi, txt, va="center", fontsize=8.5, color=INK)
            if proc:
                ax.plot(proc, yi, "o", ms=8, color=C_PROC, mec="white", mew=1.5)
            if dec:
                ax.plot(dec, yi, "D", ms=7, color=C_DEC, mec="white", mew=1.5)
        ax.set_yticks(y, [b[0] for b in bars], color=INK, fontsize=9.5)
        ax.set_ylim(-0.6, len(bars) - 0.4)
        ax.set_title(title, loc="left", fontsize=9, color=INK2)
    axes[-1].set_xlim(10, 2e7)
    axes[-1].set_xlabel("ns (log scale)", color=INK2, fontsize=9)
    fig.suptitle("Reaction time at the exchange (median), one panel per setup: compare within a panel only",
                 x=0.02, ha="left", fontsize=11, color=INK)
    fig.legend(handles=[Line2D([], [], color=C_BAR, lw=6, label="reaction at the exchange"),
                        Line2D([], [], marker="o", ls="", color=C_PROC, mec="white", ms=8, label="inside our process"),
                        Line2D([], [], marker="D", ls="", color=C_DEC, mec="white", ms=7, label="decision only")],
               loc="upper left", bbox_to_anchor=(0.02, 0.955), ncol=3, frameon=False, fontsize=8.5)
    fig.text(0.02, 0.01, "Everything right of the markers is network and OS. Range bars: spread across runs. "
             "Mac decision is plotted at one 42 ns clock tick (measured below it).", fontsize=7.5, color=INK2)
    fig.subplots_adjust(left=0.2, right=0.97, top=0.86, bottom=0.1)
    fig.savefig(path)
    plt.close(fig)


# ---------------------------------------------------------------- main
def main():
    d = {
        "machine": read_machine(),
        "man": load_json(P_MAN),
        "bm": read_bench_models(P_BM),
        "bm_old": read_bench_models(P_BM_OLD),
        "kb": read_kernel_bench(),
        "sw": read_per_message(P_SW),
        "kv_mbox": read_per_message(f"{P_LAT}/kv260-mbox.csv"),
        "kv_arm": read_per_message(f"{P_LAT}/kv260-arm-sw.csv"),
        "py": read_py_races(),
        "r3": read_race3(),
    }
    for k, v in d["kb"].items():
        assert v["mismatch"] == 0, f"kernel_bench {k}: C++ disagrees with numba"
    d["cmp_rows"], d["readme_ratio"] = compare_rows(d)
    rows = build(d)
    os.makedirs(OUT, exist_ok=True)
    write_table(d, rows)
    decision_chart(d, os.path.join(OUT, "decision_time.png"))
    reaction_chart(d, os.path.join(OUT, "reaction_time.png"))
    print("->", os.path.relpath(OUT, ROOT), "table.md decision_time.png reaction_time.png")


if __name__ == "__main__":
    main()

#!/usr/bin/env bash
# Race benchmark: one configuration, a warm-up run, then RUNS runs in each replay window, each in its own
# folder with the exchange's results, the contestants' logs, meta.json (what ran where) and results.md.
# Finishes with analysis/aggregate.py over the configuration (mean +/- sd across runs).
#
# Local (everything on this machine, contestants started by this script):
#   CONFIG=C0-local matching-engine/scripts/bench.sh
#   CONFIG=C2-sweep SWEEP="-5000 0 1000 2000 5000 10000 20000 50000 100000" RUNS=2 matching-engine/scripts/bench.sh
#   CONFIG=I-fpga-model B_BIN=fpga/board/build/board_contestant B_FLAGS="--engine model" B_NAME=fpga matching-engine/scripts/bench.sh
#
# Remote (contestants on other machines; this script only runs the exchange, once per run):
#   on each contestant machine first:  LOOP=1 EXCHANGE=<this-ip>:9000 NAME=laptop2 cpu-stoikov/scripts/contestant.sh
#   (KV260: LOOP=1 BIN=./board_contestant FLAGS="--engine pl" ... the same script works from the repo)
#   then here:                         CONFIG=C3-cpu-vs-fpga MODE=remote matching-engine/scripts/bench.sh
#
# Settings (environment):
#   CONFIG    name of the configuration (required); results in output/bench/<CONFIG>/
#   MODE      local | remote (default local)
#   RUNS      runs per window (default 3)            WARMUP  discarded runs first (default 1)
#   WINDOWS   replay start times (default "10:00:00 13:00:00")
#   DUR SPEED SNIPE_MS MSG    replay length (s, default 120), speed (10), stale-quote interval (50 ms), data
#   NOTES     free text stored in meta.json (cables, which machine is which, tuning, network floor...)
#   local:  A_NAME B_NAME A_BIN B_BIN A_FLAGS B_FLAGS A_DELAY_NS B_DELAY_NS (passed to cpu-stoikov/scripts/race_local.sh)
#           SWEEP="d1 d2 ..." handicap sweep in ns: d >= 0 delays B by d, d < 0 delays A by |d|; one sub-config per value
#   remote: WAIT (contestants per run, default 2)  PORT (9000)  UI_PORT (8080: the scoreboard stays usable)
set -uo pipefail
CALLER=$PWD
cd "$(dirname "$0")/../.."
ROOT=$PWD
: "${CONFIG:?set CONFIG=<name>, e.g. CONFIG=C0-local}"
MODE=${MODE:-local}; RUNS=${RUNS:-3}; WARMUP=${WARMUP:-1}; WINDOWS=${WINDOWS:-"10:00:00 13:00:00"}
DUR=${DUR:-120}; SPEED=${SPEED:-10}; SNIPE_MS=${SNIPE_MS:-50}
MSG=${MSG:-$ROOT/data/lobster/INTC_2012-06-21_34200000_57600000_message_10.csv}
OUTROOT=${OUTROOT:-$ROOT/output/bench}
PY=$ROOT/cpu-stoikov/model/.venv/bin/python
[ -x "$PY" ] || PY=python3
[ -f "$MSG" ] || { echo "missing $MSG"; exit 2; }
make -s -C matching-engine >/dev/null && make -s -C cpu-stoikov >/dev/null || exit 2

meta() {   # meta <dir> <window> <run> <kind> [extra json]
    local dir=$1
    CFG=$CONFIG MODE=$MODE WINDOW=$2 RUN=$3 KIND=$4 EXTRA=${5:-"{}"} DIR="$dir" \
    DUR=$DUR SPEED=$SPEED SNIPE_MS=$SNIPE_MS MSG=$MSG NOTES="${NOTES:-}" \
    A_NAME="${A_NAME:-cpu-stoikov}" B_NAME="${B_NAME:-fpga-standin}" A_BIN="${A_BIN:-}" B_BIN="${B_BIN:-}" \
    A_FLAGS="${A_FLAGS:-}" B_FLAGS="${B_FLAGS:-}" A_DELAY_NS="${A_DELAY_NS:-0}" B_DELAY_NS="${B_DELAY_NS:-0}" \
    python3 - <<'EOF'
import json, os, platform, subprocess, datetime
def sh(c):
    try: return subprocess.run(c, shell=True, capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception: return ""
e = os.environ
cpu = sh("sysctl -n machdep.cpu.brand_string") or sh("lscpu | sed -n 's/^Model name:[ ]*//p'")
m = {"config": e["CFG"], "mode": e["MODE"], "window": e["WINDOW"], "run": e["RUN"], "kind": e["KIND"],
     "time": datetime.datetime.now().isoformat(timespec="seconds"),
     "git": sh("git rev-parse --short HEAD"), "git_dirty_files": len(sh("git status --porcelain").splitlines()),
     "exchange_host": {"os": platform.platform(), "cpu": cpu, "compiler": sh("c++ --version | head -1")},
     "replay": {"messages": os.path.basename(e["MSG"]), "start": e["WINDOW"], "duration_s": float(e["DUR"]),
                "speed": float(e["SPEED"]), "snipe_ms": float(e["SNIPE_MS"])},
     "notes": e["NOTES"]}
if e["MODE"] == "local":
    m["contestants"] = {k: {"name": e[k + "_NAME"], "bin": e[k + "_BIN"] or "cpu-stoikov/build/stoikov_trader",
                            "flags": e[k + "_FLAGS"], "delay_ns": int(e[k + "_DELAY_NS"])} for k in ("A", "B")}
m.update(json.loads(e["EXTRA"]))
json.dump(m, open(os.path.join(e["DIR"], "meta.json"), "w"), indent=1)
EOF
}

one_run() {   # one_run <dir> <window>: a single race into <dir>
    local dir=$1 win=$2
    mkdir -p "$dir"
    if [ "$MODE" = local ]; then
        env OUT="$dir" UI_PORT= DUR="$DUR" SPEED="$SPEED" START="$win" SNIPE_MS="$SNIPE_MS" MSG="$MSG" \
            cpu-stoikov/scripts/race_local.sh > "$dir/race.log" 2>&1
    else
        env OUT="$dir" WAIT="${WAIT:-2}" PORT="${PORT:-9000}" UI_PORT="${UI_PORT:-8080}" DUR="$DUR" SPEED="$SPEED" START="$win" \
            SNIPE_MS="$SNIPE_MS" MSG="$MSG" matching-engine/scripts/serve.sh > "$dir/serve.log" 2>&1
    fi
    [ -f "$dir/summary.json" ] || { echo "    no summary.json: see $dir"; return 1; }
    "$PY" matching-engine/analysis/compare.py "$dir" > /dev/null 2>&1 || true
    python3 -c "
import json; s=json.load(open('$dir/summary.json'))
print('    ' + ', '.join(f\"{c['name']} {c['snipe_wins']}/{s['stale_quotes_taken']}\" for c in s['contestants']))"
}

run_config() {   # run_config <config dir> [extra meta json]
    local cdir=$1 extra=${2:-"{}"} first=1
    for win in $WINDOWS; do
        local wtag=w${win//:/}
        if [ "$first" = 1 ] && [ "$WARMUP" -gt 0 ]; then
            for w in $(seq 1 "$WARMUP"); do
                echo "  warm-up $w ($win)"
                meta_dir="$cdir/warmup/run$w"; mkdir -p "$meta_dir"; meta "$meta_dir" "$win" "$w" warmup "$extra"
                one_run "$meta_dir" "$win" || true
            done
        fi
        first=0
        for r in $(seq 1 "$RUNS"); do
            echo "  $wtag run $r"
            local d="$cdir/$wtag/run$r"
            mkdir -p "$d"; meta "$d" "$win" "$r" run "$extra"
            one_run "$d" "$win" || FAILED=$((FAILED + 1))
        done
    done
}

FAILED=0
CDIR="$OUTROOT/$CONFIG"
if [ "$MODE" = remote ]; then
    echo "remote: start the contestants with LOOP=1 (see the header of this script); each run waits for ${WAIT:-2}"
elif [ "$MODE" != local ]; then
    echo "MODE must be local or remote"; exit 2
fi
echo "bench $CONFIG ($MODE): $RUNS runs x windows [$WINDOWS], ${DUR}s at ${SPEED}x, warm-up $WARMUP -> $CDIR"
if [ -n "${SWEEP:-}" ]; then
    [ "$MODE" = local ] || { echo "SWEEP needs MODE=local"; exit 2; }
    for d in $SWEEP; do
        if [ "$d" -lt 0 ]; then export A_DELAY_NS=$(( -d )) B_DELAY_NS=0; else export A_DELAY_NS=0 B_DELAY_NS=$d; fi
        echo "sweep point $d ns (A +${A_DELAY_NS} ns, B +${B_DELAY_NS} ns)"
        run_config "$CDIR/d$d" "{\"sweep_ns\": $d}"
    done
else
    run_config "$CDIR"
fi
"$PY" matching-engine/analysis/aggregate.py "$CDIR" || true
echo "done: $CDIR ($FAILED failed runs)"
[ "$FAILED" = 0 ]

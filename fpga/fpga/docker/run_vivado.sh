#!/usr/bin/env bash
# Runs the AMD tool steps for the KV260 in the kv260-vivado container, with the tools mounted from the host.
#
#   fpga/docker/run_vivado.sh hls          Vitis HLS: csim + csynth + IP export  -> fpga/reports/csynth/
#   fpga/docker/run_vivado.sh cosim        C/RTL co-simulation on output/fpga_vectors_2k -> fpga/reports/cosim/
#   fpga/docker/run_vivado.sh probe        cycle-counter testbench in xsim
#   fpga/docker/run_vivado.sh bitstream    block design (fast mailbox path) + implementation -> fpga/vivado/overlay/, fpga/reports/impl/
#   fpga/docker/run_vivado.sh bitstream-fifo   LEGACY block design (AXI-Stream FIFO path) -> fpga/vivado/overlay_fifo/, fpga/reports/impl_fifo/
#   fpga/docker/run_vivado.sh all          hls, probe, bitstream
#   fpga/docker/run_vivado.sh shell        interactive shell with the tools on PATH
#
#   Tools come from the host directory $XILINX if it exists (x86 Linux host), otherwise from the Docker volume
#   $XILINX_VOLUME (default "xilinx", filled by fpga/docker/install_vivado.sh; this is how it works on an Apple
#   silicon Mac, with the container running under Rosetta).
#
#   XILINX=/tools/Xilinx   where the tools are installed on the host     VER=2023.2
#   XILINX_VOLUME=xilinx   Docker volume with the tools (used when $XILINX does not exist on the host)
#   NO_DOCKER=1            run directly on the host (tools installed there, no container)
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
XILINX=${XILINX:-/tools/Xilinx}; VER=${VER:-2023.2}; IMAGE=${IMAGE:-kv260-vivado}
STEP=${1:-all}

SETTINGS="source $XILINX/Vivado/$VER/settings64.sh && source $XILINX/Vitis_HLS/$VER/settings64.sh"
read -r -d '' SCRIPT <<EOF || true
set -e
$SETTINGS
cd /w
step_hls() {
    [ -f output/fpga_vectors/stream_in.hex ] || { echo "missing output/fpga_vectors: run cpu-stoikov/model/scripts/export_fpga_vectors.py first"; exit 1; }
    make -C fpga/hls hls VEC=/w/output/fpga_vectors
    mkdir -p fpga/reports/csynth && cp fpga/hls/quote_engine_prj/sol1/syn/report/*.rpt fpga/reports/csynth/
    grep -A 12 "Latency (cycles)" fpga/reports/csynth/quote_engine_csynth.rpt | head -14 || true
}
step_cosim() {
    [ -f output/fpga_vectors_2k/stream_in.hex ] || { echo "missing output/fpga_vectors_2k (export with --max-vectors 2000 --out ../../output/fpga_vectors_2k)"; exit 1; }
    COSIM=1 make -C fpga/hls hls VEC=/w/output/fpga_vectors_2k
    mkdir -p fpga/reports/cosim && cp fpga/hls/quote_engine_prj/sol1/sim/report/*.rpt fpga/reports/cosim/
    cat fpga/reports/cosim/*cosim*.rpt | head -20
}
step_probe() { make -C fpga/probe xsim; }
step_bitstream() { cd fpga/vivado && vivado -mode batch -nojournal -log /w/fpga/reports/vivado.log -source kv260_bd.tcl; }
step_bitstream_fifo() { cd fpga/vivado && vivado -mode batch -nojournal -log /w/fpga/reports/vivado_fifo.log -source kv260_bd_fifo.tcl; }
case "$STEP" in
    hls) step_hls ;;
    cosim) step_cosim ;;
    probe) step_probe ;;
    bitstream) step_bitstream ;;
    bitstream-fifo) step_bitstream_fifo ;;
    all) step_hls; step_probe; step_bitstream ;;
    shell) exec bash ;;
    *) echo "unknown step $STEP (hls, cosim, probe, bitstream, bitstream-fifo, all, shell)"; exit 2 ;;
esac
EOF

mkdir -p "$ROOT/fpga/reports"
if [ -n "${NO_DOCKER:-}" ]; then
    exec bash -c "${SCRIPT//\/w/$ROOT}"
fi
VOL=${XILINX_VOLUME:-xilinx}; HOMEVOL=${XILINX_HOME_VOLUME:-xilinx-home}
if [ -d "$XILINX/Vivado/$VER" ]; then
    TOOLS=(-v "$XILINX":"$XILINX":ro)
elif [ "$XILINX" = /tools/Xilinx ] && docker volume inspect "$VOL" >/dev/null 2>&1; then
    TOOLS=(-v "$VOL":/tools/Xilinx:ro)
else
    echo "Vivado $VER not found under $XILINX or in the Docker volume '$VOL'"
    echo "  install it with: fpga/docker/install_vivado.sh path/to/FPGAs_AdaptiveSoCs_Unified_${VER}_*_Lin64.bin"; exit 1
fi
docker image inspect "$IMAGE" >/dev/null 2>&1 || docker build --platform linux/amd64 -t "$IMAGE" -f "$ROOT/fpga/docker/Dockerfile.vivado" "$ROOT/fpga/docker"
docker volume create "$HOMEVOL" >/dev/null   # ~/.Xilinx: keeps the Kria board files between runs
TTY=""; [ -t 0 ] && TTY="-it"
exec docker run --rm $TTY --platform linux/amd64 "${TOOLS[@]}" -v "$HOMEVOL":/root/.Xilinx -v "$ROOT":/w -w /w "$IMAGE" bash -c "$SCRIPT"

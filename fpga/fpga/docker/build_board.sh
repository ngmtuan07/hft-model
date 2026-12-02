#!/usr/bin/env bash
# Builds the KV260 board contestant in an aarch64 Ubuntu 22.04 container and checks the result.
#
#   fpga/docker/build_board.sh          -> fpga/board/build-kv260/board_contestant (static, Cortex-A53)
#
# Then copy it to the board:  scp fpga/board/build-kv260/board_contestant ubuntu@<board-ip>:~/
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
IMAGE=${IMAGE:-kv260-board-build}
docker info >/dev/null 2>&1 || { echo "Docker is not running: start Docker Desktop (or the docker daemon) first"; exit 1; }
docker build -q --platform linux/arm64 -t "$IMAGE" -f "$ROOT/fpga/docker/Dockerfile.board" "$ROOT/fpga/docker" >/dev/null
docker run --rm --platform linux/arm64 -v "$ROOT":/w -w /w/fpga/board "$IMAGE" \
    sh -c 'make B=build-kv260 TUNE=-mcpu=cortex-a53 LDFLAGS="-pthread -static" all && file build-kv260/board_contestant'
# quick check inside the same container: the binary starts and the C-model engine is bit-exact
if [ -f "$ROOT/output/fpga_vectors/stream_in.hex" ]; then
    docker run --rm --platform linux/arm64 -v "$ROOT":/w -w /w/fpga/board "$IMAGE" \
        ./build-kv260/board_contestant --engine model --selftest /w/output/fpga_vectors --selftest-max 20000
fi
echo "built fpga/board/build-kv260/board_contestant"

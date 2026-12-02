# FPGA board contestant (runs on the KV260's ARM).
#   make                 native build (any machine): build/board_contestant; use --engine model or sw off the board
#   make selftest        --engine model --selftest on the golden vectors (VEC=dir, default ../../output/fpga_vectors)
#   make latency         per-message latency, no networking, on THIS machine: sw (quote_core) + model engines ->
#                        ../../output/latency/<host>-{sw,model}.csv + summary (on the board use --engine pl, see KV260_BUILD.md)
#   make kv260           aarch64 Linux build for the board in Docker (Apple silicon or any machine with
#                        linux/arm64 emulation): build-kv260/board_contestant, statically linked, Cortex-A53 tuned
#   make kv260-native    the same, run ON the board (Ubuntu 22.04 for Kria: sudo apt install g++ make)
# Shared sources: ../../cpu-stoikov/include (contestant + order manager), ../../matching-engine/include
# (protocol, sockets), ../hls (quote engine + C model).
CXX ?= c++
ARCH := $(shell uname -m)
ifneq ($(filter arm64 aarch64,$(ARCH)),)
  TUNE ?= -mcpu=native
else
  TUNE ?= -march=native
endif
CXXFLAGS ?= -O3 -std=c++17 $(TUNE) -Wall -Wextra -Wno-unused-parameter -Wno-unknown-pragmas
LDFLAGS ?= -pthread
INC := -Iinclude -I../../cpu-stoikov/include -I../../matching-engine/include -I../hls
DEPS := $(wildcard include/*.hpp) $(wildcard ../../cpu-stoikov/include/*.hpp) $(wildcard ../../matching-engine/include/*.hpp) \
        ../hls/quote_engine.cpp ../hls/quote_engine.hpp ../hls/hls_compat.hpp
B ?= build
VEC ?= ../../output/fpga_vectors

all: $(B)/board_contestant

$(B)/board_contestant: src/board_contestant.cpp $(DEPS) | $(B)
	$(CXX) $(CXXFLAGS) $(INC) -o $@ $< $(LDFLAGS)

$(B):
	mkdir -p $(B)

selftest: $(B)/board_contestant
	./$(B)/board_contestant --engine model --selftest $(VEC)

HOST := $(shell hostname -s)
LAT := ../../output/latency
latency: $(B)/board_contestant
	mkdir -p $(LAT)
	./$(B)/board_contestant --engine sw --latency-bench $(VEC) --csv $(LAT)/$(HOST)-sw.csv
	./$(B)/board_contestant --engine model --latency-bench $(VEC) --csv $(LAT)/$(HOST)-model.csv
	../../cpu-stoikov/model/.venv/bin/python latency_summary.py $(LAT)/*.csv --out $(LAT) | tail -n +5

# aarch64 Ubuntu 22.04 container (same OS as the Kria image), static, Cortex-A53: fpga/docker/build_board.sh
kv260:
	../docker/build_board.sh

kv260-native:
	$(MAKE) B=build-kv260 TUNE=-mcpu=cortex-a53 all

clean:
	rm -rf build build-kv260

.PHONY: all selftest latency kv260 kv260-native clean

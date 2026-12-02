# CPU contestant: Avellaneda-Stoikov + CST market maker, same quote datapath as the FPGA.
#   make               build/stoikov_trader, build/test_parity
#   make test          unit tests (order manager, snipes, inventory rounding); no data needed
#   make check         bit-exact check against the golden-model vectors (VEC=dir, default ../output/fpga_vectors)
#   make race          exchange + this contestant + the reference trader, on this machine (see scripts/race_local.sh)
#   make linux         Linux build in Docker (output in build-linux/)
# Shared sources: the protocol and socket helpers live in ../matching-engine/include, the quote datapath
# in ../fpga/hls (the file the FPGA synthesizes). Nothing is duplicated, so the three can't drift apart.
CXX ?= c++
ARCH := $(shell uname -m)
ifneq ($(filter arm64 aarch64,$(ARCH)),)
  TUNE := -mcpu=native
else
  TUNE := -march=native
endif
CXXFLAGS ?= -O3 -std=c++17 $(TUNE) -Wall -Wextra -Wno-unused-parameter -Wno-unknown-pragmas
LDFLAGS ?= -pthread
INC := -Iinclude -I../matching-engine/include -I../fpga/hls
DEPS := $(wildcard include/*.hpp) $(wildcard ../matching-engine/include/*.hpp) ../fpga/hls/quote_engine.cpp \
        ../fpga/hls/quote_engine.hpp ../fpga/hls/hls_compat.hpp
B ?= build
VEC ?= ../output/fpga_vectors

all: $(B)/stoikov_trader $(B)/test_parity $(B)/test_orders

$(B)/stoikov_trader: src/stoikov_trader.cpp $(DEPS) | $(B)
	$(CXX) $(CXXFLAGS) $(INC) -o $@ $< $(LDFLAGS)

$(B)/test_parity: tests/test_parity.cpp $(DEPS) | $(B)
	$(CXX) $(CXXFLAGS) $(INC) -o $@ $< $(LDFLAGS)

$(B)/test_orders: tests/test_orders.cpp $(DEPS) | $(B)
	$(CXX) $(CXXFLAGS) $(INC) -o $@ $< $(LDFLAGS)

$(B):
	mkdir -p $(B)

test: $(B)/test_orders
	./$(B)/test_orders

check: $(B)/test_parity
	./$(B)/test_parity $(VEC)

race: all
	./scripts/race_local.sh

LINUX_IMAGE ?= gcc:14
linux:
	docker run --rm --pull=never -v $(abspath ..):/w -w /w/cpu-stoikov $(LINUX_IMAGE) make B=build-linux all

clean:
	rm -rf build build-linux

.PHONY: all test check race linux clean

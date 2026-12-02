# One command for every test in the repo.
#   make test         unit tests only, no data needed (~30 s): matching engine, order manager, protocol,
#                     cycle-counter and PS<->PL mailbox RTL (if Verilator is installed)
#   make check        test + bit-exact checks on the golden vectors + Python model tests (needs output/fpga_vectors
#                     and the Python venv; see README quick start)
#   make integration  scripted races I1-I6 (needs data/lobster INTC, ~3 minutes)
#   make all-tests    check + integration
PY := cpu-stoikov/model/.venv/bin/python
VEC := output/fpga_vectors
HAVE_VERILATOR := $(shell command -v verilator 2>/dev/null)

test:
	$(MAKE) -s -C matching-engine test
	$(MAKE) -s -C cpu-stoikov test
ifneq ($(HAVE_VERILATOR),)
	$(MAKE) -s -C fpga/probe lint sim | grep -E "passed|FAIL"
	$(MAKE) -s -C fpga/mailbox lint sim | grep -E "passed|FAIL"
else
	@echo "verilator not installed: skipping the cycle-counter and mailbox RTL tests"
endif

check: test
	@[ -f $(VEC)/stream_in.hex ] || { echo "missing $(VEC): run cpu-stoikov/model/scripts/export_fpga_vectors.py (README quick start)"; exit 1; }
	$(MAKE) -s -C fpga/hls csim VEC=$(abspath $(VEC))
	$(MAKE) -s -C cpu-stoikov check VEC=$(abspath $(VEC))
	$(MAKE) -s -C fpga/board selftest VEC=$(abspath $(VEC))
	@if [ -x $(PY) ]; then $(PY) -m pytest -q cpu-stoikov/model/tests; else echo "Python venv missing: skipping model tests"; fi

integration:
	tests/integration.sh

all-tests: check integration

.PHONY: test check integration all-tests

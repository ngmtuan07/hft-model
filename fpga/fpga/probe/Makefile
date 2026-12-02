# Cycle counter RTL: lint and simulate.
#   make lint    Verilator lint of the synthesizable module
#   make sim     Verilator 5 simulation of tb_latency_probe.sv (prints "all latency_probe tests passed")
#   make xsim    the same testbench in Vivado's simulator (on the Linux box with Vivado)
VERILATOR ?= verilator

lint:
	$(VERILATOR) --lint-only -Wall -Wno-DECLFILENAME -Wno-UNUSEDSIGNAL latency_probe.v --top-module latency_probe

sim:
	$(VERILATOR) --binary --timing -Wno-fatal -Wno-DECLFILENAME -Wno-UNUSEDSIGNAL -Wno-WIDTH --top-module tb_latency_probe \
	    -Mdir obj_dir tb_latency_probe.sv latency_probe.v -o tb
	./obj_dir/tb | tee sim.log
	@grep -q "all latency_probe tests passed" sim.log

xsim:
	xvlog latency_probe.v && xvlog -sv tb_latency_probe.sv && xelab -debug off tb_latency_probe -s tb && xsim tb -R | tee sim.log
	@grep -q "all latency_probe tests passed" sim.log

clean:
	rm -rf obj_dir sim.log xsim.dir *.jou *.pb *.wdb .Xil

.PHONY: lint sim xsim clean

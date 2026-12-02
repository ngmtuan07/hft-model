# Fast PS<->PL mailbox RTL: lint and simulate.
#   make lint    Verilator lint of the synthesizable module
#   make sim     Verilator 5 simulation of tb_axi_mailbox.sv (prints "all axi_mailbox tests passed")
VERILATOR ?= verilator

lint:
	$(VERILATOR) --lint-only -Wall -Wno-DECLFILENAME -Wno-UNUSEDSIGNAL axi_mailbox.v --top-module axi_mailbox

sim:
	$(VERILATOR) --binary --timing -Wno-fatal -Wno-DECLFILENAME -Wno-UNUSEDSIGNAL -Wno-WIDTH --top-module tb_axi_mailbox \
	    -Mdir obj_dir tb_axi_mailbox.sv axi_mailbox.v -o tb
	./obj_dir/tb | tee sim.log
	@grep -q "all axi_mailbox tests passed" sim.log

clean:
	rm -rf obj_dir sim.log

.PHONY: lint sim clean

# KV260 block design, fast path: quote engine + cycle counter, fed by the ARM through an AXI4 mailbox.
#
#   PS (ARM) --HPM1_FPD (AXI4, 128-bit, direct: no interconnect)--> axi_mailbox (0xB000_0000)
#                                                                     | 256b packet            ^ 128b answer
#                                                                     v                        |
#                                                          probe(in) -> quote_engine -> probe(out)
#   PS (ARM) --HPM0_FPD AXI-Lite (interconnect)--> cycle counter registers (0xA001_0000, unchanged)
#
# The ARM sends a packet with one 32-byte store (STP q0, q1) and gets the answer with one 16-byte load (LDR q):
# no AXI-Stream FIFO IP, no width converters, no interconnect on the hot path (error-log: "Decision: fast
# PS<->PL mailbox"). The engine IP, the probe and the clock are unchanged.
# The legacy FIFO path is kept as kv260_bd_fifo.tcl (board program: --pl-path fifo).
#
# Usage (Vivado 2023.2 with the Kria board files; run after `make -C fpga/hls hls`):
#   cd fpga/vivado && vivado -mode batch -source kv260_bd.tcl      (or fpga/docker/run_vivado.sh bitstream)
# Outputs overlay/quote_engine.bit and overlay/quote_engine.hwh (PYNQ loads both; same base name).
set root [file normalize [file dirname [info script]]]
set ip_repo [file normalize $root/../hls/quote_engine_prj/sol1/impl/ip]
set probe_src [file normalize $root/../probe/latency_probe.v]
set mbox_src [file normalize $root/../mailbox/axi_mailbox.v]
set pl_mhz 250   ;# Kria Ubuntu firmware: IOPLL = 1000 MHz, so PL0 can be 333, 250 or 200 MHz, not 300 (see error-log E9)
set mbox_base 0xB0000000
set probe_base 0xA0010000

if {![file exists $ip_repo]} { error "HLS IP not found at $ip_repo: run `make -C fpga/hls hls` first" }

create_project -force kv260_qe $root/kv260_qe -part xck26-sfvc784-2LV-c
if {[llength [get_board_parts -quiet *kv260_som*]] == 0} {
    puts "Kria KV260 board files not installed: trying the Xilinx board store"
    if {[catch {
        xhub::refresh_catalog [xhub::get_xstores xilinx_board_store]
        xhub::install [xhub::get_xitems -quiet *kv260_som*]
        set_param board.repoPaths [get_property LOCAL_ROOT_DIR [xhub::get_xstores xilinx_board_store]]
    } err]} { puts "board store install failed: $err" }
}
set bp [lindex [get_board_parts -quiet -latest_file_version *kv260_som*] 0]
if {$bp ne ""} { set_property board_part $bp [current_project] } else { puts "WARNING: Kria KV260 board files not found; continuing with the bare part" }
set_property ip_repo_paths $ip_repo [current_project]
update_ip_catalog
add_files -norecurse [list $probe_src $mbox_src]

create_bd_design qe

# ---- processing system: board preset, one PL clock; HPM0_FPD for the counter registers, HPM1_FPD (128-bit) for the mailbox
set ps [create_bd_cell -type ip -vlnv xilinx.com:ip:zynq_ultra_ps_e zynq_ultra_ps_e_0]
apply_bd_automation -rule xilinx.com:bd_rule:zynq_ultra_ps_e -config {apply_board_preset 1} $ps
set_property -dict [list CONFIG.PSU__USE__M_AXI_GP0 {1} CONFIG.PSU__USE__M_AXI_GP1 {1} CONFIG.PSU__USE__M_AXI_GP2 {0} \
    CONFIG.PSU__MAXIGP1__DATA_WIDTH {128} \
    CONFIG.PSU__FPGA_PL0_ENABLE {1} CONFIG.PSU__CRL_APB__PL0_REF_CTRL__FREQMHZ $pl_mhz] $ps
set act_mhz [get_property CONFIG.PSU__CRL_APB__PL0_REF_CTRL__ACT_FREQMHZ $ps]
if {$act_mhz eq ""} { set act_mhz $pl_mhz }
set clk_khz [expr {int(round($act_mhz * 1000.0))}]
puts "PL clock: requested $pl_mhz MHz, actual $act_mhz MHz -> CLK_KHZ $clk_khz"

# ---- mailbox (RTL module reference), quote engine (HLS), cycle counter (RTL module reference)
set mbox [create_bd_cell -type module -reference axi_mailbox mbox_0]
set qe [create_bd_cell -type ip -vlnv hftmodel:hls:quote_engine quote_engine_0]
set probe [create_bd_cell -type module -reference latency_probe probe_0]
set_property -dict [list CONFIG.IN_W {256} CONFIG.OUT_W {128} CONFIG.CLK_KHZ $clk_khz] $probe

# ---- streams: mailbox -> probe(in) -> engine -> probe(out) -> mailbox
connect_bd_intf_net [get_bd_intf_pins mbox_0/m_axis]        [get_bd_intf_pins probe_0/s_in]
connect_bd_intf_net [get_bd_intf_pins probe_0/m_in]         [get_bd_intf_pins quote_engine_0/s_in]
connect_bd_intf_net [get_bd_intf_pins quote_engine_0/s_out] [get_bd_intf_pins probe_0/s_out]
connect_bd_intf_net [get_bd_intf_pins probe_0/m_out]        [get_bd_intf_pins mbox_0/s_axis]

# ---- hot path: HPM1_FPD straight into the mailbox (same clock, so no clock converter is inserted either)
connect_bd_intf_net [get_bd_intf_pins zynq_ultra_ps_e_0/M_AXI_HPM1_FPD] [get_bd_intf_pins mbox_0/s_axi]

# ---- counter registers: AXI-Lite on HPM0_FPD (automation adds the interconnect and reset block, as before)
apply_bd_automation -rule xilinx.com:bd_rule:axi4 -config {Master /zynq_ultra_ps_e_0/M_AXI_HPM0_FPD Clk_master Auto Clk_slave Auto Clk_xbar Auto} \
    [get_bd_intf_pins probe_0/s_axi]

# ---- one clock, one reset for everything in the PL
set clk_net [get_bd_nets -of_objects [get_bd_pins zynq_ultra_ps_e_0/pl_clk0]]
foreach pin {zynq_ultra_ps_e_0/maxihpm1_fpd_aclk mbox_0/aclk quote_engine_0/ap_clk probe_0/aclk} {
    set p [get_bd_pins -quiet $pin]
    if {$p ne "" && [llength [get_bd_nets -quiet -of_objects $p]] == 0} { connect_bd_net -net $clk_net $p }
}
set rst_pin [get_bd_pins rst_ps8_0_*/peripheral_aresetn]
foreach pin {mbox_0/aresetn quote_engine_0/ap_rst_n probe_0/aresetn} {
    set p [get_bd_pins -quiet $pin]
    if {$p ne "" && [llength [get_bd_nets -quiet -of_objects $p]] == 0} {
        connect_bd_net -net [get_bd_nets -of_objects $rst_pin] $p
    }
}

# ---- addresses the board program expects (move the automatically assigned segments)
assign_bd_address
proc place_seg {slave_glob offset range} {
    set seg [get_bd_addr_segs -of_objects [get_bd_addr_segs $slave_glob]]
    set_property range $range $seg
    set_property offset $offset $seg
    puts "address: $seg at [get_property offset $seg] range [get_property range $seg]"
}
place_seg probe_0/s_axi/* $probe_base 16K
place_seg mbox_0/s_axi/* $mbox_base 4K

validate_bd_design
save_bd_design
make_wrapper -files [get_files qe.bd] -top
add_files -norecurse [glob $root/kv260_qe/kv260_qe.gen/sources_1/bd/qe/hdl/qe_wrapper.v]
set_property top qe_wrapper [current_fileset]

launch_runs impl_1 -to_step write_bitstream -jobs 8
wait_on_run impl_1
if {[get_property PROGRESS [get_runs impl_1]] ne "100%"} { error "implementation did not finish: see kv260_qe/kv260_qe.runs/impl_1" }

# ---- reports for fpga/reports (the latency report needs WNS and utilization)
open_run impl_1
file mkdir $root/../reports/impl
report_timing_summary -file $root/../reports/impl/timing_summary.rpt
report_utilization -file $root/../reports/impl/utilization.rpt
set wns [get_property STATS.WNS [get_runs impl_1]]
puts "post-route WNS: $wns ns at $act_mhz MHz"
if {$wns < 0} { puts "WARNING: timing not met; lower pl_mhz at the top of this script (200) and rerun" }

file mkdir $root/overlay
file copy -force [glob $root/kv260_qe/kv260_qe.runs/impl_1/*.bit] $root/overlay/quote_engine.bit
file copy -force [glob $root/kv260_qe/kv260_qe.gen/sources_1/bd/qe/hw_handoff/qe.hwh] $root/overlay/quote_engine.hwh
puts "overlay written to $root/overlay (CLK_KHZ $clk_khz, mailbox $mbox_base, probe $probe_base)"

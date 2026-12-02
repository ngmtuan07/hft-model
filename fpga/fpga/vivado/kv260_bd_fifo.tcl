# LEGACY KV260 block design (the AXI4-Stream FIFO path). Superseded by kv260_bd.tcl (the fast mailbox path);
# kept so the earlier measurements can be reproduced. Same design as commit 021dc5c's kv260_bd.tcl; only the
# project, overlay and report folders differ (kv260_qe_fifo/, overlay_fifo/, reports/impl_fifo/) so the two builds
# never overwrite each other. Board program: --pl-path fifo. Measured round trip ~343-375 cycles (error-log).
#
# KV260 block design: quote engine + cycle counter, driven from Linux by memory-mapped registers.
#
#   PS (ARM) --HPM0_FPD AXI-Lite--> AXI4-Stream FIFO (0xA000_0000) --32b--> width conv --256b--> probe(in) --> quote_engine
#                                   cycle counter regs (0xA001_0000)                                             |
#            <---------------------- AXI4-Stream FIFO <--32b-- width conv <--128b-- probe(out) <-----------------+
#
# The board contestant (fpga/board, AxisFifoTransport + Probe) uses exactly these addresses by default.
#
# Usage (Vivado 2023.2 or 2024.x with the Kria board files; run after `make -C fpga/hls hls`):
#   cd fpga/vivado && vivado -mode batch -source kv260_bd_fifo.tcl
# Outputs overlay_fifo/quote_engine.bit and overlay_fifo/quote_engine.hwh (PYNQ loads both; same base name).
#
# UNTESTED: written without access to Vivado. Expect to adjust IP version strings, the AXI-Stream FIFO
# property names, and possibly the board-part name for your release. Each step is separate so failures
# are easy to locate; open the project in the GUI (kv260_qe/kv260_qe.xpr) to inspect the diagram.
set root [file normalize [file dirname [info script]]]
set ip_repo [file normalize $root/../hls/quote_engine_prj/sol1/impl/ip]
set probe_src [file normalize $root/../probe/latency_probe.v]
set pl_mhz 250   ;# Kria Ubuntu firmware: IOPLL = 1000 MHz, so PL0 can be 333, 250 or 200 MHz, not 300 (see error-log E9)
set fifo_base 0xA0000000
set probe_base 0xA0010000

if {![file exists $ip_repo]} { error "HLS IP not found at $ip_repo: run `make -C fpga/hls hls` first" }

create_project -force kv260_qe_fifo $root/kv260_qe_fifo -part xck26-sfvc784-2LV-c
# Kria board files: installed from the Xilinx board store if missing (needs internet; or install once
# in the GUI: Tools -> Vivado Store -> Boards -> Kria KV260 Vision AI Starter Kit)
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
add_files -norecurse $probe_src

create_bd_design qe

# ---- processing system: board preset, one PL clock, HPM0_FPD master for the registers
set ps [create_bd_cell -type ip -vlnv xilinx.com:ip:zynq_ultra_ps_e zynq_ultra_ps_e_0]
apply_bd_automation -rule xilinx.com:bd_rule:zynq_ultra_ps_e -config {apply_board_preset 1} $ps
set_property -dict [list CONFIG.PSU__USE__M_AXI_GP0 {1} CONFIG.PSU__USE__M_AXI_GP1 {0} CONFIG.PSU__USE__M_AXI_GP2 {0} \
    CONFIG.PSU__FPGA_PL0_ENABLE {1} CONFIG.PSU__CRL_APB__PL0_REF_CTRL__FREQMHZ $pl_mhz] $ps
# the frequency the PS can actually make (e.g. 299.997 MHz): the cycle counter reports it to software
set act_mhz [get_property CONFIG.PSU__CRL_APB__PL0_REF_CTRL__ACT_FREQMHZ $ps]
if {$act_mhz eq ""} { set act_mhz $pl_mhz }
set clk_khz [expr {int(round($act_mhz * 1000.0))}]
puts "PL clock: requested $pl_mhz MHz, actual $act_mhz MHz -> CLK_KHZ $clk_khz"

# ---- AXI4-Stream FIFO: AXI4-Lite data interface (PG080), no TX control, store-and-forward
set fifo [create_bd_cell -type ip -vlnv xilinx.com:ip:axi_fifo_mm_s axi_fifo_mm_s_0]
set_property -dict [list CONFIG.C_DATA_INTERFACE_TYPE {0} CONFIG.C_USE_TX_CTRL {0} CONFIG.C_USE_RX_CUT_THROUGH {false} \
    CONFIG.C_TX_FIFO_DEPTH {512} CONFIG.C_RX_FIFO_DEPTH {512} CONFIG.C_HAS_AXIS_TKEEP {true}] $fifo

# ---- width converters: 8 x 32-bit beats <-> one 256-bit packet, one 128-bit answer -> 4 x 32-bit beats
set up [create_bd_cell -type ip -vlnv xilinx.com:ip:axis_dwidth_converter axis_up_32_256]
set_property -dict [list CONFIG.S_TDATA_NUM_BYTES {4} CONFIG.M_TDATA_NUM_BYTES {32} CONFIG.HAS_TLAST {1} CONFIG.HAS_TKEEP {1}] $up
set down [create_bd_cell -type ip -vlnv xilinx.com:ip:axis_dwidth_converter axis_down_128_32]
set_property -dict [list CONFIG.S_TDATA_NUM_BYTES {16} CONFIG.M_TDATA_NUM_BYTES {4} CONFIG.HAS_TLAST {1} CONFIG.HAS_TKEEP {1}] $down

# ---- quote engine (HLS) and the cycle counter (RTL module reference)
set qe [create_bd_cell -type ip -vlnv hftmodel:hls:quote_engine quote_engine_0]
set probe [create_bd_cell -type module -reference latency_probe probe_0]
set_property -dict [list CONFIG.IN_W {256} CONFIG.OUT_W {128} CONFIG.CLK_KHZ $clk_khz] $probe

# ---- streams: FIFO -> up -> probe(in) -> engine -> probe(out) -> down -> FIFO
connect_bd_intf_net [get_bd_intf_pins axi_fifo_mm_s_0/AXI_STR_TXD] [get_bd_intf_pins axis_up_32_256/S_AXIS]
connect_bd_intf_net [get_bd_intf_pins axis_up_32_256/M_AXIS]       [get_bd_intf_pins probe_0/s_in]
connect_bd_intf_net [get_bd_intf_pins probe_0/m_in]                [get_bd_intf_pins quote_engine_0/s_in]
connect_bd_intf_net [get_bd_intf_pins quote_engine_0/s_out]        [get_bd_intf_pins probe_0/s_out]
connect_bd_intf_net [get_bd_intf_pins probe_0/m_out]               [get_bd_intf_pins axis_down_128_32/S_AXIS]
connect_bd_intf_net [get_bd_intf_pins axis_down_128_32/M_AXIS]     [get_bd_intf_pins axi_fifo_mm_s_0/AXI_STR_RXD]

# ---- registers: both AXI-Lite slaves on HPM0_FPD (automation adds the interconnect and reset block)
apply_bd_automation -rule xilinx.com:bd_rule:axi4 -config {Master /zynq_ultra_ps_e_0/M_AXI_HPM0_FPD Clk_master Auto Clk_slave Auto Clk_xbar Auto} \
    [get_bd_intf_pins axi_fifo_mm_s_0/S_AXI]
apply_bd_automation -rule xilinx.com:bd_rule:axi4 -config {Master /zynq_ultra_ps_e_0/M_AXI_HPM0_FPD Clk_master Auto Clk_slave Auto Clk_xbar Auto} \
    [get_bd_intf_pins probe_0/s_axi]

# ---- one clock, one reset for everything in the PL
# (the AXI automation above already clocked the AXI-Lite slaves; the clkrst automation rule refuses pins
#  on a net that already exists, so wire the rest directly to the same clock net and reset)
set clk_net [get_bd_nets -of_objects [get_bd_pins zynq_ultra_ps_e_0/pl_clk0]]
foreach pin {axis_up_32_256/aclk axis_down_128_32/aclk quote_engine_0/ap_clk probe_0/aclk} {
    set p [get_bd_pins $pin]
    if {[llength [get_bd_nets -quiet -of_objects $p]] == 0} { connect_bd_net -net $clk_net $p }
}
set rst_pin [get_bd_pins rst_ps8_0_*/peripheral_aresetn]
foreach pin {axis_up_32_256/aresetn axis_down_128_32/aresetn quote_engine_0/ap_rst_n probe_0/aresetn} {
    set p [get_bd_pins -quiet $pin]
    if {$p ne "" && [llength [get_bd_nets -quiet -of_objects $p]] == 0} {
        connect_bd_net -net [get_bd_nets -of_objects $rst_pin] $p
    }
}

# ---- addresses the board contestant expects (the AXI automation already assigned both slaves somewhere:
#      move those segments rather than assigning them a second time)
assign_bd_address
proc place_seg {slave_glob offset range} {
    set seg [get_bd_addr_segs -of_objects [get_bd_addr_segs $slave_glob]]
    set_property range $range $seg
    set_property offset $offset $seg
    puts "address: $seg at [get_property offset $seg] range [get_property range $seg]"
}
# probe first: automation puts it at 0xA000_4000, inside the FIFO's 64K window
place_seg probe_0/s_axi/* $probe_base 16K
place_seg axi_fifo_mm_s_0/S_AXI/* $fifo_base 64K

validate_bd_design
save_bd_design
make_wrapper -files [get_files qe.bd] -top
add_files -norecurse [glob $root/kv260_qe_fifo/kv260_qe_fifo.gen/sources_1/bd/qe/hdl/qe_wrapper.v]
set_property top qe_wrapper [current_fileset]

launch_runs impl_1 -to_step write_bitstream -jobs 8
wait_on_run impl_1
if {[get_property PROGRESS [get_runs impl_1]] ne "100%"} { error "implementation did not finish: see kv260_qe_fifo/kv260_qe_fifo.runs/impl_1" }

# ---- reports for fpga/reports (the latency report needs WNS and utilization)
open_run impl_1
file mkdir $root/../reports/impl_fifo
report_timing_summary -file $root/../reports/impl_fifo/timing_summary.rpt
report_utilization -file $root/../reports/impl_fifo/utilization.rpt
set wns [get_property STATS.WNS [get_runs impl_1]]
puts "post-route WNS: $wns ns at $act_mhz MHz"
if {$wns < 0} { puts "WARNING: timing not met; lower pl_mhz at the top of this script (250, then 200) and rerun" }

file mkdir $root/overlay_fifo
file copy -force [glob $root/kv260_qe_fifo/kv260_qe_fifo.runs/impl_1/*.bit] $root/overlay_fifo/quote_engine.bit
file copy -force [glob $root/kv260_qe_fifo/kv260_qe_fifo.gen/sources_1/bd/qe/hw_handoff/qe.hwh] $root/overlay_fifo/quote_engine.hwh
puts "overlay written to $root/overlay_fifo (CLK_KHZ $clk_khz, FIFO $fifo_base, probe $probe_base)"

// Fast path between the ARM and the quote engine: an AXI4 (full, 128-bit) slave on M_AXI_HPM1_FPD, connected
// to the PS port directly, with no interconnect, AXI-Stream FIFO IP or width converters in between.
//
// It replaces the legacy path (axi_fifo_mm_s + 2 axis_dwidth_converters, behind the HPM0 interconnect), where
// one round trip took ~375 cycles: 9 AXI-Lite writes in, then 5 serialized AXI-Lite reads out
// (error-log: "Decision: fast PS<->PL mailbox"). Here the ARM does
//
//   send:    STP q0, q1, [base]       one 32-byte write (a 2-beat burst, or 2 single beats: both work)
//   receive: LDR q0, [base + 0x20]    one 16-byte read; poll it until word 3 bit 31 (valid) is set
//
// Register map (byte offsets in a 4 KB window; the hardware decodes addr[5:4], so the map repeats every 64 B):
//   0x00 IN_LO   W   packet bits 127:0   (words 0-3: header, w1..w3)
//   0x10 IN_HI   W   packet bits 255:128 (words 4-7). A write beat that writes byte 0x1F (wstrb[15] at 0x10)
//                    launches {IN_HI, IN_LO} into the engine as one 256-bit AXI-Stream beat (TLAST = 1). Bytes are
//                    merged by wstrb, so 32-bit writes work too, as long as word 7 is written last.
//                    Reads return the staged packet (debug).
//   0x20 OUT     R   head of the answer FIFO: words 0-2 = the engine's answer words 0-2 (header echo, bid, ask);
//                    word 3 = {valid, 15'b0, answers waiting [15:0]}. The engine's own word 3 is always 0, so
//                    nothing is lost. A FULL-WIDTH read (ARSIZE = 16 bytes) with valid set pops the answer;
//                    narrower reads only peek. Empty: all words 0 (valid clear).
//        OUT     W   in ACK mode only: any write here pops the head answer (the write is posted: no wait).
//   0x30 STATUS  R   word 0 = {ack_mode, 15'b0, answers waiting [15:0]}, word 1 packets launched (count),
//                    word 2 = 0x4D424F58 ("MBOX", so software can tell this overlay from the legacy one),
//                    word 3 = answers popped (count).
//        CTRL    W   bit 0 of word 0 = ACK mode. Default 0: a full-width read of OUT pops. ACK mode = 1: reads of
//                    OUT never pop and software pops with a write to OUT. ACK mode is the fallback in case the A53
//                    splits a 16-byte LDR q into narrower reads on this port (then no read is full width).
//
// Engine side: m_axis (256-bit) -> latency_probe -> quote_engine -> latency_probe -> s_axis (128-bit).
// Transmit FIFO 2^TX_LG packets, answer FIFO 2^RX_LG answers: bursts of up to 2^RX_LG packets in flight.
// One AXI transaction per channel at a time (the PS waits on READY; AXI allows it). INCR and FIXED bursts;
// WRAP is treated as INCR.
`timescale 1ns / 1ps
`default_nettype none

module axi_mailbox #(
    parameter integer ID_W   = 16,          // M_AXI_HPM1_FPD ID width
    parameter integer ADDR_W = 40,          // only addr[11:0] is used
    parameter integer TX_LG  = 4,
    parameter integer RX_LG  = 5
) (
    (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 aclk CLK" *)
    (* X_INTERFACE_PARAMETER = "ASSOCIATED_BUSIF s_axi:m_axis:s_axis, ASSOCIATED_RESET aresetn" *)
    input  wire              aclk,
    (* X_INTERFACE_INFO = "xilinx.com:signal:reset:1.0 aresetn RST" *)
    (* X_INTERFACE_PARAMETER = "POLARITY ACTIVE_LOW" *)
    input  wire              aresetn,
    // ---- AXI4 slave (128-bit)
    input  wire [ID_W-1:0]   s_axi_awid,
    input  wire [ADDR_W-1:0] s_axi_awaddr,
    input  wire [7:0]        s_axi_awlen,
    input  wire [2:0]        s_axi_awsize,
    input  wire [1:0]        s_axi_awburst,
    input  wire              s_axi_awlock,
    input  wire [3:0]        s_axi_awcache,
    input  wire [2:0]        s_axi_awprot,
    input  wire [3:0]        s_axi_awqos,
    input  wire              s_axi_awvalid,
    output wire              s_axi_awready,
    input  wire [127:0]      s_axi_wdata,
    input  wire [15:0]       s_axi_wstrb,
    input  wire              s_axi_wlast,
    input  wire              s_axi_wvalid,
    output wire              s_axi_wready,
    output reg  [ID_W-1:0]   s_axi_bid,
    output wire [1:0]        s_axi_bresp,
    output reg               s_axi_bvalid,
    input  wire              s_axi_bready,
    input  wire [ID_W-1:0]   s_axi_arid,
    input  wire [ADDR_W-1:0] s_axi_araddr,
    input  wire [7:0]        s_axi_arlen,
    input  wire [2:0]        s_axi_arsize,
    input  wire [1:0]        s_axi_arburst,
    input  wire              s_axi_arlock,
    input  wire [3:0]        s_axi_arcache,
    input  wire [2:0]        s_axi_arprot,
    input  wire [3:0]        s_axi_arqos,
    input  wire              s_axi_arvalid,
    output wire              s_axi_arready,
    output reg  [ID_W-1:0]   s_axi_rid,
    output reg  [127:0]      s_axi_rdata,
    output wire [1:0]        s_axi_rresp,
    output reg               s_axi_rlast,
    output reg               s_axi_rvalid,
    input  wire              s_axi_rready,
    // ---- packets to the engine (256-bit)
    output wire [255:0]      m_axis_tdata,
    output wire [31:0]       m_axis_tkeep,
    output wire              m_axis_tlast,
    output wire              m_axis_tvalid,
    input  wire              m_axis_tready,
    // ---- answers from the engine (128-bit)
    input  wire [127:0]      s_axis_tdata,
    input  wire [15:0]       s_axis_tkeep,
    input  wire              s_axis_tlast,
    input  wire              s_axis_tvalid,
    output wire              s_axis_tready
);
    localparam [31:0] MAGIC = 32'h4D424F58;   // "MBOX"
    assign s_axi_bresp = 2'b00;
    assign s_axi_rresp = 2'b00;

    // next beat address: aligned to the beat size, then one beat on (INCR/WRAP); FIXED stays put
    function [11:0] next_addr(input [11:0] a, input [2:0] size, input [1:0] burst);
        reg [11:0] bytes;
        begin
            bytes = 12'd1 << size;
            next_addr = (burst == 2'b00) ? a : ((a & ~(bytes - 12'd1)) + bytes);
        end
    endfunction

    // ================================================================ transmit FIFO (packets to the engine)
    localparam integer TX_N = 1 << TX_LG;
    reg [255:0]     tx_mem [0:TX_N-1];
    reg [TX_LG:0]   tx_wr, tx_rd;
    wire            tx_empty = (tx_wr == tx_rd);
    wire            tx_full  = (tx_wr[TX_LG] != tx_rd[TX_LG]) && (tx_wr[TX_LG-1:0] == tx_rd[TX_LG-1:0]);
    assign m_axis_tdata  = tx_mem[tx_rd[TX_LG-1:0]];
    assign m_axis_tkeep  = {32{1'b1}};
    assign m_axis_tlast  = 1'b1;
    assign m_axis_tvalid = !tx_empty;

    // ================================================================ write channel
    reg         aw_active;
    reg [11:0]  w_addr;
    reg [2:0]   w_size;
    reg [1:0]   w_burst;
    reg [127:0] in_lo, in_hi;
    reg [31:0]  launched;
    reg         ack_mode;
    assign s_axi_awready = !aw_active && !s_axi_bvalid;
    assign s_axi_wready  = aw_active && !tx_full;        // a beat may launch a packet: needs room

    wire        w_fire  = s_axi_wvalid && s_axi_wready;
    wire        w_lo    = (w_addr[5:4] == 2'd0);
    wire        w_hi    = (w_addr[5:4] == 2'd1);
    wire        launch  = w_fire && w_hi && s_axi_wstrb[15];
    reg [127:0] merged;
    integer b;
    always @* begin
        merged = w_hi ? in_hi : in_lo;
        for (b = 0; b < 16; b = b + 1) if (s_axi_wstrb[b]) merged[8*b +: 8] = s_axi_wdata[8*b +: 8];
    end

    always @(posedge aclk) begin
        if (launch) tx_mem[tx_wr[TX_LG-1:0]] <= {merged, in_lo};
    end
    always @(posedge aclk) begin
        if (!aresetn) begin
            aw_active    <= 1'b0;
            s_axi_bvalid <= 1'b0;
            s_axi_bid    <= {ID_W{1'b0}};
            w_addr <= 12'd0; w_size <= 3'd0; w_burst <= 2'd0;
            in_lo <= 128'd0; in_hi <= 128'd0;
            tx_wr <= 0; tx_rd <= 0;
            launched <= 32'd0;
            ack_mode <= 1'b0;
        end else begin
            if (s_axi_awvalid && s_axi_awready) begin
                aw_active <= 1'b1;
                w_addr    <= s_axi_awaddr[11:0];
                w_size    <= s_axi_awsize;
                w_burst   <= s_axi_awburst;
                s_axi_bid <= s_axi_awid;
            end
            if (w_fire) begin
                if (w_lo) in_lo <= merged;
                if (w_hi) in_hi <= merged;
                if (w_addr[5:4] == 2'd3 && s_axi_wstrb[0]) ack_mode <= s_axi_wdata[0];
                w_addr <= next_addr(w_addr, w_size, w_burst);
                if (s_axi_wlast) begin
                    aw_active    <= 1'b0;
                    s_axi_bvalid <= 1'b1;
                end
            end
            if (s_axi_bvalid && s_axi_bready) s_axi_bvalid <= 1'b0;
            if (launch) begin
                tx_wr    <= tx_wr + 1'b1;
                launched <= launched + 1'b1;
            end
            if (m_axis_tvalid && m_axis_tready) tx_rd <= tx_rd + 1'b1;
        end
    end

    // ================================================================ answer FIFO (words 0-2 only; word 3 is 0)
    localparam integer RX_N = 1 << RX_LG;
    reg [95:0]      rx_mem [0:RX_N-1];
    reg [RX_LG:0]   rx_wr, rx_rd;
    wire [RX_LG:0]  rx_level = rx_wr - rx_rd;
    wire            rx_empty = (rx_wr == rx_rd);
    wire            rx_full  = (rx_level == RX_N[RX_LG:0]);
    assign s_axis_tready = !rx_full;
    wire            rx_push  = s_axis_tvalid && s_axis_tready;
    always @(posedge aclk) begin
        if (rx_push) rx_mem[rx_wr[RX_LG-1:0]] <= s_axis_tdata[95:0];
    end
    wire [95:0]     rx_head  = rx_mem[rx_rd[RX_LG-1:0]];

    // ================================================================ read channel
    reg         ar_active;
    reg [11:0]  r_addr;
    reg [2:0]   r_size;
    reg [1:0]   r_burst;
    reg [7:0]   r_left;            // beats still to send after the one being loaded
    reg [31:0]  popped;
    assign s_axi_arready = !ar_active;

    wire        r_load = ar_active && (!s_axi_rvalid || s_axi_rready);   // put the next beat on the bus
    wire        r_out  = (r_addr[5:4] == 2'd2);
    wire        pop_rd = r_load && r_out && (r_size == 3'd4) && !rx_empty && !ack_mode;
    wire        pop_wr = w_fire && (w_addr[5:4] == 2'd2) && ack_mode && !rx_empty;   // exclusive with pop_rd
    wire [15:0] level16 = {{(15 - RX_LG){1'b0}}, rx_level};
    reg [127:0] r_word;
    always @* begin
        case (r_addr[5:4])
            2'd0: r_word = in_lo;
            2'd1: r_word = in_hi;
            2'd2: r_word = rx_empty ? 128'd0 : {1'b1, 15'd0, level16, rx_head};
            default: r_word = {popped, MAGIC, launched, {ack_mode, 15'd0, level16}};
        endcase
    end

    always @(posedge aclk) begin
        if (!aresetn) begin
            ar_active <= 1'b0;
            s_axi_rvalid <= 1'b0;
            s_axi_rlast  <= 1'b0;
            s_axi_rdata  <= 128'd0;
            s_axi_rid    <= {ID_W{1'b0}};
            r_addr <= 12'd0; r_size <= 3'd0; r_burst <= 2'd0; r_left <= 8'd0;
            rx_wr <= 0; rx_rd <= 0;
            popped <= 32'd0;
        end else begin
            if (rx_push) rx_wr <= rx_wr + 1'b1;
            // a beat taken by the master: clear first, so a new read accepted in the same cycle (arready is
            // high once the last beat is loaded) never sees the old beat again; a load below overrides this
            if (s_axi_rvalid && s_axi_rready) s_axi_rvalid <= 1'b0;
            if (s_axi_arvalid && s_axi_arready) begin
                ar_active <= 1'b1;
                r_addr    <= s_axi_araddr[11:0];
                r_size    <= s_axi_arsize;
                r_burst   <= s_axi_arburst;
                r_left    <= s_axi_arlen;
                s_axi_rid <= s_axi_arid;
            end else if (r_load) begin
                s_axi_rvalid <= 1'b1;
                s_axi_rdata  <= r_word;
                s_axi_rlast  <= (r_left == 8'd0);
                r_addr       <= next_addr(r_addr, r_size, r_burst);
                if (r_left == 8'd0) ar_active <= 1'b0;
                else r_left <= r_left - 8'd1;
            end
            if (pop_rd || pop_wr) begin
                rx_rd  <= rx_rd + 1'b1;
                popped <= popped + 1'b1;
            end
        end
    end
endmodule

`default_nettype wire

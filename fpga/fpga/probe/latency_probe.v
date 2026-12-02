// Cycle counter for the quote engine (fpga/PLAN.md section 4).
//
// Sits on the engine's input and output AXI-Stream links as pure wires (adds 0 cycles), timestamps every
// input handshake with a free-running 64-bit counter, and on the matching output handshake records
// latency = now - t_in for BOOK packets (type byte tdata[7:0] == 0). Packets leave the engine in order,
// one out per one in, so a small FIFO of input timestamps pairs them up.
//
// AXI4-Lite registers (32-bit, byte offsets):
//   0x00 CTRL      RW  bit0 = clear statistics (write 1; self-clearing), bit1 = enable measuring
//   0x04 CNT_LO    R   counter[31:0]; reading it latches counter[63:32] into CNT_HI
//   0x08 CNT_HI    R   latched counter[63:32]
//   0x0C LAST_LAT  R   cycles, last BOOK packet
//   0x10 LAST_SEQ  R   seq of that packet (tdata[31:8], 24 bits)
//   0x14 COUNT     R   BOOK packets measured
//   0x18 MIN       R   cycles (0xFFFFFFFF until the first packet)
//   0x1C MAX       R   cycles
//   0x20 SUM_LO    R   sum of latencies [31:0]
//   0x24 SUM_HI    R   [63:32]
//   0x28 CLK_KHZ   R   build-time constant: the clock this runs on, in kHz
//   0x2C LOG_COUNT R   BOOK packets logged since the last clear (keeps counting past the log size)
//   0x30 LAST_TIN  R   counter[31:0] when the last BOOK packet entered the engine (input handshake)
//   0x34 LAST_TOUT R   counter[31:0] when its answer left the engine (output handshake); LAST_TOUT - LAST_TIN = LAST_LAT.
//                      With CNT_LO reads by the ARM before writing and after reading, this splits the whole
//                      ARM -> fabric -> ARM round trip into stages on this one clock (board --latency-bench).
//   0x80+4i HIST[i] R  i = 0..31: packets with latency i cycles; HIST[32] (0x100): 32 cycles or more
//   0x2000+8n LOG[n]   per-message log, n = 0..LOG_N-1 (ring): packet k since the clear is at n = k mod LOG_N
//                      word 0 (0x2000+8n) = seq (24 bits), word 1 (0x2004+8n) = latency in cycles
//                      The log keeps every message even when packets arrive back to back faster than
//                      software can read LAST_LAT, so bursts are measured per message too.
// Reads take two cycles (the log is block RAM); the address space is 16 KB.
`timescale 1ns / 1ps
`default_nettype none

module latency_probe #(
    parameter integer IN_W    = 256,       // engine input packet width (bits)
    parameter integer OUT_W   = 128,       // engine output packet width (bits)
    parameter integer CLK_KHZ = 300000,
    parameter integer FIFO_LG = 4,         // timestamp FIFO depth = 2^FIFO_LG packets in flight
    parameter integer LOG_LG  = 10         // per-message log: 2^LOG_LG entries (1024 = one BRAM36 pair)
) (
    input  wire                 aclk,
    input  wire                 aresetn,
    // engine input link: s_in from the source, m_in to the engine
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 s_in TDATA" *)  input  wire [IN_W-1:0]   s_in_tdata,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 s_in TKEEP" *)  input  wire [IN_W/8-1:0] s_in_tkeep,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 s_in TSTRB" *)  input  wire [IN_W/8-1:0] s_in_tstrb,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 s_in TLAST" *)  input  wire              s_in_tlast,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 s_in TVALID" *) input  wire              s_in_tvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 s_in TREADY" *) output wire              s_in_tready,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 m_in TDATA" *)  output wire [IN_W-1:0]   m_in_tdata,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 m_in TKEEP" *)  output wire [IN_W/8-1:0] m_in_tkeep,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 m_in TSTRB" *)  output wire [IN_W/8-1:0] m_in_tstrb,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 m_in TLAST" *)  output wire              m_in_tlast,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 m_in TVALID" *) output wire              m_in_tvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 m_in TREADY" *) input  wire              m_in_tready,
    // engine output link: s_out from the engine, m_out to the sink
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 s_out TDATA" *)  input  wire [OUT_W-1:0]   s_out_tdata,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 s_out TKEEP" *)  input  wire [OUT_W/8-1:0] s_out_tkeep,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 s_out TSTRB" *)  input  wire [OUT_W/8-1:0] s_out_tstrb,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 s_out TLAST" *)  input  wire               s_out_tlast,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 s_out TVALID" *) input  wire               s_out_tvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 s_out TREADY" *) output wire               s_out_tready,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 m_out TDATA" *)  output wire [OUT_W-1:0]   m_out_tdata,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 m_out TKEEP" *)  output wire [OUT_W/8-1:0] m_out_tkeep,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 m_out TSTRB" *)  output wire [OUT_W/8-1:0] m_out_tstrb,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 m_out TLAST" *)  output wire               m_out_tlast,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 m_out TVALID" *) output wire               m_out_tvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 m_out TREADY" *) input  wire               m_out_tready,
    // AXI4-Lite slave
    input  wire [13:0] s_axi_awaddr,
    input  wire        s_axi_awvalid,
    output reg         s_axi_awready,
    input  wire [31:0] s_axi_wdata,
    input  wire [3:0]  s_axi_wstrb,
    input  wire        s_axi_wvalid,
    output reg         s_axi_wready,
    output wire [1:0]  s_axi_bresp,
    output reg         s_axi_bvalid,
    input  wire        s_axi_bready,
    input  wire [13:0] s_axi_araddr,
    input  wire        s_axi_arvalid,
    output reg         s_axi_arready,
    output reg  [31:0] s_axi_rdata,
    output wire [1:0]  s_axi_rresp,
    output reg         s_axi_rvalid,
    input  wire        s_axi_rready
);
    // ---------------------------------------------------------------- passthrough (0 cycles)
    assign m_in_tdata   = s_in_tdata;
    assign m_in_tkeep   = s_in_tkeep;
    assign m_in_tstrb   = s_in_tstrb;
    assign m_in_tlast   = s_in_tlast;
    assign m_in_tvalid  = s_in_tvalid;
    assign s_in_tready  = m_in_tready;
    assign m_out_tdata  = s_out_tdata;
    assign m_out_tkeep  = s_out_tkeep;
    assign m_out_tstrb  = s_out_tstrb;
    assign m_out_tlast  = s_out_tlast;
    assign m_out_tvalid = s_out_tvalid;
    assign s_out_tready = m_out_tready;

    wire in_fire  = s_in_tvalid & m_in_tready;
    wire out_fire = s_out_tvalid & m_out_tready;

    // ---------------------------------------------------------------- free-running counter
    reg [63:0] counter;
    always @(posedge aclk) begin
        if (!aresetn) counter <= 64'd0;
        else          counter <= counter + 64'd1;
    end

    // ---------------------------------------------------------------- input timestamps, in order
    localparam integer DEPTH = 1 << FIFO_LG;
    reg [63:0]        ts_mem   [0:DEPTH-1];
    reg [23:0]        seq_mem  [0:DEPTH-1];
    reg               book_mem [0:DEPTH-1];
    reg [FIFO_LG:0]   wr_ptr, rd_ptr;              // one extra bit tells full from empty
    wire              fifo_empty = (wr_ptr == rd_ptr);

    always @(posedge aclk) begin
        if (in_fire) begin
            ts_mem[wr_ptr[FIFO_LG-1:0]]   <= counter;
            seq_mem[wr_ptr[FIFO_LG-1:0]]  <= s_in_tdata[31:8];
            book_mem[wr_ptr[FIFO_LG-1:0]] <= (s_in_tdata[7:0] == 8'd0);
        end
    end
    always @(posedge aclk) begin
        if (!aresetn) begin
            wr_ptr <= 0;
            rd_ptr <= 0;
        end else begin
            if (in_fire) wr_ptr <= wr_ptr + 1'b1;
            if (out_fire && !fifo_empty) rd_ptr <= rd_ptr + 1'b1;
        end
    end

    // head of the FIFO = the packet now leaving the engine
    wire [63:0] head_ts   = ts_mem[rd_ptr[FIFO_LG-1:0]];
    wire [23:0] head_seq  = seq_mem[rd_ptr[FIFO_LG-1:0]];
    wire        head_book = book_mem[rd_ptr[FIFO_LG-1:0]];
    wire        measure   = out_fire && !fifo_empty && head_book;

    // ---------------------------------------------------------------- statistics
    reg        enable;
    reg        clear_pulse;
    reg [31:0] last_lat, count, min_lat, max_lat;
    reg [23:0] last_seq;
    reg [31:0] last_tin, last_tout;   // counter[31:0] at the last BOOK packet's input / output handshake
    reg [63:0] sum_lat;
    reg [31:0] hist [0:32];
    reg [31:0] log_count;
    integer i;

    // Timing: the statistics are updated through a 3-stage pipeline so nothing long sits between the
    // handshake and the 1,056 histogram flip-flops (one combinational path did LUTRAM read + 64-bit subtract
    // + bin decode + min/max/sum before, ~5.8 ns). The MEASURED latency is unchanged: both timestamps are
    // still captured on their handshake cycles; only the registers update 3 cycles later.
    // stage 0: capture on the output handshake
    reg        s0_valid;
    reg [63:0] s0_now, s0_ts;
    reg [23:0] s0_seq;
    // stage 1: 64-bit difference
    reg        s1_valid;
    reg [63:0] s1_lat64;
    reg [23:0] s1_seq;
    reg [31:0] s1_tin, s1_tout;
    // stage 2: saturated 32-bit latency and the one-hot histogram bin
    reg        s2_valid;
    reg [31:0] s2_lat;
    reg [23:0] s2_seq;
    reg [32:0] s2_bin;
    reg [31:0] s2_tin, s2_tout;
    always @(posedge aclk) begin
        if (!aresetn || clear_pulse) begin   // a clear also drops measurements still in flight
            s0_valid <= 1'b0;
            s1_valid <= 1'b0;
            s2_valid <= 1'b0;
        end else begin
            s0_valid <= measure && enable;
            s0_now   <= counter;
            s0_ts    <= head_ts;
            s0_seq   <= head_seq;
            s1_valid <= s0_valid;
            s1_lat64 <= s0_now - s0_ts;
            s1_seq   <= s0_seq;
            s1_tin   <= s0_ts[31:0];
            s1_tout  <= s0_now[31:0];
            s2_valid <= s1_valid;
            s2_lat   <= (s1_lat64[63:32] != 32'd0) ? 32'hFFFFFFFF : s1_lat64[31:0];
            s2_seq   <= s1_seq;
            s2_tin   <= s1_tin;
            s2_tout  <= s1_tout;
            for (i = 0; i < 32; i = i + 1) s2_bin[i] <= (s1_lat64[63:5] == 59'd0) && (s1_lat64[4:0] == i[4:0]);
            s2_bin[32] <= (s1_lat64[63:5] != 59'd0);
        end
    end

    // stage 3: statistics (each histogram counter has its own incrementer and a registered enable)
    always @(posedge aclk) begin
        if (!aresetn || clear_pulse) begin
            last_lat <= 0;
            last_seq <= 0;
            last_tin <= 0;
            last_tout <= 0;
            count    <= 0;
            min_lat  <= 32'hFFFFFFFF;
            max_lat  <= 0;
            sum_lat  <= 0;
            for (i = 0; i <= 32; i = i + 1) hist[i] <= 0;
            log_count <= 0;
        end else if (s2_valid) begin
            log_count <= log_count + 1'b1;
            last_lat <= s2_lat;
            last_seq <= s2_seq;
            last_tin <= s2_tin;
            last_tout <= s2_tout;
            count    <= count + 1'b1;
            if (s2_lat < min_lat) min_lat <= s2_lat;
            if (s2_lat > max_lat) max_lat <= s2_lat;
            sum_lat  <= sum_lat + {32'd0, s2_lat};
            for (i = 0; i <= 32; i = i + 1) if (s2_bin[i]) hist[i] <= hist[i] + 1'b1;
        end
    end

    // ---------------------------------------------------------------- per-message log (block RAM)
    localparam integer LOG_N = 1 << LOG_LG;
    reg [55:0] log_mem [0:LOG_N-1];               // {seq[23:0], latency[31:0]}
    reg [55:0] log_q;
    always @(posedge aclk) begin
        if (s2_valid && !clear_pulse) log_mem[log_count[LOG_LG-1:0]] <= {s2_seq, s2_lat};
        log_q <= log_mem[s_axi_araddr[LOG_LG+2:3]];   // registered read: data one cycle after the address
    end

    // ---------------------------------------------------------------- AXI4-Lite
    assign s_axi_bresp = 2'b00;
    assign s_axi_rresp = 2'b00;
    reg [31:0] cnt_hi_latch;

    // write: accept address and data together, one transaction at a time
    always @(posedge aclk) begin
        if (!aresetn) begin
            s_axi_awready <= 1'b0;
            s_axi_wready  <= 1'b0;
            s_axi_bvalid  <= 1'b0;
            enable        <= 1'b1;
            clear_pulse   <= 1'b0;
        end else begin
            clear_pulse <= 1'b0;
            if (s_axi_awvalid && s_axi_wvalid && !s_axi_awready && !s_axi_bvalid) begin
                s_axi_awready <= 1'b1;
                s_axi_wready  <= 1'b1;
                if (s_axi_awaddr[13:2] == 12'd0 && s_axi_wstrb[0]) begin
                    enable      <= s_axi_wdata[1];
                    clear_pulse <= s_axi_wdata[0];
                end
            end else begin
                s_axi_awready <= 1'b0;
                s_axi_wready  <= 1'b0;
            end
            if (s_axi_awready) s_axi_bvalid <= 1'b1;
            else if (s_axi_bvalid && s_axi_bready) s_axi_bvalid <= 1'b0;
        end
    end

    // read: cycle 1 accepts the address (and starts the log RAM read), cycle 2 returns the data
    reg [11:0] ra_q;                                  // word address of the accepted read
    reg        rd_stage;
    wire [9:0] hidx = ra_q[9:0] - 10'd32;            // HIST[i] at word 32 + i
    always @(posedge aclk) begin
        if (!aresetn) begin
            s_axi_arready <= 1'b0;
            s_axi_rvalid  <= 1'b0;
            s_axi_rdata   <= 32'd0;
            cnt_hi_latch  <= 32'd0;
            ra_q          <= 12'd0;
            rd_stage      <= 1'b0;
        end else begin
            s_axi_arready <= 1'b0;
            if (s_axi_arvalid && !s_axi_arready && !rd_stage && !s_axi_rvalid) begin
                s_axi_arready <= 1'b1;
                ra_q          <= s_axi_araddr[13:2];
                rd_stage      <= 1'b1;
            end else if (rd_stage) begin
                rd_stage     <= 1'b0;
                s_axi_rvalid <= 1'b1;
                if (ra_q[11]) s_axi_rdata <= ra_q[0] ? log_q[31:0] : {8'd0, log_q[55:32]};   // LOG window
                else case (ra_q)
                    12'd0:  s_axi_rdata <= {30'd0, enable, 1'b0};
                    12'd1:  begin s_axi_rdata <= counter[31:0]; cnt_hi_latch <= counter[63:32]; end
                    12'd2:  s_axi_rdata <= cnt_hi_latch;
                    12'd3:  s_axi_rdata <= last_lat;
                    12'd4:  s_axi_rdata <= {8'd0, last_seq};
                    12'd5:  s_axi_rdata <= count;
                    12'd6:  s_axi_rdata <= min_lat;
                    12'd7:  s_axi_rdata <= max_lat;
                    12'd8:  s_axi_rdata <= sum_lat[31:0];
                    12'd9:  s_axi_rdata <= sum_lat[63:32];
                    12'd10: s_axi_rdata <= CLK_KHZ;
                    12'd11: s_axi_rdata <= log_count;
                    12'd12: s_axi_rdata <= last_tin;
                    12'd13: s_axi_rdata <= last_tout;
                    default: s_axi_rdata <= (ra_q >= 12'd32 && ra_q <= 12'd64) ? hist[hidx[5:0]] : 32'd0;
                endcase
            end else if (s_axi_rvalid && s_axi_rready) begin
                s_axi_rvalid <= 1'b0;
            end
        end
    end
endmodule

`default_nettype wire

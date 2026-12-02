// Testbench for latency_probe.v. Runs in Verilator 5 (make -C fpga/probe sim) or Vivado xsim.
//
// A behavioural "engine" between m_in and s_out delays each packet by a programmable number of cycles
// and can be stalled at its output (m_out_tready low). The testbench measures every packet's latency
// itself (output handshake cycle - input handshake cycle) and checks the probe's registers against it.
`timescale 1ns / 1ps

module tb_latency_probe;
    localparam integer IN_W = 256, OUT_W = 128, CLK_KHZ = 299997;

    reg clk = 0, rstn = 0;
    always #5 clk = ~clk;

    // source -> probe(in) -> engine -> probe(out) -> sink
    reg  [IN_W-1:0]  src_tdata = 0;
    reg              src_tvalid = 0;
    wire             src_tready;
    wire [IN_W-1:0]  eng_in_tdata;
    wire             eng_in_tvalid;
    reg              eng_in_tready = 1;
    reg  [OUT_W-1:0] eng_out_tdata = 0;
    reg              eng_out_tvalid = 0;
    wire             eng_out_tready;
    wire [OUT_W-1:0] sink_tdata;
    wire             sink_tvalid;
    reg              sink_tready = 1;

    reg  [13:0] awaddr = 0, araddr = 0;
    reg         awvalid = 0, wvalid = 0, bready = 0, arvalid = 0, rready = 0;
    reg  [31:0] wdata = 0;
    wire        awready, wready, bvalid, arready, rvalid;
    wire [1:0]  bresp, rresp;
    wire [31:0] rdata;

    latency_probe #(.IN_W(IN_W), .OUT_W(OUT_W), .CLK_KHZ(CLK_KHZ)) dut (
        .aclk(clk), .aresetn(rstn),
        .s_in_tdata(src_tdata), .s_in_tkeep({IN_W/8{1'b1}}), .s_in_tstrb({IN_W/8{1'b1}}), .s_in_tlast(1'b1),
        .s_in_tvalid(src_tvalid), .s_in_tready(src_tready),
        .m_in_tdata(eng_in_tdata), .m_in_tkeep(), .m_in_tstrb(), .m_in_tlast(), .m_in_tvalid(eng_in_tvalid), .m_in_tready(eng_in_tready),
        .s_out_tdata(eng_out_tdata), .s_out_tkeep({OUT_W/8{1'b1}}), .s_out_tstrb({OUT_W/8{1'b1}}), .s_out_tlast(1'b1),
        .s_out_tvalid(eng_out_tvalid), .s_out_tready(eng_out_tready),
        .m_out_tdata(sink_tdata), .m_out_tkeep(), .m_out_tstrb(), .m_out_tlast(), .m_out_tvalid(sink_tvalid), .m_out_tready(sink_tready),
        .s_axi_awaddr(awaddr), .s_axi_awvalid(awvalid), .s_axi_awready(awready), .s_axi_wdata(wdata), .s_axi_wstrb(4'hF),
        .s_axi_wvalid(wvalid), .s_axi_wready(wready), .s_axi_bresp(bresp), .s_axi_bvalid(bvalid), .s_axi_bready(bready),
        .s_axi_araddr(araddr), .s_axi_arvalid(arvalid), .s_axi_arready(arready), .s_axi_rdata(rdata), .s_axi_rresp(rresp),
        .s_axi_rvalid(rvalid), .s_axi_rready(rready));

    // ---- cycle count seen by the testbench
    longint cyc = 0;
    always @(posedge clk) cyc <= cyc + 1;

    // ---- behavioural engine: packet i leaves no earlier than delay cycles after it entered, in order
    integer delay = 7;
    longint  q_due [$];
    reg [IN_W-1:0] q_data [$];
    always @(posedge clk) begin
        if (eng_in_tvalid && eng_in_tready) begin
            q_due.push_back(cyc + delay);
            q_data.push_back(eng_in_tdata);
        end
        if (eng_out_tvalid && eng_out_tready) begin
            void'(q_due.pop_front());
            void'(q_data.pop_front());
        end
    end
    // outputs change only at the falling edge, so they are stable at every rising edge
    always @(negedge clk) begin
        eng_out_tvalid <= (q_due.size() > 0) && (q_due[0] <= cyc);
        eng_out_tdata  <= (q_due.size() > 0) ? q_data[0][OUT_W-1:0] : '0;
    end

    // ---- testbench's own measurement
    longint in_ts [$];
    reg     in_book [$];
    reg [23:0] in_seq [$];
    longint exp_count = 0, exp_sum = 0, exp_min = 64'hFFFFFFFF, exp_max = 0, exp_last = 0;
    longint exp_hist [0:32];
    reg [23:0] exp_last_seq = 0;
    longint in_cnt [$];                  // the probe's counter at each input handshake (for LAST_TIN / LAST_TOUT)
    longint exp_last_tin = 0, exp_last_tout = 0;
    longint exp_log_lat [$];             // every measured BOOK packet since the last clear, in order
    reg [23:0] exp_log_seq [$];
    always @(posedge clk) begin
        if (src_tvalid && src_tready) begin
            in_ts.push_back(cyc);
            in_book.push_back(src_tdata[7:0] == 8'd0);
            in_seq.push_back(src_tdata[31:8]);
            in_cnt.push_back(dut.counter);
        end
        if (sink_tvalid && sink_tready) begin
            automatic longint l = cyc - in_ts[0];
            if (in_book[0]) begin
                exp_count++; exp_sum += l; exp_last = l; exp_last_seq = in_seq[0];
                exp_last_tin = in_cnt[0] & 64'hFFFFFFFF; exp_last_tout = dut.counter & 64'hFFFFFFFF;
                if (l < exp_min) exp_min = l;
                if (l > exp_max) exp_max = l;
                exp_hist[l >= 32 ? 32 : l]++;
                exp_log_lat.push_back(l);
                exp_log_seq.push_back(in_seq[0]);
            end
            void'(in_ts.pop_front()); void'(in_book.pop_front()); void'(in_seq.pop_front()); void'(in_cnt.pop_front());
        end
    end

    // ---- AXI-Lite helpers: drive and sample at the falling edge (DUT outputs are stable there)
    task automatic axi_write(input [13:0] a, input [31:0] d);
        @(negedge clk); awaddr = a; wdata = d; awvalid = 1; wvalid = 1;
        @(negedge clk); while (!awready) @(negedge clk);
        awvalid = 0; wvalid = 0;
        while (!bvalid) @(negedge clk);
        bready = 1; @(negedge clk); bready = 0;
    endtask
    task automatic axi_read(input [13:0] a, output [31:0] d);
        @(negedge clk); araddr = a; arvalid = 1;
        @(negedge clk); while (!arready) @(negedge clk);
        arvalid = 0;
        while (!rvalid) @(negedge clk);
        d = rdata;
        rready = 1; @(negedge clk); rready = 0;
    endtask

    integer errors = 0;
    task automatic expect_eq(input string what, input longint got, input longint exp);
        if (got !== exp) begin $display("FAIL %s: got %0d expected %0d", what, got, exp); errors++; end
    endtask

    // ---- traffic
    task automatic send(input integer n, input [7:0] typ, input integer first_seq, input integer gap);
        for (integer k = 0; k < n; k++) begin
            @(negedge clk);
            src_tdata = '0;
            src_tdata[7:0] = typ;
            src_tdata[31:8] = first_seq + k;
            src_tvalid = 1;
            do @(posedge clk); while (!src_tready);
            @(negedge clk); src_tvalid = 0;
            repeat (gap) @(posedge clk);
        end
    endtask
    task automatic drain();
        while (q_due.size() > 0 || in_ts.size() > 0) @(posedge clk);
        repeat (8) @(posedge clk);        // the statistics pipeline updates a few cycles after the handshake
    endtask
    task automatic check_stats(input string tag);
        reg [31:0] v;
        axi_read(14'h14, v); expect_eq({tag, " COUNT"}, v, exp_count);
        axi_read(14'h0C, v); expect_eq({tag, " LAST_LAT"}, v, exp_last);
        axi_read(14'h10, v); expect_eq({tag, " LAST_SEQ"}, v, exp_last_seq);
        axi_read(14'h30, v); expect_eq({tag, " LAST_TIN"}, v, exp_last_tin);
        axi_read(14'h34, v); expect_eq({tag, " LAST_TOUT"}, v, exp_last_tout);
        expect_eq({tag, " LAST_TOUT - LAST_TIN"}, (exp_last_tout - exp_last_tin) & 64'hFFFFFFFF, exp_last & 64'hFFFFFFFF);
        axi_read(14'h18, v); expect_eq({tag, " MIN"}, v, exp_min);
        axi_read(14'h1C, v); expect_eq({tag, " MAX"}, v, exp_max);
        axi_read(14'h20, v); expect_eq({tag, " SUM_LO"}, v, exp_sum & 32'hFFFFFFFF);
        for (integer b = 0; b <= 32; b++) begin
            axi_read(14'h80 + 4 * b, v);
            expect_eq($sformatf("%s HIST[%0d]", tag, b), v, exp_hist[b]);
        end
        check_log(tag);
    endtask
    // per-message log: entry for packet k (since the clear) at index k mod 1024
    task automatic check_log(input string tag);
        reg [31:0] v, n;
        integer first;
        axi_read(14'h2C, n); expect_eq({tag, " LOG_COUNT"}, n, exp_log_lat.size());
        first = exp_log_lat.size() > 1024 ? exp_log_lat.size() - 1024 : 0;   // older entries were overwritten
        for (integer k = first; k < exp_log_lat.size(); k++) begin
            axi_read(14'h2000 + 8 * (k % 1024), v); expect_eq($sformatf("%s LOG[%0d].seq", tag, k), v, exp_log_seq[k]);
            axi_read(14'h2004 + 8 * (k % 1024), v); expect_eq($sformatf("%s LOG[%0d].lat", tag, k), v, exp_log_lat[k]);
        end
    endtask
    task automatic clear_all();
        axi_write(14'h00, 32'h3);
        exp_count = 0; exp_sum = 0; exp_min = 64'hFFFFFFFF; exp_max = 0; exp_last = 0; exp_last_seq = 0; exp_last_tin = 0; exp_last_tout = 0;
        exp_log_lat.delete(); exp_log_seq.delete();
        for (integer b = 0; b <= 32; b++) exp_hist[b] = 0;
    endtask

    initial begin
        reg [31:0] v, lo1, lo2, hi;
        for (integer b = 0; b <= 32; b++) exp_hist[b] = 0;
        repeat (4) @(posedge clk);
        rstn = 1;
        repeat (2) @(posedge clk);

        axi_read(14'h28, v); expect_eq("CLK_KHZ", v, CLK_KHZ);
        axi_read(14'h18, v); expect_eq("MIN after reset", v, 32'hFFFFFFFF);

        // 1. fixed latency, back to back at one packet per cycle (II=1)
        delay = 7;
        send(1, 8'd1, 0, 0);                 // a PARAM packet: not measured
        send(20, 8'd2, 1, 0);                // LUT packets: not measured
        send(100, 8'd0, 1000, 0);            // BOOK packets
        drain();
        check_stats("fixed");
        expect_eq("fixed min==max==7", exp_min == 7 && exp_max == 7, 1);

        // 2. output back-pressure: the sink stalls, latencies grow and vary
        clear_all();
        fork
            send(60, 8'd0, 5000, 1);
            begin repeat (40) begin @(negedge clk); sink_tready = ($urandom % 3) != 0; end sink_tready = 1; end
        join
        drain();
        check_stats("backpressure");

        // 3. long latency lands in the overflow bin
        clear_all();
        delay = 40;
        send(5, 8'd0, 9000, 2);
        drain();
        check_stats("overflow");
        expect_eq("overflow bin", exp_hist[32], 5);

        // 3b. more messages than the log holds: the ring keeps the newest 1024, LOG_COUNT keeps counting
        clear_all();
        delay = 5;
        send(1100, 8'd0, 20000, 0);
        drain();
        check_stats("log wrap");

        // 4. disabled: nothing counted
        axi_write(14'h00, 32'h1);            // clear, enable = 0
        clear_all();
        axi_write(14'h00, 32'h0);
        delay = 7;
        send(10, 8'd0, 100, 0);
        drain();
        axi_read(14'h14, v); expect_eq("disabled COUNT", v, 0);
        axi_write(14'h00, 32'h2);            // re-enable

        // 5. counter: LO then HI is one consistent 64-bit value that keeps increasing
        axi_read(14'h04, lo1); axi_read(14'h08, hi);
        axi_read(14'h04, lo2);
        expect_eq("counter increases", lo2 > lo1, 1);
        expect_eq("counter hi (short sim)", hi, 0);

        if (errors == 0) $display("all latency_probe tests passed");
        else $display("%0d latency_probe checks FAILED", errors);
        $finish;
    end

    initial begin #2000000; $display("FAIL: timeout"); $finish; end
endmodule

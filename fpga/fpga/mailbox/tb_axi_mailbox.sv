// Testbench for axi_mailbox.v: drives the AXI4 slave the way the A53 does (STP q0,q1 as one 2-beat burst or as
// two single beats, LDR q polling) and also with 32-bit accesses, against a behavioural engine with a fixed delay
// and random back-pressure. Checks every answer, in order, the valid flag, the waiting count, pop-only-on-full-
// width-reads, STATUS, and bursts that fill the answer FIFO.
// Run: make -C fpga/mailbox sim   (prints "all axi_mailbox tests passed")
`timescale 1ns / 1ps

module tb_axi_mailbox;
    reg clk = 0, rstn = 0;
    always #2 clk = ~clk;

    reg  [15:0]  awid = 0, arid = 0;
    reg  [39:0]  awaddr = 0, araddr = 0;
    reg  [7:0]   awlen = 0, arlen = 0;
    reg  [2:0]   awsize = 4, arsize = 4;
    reg  [1:0]   awburst = 1, arburst = 1;
    reg          awvalid = 0, wvalid = 0, wlast = 0, bready = 0, arvalid = 0, rready = 0;
    reg  [127:0] wdata = 0;
    reg  [15:0]  wstrb = 0;
    wire         awready, wready, bvalid, arready, rvalid, rlast;
    wire [15:0]  bid, rid;
    wire [1:0]   bresp, rresp;
    wire [127:0] rdata;
    wire [255:0] m_tdata;
    wire         m_tvalid, m_tlast;
    wire [31:0]  m_tkeep;
    reg          m_tready = 1;
    reg  [127:0] s_tdata = 0;
    reg          s_tvalid = 0;
    wire         s_tready;

    axi_mailbox dut (
        .aclk(clk), .aresetn(rstn),
        .s_axi_awid(awid), .s_axi_awaddr(awaddr), .s_axi_awlen(awlen), .s_axi_awsize(awsize), .s_axi_awburst(awburst),
        .s_axi_awlock(1'b0), .s_axi_awcache(4'd0), .s_axi_awprot(3'd0), .s_axi_awqos(4'd0),
        .s_axi_awvalid(awvalid), .s_axi_awready(awready),
        .s_axi_wdata(wdata), .s_axi_wstrb(wstrb), .s_axi_wlast(wlast), .s_axi_wvalid(wvalid), .s_axi_wready(wready),
        .s_axi_bid(bid), .s_axi_bresp(bresp), .s_axi_bvalid(bvalid), .s_axi_bready(bready),
        .s_axi_arid(arid), .s_axi_araddr(araddr), .s_axi_arlen(arlen), .s_axi_arsize(arsize), .s_axi_arburst(arburst),
        .s_axi_arlock(1'b0), .s_axi_arcache(4'd0), .s_axi_arprot(3'd0), .s_axi_arqos(4'd0),
        .s_axi_arvalid(arvalid), .s_axi_arready(arready),
        .s_axi_rid(rid), .s_axi_rdata(rdata), .s_axi_rresp(rresp), .s_axi_rlast(rlast), .s_axi_rvalid(rvalid), .s_axi_rready(rready),
        .m_axis_tdata(m_tdata), .m_axis_tkeep(m_tkeep), .m_axis_tlast(m_tlast), .m_axis_tvalid(m_tvalid), .m_axis_tready(m_tready),
        .s_axis_tdata(s_tdata), .s_axis_tkeep(16'hFFFF), .s_axis_tlast(1'b1), .s_axis_tvalid(s_tvalid), .s_axis_tready(s_tready));

    // ---- behavioural engine: answer = f(packet) after DELAY cycles, in order; word 3 is always 0 like quote_engine
    function automatic [127:0] answer_of(input [255:0] p);
        answer_of = {32'd0, p[95:64] ^ p[255:224], p[63:32] + p[191:160], p[31:0]};
    endfunction
    localparam integer DELAY = 11;
    longint cyc = 0;
    always @(posedge clk) cyc <= cyc + 1;
    longint      due [$];
    reg [127:0]  ans [$];
    bit          random_bp = 0;                       // random back-pressure on both engine links
    always @(posedge clk) begin
        if (m_tvalid && m_tready) begin
            if (!m_tlast || m_tkeep !== 32'hFFFFFFFF) begin $display("FAIL tlast/tkeep"); errors++; end
            due.push_back(cyc + DELAY);
            ans.push_back(answer_of(m_tdata));
            sent_to_engine.push_back(m_tdata);
        end
        if (s_tvalid && s_tready) begin void'(due.pop_front()); void'(ans.pop_front()); end
    end
    reg fired = 0;                                    // answer handshake on the last rising edge
    always @(posedge clk) fired <= s_tvalid && s_tready;
    always @(negedge clk) begin
        m_tready <= random_bp ? ($urandom % 3 != 0) : 1'b1;
        if (!s_tvalid || fired) begin                 // hold valid and data until the handshake (AXI-Stream rule)
            s_tvalid <= (due.size() > 0) && (due[0] <= cyc) && (!random_bp || $urandom % 2 == 0);
            s_tdata  <= (ans.size() > 0) ? ans[0] : '0;
        end
    end

    // ---- AXI4 master helpers (drive at negedge, sample at posedge-stable values)
    integer errors = 0;
    reg [255:0] sent_to_engine [$];
    task automatic expect_eq(input string what, input logic [127:0] got, input logic [127:0] exp);
        if (got !== exp) begin $display("FAIL %s: got %h expected %h", what, got, exp); errors++; end
    endtask

    // Handshake rule used by every helper: drive at the falling edge, check READY/VALID at the falling edge
    // (stable there), and a handshake then happens at the next rising edge.
    task automatic aw(input [11:0] a, input [7:0] len, input [2:0] size);
        @(negedge clk); awaddr = {28'd0, a}; awlen = len; awsize = size; awburst = 1; awvalid = 1; awid = awid + 1;
        while (!awready) @(negedge clk);
        @(negedge clk); awvalid = 0;
    endtask
    task automatic w(input [127:0] d, input [15:0] s, input bit last);
        @(negedge clk); wdata = d; wstrb = s; wlast = last; wvalid = 1;
        while (!wready) @(negedge clk);
        @(negedge clk); wvalid = 0; wlast = 0;
    endtask
    task automatic b();
        reg [15:0] exp_id;
        exp_id = awid;
        @(negedge clk); bready = 1;
        while (!bvalid) @(negedge clk);
        if (bid !== exp_id) begin $display("FAIL BID %0d expected %0d", bid, exp_id); errors++; end
        @(negedge clk); bready = 0;
    endtask
    // read len+1 beats from a (size 2^size bytes); returns the beats
    task automatic rd(input [11:0] a, input [7:0] len, input [2:0] size, output reg [127:0] beats [0:3]);
        integer k;
        @(negedge clk); araddr = {28'd0, a}; arlen = len; arsize = size; arburst = 1; arvalid = 1; arid = arid + 3;
        while (!arready) @(negedge clk);
        @(negedge clk); arvalid = 0;
        for (k = 0; k <= len; k++) begin
            if (random_bp) repeat ($urandom % 3) @(negedge clk);
            rready = 1;
            while (!rvalid) @(negedge clk);
            beats[k] = rdata;
            if (rid !== arid) begin $display("FAIL RID"); errors++; end
            if (rlast !== (k == len)) begin $display("FAIL RLAST beat %0d of %0d", k, len); errors++; end
            @(negedge clk); rready = 0;
        end
    endtask

    // the three ways software can send a packet
    task automatic send_burst(input [255:0] p);       // STP q0,q1 as one 2-beat burst
        aw(12'h000, 8'd1, 3'd4); w(p[127:0], 16'hFFFF, 0); w(p[255:128], 16'hFFFF, 1); b();
    endtask
    task automatic send_singles(input [255:0] p);     // STP q0,q1 as two single beats
        aw(12'h000, 8'd0, 3'd4); w(p[127:0], 16'hFFFF, 1); b();
        aw(12'h010, 8'd0, 3'd4); w(p[255:128], 16'hFFFF, 1); b();
    endtask
    task automatic send_words(input [255:0] p);       // eight 32-bit stores, word 7 last
        integer k;
        for (k = 0; k < 8; k++) begin
            aw(12'(4 * k), 8'd0, 3'd2);
            w({4{p[32*k +: 32]}}, 16'hF << (4 * (k % 4)), 1); b();
        end
    endtask

    reg [255:0] pkts [$];
    function automatic [255:0] mkpkt(input integer n);
        mkpkt = {$urandom, $urandom, $urandom, $urandom, $urandom, $urandom, $urandom, {n[23:0], 8'd0}};
    endfunction
    // poll OUT with full-width reads until valid; check it against the next expected answer
    task automatic recv_check(input string tag, input integer waiting_min);
        reg [127:0] bt [0:3];
        integer polls;
        polls = 0;
        do begin rd(12'h020, 8'd0, 3'd4, bt); polls++; end while (!bt[0][127] && polls < 1000);
        if (!bt[0][127]) begin $display("FAIL %s: no answer", tag); errors++; return; end
        expect_eq({tag, " answer"}, {32'd0, bt[0][95:0]}, answer_of(pkts.pop_front()));
        if (bt[0][111:96] < waiting_min) begin $display("FAIL %s: waiting %0d < %0d", tag, bt[0][111:96], waiting_min); errors++; end
    endtask

    reg [127:0] bt [0:3];
    integer n = 0, k, way;
    initial begin
        repeat (5) @(posedge clk); rstn = 1; repeat (2) @(posedge clk);

        // empty: OUT reads all zero, STATUS shows the magic
        rd(12'h020, 8'd0, 3'd4, bt); expect_eq("empty OUT", bt[0], 128'd0);
        rd(12'h030, 8'd0, 3'd4, bt); expect_eq("STATUS magic", {96'd0, bt[0][95:64]}, {96'd0, 32'h4D424F58});

        // one packet each way, one at a time
        for (k = 0; k < 20; k++) begin
            pkts.push_back(mkpkt(n++));
            case (k % 3) 0: send_burst(pkts[$]); 1: send_singles(pkts[$]); 2: send_words(pkts[$]); endcase
            recv_check($sformatf("single %0d", k), 1);
        end
        // the engine saw exactly the packets that were written
        rd(12'h030, 8'd0, 3'd4, bt);
        expect_eq("STATUS launched", {96'd0, bt[0][63:32]}, 128'd20);
        expect_eq("STATUS popped", {96'd0, bt[0][127:96]}, 128'd20);
        expect_eq("STATUS waiting", {96'd0, bt[0][31:0]}, 128'd0);

        // narrow reads only peek: the answer is still there for the full-width read
        pkts.push_back(mkpkt(n++)); send_burst(pkts[$]);
        repeat (30) @(posedge clk);
        rd(12'h02C, 8'd0, 3'd2, bt); if (!bt[0][127]) begin $display("FAIL narrow peek: valid clear"); errors++; end
        rd(12'h020, 8'd0, 3'd2, bt);
        recv_check("after peeks", 1);
        rd(12'h020, 8'd0, 3'd4, bt); expect_eq("empty after pop", bt[0], 128'd0);

        // a 2-beat read at 0x20: beat 0 pops the answer, beat 1 is STATUS
        pkts.push_back(mkpkt(n++)); send_burst(pkts[$]);
        repeat (30) @(posedge clk);
        rd(12'h020, 8'd1, 3'd4, bt);
        expect_eq("burst read answer", {32'd0, bt[0][95:0]}, answer_of(pkts.pop_front()));
        expect_eq("burst read STATUS magic", {96'd0, bt[1][95:64]}, {96'd0, 32'h4D424F58});

        // a new read accepted in the same cycle as the previous read's beat (the PS can do this): the second
        // read must return the second answer, not the first one again
        begin
            reg [127:0] r1, r2;
            pkts.push_back(mkpkt(n++)); send_burst(pkts[$]);
            pkts.push_back(mkpkt(n++)); send_burst(pkts[$]);
            repeat (40) @(posedge clk);
            @(negedge clk); araddr = 40'h020; arlen = 0; arsize = 4; arburst = 1; arvalid = 1; arid = 16'h55;
            while (!arready) @(negedge clk);
            @(negedge clk); arvalid = 0;
            while (!rvalid) @(negedge clk);
            r1 = rdata;                                   // beat 1 waiting, rready low
            arid = 16'h66; arvalid = 1; rready = 1;       // beat 1 and read 2 handshake on the same edge
            if (!arready) begin $display("FAIL overlap: arready low while beat 1 waits"); errors++; end
            @(negedge clk); arvalid = 0;
            while (!rvalid) @(negedge clk);
            r2 = rdata;
            if (rid !== 16'h66) begin $display("FAIL overlap: RID %h", rid); errors++; end
            @(negedge clk); rready = 0;
            expect_eq("overlap read 1", {32'd0, r1[95:0]}, answer_of(pkts.pop_front()));
            expect_eq("overlap read 2", {32'd0, r2[95:0]}, answer_of(pkts.pop_front()));
        end

        // ACK mode: reads only peek, a write to OUT pops
        aw(12'h030, 8'd0, 3'd4); w(128'd1, 16'hFFFF, 1); b();
        rd(12'h030, 8'd0, 3'd4, bt); if (!bt[0][31]) begin $display("FAIL ack_mode not set"); errors++; end
        pkts.push_back(mkpkt(n++)); send_burst(pkts[$]);
        pkts.push_back(mkpkt(n++)); send_burst(pkts[$]);
        repeat (40) @(posedge clk);
        rd(12'h020, 8'd0, 3'd4, bt); expect_eq("ack: peek 1", {32'd0, bt[0][95:0]}, answer_of(pkts[0]));
        rd(12'h020, 8'd0, 3'd4, bt); expect_eq("ack: peek again", {32'd0, bt[0][95:0]}, answer_of(pkts[0]));
        aw(12'h020, 8'd0, 3'd4); w(128'd0, 16'hFFFF, 1); b();          // ack
        void'(pkts.pop_front());
        rd(12'h020, 8'd0, 3'd4, bt); expect_eq("ack: next answer", {32'd0, bt[0][95:0]}, answer_of(pkts[0]));
        aw(12'h020, 8'd0, 3'd4); w(128'd0, 16'hFFFF, 1); b();
        void'(pkts.pop_front());
        rd(12'h020, 8'd0, 3'd4, bt); expect_eq("ack: empty", bt[0], 128'd0);
        aw(12'h020, 8'd0, 3'd4); w(128'd0, 16'hFFFF, 1); b();          // ack on empty: no effect
        aw(12'h030, 8'd0, 3'd4); w(128'd0, 16'hFFFF, 1); b();          // back to pop-on-read
        rd(12'h030, 8'd0, 3'd4, bt);
        expect_eq("ack: launched == popped", {96'd0, bt[0][63:32]}, {96'd0, bt[0][127:96]});
        if (bt[0][31]) begin $display("FAIL ack_mode not cleared"); errors++; end

        // bursts: 32 packets in flight (fills the answer FIFO; the engine is held off by tready), with back-pressure
        random_bp = 1;
        for (integer rep = 0; rep < 4; rep++) begin
            for (k = 0; k < 32; k++) begin pkts.push_back(mkpkt(n++)); send_burst(pkts[$]); end
            repeat (60) @(posedge clk);
            for (k = 0; k < 32; k++) recv_check($sformatf("burst %0d/%0d", rep, k), 1);
        end
        // random interleaving of sends and receives with back-pressure
        for (k = 0; k < 300; k++) begin
            if (pkts.size() < 20 && ($urandom % 2 || pkts.size() == 0)) begin
                pkts.push_back(mkpkt(n++));
                way = $urandom % 3;                   // once: Verilator re-evaluates a case expression per item
                case (way) 0: send_burst(pkts[$]); 1: send_singles(pkts[$]); default: send_words(pkts[$]); endcase
            end else recv_check($sformatf("mixed %0d", k), 1);
        end
        while (pkts.size() > 0) recv_check("drain", 1);
        random_bp = 0;
        rd(12'h030, 8'd0, 3'd4, bt);
        expect_eq("final launched == popped", {96'd0, bt[0][63:32]}, {96'd0, bt[0][127:96]});
        expect_eq("final launched", {96'd0, bt[0][63:32]}, 128'(n));
        if (sent_to_engine.size() != n) begin $display("FAIL engine saw %0d packets, sent %0d", sent_to_engine.size(), n); errors++; end

        if (errors == 0) $display("all axi_mailbox tests passed (%0d packets)", n);
        else $display("%0d axi_mailbox checks FAILED", errors);
        $finish;
    end
    initial begin #50000000; $display("FAIL timeout"); $finish; end
endmodule

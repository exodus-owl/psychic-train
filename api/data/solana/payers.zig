//! Counts one Solana block. Runs at the provider, inside their Substreams engine, and gives per block:
//!   1  the first 5 bytes of the SHA-256 of each fee payer, once, and only of the payers in the sample (1 in 16)
//!   2  the transactions   3  the failed ones among them   4  the votes, which are left out of 1 to 3
//!   5  the slot of the block before this one
//! A payer is in the sample when bits 40 to 43 of its hash are 0. Those bits are not in the 5 bytes that are sent.
//! Building it: `build.md`. The file that is used is `payers.wasm`, and `payers.sha256` says which one that is.
const std = @import("std");

extern "env" fn output(ptr: [*]const u8, len: u32) void;
extern "env" fn register_panic(m: [*]const u8, ml: u32, f: [*]const u8, fl: u32, line: u32, col: u32) void;

const gpa = std.heap.wasm_allocator;

export fn alloc(size: u32) [*]u8 {
    return (gpa.alloc(u8, size) catch fail("out of memory")).ptr;
}
export fn dealloc(ptr: [*]u8, size: u32) void {
    gpa.free(ptr[0..size]);
}
fn fail(msg: []const u8) noreturn {
    register_panic(msg.ptr, @intCast(msg.len), "payers.zig", 10, 0, 0);
    @trap();
}

const Field = struct { no: u64, bytes: []const u8 };

/// Walks one protobuf message; numbers come back with empty bytes.
const Reader = struct {
    b: []const u8,
    fn varint(r: *Reader) u64 {
        var v: u64 = 0;
        var s: u32 = 0;
        while (s < 64) : (s += 7) {
            if (r.b.len == 0) fail("block ends inside a number");
            const c = r.b[0];
            r.b = r.b[1..];
            v |= @as(u64, c & 127) << @intCast(s);
            if (c < 128) return v;
        }
        fail("number too long");
    }
    fn take(r: *Reader, n: u64) []const u8 {
        if (n > r.b.len) fail("block ends inside a field");
        const k: usize = @intCast(n);
        defer r.b = r.b[k..];
        return r.b[0..k];
    }
    fn next(r: *Reader) ?Field {
        if (r.b.len == 0) return null;
        const tag = r.varint();
        const none: []const u8 = r.b[0..0];
        switch (tag & 7) {
            0 => {
                const at = r.b;
                _ = r.varint();
                return .{ .no = tag >> 3, .bytes = at[0 .. at.len - r.b.len] };
            },
            1 => _ = r.take(8),
            2 => return .{ .no = tag >> 3, .bytes = r.take(r.varint()) },
            5 => _ = r.take(4),
            else => fail("unknown wire type"),
        }
        return .{ .no = tag >> 3, .bytes = none };
    }
};

fn key(comptime text: []const u8) [32]u8 {
    @setEvalBranchQuota(100000);
    const abc = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz";
    var n: u256 = 0;
    for (text) |c| n = n * 58 + std.mem.indexOfScalar(u8, abc, c).?;
    var out: [32]u8 = undefined;
    std.mem.writeInt(u256, &out, n, .big);
    return out;
}
const VOTE = key("Vote111111111111111111111111111111111111111");
const BUDGET = key("ComputeBudget111111111111111111111111111111");

const Tx = struct { payer: ?[]const u8 = null, vote: bool = false, failed: bool = false };

fn readTx(bytes: []const u8) Tx {
    var tx: Tx = .{};
    var r: Reader = .{ .b = bytes };
    while (r.next()) |f| switch (f.no) {
        1 => {
            var t: Reader = .{ .b = f.bytes };
            while (t.next()) |g| if (g.no == 2) readMessage(g.bytes, &tx);
        },
        2 => {
            var m: Reader = .{ .b = f.bytes };
            while (m.next()) |g| if (g.no == 1) {
                tx.failed = true;
            };
        },
        else => {},
    };
    return tx;
}

fn readMessage(bytes: []const u8, tx: *Tx) void {
    var keys: [256][]const u8 = undefined;
    var n: usize = 0;
    var r: Reader = .{ .b = bytes };
    while (r.next()) |f| if (f.no == 2) {
        if (n == keys.len) fail("more than 256 accounts");
        keys[n] = f.bytes;
        n += 1;
    };
    if (n > 0) tx.payer = keys[0];
    var votes: u32 = 0;
    var others: u32 = 0;
    r = .{ .b = bytes };
    while (r.next()) |f| if (f.no == 4) {
        var at: u64 = 0;
        var i: Reader = .{ .b = f.bytes };
        while (i.next()) |g| if (g.no == 1) {
            var v: Reader = .{ .b = g.bytes };
            at = v.varint();
        };
        const program: []const u8 = if (at < n) keys[@intCast(at)] else "";
        if (std.mem.eql(u8, program, &VOTE)) votes += 1 else if (!std.mem.eql(u8, program, &BUDGET)) others += 1;
    };
    tx.vote = votes > 0 and others == 0;
}

fn put(out: *std.ArrayList(u8), value: u64) void {
    var v = value;
    while (v > 127) : (v >>= 7) out.append(gpa, @as(u8, @truncate(v)) | 128) catch fail("out of memory");
    out.append(gpa, @truncate(v)) catch fail("out of memory");
}

export fn map_payers(ptr: [*]const u8, len: u32) void {
    var seen: std.AutoArrayHashMapUnmanaged([5]u8, void) = .empty;
    var count: u64 = 0;
    var failed: u64 = 0;
    var votes: u64 = 0;
    var parent: ?u64 = null;
    var r: Reader = .{ .b = ptr[0..len] };
    while (r.next()) |f| if (f.no == 3) {
        var v: Reader = .{ .b = f.bytes };
        parent = v.varint();
    } else if (f.no == 4) {
        const tx = readTx(f.bytes);
        if (tx.vote) {
            votes += 1;
            continue;
        }
        const payer = tx.payer orelse fail("transaction without fee payer");
        var h: [32]u8 = undefined;
        std.crypto.hash.sha2.Sha256.hash(payer, &h, .{});
        if (h[5] >> 4 == 0) seen.put(gpa, h[0..5].*, {}) catch fail("out of memory");
        count += 1;
        if (tx.failed) failed += 1;
    };
    var out: std.ArrayList(u8) = .empty;
    put(&out, 1 << 3 | 2);
    put(&out, seen.count() * 5);
    for (seen.keys()) |k| out.appendSlice(gpa, &k) catch fail("out of memory");
    for ([_]u64{ count, failed, votes, parent orelse fail("block without a parent") }, 2..) |value, no| {
        put(&out, no << 3);
        put(&out, value);
    }
    output(out.items.ptr, @intCast(out.items.len));
    out.deinit(gpa);
    seen.deinit(gpa);
}

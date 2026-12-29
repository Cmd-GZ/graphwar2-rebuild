#!/usr/bin/env python3
"""Compare three root log sites, the cached purchase holder and selected-level reads.

The machines execute command dispatch, formatting and RefCell code. Godot, the
clock, server startup and the client connection are synthetic. No game is run.
"""

import argparse
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE

from player_machine import CX, DI, DX, IP, R8, R9, SI, rustc_196
from screenshot_lifetime import MASK, Probe, equal, words


METHOD = "purchase_graphwar_support"
LOGS = {b"unlock_skins": 613, b"save_screenshot": 513, b"save_summary": 532}
NODE = "godot_core::gen::classes::node::re_export::Node"
ROOT = "gw2_rebuild::graphwar_root_node::GraphwarRootNode"


class Busy(Exception):
    """Stop at the first panic entry without unwinding a synthetic stack."""


class Buttons(Probe):
    """Only mock OS permission calls here. Never initialize image saving."""

    def endpoints(self):
        def singleton(u):
            u.reg_write(DX, 8)
            return 7

        def permission(u):
            self.calls.append("permission")
            return 0

        m = self.m
        self.hook(
            m.rq(0x9BA748)
            if self.original
            else m.pick("::Os as godot_core::obj::traits::Singleton>::singleton"),
            singleton,
        )
        self.hook(m.rq(0x9BAA70) if self.original else m.pick("::Os>::request_permissions"), permission)


def logs(p, previous):
    m = p.m
    trace = []
    busy_sites = []
    insert_sites = {}
    if not p.original:
        end = min(pc for pc, _ in m.symbols if pc > p.button)
    tracker = m.alloc(24)
    m.wr(tracker, words(0, 0, 1))

    def observe(u, _, addr, size, value, data):
        nonlocal copy
        if addr == p.logger + 16:
            equal((size, value & MASK), (8, 0 if "take" in trace else MASK), "logger flag")
            if not value:
                trace.append("release")
                return
            trace.append("take")
            if not previous:
                chunks = {a: m.rd(a, n) for a, (n, align) in m.blocks.items() if a >= start and align == 1}
                candidates = [a for a, buf in chunks.items() if buf == message]
                equal(len(candidates), 1, "owned message at logger borrow")
                copy = candidates[0]
                prefixes = [a for a, buf in chunks.items() if buf.startswith(prefix)]
                equal(len(prefixes), 1, "formatted prefix at logger borrow")
                prefix_addr = prefixes[0]
                equal(prefix_addr < copy, True, "prefix allocated before message")
                if mark:
                    # Change the separate buffers before joining; check both reach the final entry.
                    m.wr(prefix_addr, b"{")
                    m.wr(copy, b"#")
        elif addr == p.logger + 40:
            equal((size, value), (8, 1), "one log entry")
            if not previous:
                pc = u.reg_read(IP)
                equal(m.rq(p.logger + 16), MASK, "exclusive at length write")
                equal(p.rust(m.rq(p.logger + 32)), log, "stored line at length write")
                if trace[-1] == "take":
                    equal(not p.original and p.button <= pc < end, True, "inline push in button")
                    trace.append("inline")
                else:
                    equal(trace[-1], "append", "out-of-line logger")
                    equal(pc in range(0x44dcf0, 0x44dd54) if p.original else pc in logger_writes,
                          True, "length write inside log")
                value = (trace[-1], hex(pc))
                equal(insert_sites.setdefault(line, value), value, "same insert site")
            trace.append("insert")

    def append(u, *_):
        equal((u.reg_read(DI), m.rq(p.logger + 16)), (p.logger + 24, MASK), "borrow at log call")
        equal(p.rust(u.reg_read(SI)), log, "log argument")
        trace.append("append")

    def clock(u):
        trace.append(("time", m.rq(p.logger + 16)))
        u.reg_write(DX, 456_000_000)
        return 1_735_689_600

    def free(u):
        if copy and u.reg_read(DI) == copy:
            trace.append(("free", m.rq(p.logger + 16)))
        return discard(u)

    def conflict(u):
        path, n, row, col = struct.unpack("<QQII", m.rd(u.reg_read(DI), 24))
        equal(m.rd(path, n), b"src/graphwar_root_node.rs", "busy logger location")
        if p.original:
            equal((row, col), (line, 17 if line == 613 else 21), "original log site")
        busy_sites.append((row, col))
        raise Busy

    def rtti(u):
        trace.append(("rtti", m.rq(u.reg_read(DI)), p.arg(u, SI, DX)))

    def deferred(u):
        base = u.reg_read(SI)
        equal((p.arg(u, DX, CX), u.reg_read(R9)), (METHOD, 0), "deferred call")
        equal((m.rq(p.logger + 16), p.logs()), (0, (log,)), "log before deferred")
        trace.append(("call", m.rq(base), base == p.root + 0x48))
        m.wr(u.reg_read(DI), result)
        return u.reg_read(DI)

    def hook(pc, action):
        if pc in m.hooks:
            m.hooks[pc] = action
        else:
            p.hook(pc, action)

    result = words(0, 901, 902)

    def drop(u):
        equal(m.rd(u.reg_read(DI), len(result)), result, "deferred result")
        trace.append("drop")

    m.uc.hook_add(UC_HOOK_MEM_WRITE, observe, begin=p.logger + 16, end=p.logger + 47)
    alloc_free = m.one("__rustc::__rust_dealloc")
    discard = m.hooks[alloc_free]
    hook(alloc_free, free)
    if p.original:
        hook(0x4066C0, rtti)
        hook(0x39FE10, deferred)
        hook(m.rq(0x9BA720), drop)
        hook(m.rq(0x9BA8C0), clock)
        hook(m.rq(0x9BA6D0), conflict)
    else:
        for pc, name in m.symbols:
            if name.endswith(("::Control>>::check_rtti", "::Node>>::check_rtti")):
                hook(pc, rtti)
        hook(m.pick("::Object>::call_deferred::<&str>"), deferred)
        hook(m.pick("::Variant as core::ops::drop::Drop>::drop"), drop)
        hook(m.pick("<std::time::SystemTime>::now"), clock)
        hook(m.pick("core::cell::panic_already_borrowed"), conflict)
        hook(m.pick("::CommandBusHost>::on_start_video"), lambda u: m.wr(u.reg_read(DI), words(0, 0, 0)))

    if not previous:
        sites = (
            {0x44DCF0}
            if p.original
            else {pc for pc, name in m.symbols if name.endswith("::GraphwarLogger>::log")}
        )
        logger_writes = set()
        for pc in sites:
            if not p.original:
                end_log = min(v for v, _ in m.symbols if v > pc)
                logger_writes.update(range(pc, end_log))
            m.uc.hook_add(UC_HOOK_CODE, append, begin=pc, end=pc)
    else:

        def cast(kind):
            def perform(u):
                dst, a, b = (u.reg_read(r) for r in (DI, SI, DX))
                if kind == "to-node":
                    a, b = m.rq(a), m.rq(a + 8)
                trace.append((kind, a, b))
                m.wr(dst, words(0, a, b, 0) if kind == "to-root" else words(0, a, b))
                return dst

            return perform

        def lookup(u):
            trace.append(("lookup", p.arg(u, CX, R8)))
            m.wr(u.reg_read(DI), words(found, 90, 91))
            return u.reg_read(DI)

        def has(u):
            equal(p.arg(u, SI, DX), METHOD, "legacy method query")
            trace.append(("has", m.rq(u.reg_read(DI))))
            return int(present)

        hook(m.pick(f"::Control>>::owned_cast::<{NODE}>"), cast("cast"))
        hook(m.pick(f"::Node>>::owned_cast::<{ROOT}>"), cast("to-root"))
        hook(m.pick(f"::GraphwarRootNode>>::owned_cast::<{NODE}>"), cast("to-node"))
        hook(m.pick(f"::GraphwarNodes>::get_node_by_name_rec::<{NODE}>"), lookup)
        hook(m.pick("::Object>::has_method::<&str>"), has)

    m.uc.ctl_flush_tb()
    for key, line in LOGS.items():
        prefix = f"[2025-01-01 00:00:00.456 UTC] src/graphwar_root_node.rs:{line} - ".encode()
        message = key if line == 613 else b"Waiting for permissions."
        cases = [(1, 0, 1), (1, 0, 0), (0, 0, 1), (0, 1, 1)] if line == 613 else [(0, 0, 0)]
        marked = [] if previous else [cases[0]]
        for i, (cached, found, present) in enumerate([*cases, *marked, (1, 0, None)]):
            mark = not previous and i == len(cases)
            log = (b"{" + prefix[1:] + b"#" + message[1:] if mark else prefix + message).decode()
            p.reset(screen=False, plane=False, panel=False)
            p.calls = []
            m.wr(p.root + 0x40, words(cached, 80, 81))
            m.wr(p.hi + 0x120, words(tracker, 6, 1006))
            m.wr(p.command, key)
            trace.clear()
            copy, start = 0, m.heap_ptr
            if present is None:
                m.wr(p.logger + 16, words(1))
                try:
                    m.invoke(p.button, p.root, p.command, len(key))
                except Busy:
                    equal(trace, [] if previous else [("time", 1)], "busy logger")
                    equal((m.rq(p.logger + 16), p.logs()), (1, ()), "failed borrow")
                    continue
                raise AssertionError("missing logger borrow failure")
            m.invoke(p.button, p.root, p.command, len(key))
            equal(p.calls, [] if line == 613 else ["permission"], "permissions")
            expected = (
                ["take", ("time", MASK), "insert", "release"]
                if previous
                else [("time", 0), "take", insert_sites[line][0], "insert", "release", ("free", 0)]
            )
            if line == 613:
                handle = 80 if cached else 90
                if previous:
                    expected += (
                        [("rtti", 80, "clone"), ("cast", 80, 81)]
                        if cached
                        else [
                            ("rtti", 6, "clone"),
                            ("to-root", 6, 1006),
                            ("to-node", 6, 1006),
                            ("lookup", "IAP_holder"),
                        ]
                    )
                    if cached or found:
                        expected += [("rtti", handle, "upcast_ref"), ("has", handle)]
                sent = (cached or found) and present if previous else cached
                if sent:
                    expected += [("rtti", handle, "upcast_ref"), ("call", handle, not previous), "drop"]
            equal(trace, expected, (key, cached, found, present))
            equal((m.rq(p.logger + 16), p.logs()), (0, (log,)), "log")
    if not previous:
        equal(sorted(insert_sites), [513, 532, 613], "all three log sites")
        print("observed insertions", insert_sites)
    print(
        "4 holder cases, 2 permission waits, marked logs:",
        0 if previous else 3,
        "busy logger sites:",
        busy_sites,
    )


def inline_level_hooks(p, be, trace_entry, key_output, split):
    """Pin the optimized call sites before stubbing only the backend work."""
    m = p.m
    backend = "::GraphwarBackend>::start_client_to_local_server"
    if any(name.endswith(backend) for _, name in m.symbols):
        def connect_backend(u):
            equal(u.reg_read(DI), be + 24, "local backend")
            trace_entry(u, "connect")
            m.wr(be + 0x1F8, words(1))

        p.hook(m.pick(backend), connect_backend)
    else:
        client = m.pick("::GraphwarRootNode>::start_local_client")
        seq = m.rd(client, 64)
        # begin exclusive borrow, test server, jump to release on None
        marker = "04" if rustc_196(m.binary_file) else "fe"
        sig = bytes.fromhex(f"48 c7 47 10 ff ff ff ff 83 7f 78 {marker} 0f 84")
        equal(seq.count(sig), 1, "inline local server test")
        at = seq.index(sig) + 8
        release = client + at + 10 + struct.unpack_from("<i", seq, at + 6)[0]
        equal(m.rd(release, 4), bytes.fromhex("48 ff 43 10"), "backend release")
        equal(seq[at+10:at+16], bytes.fromhex("48 8d 7b 78 ff 15"), "port call")
        slot = client + at + 20 + struct.unpack_from("<i", seq, at + 16)[0]
        equal(m.rq(slot), m.pick("::GraphwarGameServer>::get_server_port"), "port guard")

        def connect(u, *_):
            equal(u.reg_read(DI), be, "inline backend")
            trace_entry(u, "connect")
            # Emulate a successful connect. wait_for_players is stubbed below.
            m.wr(be + 0x1F8, words(1))
            u.reg_write(IP, release)

        pc = client + at
        m.uc.hook_add(UC_HOOK_CODE, connect, begin=pc, end=pc)

    def wait(u):
        equal(u.reg_read(DI), be + 0x1F8, "inline client")
        trace_entry(u, "wait")

    def setup(u):
        equal(u.reg_read(DI), be + 0x78, "inline server")
        trace_entry(u, "setup")
        key_output(u)

    if split:
        (wait_for_players,) = {
            addr for addr, name in m.symbols
            if "GraphwarGameClient>::wait_for_players::<" in name
            and "GraphwarRootNode>::start_selected_level::" in name
        }
    else:
        wait_for_players = m.pick("::GraphwarGameClient>::wait_for_players")
    p.hook(wait_for_players, wait)
    p.hook(m.pick("::GraphwarGameServer>::setup_level"), setup)


def selection(p, previous, split=False):
    """Keep both strings alive while the startup stubs replace the selected level."""
    m = p.m
    be, field, cmd = m.alloc(0x500), p.root + 0xB0, m.alloc(512)
    old, new = b"level_2", b"level_19"
    strings = {}
    for key in (old, new):
        buf = m.alloc(len(key))
        m.wr(buf, key)
        strings[key] = words(len(key), buf, len(key))

    def access(u, kind, addr, size, value, data):
        if addr == be + 16:
            trace.append(("borrow", value & MASK))
        else:
            trace.append(("key", addr - field))

    def entry(u, name):
        equal(m.rq(be + 16), MASK, name + " borrow")
        if direct or name == "forward" or (name != "server" and not inline):
            equal(u.reg_read(DI), be + 24, name + " receiver")
        trace.append(name)
        if flip == name:
            m.wr(field, strings[new])

    def server(u):
        entry(u, "server")
        equal((u.reg_read(SI) & 0xFFFF, u.reg_read(DX) & 0xFFFF), (1, 35245), "port")
        if not direct:
            m.wr(u.reg_read(DI), bytes(128))
        return u.reg_read(DI)

    def connect(u):
        entry(u, "connect")
        return 1

    def key_output(u):
        ptr, n = u.reg_read(SI), u.reg_read(DX)
        buffers = {struct.unpack("<QQQ", header)[1]: text for text, header in strings.items()}
        equal(ptr in buffers and n <= len(buffers[ptr]), True, "bounded level key")
        trace.append(m.rd(ptr, n))

    def setup(u):
        entry(u, "setup")
        key_output(u)

    def forward(u):
        entry(u, "forward")
        equal(
            (u.reg_read(SI), u.reg_read(DX), m.rd(cmd, len(key))), (cmd, len(key), key), "backend argument"
        )

    direct = p.original or any(n.endswith("::GraphwarBackend>::setup_level") for _, n in m.symbols)
    inline = split or (not direct and any(
        n.endswith("::GraphwarGameClient>::wait_for_players") for _, n in m.symbols
    ))
    if p.original:
        for slot, target, fn in (
            (0x9BAA88, 0x5148A0, server),
            (0x9BAA90, 0x515590, connect),
            (0x9BAA98, 0x5147B0, setup),
            (0x9BA890, 0x514A10, forward),
        ):
            equal(m.rq(slot), target, "backend slot")
            p.hook(target, fn)
    else:
        if direct:
            p.hook(m.pick("::GraphwarBackend>::start_server"), server)
            p.hook(m.pick("::GraphwarBackend>::start_client_to_local_server"), connect)
            p.hook(m.pick("::GraphwarBackend>::setup_level"), setup)
        else:
            p.hook(m.pick("::GraphwarGameServer>::new"), server)
            p.hook(m.pick("::GraphwarGameServer>::start"), lambda u: None)
        if inline:
            inline_level_hooks(p, be, entry, key_output, split)
        elif not direct:
            p.hook(
                m.pick(
                    "::GraphwarBackend>::start_client_to_local_server::"
                    "<<gw2_rebuild::graphwar_backend::GraphwarBackend>::network_client>"
                ),
                connect,
            )
            p.hook(
                m.pick(f"::GraphwarBackend>::setup_level::<<{ROOT}>::start_selected_level::{{closure#0}}>"),
                setup,
            )
        p.hook(m.pick("::GraphwarBackend>::button_pressed"), forward)
    m.uc.hook_add(UC_HOOK_MEM_READ, access, begin=field, end=field + 23)
    m.uc.hook_add(UC_HOOK_MEM_WRITE, access, begin=be + 16, end=be + 23)
    m.uc.ctl_flush_tb()
    p.reset(screen=False, plane=False, panel=False)
    m.wr(p.hi + 0x168, words(be))
    m.wr(p.hi + 0x1F8, struct.pack("<HH", 1, 35245))
    m.wr(cmd, b"start_level")
    take, release = ("borrow", MASK), ("borrow", 0)
    old_abi = p.original or rustc_196(m.binary_file)
    for flip in ("absent", "stable", "server", "connect"):
        trace = []
        m.wr(field, words(2**63 if old_abi else MASK, 0, 0) if flip == "absent" else strings[old])
        m.wr(be, words(3, 1, 0))
        m.wr(be + 0x78, words(4 if old_abi else MASK - 1))
        m.invoke(p.button, p.root, cmd, 11)
        expected = [("key", 0)]
        if flip != "absent":
            load = [("key", 8), ("key", 16)]
            start = [take, "server", release, take, "connect", release, take]
            if split:
                expected += [load[1], *start, load[0], "wait"]
                expected += ["setup", old if flip == "stable" else new[:len(old)], release]
            else:
                expected += load + start if previous else start + load
                if inline:
                    expected.append("wait")
                expected += ["setup", old if previous or flip == "stable" else new, release]
        equal(trace, expected, flip)
        equal(m.rq(be + 16), 0, "backend after setup")
    for key in (
        b"",
        b"start_game",
        b"fire",
        b"fire\0",
        b"add_bot_6",
        "⏮️".encode(),
        "你好".encode(),
        b"x" * 350,
    ):
        trace = []
        m.wr(cmd, key + b"\0")
        m.invoke(p.button, p.root, cmd, len(key))
        equal(trace, [take, "forward", release], "forwarding")
    if split:
        print("reproduced separate reads of length and pointer in two synthetic replacements")
    print("4 selection cases and 8 forwarded keys matched")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, action="append", required=True)
    ap.add_argument("--split-level", type=Path, action="append", default=[])
    ap.add_argument("--previous", type=Path, action="append", default=[])
    args = ap.parse_args()
    if not __debug__:
        ap.error("run without -O")
    if any(a.samefile(b) for x, y in ((args.player, args.previous + args.split_level),
                                      (args.previous, args.split_level)) for a in x for b in y):
        ap.error("a player cannot also be a previous build")
    for paths, previous in (([None, *args.player], False), (args.previous, True), (args.split_level, False)):
        for path in paths:
            p = Buttons(path)
            logs(p, previous)
            selection(p, previous, path in args.split_level)


if __name__ == "__main__":
    main()

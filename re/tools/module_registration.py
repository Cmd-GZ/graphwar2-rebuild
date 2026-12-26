#!/usr/bin/env python3
"""Check the registry borrow at subscription, bind and module insertion.

Real 2.0.60 Linux client, recorder (both routes), server and Android client.
Optionally compare a symbolized Linux player. Its recorder can be standalone
or inlined in the remote backend route. No host process, engine or TCP.
"""

import argparse
from collections import Counter
from pathlib import Path
import struct

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86_const import (
    X86_OP_IMM,
    X86_OP_MEM,
    X86_REG_RIP,
    X86_REG_RSP,
    X86_REG_RDI,
)
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, UC_HOOK_MEM_READ
from unicorn.arm64_const import UC_ARM64_REG_X0 as X0, UC_ARM64_REG_PC as APC
from backend_subscription_oracle import Routes
from linux_oracle import _require as check
from manager_constructor_oracle import ArmClient, Constructors
from player_client_machine import PLAYER_CLIENT_CTOR, PlayerRoom
from player_machine import Machine, DI, SI, DX, IP, SP
from server_connection_oracle import Server, PORT, LISTENER

MASK = 2**64 - 1
INSERT = "<hashbrown::map::HashMap<core::any::TypeId, alloc::rc::Rc<dyn core::any::Any>, std::hash::random::RandomState>>::insert"

RECORDER = "::GraphwarGameClient>::start_game_recorder"


def start_recorder(vm):
    if any(name.endswith(RECORDER) for _, name in vm.symbols):
        entry = vm.pick(RECORDER)
        print("player recorder standalone", hex(entry))
        vm.invoke(entry, vm.client)
        return

    start, stop, offset = inline_recorder(vm)
    print(
        "player recorder inline",
        hex(start),
        "to",
        hex(stop),
        "client at rsp +",
        hex(offset),
    )
    # Recreate only the caller's live stack object. No registration,
    # reference count, or borrow operation is replaced by the probe.
    sp = vm.STACK_BASE + vm.STACK_SIZE - 0x2000
    vm.wr(sp + offset, vm.rd(vm.client, 72))
    vm.uc.reg_write(SP, sp)
    vm.uc.emu_start(start, stop, timeout=30_000_000)
    check(
        vm.uc.reg_read(IP) == stop and vm.uc.reg_read(SP) == sp,
        "incomplete recorder slice",
    )
    check(vm.uc.reg_read(DI) == sp + offset, "wrong client at connect")
    vm.wr(vm.client, vm.rd(sp + offset, 72))


def inline_recorder(m):
    """Locate the code from the client constructor's return up to the call to connect."""
    route = m.pick(
        "::GraphwarBackend>::start_client_to_remote_server::"
        "<<gw2_rebuild::graphwar_backend::GraphwarBackend>::network_client>"
    )
    end = min(pc for pc, _ in m.symbols if pc > route)
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    code = list(md.disasm(m.rd(route, end - route), route))
    calls = {}
    for i, ins in enumerate(code):
        if ins.mnemonic != "call":
            continue
        arg = ins.operands[0]
        target = None
        if arg.type == X86_OP_IMM:
            target = arg.imm
        elif arg.type == X86_OP_MEM and arg.mem.base == X86_REG_RIP:
            target = m.relative_slots.get(ins.address + ins.size + arg.mem.disp)
        calls[i] = target

    def site(suffix):
        addr = m.pick(suffix)
        hits = [i for i, target in calls.items() if target == addr]
        check(len(hits) == 1, ("recorder route", suffix, hits))
        return hits[0]

    start = site(PLAYER_CLIENT_CTOR) + 1
    stop = site("::GraphwarGameClient>::connect")
    new = site("::GraphwarGameRecorder>::new")
    add = site(
        "::GraphwarModuleContainer>::add_module::<gw2_rebuild::graphwar_game_recorder::GraphwarGameRecorder>"
    )
    check([i for i in calls if start <= i < stop] == [new, add], "recorder slice calls")

    # The slice loads client.modules first, then passes &client to connect.
    def stack_offset(ins, mnemonic):
        check(
            ins.mnemonic == mnemonic and len(ins.operands) == 2,
            ("recorder stack", hex(ins.address)),
        )
        arg = ins.operands[1]
        check(
            arg.type == X86_OP_MEM
            and arg.mem.base == X86_REG_RSP
            and not arg.mem.index,
            ins.op_str,
        )
        return arg.mem.disp

    offset = stack_offset(code[stop - 1], "lea")
    check(code[stop - 1].operands[0].reg == X86_REG_RDI, "connect receiver")
    check(
        0 <= offset < 0x1000 and stack_offset(code[start], "mov") == offset + 64,
        "client layout",
    )
    return code[start].address, code[stop].address, offset


class Watch:
    def __init__(self, m, server=False):
        self.m = m
        self.server = server
        self.original = not isinstance(m, Machine)
        self.arm = isinstance(m, ArmClient)
        self.n = 20 if server else (22 if self.arm else 23)
        self.insertions, self.timeline = [], []
        if self.original:
            insert, sub = (0x465068, 0x486BC8) if self.arm else (0x443BC0, 0x3D38F0)
        else:
            insert = m.one(INSERT)
            sub = m.pick("::GraphwarEventHandler>::subscribe_to_event")
        self.watches = []
        for pc, f in [(insert, self.insert), (sub, self.subscribe)]:
            self.watches.append(m.uc.hook_add(UC_HOOK_CODE, f, begin=pc, end=pc))
        # Discover the registry address only at insert. Reconstruct its earlier
        # lifetime from 8-byte writes recorded before that first insertion.
        self.watches.append(m.uc.hook_add(UC_HOOK_MEM_WRITE, self.write))
        if server:
            self.watches.append(m.uc.hook_add(UC_HOOK_MEM_READ, self.read))

    def read(self, u, act, p, n, v, _):
        if len(self.insertions) == 20 and p == self.insertions[2][1] + 148 and n == 2:
            self.timeline.append(
                ("port", self.m.rq(self.insertions[0][0] + 16), u.reg_read(IP))
            )

    def write(self, u, act, p, n, v, _):
        if n == 8:
            self.timeline.append((p, v & MASK, u.reg_read(APC if self.arm else IP)))

    def subscribe(self, u, pc, *_):
        if len(self.insertions) >= self.n:
            return
        p, n = map(u.reg_read, [X0 + 1, X0 + 2] if self.arm else [SI, DX])
        check(0 < n < 112, ("name length", hex(pc), n))
        self.timeline.append(("subscribe", self.m.rd(p, n).decode(), pc))

    def insert(self, u, pc, *_):
        m = self.m
        p, q = map(u.reg_read, [X0, X0 + 2] if self.arm else [DI, DX])
        check(m.rq(p - 8) == MASK, ("insert without exclusive borrow", hex(p)))
        self.insertions.append((p - 24, q, m.rq(q)))
        self.timeline.append(("insert", len(self.insertions), pc))

    def bind(self):
        self.timeline.append(("bind", None, None))

    def finish(self, label, *, trace=False):
        m = self.m
        for h in self.watches:
            m.uc.hook_del(h)
        check(len(self.insertions) == self.n, (label, len(self.insertions)))
        (c,) = set(p for p, _, _ in self.insertions)
        check(m.rq(c + 48) == self.n, (label, "registry length"))
        check(m.rq(c + 16) == 0, (label, "registry guard leaked"))
        check(
            len(set(q for _, q, _ in self.insertions)) == self.n,
            (label, "reused object"),
        )
        self.port_release = None
        self.port_read = None
        listener = self.insertions[2][1] if self.server else None
        complete = False
        strong = [s for _, _, s in self.insertions]
        current, weak, acquired = None, None, 0
        rows = []
        subs = []
        bind = None
        for p, v, pc in self.timeline:
            if p == c + 16:
                current = v
                acquired += v == MASK
                if trace:
                    print(" registry borrow", hex(pc), v if v != MASK else -1)
            elif p == c + 8:
                weak = v
            elif p == "subscribe":
                check(current in (0, MASK), (label, "missing borrow word", v, current))
                subs.append((v, current == MASK, weak))
            elif p == "bind":
                check(current in (0, MASK) and not bind, (label, "bind"))
                bind = (current == MASK, weak)
            elif p == "insert":
                complete = v == self.n
                check(
                    current == MASK and weak is not None,
                    (label, "guard reconstruction"),
                )
                rows.append((strong[v - 1], weak, tuple(subs)))
                if trace:
                    print(
                        " insert",
                        v,
                        "strong",
                        strong[v - 1],
                        "weak",
                        weak,
                        "subscriptions",
                        subs,
                    )
                subs = []
            elif p == "port" and self.port_read is None:
                check(v == current, "port registry guard")
                self.port_read = (hex(pc), v)
            elif p == listener and v == 1 and complete and self.port_release is None:
                check(self.port_read is not None, "port release before read")
                self.port_release = (hex(pc), current)
        check(
            not subs and len(rows) == self.n and acquired == self.n,
            (label, "events", acquired),
        )
        if self.server:
            check(bind is not None and self.port_release is not None, label)
        subrows = [s for row in rows for s in row[2]]
        print(
            label,
            "insert Rc",
            dict(Counter(strong)),
            "exclusive during subscribe",
            sum(s[1] for s in subrows),
            "/",
            len(subrows),
            "bind",
            bind,
            "weak at insert",
            [r[1] for r in rows],
        )
        if self.original:
            check(all(s == 2 for s in strong), label)
            check(
                len(subrows) == (79 if self.server else 69 if self.arm else 101), label
            )
            check(all(s[1] for s in subrows), label)
            if self.server:
                check(bind[0], label)
        return rows, bind


class OriginalServer(Server):
    def start_thread(self):
        self.watch = Watch(self, True)
        return super().start_thread()

    def bind(self, u):
        self.watch.bind()
        return super().bind(u)


class End(Exception):
    pass


class Player(PlayerRoom):
    def __init__(self, path, server):
        Machine.__init__(self, path)
        self.seed = 77
        self.watch = Watch(self, server)
        if server:
            self.server()
        else:
            self.client = client = self.alloc(72)
            addr = self.alloc(32)
            self.wr(addr, struct.pack("<Q", 2))
            self.invoke(
                self.pick(PLAYER_CLIENT_CTOR),
                client,
                addr,
                0,
                0,
                0,
            )
            # The TCP wrapper or the whole constructor can carry both draws.
            handler = client + 8
            container = self.rq(client + 64) + 16
            seeds = [struct.unpack("<QQ", self.rd(p + 40, 16)) for p in (handler, container)]
            check(seeds == [(self.seed, 45678), (self.seed + 1, 45678)], ("client seeds", seeds))
            start_recorder(self)

    def server(self):
        def bind(u):
            p, s, n = map(u.reg_read, [DI, SI, DX])
            check(self.rd(s, n) == f"[::]:{PORT}".encode(), "bind address")
            self.watch.bind()
            self.wr(p, struct.pack("<IIQ", 0, LISTENER, 0))
            return p

        def local(u):
            p, s = map(u.reg_read, [DI, SI])
            check(self.u32(s) == LISTENER, "listener")
            self.wr(p, struct.pack("<HIH", 0, 0, PORT) + bytes(24))
            return p

        def nonblock(u):
            check(
                self.u32(u.reg_read(DI)) == LISTENER and u.reg_read(SI) == 1,
                "nonblocking",
            )
            return 0

        def stop(*_):
            raise End()

        for sym, f in [
            (self.bind_name(), bind),
            ("<std::net::tcp::TcpListener>::local_addr", local),
            ("<std::net::tcp::TcpListener>::set_nonblocking", nonblock),
        ]:
            pc = self.one(sym)
            check(pc not in self.hooks, sym)
            self.hooks[pc] = f
            self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=pc, end=pc)
        end = self.one(
            "<std::sync::mpmc::Sender<core::result::Result<u16, alloc::string::String>>>::send"
        )
        self.uc.hook_add(UC_HOOK_CODE, stop, begin=end, end=end)
        # Only the two Arc handles and requested address are used up to
        # the port notification. Stop before the channel send executes.
        arg = self.alloc(72)
        arcs = [self.alloc(384), self.alloc(384)]
        for arc in arcs:
            self.wr(arc, struct.pack("<QQ", 2, 1))
        self.wr(arg + 48, struct.pack("<QQHHB", *arcs, 1, PORT, 0))
        try:
            self.invoke(
                self.one("gw2_rebuild::graphwar_game_server::game_server_thread"), arg
            )
        except End:
            return
        raise AssertionError("never reached port notification")


def main():
    if not __debug__:
        raise RuntimeError("run without -O")
    ap = argparse.ArgumentParser(description=__doc__)
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--baseline", type=Path, help="unfixed Linux player")
    group.add_argument(
        "--player", type=Path, help="Linux player to check against the originals"
    )
    ap.add_argument("--trace", action="store_true")
    args = ap.parse_args()

    def report(w, label):
        return w.finish(label, trace=args.trace)

    def client(remote):
        m = Routes()
        w = Watch(m)
        m.port = 11000
        m.wq(m.backend + 0x60, 0)
        if remote:
            m.invoke_sparse(0x5159A0, m.backend, m.addr)
        else:
            m.invoke_sparse(0x515590, m.backend)
        check(len(m.calls_to_connect) == 1, "connect")
        return report(w, "Linux remote" if remote else "Linux local")

    linux = client(False)
    check(linux == client(True), "different local and remote registration")
    android = ArmClient()
    watch = Watch(android)
    Constructors(android)
    check(report(watch, "Android client")[0] == linux[0][:22], "Android client")
    server = report(OriginalServer().watch, "Linux server")
    if path := args.player or args.baseline:
        for is_server, orig in [(False, linux), (True, server)]:
            label = "player server" if is_server else "player client"
            player = report(Player(path, is_server).watch, label)
            if args.player:
                check(player == orig, (label, "player differs"))
            else:
                check(
                    all(row[0] == 1 for row in player[0]), (label, "baseline Rc counts")
                )
                for i, (left, right) in enumerate(
                    zip(orig[0], player[0], strict=True), 1
                ):
                    extra = int(is_server or 4 <= i <= 22)
                    check(
                        right[1] == left[1] + extra,
                        (label, i, "baseline registry Weak count"),
                    )
                    check(
                        [s[0] for s in left[2]] == [s[0] for s in right[2]],
                        (label, i, "subscriptions"),
                    )
                    check(
                        all(
                            s[1] == (not is_server and i not in (2, 3))
                            for s in right[2]
                        ),
                        (label, i, "baseline borrow"),
                    )
                if is_server:
                    check(
                        orig[1] == (True, 2) and player[1] == (False, 3),
                        (label, "baseline bind"),
                    )
    print("PASS")


if __name__ == "__main__":
    main()

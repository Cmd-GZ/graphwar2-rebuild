"""Observe the key and temporary lifetimes of two EntityRemoved subscribers.

Invoke the registered Linux closures in Unicorn. Seed tables with the original
u32 hash and compare defined FIFO fields. A separate diagnostic reserves an
empty collector result on return, making the caller's drop point observable.
"""

import argparse
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from linux_oracle import REF_DIR, LinuxOracle, _require as check
from manager_callbacks import handler_inputs, seed_map
from player_machine import Machine, AX, CX, DI, DX, IP, SI, SP, rustc_196


HI = 1 << 63
BUSY = (1 << 64) - 1
MAX = (1 << 32) - 1
# The pair collides in the initial bucket and fingerprint with seeds 11 and 22.
FIRST, SECOND = 0x13579BE6, 0x13579C24
ROWS = {FIRST: 41, SECOND: 42, 7: 42, 8: 42, 0: MAX, MAX: 0}
ENTRIES = {
    "Player": (0x455410, 0x4553F0, 0x3D2430, 0x455250, 0x486BC0),
    "Target": (0x465910, 0x4658D0, 0x3D11D0, 0x465870, 0x486E20),
}


def words(*args):
    return pack("<%dQ" % len(args), *args)


def check_key(log, previous, stub):
    # Inline remove can reuse the u32 from a register after hash_one.
    want = (
        ["tag", "hash", "input", "hashed", "input"]
        if previous
        else ["tag", "input", "save", "hash", "local", "hashed"]
    )
    if not previous and (stub or log[-1:] == ["local"]):
        want.append("local")
    check(log == want, ("key order", log, want))


def check_lifetime(log, previous):
    expected = [
        "erase",
        "collect",
        "result",
        "reserve",
        "ready",
        "take",
        "publish",
        "give",
    ]
    expected.insert(4 if previous else len(expected), "drop")
    check(log == expected, ("temporary order", log, expected))


def reject(fn, marker):
    try:
        fn()
    except AssertionError as err:
        if marker not in str(err):
            raise
        return
    raise AssertionError("unexpected acceptance of " + marker)


class Probe:
    def __init__(self, linux, vm, previous=False):
        self.linux, self.m, self.previous = linux, vm, previous
        self.ref = vm is linux
        self.none = HI if self.ref or rustc_196(vm.binary_file) else BUSY
        if self.ref:
            check(vm.rq(0x9BAC98) == 0x3C2530 and vm.rq(0x9BAC80) == 0x3D3530)
            self.hash, self.collect, self.add = 0x47DEC0, 0x3BF230, 0x3D3530
            self.borrow, self.panics = 0x9252F0, {0x925660}
        else:
            self.hash = vm.pick("::hash::BuildHasher>::hash_one::<&u32>")
            self.add = vm.pick("::GraphwarEventQueue>::add_event")
            (self.collect,) = {
                pc
                for pc, n in vm.symbols
                if "::GraphwarPlayerManager>::get_players_from_connection::" in n
                and n.endswith(">::from_iter")
            }
            self.borrow = vm.one("core::cell::panic_already_borrowed")
            self.panics = {
                vm.one("core::panicking::" + n) for n in ("panic", "panic_fmt")
            }
        self.active = False
        vm.uc.hook_add(UC_HOOK_CODE, self.code)
        vm.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.memory)
        vm.uc.ctl_flush_tb()

    def build(self, kind, rows):
        m = self.m
        self.player = kind == "Player"
        self.width = 8 if self.player else 4
        ctor, cb, self.weak, self.method, remove = ENTRIES[kind]
        if self.ref:
            self.removes = {remove}
        else:
            owner = f"::Graphwar{kind}Manager>::"
            ctor = m.pick(owner + "new")
            cb = m.pick(owner + "subscribe_to_events_event_handler::{closure#1}")
            self.method = next(
                (
                    pc
                    for pc, n in m.symbols
                    if n.endswith(owner + "handle_entity_removed_event")
                ),
                None,
            )
            pair = "u32" if self.player else "()"
            prefix = f"<hashbrown::raw::RawTable<(u32, {pair})>>::remove_entry::"
            self.removes = {pc for pc, n in m.symbols if n.startswith(prefix)}
        self.inline_end = (
            min((p for p, _ in m.symbols if p > cb), default=0)
            if self.method is None
            else 0
        )
        h, self.q, c = handler_inputs(m)
        self.rc = m.invoke(ctor, h, self.q, c)
        check(m.rd(self.rc, 48) == words(1, 4, 0, self.rc, self.q, c), "constructor")
        self.table = self.rc + 48
        self.event = m.alloc(72)
        (entry,) = [p for p in LinuxOracle.buckets(m, h + 8, 56) if m.rq(p) == 14]
        (sub,) = LinuxOracle.buckets(m, entry + 8, 24)
        self.env, vt = unpack("<QQ", m.rd(sub + 8, 16))
        self.entry = m.rq(vt + 32)
        check(m.rq(self.env) == self.rc and self.entry == cb, "registered callback")
        seed_map(
            self.linux,
            m,
            self.table,
            self.width,
            {k: pack("<II", k, v)[: self.width] for k, v in rows.items()},
        )
        self.ctrl = m.rq(self.table)
        if rows:
            check(m.rd(self.ctrl + 22, 2) == b"99", "collision group")
            check(
                [m.u32(self.ctrl - self.width * i) for i in (23, 24)] == [FIRST, SECOND]
            )
        # Preserve one earlier event at the end of the ring. A single new push wraps.
        self.buf = m.rq(self.q + 32)
        m.wr(self.q + 48, words(1))
        self.prior = pack("<QI", HI + 14, 87).ljust(72, b"\0")
        m.wr(self.buf + 15 * 72, self.prior)

    def table_rows(self):
        m = self.m
        return [
            (m.u32(p), m.u32(p + 4) if self.player else None)
            for p in LinuxOracle.buckets(m, self.table, self.width)
        ]

    def code(self, u, pc, *_):
        if not self.active:
            return
        m = self.m
        if self.injected and self.injected not in m.blocks and "drop" not in self.steps:
            self.sites["after_drop"] = hex(pc)
            self.steps.append("drop")
        if self.ref and pc == self.weak:
            check(
                u.reg_read(DI) == self.rc
                and u.reg_read(SI) == self.method
                and u.reg_read(DX) == self.event,
                "WeakCaller arguments",
            )
            self.entered.append("WeakCaller")
        if pc == self.method:
            check(
                u.reg_read(DI) == self.rc + 24 and u.reg_read(SI) == self.event,
                "callback receiver",
            )
            self.entered.append("method")
        if pc == self.hash:
            check(m.rq(self.rc + 16) == BUSY and u.reg_read(DI) == self.table + 32)
            self.keyptr = u.reg_read(SI)
            self.hash_end = m.rq(u.reg_read(SP))
            check(m.u32(self.keyptr) == self.key, "hashed value")
            if self.previous:
                check(
                    self.keyptr == self.event + 8, "expected previous event reference"
                )
            else:
                check(self.keyptr in self.saved, "expected stack reference")
                self.keys.append("save")
                self.sites["save"] = hex(self.saved[self.keyptr])
            self.keys.append("hash")
            self.sites["hash_return"] = hex(self.hash_end)
        if pc == self.hash_end:
            self.keys.append("hashed")
            self.h = u.reg_read(AX)
        if pc in self.removes:
            regs = (SI, DX, CX) if self.player else (DI, SI, DX)
            check(
                tuple(u.reg_read(r) for r in regs) == (self.table, self.h, self.keyptr),
                "remove_entry arguments",
            )
            self.outlined += 1
            self.sites["remove_entry"] = hex(pc)
        if pc == self.collect:
            it = u.reg_read(SI)
            check(
                self.player and self.table_rows() == self.remaining, "pre-collect rows"
            )
            check(
                m.rq(it) == self.ctrl
                and m.rq(it + 32) == len(self.remaining)
                and m.u32(m.rq(it + 40)) == self.conn,
                "collector input",
            )
            self.out = u.reg_read(DI)
            self.collect_end = m.rq(u.reg_read(SP))
            self.sites["collect_return"] = hex(self.collect_end)
            self.steps.append("collect")
        if pc == self.collect_end:
            cap, ptr, n = unpack("<3Q", m.rd(self.out, 24))
            check(
                n == len(self.owners) and cap >= n and (n or cap == 0),
                "collector length",
            )
            check(
                [m.u32(ptr + i * 4) for i in range(n)] == self.owners, "collector IDs"
            )
            self.steps.append("result")
            if self.mode == "reserve":
                check(cap == n == 0)
                self.injected = m.new(16, 4)
                m.wr(self.out, words(4, self.injected, 0))
                self.steps.append("reserve")
        if pc == self.add:
            check(u.reg_read(DI) == self.q + 24 and m.rq(self.q + 16) == BUSY)
            check(self.read_event(u.reg_read(SI)) == self.conn, "published payload")
            self.adds += 1
        if pc == self.borrow or pc in self.panics:
            label = "borrow" if pc == self.borrow else "panic"
            self.steps.append(label)
            self.sites[label] = hex(m.rq(u.reg_read(SP)) - 6)
            u.reg_write(IP, m.RET_SENTINEL)

    def read_event(self, p):
        m = self.m
        check(m.rq(p) == HI + 6 and m.rq(p + 8) == self.none, "ConnectionRemoved/None")
        return m.u32(p + 32)

    def memory(self, u, access, addr, size, val, _):
        if not self.active:
            return
        m = self.m
        rd = access == UC_MEM_READ
        pc = u.reg_read(IP)
        if addr < self.event + 12 and addr + size > self.event:
            check(rd)
            if m.rq(self.rc + 16) != BUSY:
                # The inlined target closure can hoist immutable loads above
                # Weak::upgrade, even when the later tag check will fail.
                check(
                    self.method is None
                    and self.entry <= pc < self.inline_end
                    and m.rq(self.rc + 16) == 0
                    and not self.steps
                    and self.keyptr is None,
                    "early event access outside inline closure",
                )
                self.sites.setdefault("prefetch", []).append(hex(pc))
            if addr == self.event and size == 8:
                self.keys.append("tag")
            else:
                check(addr == self.event + 8 and size == 4, "input width")
                self.keys.append("input")
                self.sites.setdefault("input", []).append(hex(pc))
        if (
            self.keys == ["tag", "input"]
            and not rd
            and size == 4
            and val & MAX == self.key
        ):
            if u.reg_read(SP) <= addr < u.reg_read(SP) + 1024:
                check(m.rq(self.rc + 16) == BUSY, "saved key outside manager borrow")
                self.saved[addr] = pc
        if rd and addr == self.keyptr and not self.previous and not self.probed:
            check(size == 4 and m.u32(addr) == self.key)
            self.keys.append("local")
            self.sites.setdefault("local", []).append(hex(pc))
        if rd and self.ctrl <= addr < self.ctrl + 48:
            check(self.h is not None, "probe before hash")
            self.probed = True
        if (
            rd
            and self.ctrl - 32 * self.width <= addr < self.ctrl
            and "erase" not in self.steps
        ):
            if size == 4 and (self.ctrl - addr) % self.width == 0:
                self.compared.append(m.u32(addr))
        if not rd and addr == self.table + 24:
            check(self.probed and size == 8 and val == len(self.remaining))
            self.steps.append("erase")
        if addr == self.q + 16:
            check(size == 8 and m.rq(self.rc + 16) == BUSY)
            before = m.rq(addr)
            if rd:
                if "take" not in self.steps:
                    check(before == self.busy)
                    self.steps.append("ready")
                    self.sites["check"] = hex(pc)
                else:
                    check(before == BUSY)
            elif val & BUSY == BUSY:
                check(before == 0)
                self.steps.append("take")
                self.sites["take"] = hex(pc)
            else:
                check(
                    val == 0
                    and before == BUSY
                    and self.read_event(self.buf) == self.conn
                )
                self.steps.append("give")
                self.sites["give"] = hex(pc)
        if addr == self.q + 48 and not rd:
            check(val == 2 and m.rq(self.q + 16) == BUSY)
            self.steps.append("publish")

    def run(self, kind, k, mode="normal", busy=0):
        self.build(kind, {} if mode == "empty" else ROWS)
        m = self.m
        self.key, self.mode, self.busy = k, mode, busy
        self.probed = False
        self.hash_end = self.keyptr = self.collect_end = self.h = None
        self.saved, self.sites = {}, {}
        self.keys, self.compared, self.steps, self.entered = [], [], [], []
        self.injected = self.outlined = self.adds = 0
        wrong = mode == "wrong"
        rows = self.table_rows()
        self.remaining = [(i, v) for i, v in rows if i != k or wrong]
        hit = len(self.remaining) < len(rows)
        self.conn = dict(rows)[k] if self.player and hit else None
        self.owners = (
            [i for i, v in self.remaining if v == self.conn] if self.player else []
        )
        send = self.conn is not None and not self.owners
        m.wr(self.q + 16, words(busy))
        event = pack("<QI", HI + (5 if wrong else 14), k).ljust(72, b"\0")
        m.wr(self.event, event)
        blocks = dict(m.blocks)
        self.active = True
        m.invoke(self.entry, self.env, self.event)
        self.active = False
        check(
            self.entered
            == (
                ["WeakCaller", "method"]
                if self.ref
                else ["method"]
                if self.method
                else []
            ),
            ("method path", self.entered),
        )
        check(m.rd(self.event, 72) == event and self.table_rows() == self.remaining)
        check(
            m.rq(self.table + 24) == len(self.remaining) and blocks == m.blocks,
            "table length or leaked allocation",
        )
        if wrong:
            prefetched = self.sites.get("prefetch", [])
            check(
                self.keys == (["tag", "input"] if len(prefetched) == 2 else ["tag"])
                and self.steps == ["panic"]
                and not self.saved,
                "wrong tag",
            )
        else:
            check(
                self.probed and self.outlined in ((1,) if self.ref else (0, 1)),
                "remove path",
            )
            check_key(self.keys, self.previous, self.outlined)
            if k == SECOND and hit:
                check(
                    self.compared == [FIRST, SECOND], ("collision order", self.compared)
                )
            if mode == "reserve":
                check_lifetime(self.steps, self.previous)
                check(self.injected in m.frees)
            else:
                want = ["erase"] if hit else []
                if self.conn is not None:
                    want.extend(["collect", "result"])
                if send:
                    want.extend(
                        ["ready", "borrow"]
                        if busy
                        else ["ready", "take", "publish", "give"]
                    )
                check(self.steps == want, ("order", self.steps, want))
        count = int(send and not busy)
        # Keep inlined FIFO pushes under the same borrow and slot checks.
        check(self.adds == count if self.ref else self.adds <= count)
        check(m.rq(self.q + 48) == 1 + count)
        check(m.rq(self.q + 40) == 15 and m.rd(self.buf + 15 * 72, 72) == self.prior)
        check(m.rq(self.q + 16) == busy and m.rq(self.q + 72) == 0)
        if not wrong and not (send and busy):
            check(m.rd(self.rc, 24) == words(1, 4, 0), "callback borrow leaked")
        if (
            mode in ("reserve", "wrong")
            or (kind == "Target" and k == SECOND)
            or (busy and send)
        ):
            print(kind, mode, hex(self.entry), self.sites, self.steps)
        if mode == "reserve":
            self.order = self.steps
        if k == SECOND and hit:
            self.collision = self.keys, self.outlined
        return (
            self.h,
            self.remaining,
            self.owners,
            self.read_event(self.buf) if count else None,
        )

    def cases(self, negative=False):
        out = []
        rejected = 0
        for kind in ENTRIES:
            for key, mode, busy in [
                (FIRST, "empty", 0),
                (41, "miss", 1),
                (SECOND, "collision", 1),
                (0, "zero", 0),
                (MAX, "max", 0),
                (FIRST, "wrong", 0),
            ]:
                out.append(self.run(kind, key, mode, busy))
            if kind == "Player":
                for mode, busy in [
                    ("last", 0),
                    ("busy", 1),
                    ("exclusive", BUSY),
                    ("reserve", 0),
                ]:
                    out.append(self.run(kind, FIRST, mode, busy))
            if negative:
                keys, stub = self.collision
                for i in range(len(keys)):
                    reject(
                        lambda: check_key(keys[:i] + keys[i + 1 :], False, stub),
                        "key order",
                    )
                reject(lambda: check_key(keys + ["input"], False, stub), "key order")
                rejected += len(keys) + 1
                if kind == "Player":
                    for i in range(len(self.order)):
                        reject(
                            lambda: check_lifetime(
                                self.order[:i] + self.order[i + 1 :], False
                            ),
                            "temporary order",
                        )
                    reject(lambda: check_lifetime(self.order, True), "temporary order")
                    rejected += len(self.order) + 1
        print(
            len(out),
            "cases",
            "previous" if self.previous else "reference" if self.ref else "current",
        )
        if negative:
            print(
                "negative controls:",
                rejected,
                "altered or misclassified traces rejected",
            )
        return out


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    p.add_argument("--player", type=Path, action="append", default=[])
    p.add_argument("--previous", type=Path, action="append", default=[])
    args = p.parse_args()
    if not __debug__:
        p.error("the machine services require assertions")
    if {x.resolve() for x in args.player} & {x.resolve() for x in args.previous}:
        p.error("the same path cannot identify both previous and current guests")
    linux = Machine(REF_DIR / "game/libgraphwarrust.so", reference=True)
    ref = Probe(linux, linux).cases(args.negative)
    for previous, paths in [(True, args.previous), (False, args.player)]:
        for path in paths:
            check(
                Probe(linux, Machine(path), previous).cases() == ref,
                ("defined output", path),
            )


if __name__ == "__main__":
    main()

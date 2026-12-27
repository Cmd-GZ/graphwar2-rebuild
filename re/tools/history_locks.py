"""Observe the Linux FunctionInfo subscriber with a fresh real client and SoldierManager.

Pass the pre-fix build with --previous and the current build with --player.
The baseline explicitly asserts the pre-fix owner_id read order only.
"""

import argparse
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from linux_oracle import LinuxOracle, SHA256, _require as check
from manager_sync_oracle import HIGH, words
from player_client_machine import PlayerRoom
from player_machine import DI, SI, IP, rustc_196
from state_callbacks_oracle import Probe


def string(m, ptr):
    cap, address, n = unpack("<QQQ", m.rd(ptr, 24))
    check(
        cap == n < 1024 and (address == 1 if n == 0 else address > 1), "cloned String"
    )
    return address, m.rd(address, n) if n else b""


def describe(p):
    return ",".join(f"{name}@{pc:#x}" for name, pc in p)


def expected(old, some, hit, grow):
    if not some:
        return []
    seq = ["lookup", "borrow", "owner"] if old else ["owner", "lookup", "borrow"]
    if hit:
        seq += ["clone"]
        if grow:
            seq += ["grow"]
        seq += ["len"]
    return seq + ["release"]


def order(trace, old, some, hit, grow):
    names = [s for s, pc in trace]
    target = expected(old, some, hit, grow)
    check(names == target, (target, describe(trace)))


class History:
    def __init__(self, path, old):
        if not path:
            print("Linux reference", SHA256)
        self.old = old
        self.m = m = PlayerRoom(path, 77) if path else Probe(77)
        self.call = m.invoke if path else m.invoke_sparse
        self.none = HIGH if not path or rustc_196(path) else HIGH * 2 - 1
        self.soldier = (m.manager("soldier_manager") if path else m.managers[5]) - 24
        rows = []
        for p in LinuxOracle.buckets(m, m.handler + 8, 56):
            if m.rq(p) == 35:
                for s in LinuxOracle.buckets(m, p + 8, 24):
                    obj = m.rq(s + 8)
                    rows.append((m.rq(m.rq(s + 16) + 32), obj, m.rq(obj) + 24))
        [(self.callback, self.obj, self.history)] = rows
        h = self.history
        check(
            m.rq(h + 24) == h - 24 and m.rq(h + 40) == m.rq(m.client + 64), "recorder"
        )
        check(m.rq(h) == m.rq(h + 16) == 0 and m.rq(self.soldier + 72) == 0, "empty")
        if path:
            wk = m.pick(
                "::get_module_wk::<gw2_rebuild::graphwar_soldier_manager::GraphwarSoldierManager>"
            )
            clone = m.one("<alloc::string::String as core::clone::Clone>::clone")
            grow = m.pick("::function_history_recorder::FunctionData>>::grow_one")
        else:
            wk, clone, grow = 0x46E580, m.rq(0x9BA8F0), m.rq(0x9BB278)
            check((clone, grow) == (0x91E260, 0x460C90), "relocation")
        self.trace = None
        self.ev = m.alloc(72)
        self.previous = b""
        self.ptrs = set()
        # Re-use one source allocation with spare capacity across seven callbacks.
        self.repeated = m.string("x" * 13)[:16] + pack("<Q", 1)
        self.contents = []
        self.count = 0
        self.growth = []
        self.obs = {}
        for name, pc in (("lookup", wk), ("clone", clone), ("grow", grow)):
            m.uc.hook_add(UC_HOOK_CODE, self.enter, name, begin=pc, end=pc)
        for addr, flag in (
            (self.ev + 56, UC_HOOK_MEM_READ),
            (self.soldier + 16, UC_HOOK_MEM_WRITE),
            (h + 16, UC_HOOK_MEM_WRITE),
        ):
            m.uc.hook_add(flag, self.watch, addr, begin=addr, end=addr)
        m.uc.ctl_flush_tb()

    def enter(self, uc, pc, size, name):
        if self.trace is None:
            return
        m = self.m
        if name == "lookup":
            check(uc.reg_read(DI) == self.history + 40, "container")
            check(m.rq(self.soldier + 16) == self.shared, "premature borrow")
        else:
            self.locked()
            if name == "clone":
                check(
                    uc.reg_read(SI) == self.ev + 32,
                    "clone must source corrected_function",
                )
                self.out = uc.reg_read(DI)
            else:
                check(
                    uc.reg_read(DI) == self.history
                    and m.rq(self.history) == self.count,
                    "grow",
                )
                check(
                    string(m, self.out)[1] == self.text, "clone unfinished before grow"
                )
        self.trace.append((name, pc))

    def locked(self):
        check(
            self.m.rq(self.soldier) == 2
            and self.m.rq(self.soldier + 16) == self.shared + 1,
            "guard must be held",
        )
        check(self.m.rq(self.history - 8) == HIGH * 2 - 1, "RefMut")

    def watch(self, uc, access, addr, size, value, target):
        if self.trace is None:
            return
        m = self.m
        check(addr == target, "address")
        if target == self.ev + 56:
            check(size == 4, "owner width")
            name = "owner"
        elif target == self.soldier + 16:
            check(
                size == 8 and value in (self.shared, self.shared + 1),
                "borrow transition",
            )
            name = "borrow" if value == self.shared + 1 else "release"
        else:
            self.locked()
            check(size == 8 and value == self.count + 1, "entries length")
            self.entry = m.rq(self.history + 8) + self.count * 32
            check(m.rd(self.entry, 24) == m.rd(self.out, 24), "moved cloned String")
            check(m.rd(self.entry + 24, 8) == self.ids, "ids before len")
            name = "len"
        self.trace.append((name, uc.reg_read(IP)))

    def fire(self, sid, text, pid=None, shared=0):
        m, h = self.m, self.history
        self.shared = shared
        self.text = text.encode() if text is not None else None
        self.ids = words(pid or 0, sid)
        if text is None:
            source = pack("<QQQ", self.none, 0, 0)
        elif text == "x":
            source = self.repeated
        else:
            source = m.string(text) if text else pack("<QQQ", 0, 1, 0)
        data = (
            pack("<Q", HIGH + 35) + m.string("uncorrected") + source + words(sid)
        ).ljust(72, b"\0")
        m.wr(self.ev, data)
        before = m.rd(h, 24)
        cap, _, n = unpack("<QQQ", before)
        check(n == self.count and n <= cap and m.rq(self.soldier + 16) == 0, "start")
        if shared:
            m.wr(self.soldier + 16, pack("<Q", shared))
        self.out = None
        self.trace = []
        self.call(self.callback, self.obj, self.ev)
        trace, self.trace = self.trace, None
        hit = pid is not None
        order(trace, self.old, text is not None, hit, n == cap)
        for name, pc in trace:
            check(self.obs.setdefault((name, hit), pc) == pc, ("site", name))
        check(m.rq(self.soldier + 16) == shared and m.rq(self.soldier) == 1, "release")
        check(m.rq(h - 8) == 0 and m.rq(h - 24) == 1, "callback return")
        if shared:
            m.wr(self.soldier + 16, bytes(8))
        check(m.rd(self.ev, 72) == data, "event unchanged")
        ptr2 = m.rq(h + 8)
        check(m.rd(ptr2, n * 32) == self.previous if n else True, "earlier entries")
        if hit:
            if n == cap:
                check(m.rq(h) == max(4, 2 * cap), "capacity")
                self.growth.append(n)
            else:
                check(m.rd(h, 16) == before[:16], "spare")
            check(m.rq(h + 16) == n + 1 and self.entry == ptr2 + n * 32, "append")
            dest, payload = string(m, self.entry)
            check(payload == self.text, "corrected text")
            if text:
                check(dest not in self.ptrs and dest != m.rq(self.ev + 40), "alias")
                self.ptrs.add(dest)
            self.contents.append(payload)
            self.count += 1
            self.previous = m.rd(ptr2, self.count * 32)
        else:
            check(m.rd(h, 24) == before, "unexpected push")
        return trace

    def run(self):
        self.fire(101, None)
        self.fire(101, "empty table")
        self.m.step(15, words(101, 7))
        self.fire(101, None)
        self.fire(999, "unknown owner")
        trace = self.fire(101, "x", 7)
        self.fire(101, "x", 7)
        self.fire(101, "", 7)
        self.fire(101, "λ+π", 7)
        self.fire(101, None)
        self.fire(999, "", shared=1)
        self.fire(101, "x", 7, shared=1)
        self.m.step(15, words(102, 42))
        for _ in range(4):
            self.fire(102, "x", 42)
        self.fire(102, "", 42)
        check(
            self.count == 10 and self.growth == [0, 4, 8] and len(self.ptrs) == 8,
            "total",
        )
        original = unpack("<QQQ", self.repeated)[1]
        check(self.m.rd(original, 13) == b"x" * 13, "source unchanged")
        self.m.wr(original, b"y")
        entries = self.m.rq(self.history + 8)
        check(
            [string(self.m, entries + 32 * i)[1] for i in range(self.count)]
            == self.contents,
            "source isolation",
        )
        print(
            "baseline" if self.old else "match",
            describe(trace),
            "10 appends/6 skips, 8 buffers, grow@0,4,8",
        )
        return trace


def controls(trace):
    def reject(rows):
        try:
            order(rows, False, True, True, True)
        except AssertionError:
            return
        raise AssertionError("negative control failed")

    reject(trace[1:3] + trace[:1] + trace[3:])
    reject(trace[:3] + trace[4:])
    reject(trace[:3] + trace[4:5] + trace[3:4] + trace[5:])
    reject(trace[:4] + trace[5:])
    reject(trace[:-2] + trace[-1:] + trace[-2:-1])
    print(
        "5 mutated trace controls rejected: late owner, no clone, late clone, no grow, early release"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--previous",
        "--baseline",
        dest="baseline",
        type=Path,
        action="append",
        default=[],
    )
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--negative", action="store_true")
    if not __debug__:
        parser.error("requires Python assertions")
    args = parser.parse_args()
    if set(args.baseline) & set(args.player):
        parser.error("same file supplied in both groups")
    trace = History(None, False).run()
    if args.negative:
        controls(trace)
    for path in args.baseline:
        History(path, True).run()
    for path in args.player:
        History(path, False).run()


if __name__ == "__main__":
    main()

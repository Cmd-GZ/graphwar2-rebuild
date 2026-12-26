#!/usr/bin/env python3
"""Compare command ownership, player lookup and queued requests in Linux guest code.

The reference registry test keeps all 22 client modules. Paired tests supply
three manager handles to exercise missing and busy managers independently.
They stop at the first panic or failed allocation, before unwinding.
"""

import argparse
from collections import Counter
import hashlib
from itertools import permutations
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

from input_delivery_oracle import registrations, Delivery, DrawOracle
from linux_oracle import REF_DIR, _require as check
from player_machine import Machine, DI, SI, DX, IP, SP


ORIG = REF_DIR / "game/libgraphwarrust.so"
PREVIOUS = {
    "c160b59eee5a6edc75082153194855320c35ab2248225d8f6cfed6e19e103c36",
    "1bdb9c66122e4b5e9de010faadaee06ffb413e9d8da768682164912d477feb05",
}

MASK = (1 << 64) - 1


def words(*x):
    return struct.pack("<" + "Q" * len(x), *(k & MASK for k in x))


def ints(x):
    return struct.pack("<" + "I" * len(x), *x)


class Stop(Exception):
    pass


class Guest:
    """X backend, T turn, L local, B bots, Q queue, M module container."""

    def __init__(self, p):
        self.reference = org = p == ORIG
        self.m = m = Machine(p, reference=org)

        def pick(a, b):
            return a if org else m.pick(b)

        def register(pc, fn):
            assert pc not in m.hooks
            m.hooks[pc] = fn
            m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=pc, end=pc)

        def entry(a, i, once=False):
            if org:
                return a
            s = "::ready::{closure#" + str(i) + "}"
            if once:
                s += " as core::ops::function::FnOnce<(&str,)>>::call_once::{shim:vtable#0}"
            addrs = {
                pc
                for pc, n in m.symbols
                if "graphwar_root_node::GraphwarRootNode as " in n and n.endswith(s)
            }
            assert len(addrs) == 1, addrs
            return addrs.pop()

        self.pc = dict(
            edit=entry(0x3A54E0, 0),
            submit=entry(0x3A55E0, 1),
            keypad=entry(0x3A5620, 3),
            submit_once=entry(0x3B7020, 1, True),
            keypad_once=entry(0x3B6E00, 3, True),
            once=entry(0x3B6ED0, 0, True),
            update=pick(0x516AD0, "::GraphwarGameClient>::update_function"),
            fire=pick(0x516510, "::GraphwarGameClient>::fire_function"),
        )
        self.hash = pick(0x47DEC0, "::BuildHasher>::hash_one::<&u32>")
        print(" ".join(k + "=" + hex(v) for k, v in self.pc.items()))
        for key, pc, cls in [
            ("T", 0x46B740, "GraphwarTurnManager"),
            ("L", 0x46C430, "GraphwarLocalPlayerManager"),
            ("B", 0x46B460, "GraphwarComputerPlayerManager"),
        ]:
            if not org:
                ids = {
                    a for a, s in m.symbols if "::get_module::<" in s and s.endswith("::" + cls + ">")
                }
                assert len(ids) == 1, ids
                pc = ids.pop()
            register(pc, lambda u, key=key: self.module(u, key))
        for mode, pc, name in [
            ("borrow", 0x925320, "core::cell::panic_already_mutably_borrowed"),
            ("exclusive", 0x9252F0, "core::cell::panic_already_borrowed"),
            ("unwrap", 0x925410, "core::option::unwrap_failed"),
            ("alloc_err", 0x91DD8C, "alloc::raw_vec::handle_error"),
        ]:
            register(pick(pc, name), lambda u, mode=mode: self.panic(u, mode))
        for key in ("fire", "update"):
            pc = self.pc[key]
            m.uc.hook_add(UC_HOOK_CODE, lambda u, a, n, d, k=key: self.enter(u, k), begin=pc, end=pc)
        m.uc.hook_add(
            UC_HOOK_MEM_WRITE, self.write, begin=m.HEAP_BASE, end=m.HEAP_BASE + m.HEAP_SIZE - 1
        )
        for fn, title in [("alloc", "+"), ("dealloc", "-")]:
            a = m.one("__rustc::__rust_" + fn)
            old = m.hooks[a]
            m.hooks[a] = lambda u, old=old, title=title: self.alloc(u, title, old)
        self.watch = {}

    def panic(self, u, mode):
        self.tr.append("panic:" + mode)
        self.err = mode
        self.err_site = hex(self.m.rq(u.reg_read(SP)))
        if self.reference and self.err_site in ("0x516ed1", "0x516875"):
            loc = u.reg_read(DI)
            file, size, line, col = struct.unpack("<QQII", self.m.rd(loc, 24))
            check(self.m.rd(file, size) == b"src/graphwar_game_client.rs", hex(file))
            expected = 173 if self.err_site == "0x516ed1" else 159
            check((line, col) == (expected, 41), (line, col))
        raise Stop

    def enter(self, u, k):
        assert u.reg_read(DI) == self.client
        p, n = u.reg_read(SI), u.reg_read(DX)
        assert self.m.rd(p, n) == self.expected, (k, self.m.rd(p, n), self.expected)
        name = self.which(p)
        self.tr.append(k + "@" + name)

    def alloc(self, u, title, old):
        p, n = u.reg_read(DI), u.reg_read(SI)
        if title == "+":
            label = ("text" if n == 1 else "list" if n == 4 else "unknown") + str(len(self.names))
            self.tr.append("alloc " + label + " " + str(p))
            if self.fail == label:
                return 0
            a = old(u)
            self.names[a] = label
            return a
        self.tr.append("free " + self.which(p))
        return old(u)

    def which(self, v):
        return self.names.get(v, "empty" if v == 1 else "???")

    def write(self, u, ac, a, n, v, d):
        if a in self.watch:
            t = self.watch[a]
            if t == "cache.ptr":
                v = self.which(v)
            elif v & MASK == MASK:
                v = -1
            self.tr.append(t + "=" + str(v))

    def module(self, u, key):
        assert u.reg_read(DI) == self.rc["M"] + 24
        if key == "T":
            self.round += 1
            if self.round == 2:
                # Force a change between update and fire, without running another thread.
                if self.flip is not False:
                    self.turndata(self.flip)
                if self.deferred:
                    self.m.wr(self.rc["T"] + 16, words(-1))
        self.tr.append("get" + key)
        if self.missing == key and (not self.deferred or self.round == 2):
            return 0
        p = self.rc[key]
        self.m.wr(p, words(self.m.rq(p) + 1))
        return p

    def turndata(self, ids):
        """Build the sequential vector or just the iterated simultaneous-turn buckets."""
        m = self.m
        a = self.arc + 24
        if self.seq:
            p = m.alloc(4 * len(ids) + 4)
            m.wr(p, ints(ids))
            m.wr(a, words(len(ids), p, len(ids), max(len(ids) - 1, 0)))
        else:
            assert len(ids) <= 14
            ctrl = m.alloc(16 * 40 + 32) + 16 * 40
            m.wr(ctrl, (b"\x00" * len(ids) + b"\xff" * (16 - len(ids))) * 2)
            for i, pid in enumerate(ids):
                m.wr(ctrl - 40 * (i + 1), ints([pid]))
            m.wr(a + 40, words(ctrl, 15, 14 - len(ids), len(ids)))
            m.wr(a + 88, b"\x01")

    def case(
        self,
        entry="edit",
        text=" x\x00π\n ",
        cache="prevπ",
        client=True,
        local=(7, 9, 22),
        bots=(9,),
        order=(11, 9, 7, 22),
        seq=False,
        staged=False,
        missing=None,
        busy=None,
        flip=False,
        deferred=False,
        fail=None,
    ):
        m = self.m
        self.tr = []
        self.round = 0
        self.flip = flip
        self.seq = seq
        self.deferred = deferred
        self.fail = fail
        self.err = None
        self.err_site = ""
        self.missing = missing
        # Bias each reference count so the guest releases only its own handles.
        self.rc = {k: m.alloc(768) for k in "XTBLQM"}
        r = self.rc
        for k, p in r.items():
            m.wr(p, words(3, 1, -1 if k == busy else 0))
        self.client = c = r["X"] + 0x1F8
        if client:
            m.wr(c, words(r["Q"]))
        m.wr(c + 0x40, words(r["M"]))
        self.arc = m.alloc(192)
        m.wr(self.arc, words(3, 1))
        m.wr(r["T"] + 48, words(self.arc))
        self.turndata(order)
        player_ids = m.alloc(128)
        m.wr(player_ids, ints(local))
        m.wr(r["L"] + 24, words(len(local), player_ids, len(local)))
        b = r["B"]
        ctrl = m.alloc(16 * 120 + 32) + 16 * 120
        m.wr(b + 0x50, words(12345, 67890))
        group = bytearray([255] * 16)
        for bot in bots:
            key = m.alloc(4)
            m.wr(key, ints([bot]))
            h = m.invoke(self.hash, b + 0x50, key)
            i = h & 15
            while group[i] != 255:
                i = (i + 1) & 15
            group[i] = h >> 57
            m.wr(ctrl - 120 * (1 + i), ints([bot]))
        m.wr(ctrl, bytes(group) * 2)
        m.wr(b + 48, words(ctrl, 15, 14 - len(bots), len(bots)))
        # Start at the final slot to exercise wraparound. The staging vector stays contiguous.
        dq, v = m.alloc(8 * 72), m.alloc(8 * 72)
        m.wr(r["Q"] + 24, words(8, dq, 7, 0, 8, v, 0, int(staged)))
        x = r["X"]
        box = m.new(8, 8) if entry.endswith("once") else m.alloc(8)
        m.wr(box, words(x))
        old = cache.encode()
        ptr = m.new(len(old), 1) if old else 1
        if old:
            m.wr(ptr, old)
        m.wr(x + 0xF8, words(len(old), ptr, len(old)))
        arg = ("fire" if entry.startswith(("submit", "keypad")) else text).encode()
        self.expected = old if entry.startswith(("submit", "keypad")) else arg
        argp = m.alloc(len(arg) + 1)
        m.wr(argp, arg + b"\0")
        self.names = {argp: "input", box: "box"}
        if old:
            self.names[ptr] = "old"
        self.watch = {p + 16: k for k, p in r.items()}
        self.watch.update({p: k + ".rc" for k, p in r.items()})
        self.watch.update(
            {
                x + 0xF8: "cache.cap",
                x + 0x100: "cache.ptr",
                x + 0x108: "cache.len",
                r["Q"] + 48: "dq",
                r["Q"] + 72: "vec",
                self.arc + 16: "lock",
            }
        )
        try:
            m.invoke(self.pc[entry], c if entry in ("update", "fire") else box, argp, len(arg))
        except Stop:
            pass
        except BaseException:
            print("ERROR", hex(m.uc.reg_read(IP)), self.tr)
            raise
        self.watch = {}
        out = []
        for i in range(m.rq(r["Q"] + (72 if staged else 48))):
            a = v + 72 * i if staged else dq + 72 * ((7 + i) % 8)
            tag = m.rq(a) - (1 << 63)
            if tag == 34:
                s = m.rd(m.rq(a + 16), m.rq(a + 24))
                assert s == self.expected
                out.append(("update", m.u32(a + 32), s.decode(), self.which(m.rq(a + 16))))
            else:
                assert tag == 32, tag
                out.append(("fire", m.u32(a + 8)))
        cache = m.rd(m.rq(x + 0x100), m.rq(x + 0x108)).decode()
        return dict(trace=self.tr, events=out, cache=cache, error=self.err, site=self.err_site)


def cases():
    for e in ("edit", "once", "submit", "keypad", "submit_once", "keypad_once", "fire", "update"):
        for extra in (
            {},
            {"text": "", "cache": ""},
            {"text": ""},
            {"cache": ""},
            {"seq": True},
            {"order": []},
            {"order": [], "seq": True},
            {"order": [0xFFFFFFFF], "local": [0xFFFFFFFF]},
            {"order": [11], "busy": "B"},
            {"staged": True},
            {"local": []},
            {"busy": "Q"},
            {"busy": "M"},
            {"busy": "T"},
            {"busy": "L"},
            {"busy": "B"},
            {"missing": "T"},
            {"missing": "L"},
            {"missing": "B"},
            {"busy": "T", "missing": "L"},
        ):
            yield dict(entry=e, **extra)
        if e not in ("fire", "update"):
            yield dict(entry=e, client=False)
            yield dict(entry=e, busy="X")
        if e not in ("edit", "once", "update"):
            yield dict(entry=e, flip=[22])
            yield dict(entry=e, order=[], flip=[22])
            yield dict(entry=e, flip=[])
            yield dict(entry=e, deferred=True, missing="L")
        if e not in ("update", "fire"):
            for fail in ("text3", "list4", "text5"):
                yield dict(entry=e, fail=fail)
    for ids in permutations([7, 11, 22]):
        for bots in ([], [7], [22], [7, 22]):
            for e in ("edit", "submit"):
                yield dict(entry=e, order=ids, bots=bots)


def compare(a, b):
    """Require the same payload even when checking known differences in the older binary."""
    check(a["cache"] == b["cache"] and a["events"] == b["events"], (a, b))
    x, y = a["trace"], b["trace"]
    if x == y and a["error"] == b["error"]:
        return "same"
    if a["error"] == "borrow" and b["error"] == "unwrap" and x[-3:] == ["getT", "M=0", "panic:borrow"]:
        return "error_order"
    if (
        a["error"] == "borrow"
        and b["error"] == "borrow"
        and x[-3:] == ["getT", "M=0", "panic:borrow"]
        and y[-3:] == ["getB", "M=0", "panic:borrow"]
    ):
        return "later_borrow_failure"

    def clean(t):
        return [s for s in t if s not in ("T=1", "T=0")]

    check(clean(x) == clean(y) and a["error"] == b["error"], (a, b))
    return "turn_borrow"


def registered():
    """Check the borrow at every lookup without overriding the module registry."""
    tables = registrations()
    total = 0
    for seed in [2, 7]:
        q = Delivery(tables, seed)
        q.prepare("SimultaneousTurns", [(7, 18), (11, 42), (22, 18)], [(7, 107), (11, 111), (22, 122)])

        def find(n):
            return next(t[-1] for t in q.registry[-22:] if t[1] == n)

        turn, local, bots = (find(k) for k in (0x46A030, 0x4694F0, 0x469E50))
        trace = []
        for name, ptr in [
            ("T", turn),
            ("L", local),
            ("B", bots),
            ("Q", q.queue),
            ("M", q.rq(q.client + 64)),
        ]:

            def record(u, kind, a, n, value, _, p=ptr, k=name):
                if a == p + 16 or a == p and k in ("T", "B", "L"):
                    trace.append((u.reg_read(IP), k + (".rc" if a == p else ""), value, q.rq(turn + 16)))

            q.uc.hook_add(UC_HOOK_MEM_WRITE, record, begin=ptr, end=ptr + 23)
        for keys in [[], [7], [7, 22]]:
            DrawOracle.bot_keys(q, keys)
            for entry, arg in [("edit", "a\0π"), ("submit", "fire")]:
                trace.clear()
                q.send(entry, arg)
                end = [(i, s) for i, s in enumerate(trace) if s[1] == "T"]
                check([s[2] for _, s in end] == [1, 0] * (1 if entry == "edit" else 2), end)
                for first, last in zip(end[::2], end[1::2], strict=True):
                    inside = trace[first[0] + 1 : last[0]]
                    check(all(s[3] == 1 for s in inside), trace)
                    check(
                        [s[1] for s in inside if s[1] in ("B.rc", "L.rc")]
                        == ["L.rc", "B.rc", "B.rc", "L.rc"],
                        inside,
                    )
                    check(trace[last[0] + 1][1] == "T.rc", trace)
                    check(sum(s[1] == "Q" for s in inside) == (2 if len(keys) < 2 else 0), inside)
                total += 1
    check(total == 12, total)
    print("Reference registry", total, "callbacks")


def check_reference(cfg, a):
    if cfg.get("busy") == "T" or cfg.get("deferred"):
        check(a["error"] == "borrow" and a["trace"][-3:] == ["getT", "M=0", "panic:borrow"], a)
        check(a["site"] == ("0x516875" if cfg.get("deferred") else "0x516ed1"), a)
        if cfg.get("deferred"):
            check([(k, i) for k, i, *_ in a["events"]] == [("update", 7)], a)
    if "flip" in cfg:
        expected = [("update", 7)] if cfg.get("order") != [] else []
        if cfg["flip"]:
            expected.append(("fire", 22))
        check([(k, i) for k, i, *_ in a["events"]] == expected, a)
    if not a["error"]:
        trace = a["trace"]
        check(trace.count("getT") == trace.count("T=1") == trace.count("T=0"), a)
        for i, op in enumerate(trace):
            if op == "getT":
                check(trace[i : i + 5] == ["getT", "M=0", "T=1", "M=1", "getL"], a)
            if op == "T=0":
                check(trace[i - 2 : i + 2] == ["B.rc=3", "L.rc=3", "T=0", "T.rc=3"], a)
    if cfg.get("fail"):
        check(a["error"] == "alloc_err", a)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--player", type=Path)
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O to enable upstream registration checks")
    registered()
    ref = Guest(ORIG)
    rows = []
    for cfg in cases():
        a = ref.case(**cfg)
        check_reference(cfg, a)
        rows.append((cfg, a))
    counts = Counter(tuple(x[0] for x in r["events"]) for _, r in rows)
    check(counts == {(): 146, ("update",): 49, ("fire",): 5, ("update", "fire"): 58}, counts)
    stops = Counter(r["error"] for _, r in rows)
    check(stops == {None: 157, "borrow": 45, "exclusive": 14, "unwrap": 24, "alloc_err": 18}, stops)
    print("Reference", len(rows), "requests", counts, "stops", stops)
    for path, old in [(args.previous, True), (args.player, False)]:
        if path is None:
            continue
        if old:
            check(hashlib.sha256(path.read_bytes()).hexdigest() in PREVIOUS, "unexpected old library")
        guest = Guest(path)
        results = Counter()
        for cfg, a in rows:
            b = guest.case(**cfg)
            verdict = compare(a, b)
            if not old:
                check(verdict == "same", (cfg, a, b))
            results[verdict] += 1
        expected = (
            {"same": 34, "turn_borrow": 203, "later_borrow_failure": 8, "error_order": 13}
            if old
            else {"same": 258}
        )
        check(results == expected, results)
        print("previous" if old else "current", results)


if __name__ == "__main__":
    main()

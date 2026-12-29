#!/usr/bin/env python3
"""Execute the installed turn callbacks, removal, rotation and timer publication.

Only synthetic IDs, life notices and ticks.  --previous expects the cached
deadline in next_turn.  --player expects a reread during the queue borrow.
"""

import argparse
from collections import Counter
import gc
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ

from linux_oracle import LinuxOracle, REF_DIR, SHA256, _require as check, emu
from player_machine import CX, DI, DX, IP, R8, SI, player_elf_machines
from turn_lifetime_oracle import EmptyClient, turn_room, fn, ids, read_roster, words
from turn_removal_oracle import removal_sites

HIGH = 1 << 63
MAX = 2 * HIGH - 1
METHOD = "::GraphwarTurnManager>::subscribe_to_events_event_handler::{closure#"
TICKS = (1800, 3600, 7200, 10800, 18000, None)


def slot(m, tag, owner):
    [bucket] = [b for b in LinuxOracle.buckets(m, m.handler + 8, 56) if m.rq(b) == tag]
    [entry] = [b for b in LinuxOracle.buckets(m, bucket + 8, 24) if m.rq(m.rq(b + 8)) == owner]
    capture, vt = unpack("<QQ", m.rd(entry + 8, 16))
    size, align, once, body = unpack("<4Q", m.rd(vt + 8, 32))
    check((size, align, m.u32(entry)) == (8, 8, {5: 52, 14: 53}[tag]), "registration")
    if isinstance(m, EmptyClient):
        check(
            (vt, once, body) == {5: (0x957BE8, 0x47ACA0, 0x463750), 14: (0x957C10, 0x47AF60, 0x463770)}[tag],
            "vtable",
        )
    elif getattr(m, "legacy", False):
        # Both callbacks have the same legacy spelling. The registered tag,
        # manager handle and callback vtable above distinguish the two slots.
        name = (
            "gw2_rebuild::graphwar_turn_manager::GraphwarTurnManager::"
            "subscribe_to_events_event_handler::{{closure}}"
        )
        hits = m.sites(name)
        check(len(hits) == 2 and body in hits, ("turn closures", hits))
    else:
        check(body == m.pick(METHOD + str(int(tag == 14)) + "}"), "callback body")
    return body, capture


class Probe:
    def __init__(self, m, mode, previous):
        self.m, self.mode, self.previous = m, mode, previous
        self.ref = isinstance(m, EmptyClient)
        self.t = m.managers[13]
        self.rc = self.t - 24
        self.arc = m.rq(self.t + 24)
        self.queue = m.queue
        self.life = m.managers[11]
        self.l_arc = m.rq(self.life + 16)
        self.send, self.remove = [slot(m, k, self.rc) for k in (5, 14)]
        check(self.send[0] != self.remove[0], "merged turn callbacks")
        self.out = m.alloc(24)
        self.event = m.alloc(72)
        self.rows, self.counts = [], Counter()
        self.sites = set()
        self.phase = None
        self.next = fn(m, 0x463DA0, "TurnManager", "next_turn")
        self.is_on = fn(m, 0x462B50, "TurnManager", "is_on_turn")
        self.queries = [
            fn(m, pc, "TurnManager", "get_current_turn_" + k)
            for pc, k in ((0x463340, "players"), (0x463460, "soldiers"))
        ]
        self.error = None
        check(self.refs() == (1, 4, 0), "initial counts")
        check(m.rd(self.arc + 96, 16) == pack("<QQ", 12345, 45678), "turn keys")
        if self.ref:
            for addr, dest in (
                (0x9BAC98, 0x3C2530),
                (0x9BAC80, 0x3D3530),
                (0x9BAC88, 0x3D38F0),
                (0x9BA608, 0x925660),
                (0x9BA678, 0x925430),
                (0x9BA6D0, 0x9252F0),
            ):
                check(m.rq(addr) == dest, "GOT")
        code = {
            self.send[0]: "send",
            self.remove[0]: "remove",
            fn(m, 0x463580, "TurnManager", "handle_entity_removed_event"): "handle",
            fn(m, 0x462FE0, "TurnManager", "send_all_info_events"): "sync",
            fn(m, 0x454950, "LifeManager", "get_alive"): "alive",
            self.queries[0]: "players",
            self.queries[1]: "soldiers",
            0x486F20 if self.ref else removal_sites(m)[2]: "erase",
            0x528070 if self.ref else m.one("__rustc::__rust_dealloc"): "free",
            0x3D3530 if self.ref else m.qadd: "publish",
            0x9252F0 if self.ref else m.one("core::cell::panic_already_borrowed"): "busy",
            0x925430 if self.ref else m.one("core::result::unwrap_failed"): "poison",
            0x925660 if self.ref else m.one("core::panicking::panic"): "wrong",
            0x8F5CC0 if self.ref else m.one("<std::sys::sync::mutex::futex::Mutex>::lock_contended"): "wait",
        }
        if self.ref:
            code.update({0x3D1C10: "call", 0x3D2ED0: "call0"})
        else:
            code[m.one("core::panicking::panic_fmt")] = "wrong"
        for pc, name in code.items():
            m.uc.hook_add(UC_HOOK_CODE, self.code, name, begin=pc, end=pc)
        for base, n, role in (
            (self.rc, 24, "rc"),
            (self.queue + 16, 8, "queue"),
            (self.arc + 16, 4, "turn"),
            (self.arc + 48, 8, "index"),
            (self.arc + 88, 8, "length"),
            (self.life - 8, 8, "life"),
            (self.l_arc + 16, 4, "life_lock"),
        ):
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.write, (role, base), begin=base, end=base + n - 1)
        m.uc.hook_add(
            UC_HOOK_MEM_WRITE | UC_HOOK_MEM_READ, self.timer, begin=self.arc + 56, end=self.arc + 63
        )
        m.uc.ctl_flush_tb()
        m.invoke(fn(m, 0x462D20, "TurnManager", "set_turn_mode"), self.t, mode)
        m.step()

    def refs(self):
        return unpack("<3Q", self.m.rd(self.rc, 24))

    def roster(self):
        return read_roster(self.m, self.arc)

    def start(self, phase, replace=None):
        self.phase, self.replace = phase, replace
        self.before, self.error = self.roster(), None
        self.log, self.reads, self.pending = [], [], {}
        self.lock_count = 0
        self.calls = 0

    def code(self, u, pc, n, role):
        if not self.phase:
            return
        m = self.m
        a, b = u.reg_read(DI), u.reg_read(SI)
        locked = m.u32(self.arc + 16)
        if role in ("wrong", "busy", "poison", "wait"):
            if role == "wait":
                check(a == self.arc + 16, "waited on wrong mutex")
                loc = None
            else:
                p = {"wrong": u.reg_read(DX), "busy": a, "poison": u.reg_read(R8)}[role]
                ptr, length, row, col = unpack("<QQII", m.rd(p, 24))
                check(0 < length < 128, "panic location length")
                loc = (m.rd(ptr, length).decode(), row, col)
            self.error = role, loc, locked
            u.reg_write(IP, 0xDEADBEEF if self.ref else m.RET_SENTINEL)
            return
        if role in ("send", "remove"):
            check(a == (self.send if role == "send" else self.remove)[1], "capture")
            self.evt = b
            self.calls += 1
        elif role in ("call", "call0"):
            check(a == self.rc and b == (0x463580 if role == "call" else 0x462FE0), "WeakCaller")
            if role == "call":
                check(u.reg_read(DX) == self.evt, "event forwarding")
        elif role in ("sync", "handle"):
            check(
                a == self.t and self.refs() == (2, 5, MAX) and locked == int(self.phase == "wait"),
                "callback borrow",
            )
            if role == "handle":
                check(b == self.evt, "event identity")
            self.log.append((role,))
        elif role == "alive":
            check(a == self.life and locked == 1 and m.rq(a - 8) == 1, "life lookup")
            self.log.append(("alive", b & 0xFFFFFFFF))
        elif role in ("players", "soldiers"):
            check(not locked and b == self.t, "getter boundary")
            self.log.append((role,))
        elif role == "erase":
            check(b == self.arc + 64 and locked == 1, "erase target")
            pid = m.u32(u.reg_read(CX))
            self.log.append(("erase", pid))
            for addr in LinuxOracle.buckets(m, b, 40):
                if m.u32(addr) == pid and m.rq(addr + 8):
                    self.pending[m.rq(addr + 16)] = pid, m.rq(addr + 8) * 4
        elif role == "free" and a in self.pending:
            pid, size = self.pending.pop(a)
            check((b, u.reg_read(DX), locked) == (size, 4, 1), "soldier vector free")
            check(pid not in [v[0] for v in self.roster()["entries"]], "stale bucket")
            self.log.append(("drop", pid))
        elif role == "publish":
            tag = m.rq(b) - HIGH
            # Ignore only the inbound EntityRemoved itself, outside slot 13.
            if tag == 14 and self.phase == "notice" and not self.calls:
                return
            check(a == self.queue + 24 and m.rq(a - 8) == MAX and locked == 1, "publication")
            check(tag in (43, 47, 49), ("event tag", tag))
            args = (
                (m.rd(b + 8, 1)[0],)
                if tag == 47
                else (m.u32(b + 8), m.u32(b + 12) if tag == 43 else m.rd(b + 12, 1)[0])
            )
            self.log.append(("event", tag, *args))
            if self.phase == "turn" and tag == 43:
                check(
                    [e[0] for e in self.roster()["entries"]] == [e[0] for e in self.before["entries"]],
                    "early elimination",
                )

    def write(self, u, kind, addr, width, value, item):
        if not self.phase:
            return
        role, base = item
        if role in ("life", "life_lock") and self.phase != "turn":
            return
        value &= MAX
        if role == "rc":
            role = ("strong", "weak", "borrow")[(addr - base) // 8]
        elif role == "turn":
            self.lock_count += value == 1
        elif role == "queue" and self.phase == "notice":
            return
        if role == "queue" and self.phase == "turn" and self.lock_count == 2 and value == MAX:
            if self.replace is not None:
                self.m.wr(self.arc + 56, words(*self.replace))
        if role in ("index", "length"):
            check(self.m.u32(self.arc + 16) == 1, "update outside turn lock")
        self.log.append((role, value))

    def timer(self, u, kind, p, width, value, _):
        if self.phase != "turn":
            return
        check(self.lock_count == 2 and self.m.u32(self.arc + 16) == 1, "timer lock")
        borrowed = self.m.rq(self.queue + 16)
        if kind == UC_MEM_READ:
            check(borrowed == MAX, "timer reread before queue borrow")
            self.reads.append((p - self.arc, width))
            self.sites.add((hex(u.reg_read(IP)), p - self.arc, width))
        else:
            check(not borrowed, "timer write during queue borrow")
            self.log.append(("write", p - self.arc, width, value & 0xFFFFFFFF))

    def finish(self, label, *values):
        self.phase = None
        check(not self.error and not self.pending, ("unclean exit", self.error, self.pending))
        check(
            self.refs() == (1, 4, 0)
            and not self.m.u32(self.arc + 16)
            and not self.m.rq(self.queue + 16)
            and not self.m.rq(self.life - 8),
            "guard leak",
        )
        self.rows.append((label, self.log, self.roster(), self.m.rd(self.arc + 56, 8), *values))
        self.counts[label] += 1

    def notice(self, eid):
        self.start("notice")
        self.m.step(14, words(eid))
        kept = [r for r in self.before["entries"] if r[0] != eid]
        hit = len(kept) < len(self.before["entries"])
        expected = [("weak", 5), ("strong", 2), ("borrow", MAX), ("handle",), ("turn", 1), ("erase", eid)]
        if hit:
            expected.extend((("length", len(kept)), ("drop", eid)))
        expected.extend((("turn", 0), ("borrow", 0), ("strong", 1), ("weak", 4)))
        check(self.calls == 1 and self.log == expected, ("slot 13", eid, self.log))
        check(self.roster() == dict(self.before, entries=kept), "entry or index changed")
        self.finish("hit" if hit else "miss", eid)

    def announce_zero(self, pid):
        self.start("zero")
        self.m.step(43, words(pid, 0))
        order = self.before["order"][:]
        if pid not in order:
            order.append(pid)
        kept = [r for r in self.before["entries"] if r[0] != pid]
        check(self.roster() == dict(order=order, current=order.index(pid), entries=kept), "TurnInfo zero")
        check(
            [s[0] for s in self.log if s[0] in ("index", "erase", "event")] == ["index", "erase", "event"],
            ("set_turn order", self.log),
        )
        self.finish("zero", pid)

    def query(self, eid):
        self.start("query")
        out = []
        for pc in self.queries:
            self.m.invoke(pc, self.out, self.t)
            out.append(ids(self.m, self.out))
        players = [r[0] for r in self.before["entries"]]
        if not self.mode:
            players = [self.before["order"][self.before["current"]]] if self.before["order"] else []
        soldiers = [s[i] for p, s, i in self.before["entries"] if p in players and s]
        check(out == [players, soldiers], ("getter mismatch", out))
        on = self.m.invoke(self.is_on, self.t, eid) & 255
        check(on == int(eid in players + soldiers), "is_on_turn")
        names = ["players", "soldiers", "soldiers"] + ([] if eid in soldiers else ["players"])
        check(
            self.log == [op for name in names for op in ((name,), ("turn", 1), ("turn", 0))],
            ("getter or lock order", self.log),
        )
        self.finish("query", eid, out, on)

    def cursor(self, u, kind, p, n, value, owner):
        check(n == 8 and self.m.u32(self.arc + 16) == 1, "soldier cursor lock")
        soldiers = next(r[1] for r in self.before["entries"] if r[0] == owner)
        check(value == (self.m.rq(p) + 1) % len(soldiers), "soldier cursor")
        self.log.append(("soldier", owner, value, soldiers[value]))

    def rotate(self, now, time, replace=None):
        m = self.m
        m.wr(m.tick + 64, words(now))
        m.step(48, words(time))
        old = m.u32(self.arc + 60)
        self.start("turn", replace)
        hooks = []
        for b in LinuxOracle.buckets(m, self.arc + 64, 40):
            hooks.append(m.uc.hook_add(UC_HOOK_MEM_WRITE, self.cursor, m.u32(b), begin=b + 32, end=b + 39))
        m.uc.ctl_flush_tb()
        try:
            m.invoke(self.next, self.t)
        finally:
            self.phase = None
            for hook in hooks:
                m.uc.hook_del(hook)
            m.uc.ctl_flush_tb()
        m.step()
        d = TICKS[time]
        tick = (now + d) & 0xFFFFFFFF if d else 0
        expected = replace or (int(d is not None), tick if d else old)
        check(m.rd(self.arc + 56, 8) == words(*expected), "timer storage")
        target = expected[1] if expected[0] & 255 else 0
        reads = [] if self.previous else [(56, 1)] + ([(60, 4)] if expected[0] & 255 else [])
        check(self.reads == reads, ("timer reads", time, self.reads, reads))
        check([s[1] for s in self.log if s[0] == "turn"] == [1, 0, 1, 0], "lock order")
        events = [s[1:] for s in self.log if s[0] == "event"]
        check(events[-1] == (49, tick if self.previous else target, time), ("timer payload", events))
        check(all(s[0] == 43 for s in events[:-1]), "turn events")
        if replace:
            check(tick != target and not events[:-1], "ineffective negative control")
            print("timer perturbation", time, tuple(map(hex, expected)), "->", hex(events[-1][1]))
            return
        selected = [s[3] for s in self.log if s[0] == "soldier"]
        check(selected == [s[1] for s in self.log if s[0] == "alive"], "soldier checks")
        self.counts["soldiers"] += len(selected)
        after = self.roster()
        doomed = [e[1] for e in events[:-1] if e[2] == 0]
        check([s[1] for s in self.log if s[0] == "erase"] == doomed, "deferred removal order")
        check([s[1] for s in self.log if s[0] == "drop"] == doomed, "vector drop order")
        check(after["order"] == self.before["order"], "order compacted")
        if self.mode:
            prior = [e[0] for e in self.before["entries"]]
            check([e[1] for e in events[:-1]] == prior, "bucket order")
            check([e[0] for e in after["entries"]] == [i for i in prior if i not in doomed], "kept")
            check(after["current"] == self.before["current"], "simultaneous cursor")
        else:
            check(len(events) <= 2 and not doomed, "sequential elimination")
            if events[:-1]:
                check(events[0][1] == after["order"][after["current"]], "active player")
        self.counts["deferred"] += len(doomed)
        self.finish("rotate", now, time)

    def controls(self):
        m = self.m
        m.wr(self.event, pack("<Q", HIGH + 14) + words(101) + bytes(60))
        self.start("direct")
        m.invoke(*self.send, self.event)
        check(
            [s for s in self.log if s[0] in ("sync", "event", "handle")]
            == [("sync",), ("event", 47, self.mode)],
            "call_0 must ignore the event",
        )
        self.finish("call_0")
        m.step()
        for role, addr, bad, lock, original in (
            ("expired", self.rc, 0, 0, None),
            ("busy", self.rc + 16, 1, 0, (17, 28)),
            ("wrong", self.event, HIGH + 5, 0, (428, 18)),
            ("poison", self.arc + 20, 1, 1, (423, 49)),
            ("wait", self.arc + 16, 1, 1, None),
        ):
            saved = [(p, m.rd(p, n)) for p, n in ((self.rc, 24), (self.arc + 16, 8), (self.event, 8))]
            if role == "poison":
                m.wr(addr, b"\1")
            else:
                m.wr(addr, pack("<Q", bad))
            self.start(role)
            m.invoke(*self.remove, self.event)
            check(self.calls == 1 and self.roster() == self.before, ("failure mutated table", role))
            if role == "expired":
                check(not self.error and self.log == [("weak", 5), ("weak", 4)], "expired Weak")
            else:
                check(self.error and self.error[::2] == (role, lock), (role, self.error))
                if original:
                    f, *rc = self.error[1]
                    owner = "weak_caller" if role == "busy" else "graphwar_turn_manager"
                    check(
                        f == "src/" + owner + ".rs" and (not self.ref or tuple(rc) == original),
                        ("location", f, rc),
                    )
            print(role, self.error)
            # Stop at the helper boundary. No unwind, blocking or real mutex wake.
            for p, data in saved:
                m.wr(p, data)
            self.error = None
            self.finish("control", role)

    def run(self, negative):
        m = self.m
        self.notice(0xFFFFFFFF)
        self.rotate(7, 0)
        for p, s in ((101, 1010), (101, 1011), (102, 1020), (103, 1030), (104, 1040), (102, 1021)):
            m.step(43, words(p, s))
            m.invoke(fn(m, 0x454B40, "LifeManager", "set_alive"), self.life, s, 1, 0, 0)
            m.step()
        self.query(1021)
        self.notice(104)
        self.notice(104)
        self.notice(102)
        self.query(102)
        self.query(1021)
        self.rotate(100, 1)
        self.notice(1030)
        self.query(1030)
        self.rotate(0xFFFFFFFE, 2)
        self.rotate(201, 3)
        m.step(43, words(104, 1041))
        check(self.roster()["order"] == [101, 102, 103, 104], "reentry duplicated ID")
        self.notice(104)
        self.query(104)
        self.rotate(212, 4)
        self.announce_zero(101)
        self.announce_zero(101)
        self.announce_zero(777)
        self.notice(103)
        self.rotate(213, 5)
        for pid in range(110, 117):
            m.step(43, words(pid, pid * 10))
        self.rotate(214, 0)
        self.query(116)
        check(self.counts["deferred"] == (8 if self.mode else 0), "simultaneous elimination")
        if negative:
            self.controls()
        print("mode", self.mode, dict(self.counts), "timer reads", sorted(self.sites))
        normal = (self.rows, list(m.history))
        if negative and self.mode == 1:
            self.rotate(305, 0, (0x100, 0x12345678))
            self.rotate(306, 5, (2, 0x12345678))
            self.rotate(307, 1, (1, 0x89ABCDEF))
        return normal


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", help="run all normal checks (default)")
    p.add_argument("--negative", action="store_true", help="exercise direct failure and timer controls")
    p.add_argument("--player", type=Path, action="append", default=[])
    p.add_argument("--previous", type=Path, action="append", default=[])
    args = p.parse_args()
    if not __debug__:
        p.error("enable Python assertions")
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    paths = [Path(emu.SO)] + args.player + args.previous
    if any(not f.is_file() for f in paths) or len({f.resolve() for f in paths}) != len(paths):
        p.error("provide distinct unstripped Linux builds")
    if len(paths) > 1:
        check(set(player_elf_machines(paths[1:]).values()) == {62}, "Linux x86-64 required")
    print("original", SHA256)
    for mode in (0, 1):
        ref = Probe(EmptyClient(12281), mode, False).run(args.negative)
        gc.collect()
        for path in paths[1:]:
            print("cached" if path in args.previous else "reread", path)
            actual = Probe(turn_room(path, 12281), mode, path in args.previous).run(args.negative)
            for group, a, b in zip(("accesses", "serialization"), actual, ref, strict=True):
                for i, (got, want) in enumerate(zip(a, b, strict=True)):
                    check(got == want, (group, i, got, want))
            gc.collect()
        print("mode", mode, len(ref[0]), "records", sum(map(len, ref[1])), "serialized events")


if __name__ == "__main__":
    main()

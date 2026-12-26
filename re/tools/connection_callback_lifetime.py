#!/usr/bin/env python3
"""Compare Linux connection callbacks in memory without opening any sockets.

Guest code owns the lookups, RefCell access, removals and queue operations.
Supply controlled write results (including a custom io::Error), fake descriptors
and a module lookup boundary. Stop at panic entry without running the unwinder.
"""

from pathlib import Path
import argparse
import hashlib
from ipaddress import ip_address
import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from player_machine import Machine, DI, SI, DX, IP
from linux_oracle import REF_DIR, _require as check

HIGH = 1 << 63
MASK = (1 << 64) - 1
ORIGINAL = REF_DIR / "game/libgraphwarrust.so"
OLD = "1bdb9c66122e4b5e9de010faadaee06ffb413e9d8da768682164912d477feb05"


def q(*xs):
    return struct.pack("<" + "Q" * len(xs), *xs)


def w(*xs):
    return struct.pack("<" + "I" * len(xs), *xs)


def encode_ip(ip):
    address = ip_address(ip)
    return bytes([int(address.version == 6)]) + address.packed


class Done(Exception):
    pass


class Guest(Machine):
    def __init__(self, path=None):
        self.ref = path is None
        super().__init__(path or ORIGINAL, reference=self.ref)
        self.serv, self.cli = "GraphwarServerConnectionHandler", "GraphwarClientConnectionHandler"

        def addr(pc, owner, method):
            if self.ref:
                return pc
            hits = {
                a
                for a, n in self.symbols
                if n.startswith("<gw2_rebuild::") and "::" + owner in n and n.endswith(">::" + method)
            }
            check(len(hits) == 1, (owner, method, hits))
            return hits.pop()

        self.pc = {
            "remove": addr(0x45A7B0, self.serv, "handle_connection_removed_event"),
            "unicast": addr(0x45AAB0, self.serv, "forward_connection_specific_event"),
            "broadcast": addr(0x45A560, self.serv, "forward_event"),
            "up": addr(0x459690, self.cli, "forward_event"),
            "clear": addr(0x45A6B0, self.serv, "handle_clear_bans_request_event"),
            "ban": addr(0x45AD30, self.serv, "handle_ban_connection_request_event"),
            "tick": addr(0x45B020, self.serv, "tick"),
        }

        def target(pc, tail):
            return pc if self.ref else self.pick(tail)

        self.hash = target(0x47DEC0, "::BuildHasher>::hash_one::<&u32>")
        self.uc.hook_add(UC_HOOK_CODE, self.hash_entry, begin=self.hash, end=self.hash)
        self.uc.hook_add(
            UC_HOOK_MEM_WRITE, self.memory, begin=self.HEAP_BASE, end=self.HEAP_BASE + self.HEAP_SIZE - 1
        )

        def install(addr, fn):
            check(addr not in self.hooks, hex(addr))
            self.hooks[addr] = fn
            self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=addr, end=addr)

        def slot(ptr, name):
            return self.rq(ptr) if self.ref else self.one(name)

        install(slot(0x9BAFD8, "<std::net::tcp::TcpStream>::set_nonblocking"), self.nonblock)
        install(slot(0x9BBD80, "<std::net::tcp::TcpStream>::shutdown"), self.shutdown)
        if self.ref:
            install(slot(0x9BBD88, "<std::net::tcp::TcpListener>::accept"), self.accept)
        install(
            target(0x46D260, "::get_module_wk::<gw2_rebuild::graphwar_ban_list::GraphwarBanList>"),
            self.ban,
        )
        install(
            target(
                0x46D040, "::get_module_wk::<gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler>"
            ),
            self.clock,
        )
        install(
            target(0x3D89E0, "::GraphwarStreamBuffer>::write_event::<std::net::tcp::TcpStream>"),
            self.write,
        )
        install(target(0x3E2830, "::GraphwarRemoteEventHandler>::handle_server_remote_event"), self.down)
        install(slot(0x9BA870, "core::option::unwrap_failed"), lambda u: self.panic(u, "unwrap"))
        if not self.ref:
            install(self.one("core::option::expect_failed"), lambda u: self.panic(u, "expect"))
        if not self.ref:
            self.final_drop = self.alloc(8)
            install(self.final_drop, self.custom_drop)
        free = self.one("__rustc::__rust_dealloc")
        self.default_drop = self.hooks[free]
        self.hooks[free] = self.dealloc
        install(
            slot(0x9BA878, "core::cell::panic_already_mutably_borrowed"),
            lambda u: self.panic(u, "shared"),
        )
        install(
            slot(0x9BA6D0, "core::cell::panic_already_borrowed"), lambda u: self.panic(u, "exclusive")
        )
        self.errno = self.alloc(8)
        self.wr(self.errno, w(11))
        self.active = False
        print({k: hex(v) for k, v in self.pc.items()})

    def custom_drop(self, u):
        check(u.reg_read(DI) == self.err, self.log)
        self.log.append("free:error")
        self.discard(self.err, 32, 8)
        return 0

    def dealloc(self, u):
        p = u.reg_read(DI)
        if p == self.err:
            self.log.append("free:error")
        elif p == self.clone:
            self.log.append("free:reason")
        elif self.raw and u.reg_read(SI) == len(self.raw) and self.rd(p, len(self.raw)) == self.raw:
            self.log.append("free:reason")
        else:
            self.log.append("free:other")
        return self.default_drop(u)

    def host(self, u, name):
        if name == "accept4":
            self.log.append("accept")
            if self.accept_ok:
                self.wr(u.reg_read(SI), w(2, 0x0100007F, 0, 0))
                self.wr(u.reg_read(DX), w(16))
                return 42
            return MASK
        if name == "__errno_location":
            return self.errno
        if name == "close":
            check(u.reg_read(DI) == 42, u.reg_read(DI))
            self.log.append("close")
            return 0
        return super().host(u, name)

    def memory(self, u, access, address, size, value, _):
        if not self.active:
            return
        if address == self.queue + 16:
            self.log.append("borrow:Q" if value & MASK == MASK else "release:Q")
        if address == self.queue + 48:
            self.log.append("queued")
        if address == self.server + 32:
            self.log.append("remove:fd")
        if address == self.server + 80:
            self.log.append("remove:last")
        if address == self.bans + 16:
            self.log.append("b=" + str(-1 if value & MASK == MASK else value))
        if address == self.bans + 48:
            self.log.append("banned")
        if address == self.bans + 96:
            self.log.append("remove:ip")

    def hash_entry(self, u, *_):
        if self.active and u.reg_read(DI) == self.server + 40:
            self.log.append("hash:fd")
        if self.active and u.reg_read(DI) == self.bans + 104:
            self.log.append("ip:" + str(self.u32(u.reg_read(SI))))

    def panic(self, u, kind):
        self.log.append("panic:" + kind)
        loc = u.reg_read(DX if kind == "expect" else DI)
        site, length, line, col = struct.unpack("<QQII", self.rd(loc, 24))
        self.site = (self.rd(site, length).decode(), line, col)
        raise Done

    def shutdown(self, u):
        check(self.u32(u.reg_read(DI)) == 42, self.log)
        self.log.append("shutdown")
        return 0

    def nonblock(self, u):
        check(self.u32(u.reg_read(DI)) == 42 and u.reg_read(SI) & 1 == 1, self.log)
        self.log.append("nonblock")
        return 0

    def accept(self, u):
        self.log.append("accept")
        if self.accept_ok:
            self.wr(u.reg_read(DI), w(0, 42, 0x1007F00) + bytes(28))
        else:
            self.wr(u.reg_read(DI), q(1, (11 << 32) | 2))

    def ban(self, u):
        self.log.append("ban")
        return 0 if self.no_module else self.bans

    def clock(self, u):
        self.log.append("tick")
        return 0

    def write(self, u):
        stream, ev = u.reg_read(DI), u.reg_read(SI)
        check(self.u32(stream) == 42, (self.log, self.rd(stream, 4)))
        check(self.rq(ev) == HIGH + 6, hex(self.rq(ev)))
        check(self.u32(ev + 32) == 7 and ((self.rq(ev + 8) == self.none) == self.na), self.log)
        if not self.na:
            check(self.rq(ev + 24) == len(self.raw), self.log)
        if self.raw:
            p, n = self.rq(ev + 16), self.rq(ev + 24)
            check(self.rd(p, n) == self.raw, (self.log, n))
            if p != self.text:
                self.clone = p
        self.log.append("write:" + ("new" if ev != self.event else "old"))
        return self.err + 1 if self.fail else 0

    def down(self, u):
        ev = u.reg_read(DI)
        check(self.rq(ev) == HIGH + 6 and self.u32(ev + 32) == 7, self.log)
        check(self.rq(ev + 8) == self.none, self.log)
        check(self.u32(self.stream + 16) == 1, "stream not locked")
        self.log.append("dispatch")

    def table(self, address, stride, fill, put, write, other=None):
        mask = 15
        self.wr(address + 32, q(123, 456))
        key = self.alloc(8)
        ctrl = self.alloc(stride * 16 + 32) + stride * 16
        group = bytearray([255] * 16)
        entries = [(7, write)] if fill else []
        if other is not None:
            entries.append((8, other))
        for number, value in entries:
            self.wr(key, w(number))
            h = self.invoke(self.hash, address + 32, key)
            i = h & mask
            while group[i] != 255:
                i = (i + 1) & mask
            group[i] = h >> 57
            self.wr(ctrl - (i + 1) * stride, w(number))
            self.wr(ctrl - (i + 1) * stride + put, value)
        self.wr(ctrl, bytes(group) * 2)
        self.wr(address, q(ctrl, mask, 14 - len(entries), len(entries)))

    def case(
        self,
        entry,
        reason="left_π_255",
        fill=True,
        fail=True,
        no_module=False,
        borrowed=0,
        pair=(7, 7),
        endpoints=("192.0.2.17",),
        accept_ok=False,
    ):
        self.accept_ok = accept_ok
        self.no_module = no_module
        self.log = []
        self.site = None
        self.clone = None
        self.fail = fail
        self.queue = self.alloc(176)
        self.wr(self.queue, q(3, 1, 0, 8, self.alloc(72 * 8), 0, 0, 0, 8, 0, 0))
        self.server = self.alloc(176)
        self.wr(self.server + 104, q(self.queue))
        self.bans = self.alloc(160)
        self.wr(self.bans, q(3, 1, borrowed & MASK))
        self.client = self.alloc(144)
        self.wr(self.client, w(1, 7))
        self.stream = self.alloc(64)
        self.wr(self.stream, q(3, 1, 0) + w(42))
        self.wr(self.client + 48, q(self.stream, self.queue))
        self.table(self.server + 8, 40, fill, 36, w(42))
        self.table(self.server + 56, 8, True, 4, w(20))
        self.table(self.bans + 24, 17, False, 0, b"")
        addresses = {n: encode_ip(ip) for n, ip in enumerate(endpoints, 7)}
        self.table(self.bans + 72, 24, True, 4, addresses[7].ljust(17, b"\x00"), addresses.get(8))
        # A custom io::Error with a zero-size payload exercises the guest destructor.
        self.err = self.new(24 if self.ref else 32, 8)
        if self.ref:
            self.wr(self.err, q(1, self.alloc(24), 5))
        else:
            self.wr(self.err, q(1, self.alloc(24), 5, self.final_drop))
        self.event = self.alloc(72)
        self.raw = (reason or "").encode()
        self.none = HIGH if self.ref else MASK
        self.na = reason is None
        self.text = self.alloc(32)
        self.wr(self.text, self.raw)
        self.wr(
            self.event,
            q(HIGH + 6, len(self.raw) if reason is not None else self.none, self.text, len(self.raw))
            + w(7),
        )
        if entry == "ban":
            self.wr(self.event, q(HIGH + 72) + w(*pair))
        self.active = True
        try:
            self.invoke(self.pc[entry], self.client if entry == "up" else self.server, self.event)
        except Done:
            pass
        except Exception:
            print("fault", hex(self.uc.reg_read(IP)), self.log)
            raise
        finally:
            self.active = False
        if "queued" in self.log:
            ge = self.rq(self.queue + 32)
            check(
                self.rq(self.queue + 48) == 1
                and self.rq(ge) == HIGH + 6
                and self.rq(ge + 8) == self.none
                and self.u32(ge + 32) == 7,
                self.log,
            )
        if entry == "ban" and not self.site:
            # Check the address itself, not just a write to the length field.
            ip = addresses.get(pair[0])
            insert = ip is not None and ip != addresses.get(pair[1])
            count = self.rq(self.bans + 48)
            check(count == int(insert), (count, self.log))
            ctrl = self.rq(self.bans + 24)
            slots = [i for i, b in enumerate(self.rd(ctrl, 16)) if b < 128]
            check(len(slots) == count, self.log)
            if insert:
                check(self.rd(ctrl - (slots[0] + 1) * 17, len(ip)) == ip, self.log)
        if self.site:
            check(self.site[0] == "src/graphwar_server_connection_handler.rs", self.site)
        return self.log, self.site


def cases():
    for method in ("up", "broadcast", "unicast", "remove"):
        for fail in (True, False):
            yield method + ("-err" if fail else "-ok"), method, dict(fail=fail)
    for tag, opts in [
        ("none", dict(reason=None)),
        ("empty", dict(reason="")),
        ("absent", dict(fill=False)),
    ]:
        yield "remove-" + tag, "remove", opts
    for name, pair in [("same", (7, 7)), ("absent", (8, 7)), ("leaderless", (7, 8))]:
        for n in (0, 1, -1):
            yield "ban-" + name + str(n), "ban", dict(pair=pair, borrowed=n)
    for label, ip, leader in [
        ("alias4", "192.0.2.17", "192.0.2.17"),
        ("other4", "192.0.2.17", "192.0.2.18"),
        ("alias6", "2001:db8::7", "2001:db8::7"),
        ("other6", "2001:db8::7", "2001:db8::8"),
        ("mapped", "192.0.2.17", "::ffff:192.0.2.17"),
    ]:
        for n in (0, 1):
            yield f"ban-{label}-{n}", "ban", dict(pair=(7, 8), borrowed=n, endpoints=(ip, leader))
    for method in ("ban", "clear", "remove"):
        yield method + "-missing", method, dict(no_module=True)
    yield "accept-missing", "tick", dict(no_module=True, accept_ok=True)
    yield "clock-missing", "tick", dict(no_module=True)
    yield "expiry-missing", "tick", dict(no_module=True, fill=False)


def run(guest):
    output = {}
    for name, method, opts in cases():
        events, site = guest.case(method, **opts)
        print(name, " ".join(events), *([site] if site else []))
        check(name not in output, name)
        output[name] = (events, site)
    return output


def compare(rows, cur):
    diffs = []
    for key, (expected, _) in cur.items():
        if rows[key][0] != expected:
            diffs.append(key)
    print("guest traces differing (excluding panic source locations)", len(diffs), diffs)
    return diffs


def verify(cur, previous=False):
    check(len(cur) == 36, len(cur))
    for label in ("alias4", "alias6", "other4", "other6", "mapped"):
        unlocked = cur[f"ban-{label}-0"][0]
        locked = cur[f"ban-{label}-1"][0]
        same = label.startswith("alias")
        check(("banned" in unlocked) != same, unlocked)
        check(locked[-1] == ("b=1" if same and not previous else "panic:exclusive"), locked)
    for key, line, col in [
        ("remove", 224, 97),
        ("ban", 233, 105),
        ("clear", 247, 97),
        ("accept", 207, 97),
        ("clock", 258, 99),
        ("expiry", 291, 105),
    ]:
        ops, loc = cur[key + "-missing"]
        check(ops[-1] == ("panic:expect" if previous else "panic:unwrap"), (key, ops))
        if not previous:
            check(loc[1:] == (line, col), loc)
    for k, last in [
        ("up", "dispatch"),
        ("unicast", "release:Q"),
        ("broadcast", "release:Q"),
        ("remove", "release:Q"),
    ]:
        ops = cur[k + "-err"][0]
        check((ops.index(last) > ops.index("free:error")) == previous, ops)
        check("free:error" not in cur[k + "-ok"][0], k)
    for k in ("remove-err", "remove-ok", "remove-none", "remove-empty"):
        ops = cur[k][0]
        check(("write:old" if previous else "write:new") in ops, ops)
        check(ops.count("hash:fd") == (2 if previous else 3), ops)
        check(ops[ops.index("shutdown") : ops.index("ban")] == ["shutdown", "close", "remove:last"], ops)
    for k in ("remove-err", "remove-ok", "remove-absent"):
        ops = cur[k][0]
        check(("free:reason" in ops) != previous, ops)
        if not previous:
            check(ops[-1] == "free:reason", ops)
    for k in ("ban-same1", "ban-absent1"):
        ops = cur[k][0]
        check(ops[-1] == ("panic:exclusive" if previous else "b=1"), ops)
    check("banned" in cur["ban-leaderless0"][0], cur["ban-leaderless0"])
    check(cur["ban-leaderless1"][0][-1] == "panic:exclusive", cur["ban-leaderless1"])


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--check", action="store_true", required=True)
    args.add_argument("--previous", type=Path, help="Pinned pre-fix negative control")
    args.add_argument("--player", type=Path, help="Optimized Linux build with the expected guest ABI.")
    qargs = args.parse_args()
    current = run(Guest())
    verify(current)
    if qargs.previous:
        check(hashlib.sha256(qargs.previous.read_bytes()).hexdigest() == OLD, "wrong baseline")
        old = run(Guest(qargs.previous))
        verify(old, True)
        check(bool(compare(old, current)), "negative control matched")
    if qargs.player:
        diff = compare(run(Guest(qargs.player)), current)
        check(not diff, diff)
        print(len(current), "callback traces match apart from panic locations")

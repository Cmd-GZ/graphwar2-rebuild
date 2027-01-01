#!/usr/bin/env python3
"""Match the client history publication path across seven frozen event projections.

For each file use a new real 22-module client, its own deserializer, remote
handler and queue. Send just SoldierInfo, EntityRemoved, GameStateInfo,
FunctionFire, and FunctionInfo in file order. No gameplay time advances and
the other tags are omitted. No private text or original bytes are written.
--player requires the entry at the length store. --length-first checks a
different ARM64 order and requires all five slot stores before RefMut release.
"""

import argparse
import gc
import gzip
import json
import re
import subprocess
from collections import Counter, defaultdict
from functools import cached_property, partial
from pathlib import Path
from struct import pack, unpack

import capstone as cs
from crossarch_emu import A64, MAGIC, HEAP_LO, HEAP_HI, a64c
from game_client_oracle import HIGH
from linux_oracle import REF_DIR, LinuxOracle
from linux_oracle import _require as check
from manager_constructor_oracle import ArmClient
from module_container_oracle import AndroidOracle
from plane_state_oracle import GodotCalls
from player_client_machine import PLAYER_CLIENT_CTOR, REPLAY_ENDPOINT, PlayerRoom
from player_machine import DX, IP, SI, Machine, dispatch_names, player_elf_machines, rustc_196
from player_transport_names import client_type
from replay_reader_oracle import SNAPSHOT, require_snapshot
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE


REGISTRY = "gw2_rebuild::graphwar_module_container::GraphwarModuleContainer"


def arm_owner(owner):
    module = re.sub(r"(?<!^)(?=[A-Z])", "_", owner).lower()
    return f"gw2_rebuild::{module}::{owner}"


def module_type(owner, symbols=()):
    if owner == "GraphwarClientConnectionHandler":
        return client_type(symbols)
    return arm_owner(owner)


def arm_targets(symbols, suffix):
    """Resolve an inherent method, retaining both legacy closures for a later tag check."""
    if suffix == PLAYER_CLIENT_CTOR:
        receiver = arm_owner("GraphwarGameClient")
        # Legacy with_transport omits its type argument and cannot prove TCP.
        forms = {
            f"<{receiver}>::new",
            f"{receiver}::new",
            f"<{receiver}>::with_transport::<std::net::tcp::TcpStream>",
        }
    elif suffix == "::time::Instant>::now":
        forms = {"<std::time::Instant>::now"}
    elif suffix == "core::cell::panic_already_borrowed":
        forms = {suffix}
    else:
        shape = re.fullmatch(
            r"::(Graphwar[A-Za-z]+|FunctionHistoryRecorder)>::(.+)", suffix
        )
        check(shape is not None, ("unexpected method key", suffix))
        owner, method = shape.groups()
        receiver = arm_owner(owner)
        older = method.replace("::{closure#0}", "::{{closure}}")
        if (
            owner == "GraphwarRemoteEventHandler"
            and method == "handle_client_remote_event::<std::net::tcp::TcpStream>"
        ):
            older = "handle_client_remote_event"
        forms = {*dispatch_names(f"<{receiver}>::{method}"), f"{receiver}::{older}"}
    hits = [(pc, name) for pc, name in symbols if name in forms]
    check(
        len({name for _, name in hits}) == 1,
        ("missing or mixed room names", suffix, hits),
    )
    return {pc for pc, _ in hits}


class RoomSymbols:
    def legacy_module_types(self, count=22, *, symbols=None, type_name=None):
        """Identify concrete registry values without using the expected install order."""
        # Legacy symbols omit the generic argument of add_module and get_module.
        # Destructor aliases use the closure registered on the same allocation.
        drops, callbacks = defaultdict(set), defaultdict(set)
        if symbols is None:
            symbols = self.names
        if type_name is None:
            type_name = partial(module_type, symbols=symbols)
        for pc, name in symbols:
            match = re.fullmatch(
                r"core::ptr::drop_in_place<core::cell::RefCell<(gw2_rebuild::\w+::(\w+)"
                r"(?:<std::net::tcp::TcpStream>)?)>>",
                name,
            )
            if match and match[1] == type_name(match[2]):
                drops[pc].add(match[2])
            match = re.fullmatch(
                r"(gw2_rebuild::\w+::(\w+))::subscribe_to_events_event_handler::\{\{closure\}\}",
                name,
            )
            if match and match[1] == arm_owner(match[2]):
                callbacks[pc].add(match[2])
        connected = defaultdict(set)
        for b in LinuxOracle.buckets(self, self.handler + 8, 56):
            if self.rq(b) != 5:
                continue
            for v in LinuxOracle.buckets(self, b + 8, 24):
                pc = self.rq(self.rq(v + 16) + 32)
                if pc in callbacks:
                    connected[self.rq(self.rq(v + 8))].update(callbacks[pc])
        types = {}
        for h in LinuxOracle.buckets(self, self.rq(self.modules) + 24, 32):
            rc, vtable = unpack("<2Q", self.rd(h + 16, 16))
            owners = drops[self.rq(vtable)]
            if len(owners) > 1 or rc in connected:
                owners = owners & connected[rc]
            check(
                rc not in types and len(owners) == 1,
                ("registry owner", hex(rc), owners),
            )
            types[rc] = next(iter(owners))
        check(
            len(types) == len(set(types.values())) == count,
            ("registry", count, sorted(types.values())),
        )
        return types

    def pick(self, s):
        pcs = arm_targets(self.names, s)
        check(len(pcs) == 1, ("ambiguous room method", s, pcs))
        return pcs.pop()


class ArmRoom(RoomSymbols, AndroidOracle):
    def __init__(self, path):
        self.reference = path is None
        if path:
            A64.__init__(self, str(path))
            self.names = [
                (int(a, 16), n)
                for a, kind, n in (
                    s.split(None, 2)
                    for s in subprocess.check_output(
                        ["nm", "-C", "--defined-only", path], text=True
                    ).splitlines()
                )
                if kind in ("t", "T")
            ]
            now = self.pick("::time::Instant>::now")
            self.ctor = self.pick("::GraphwarGameClient>::new")
            self.pump = self.pick("::GraphwarEventHandler>::process_events")
            self.remote = self.pick(
                "::GraphwarRemoteEventHandler>::handle_server_remote_event"
            )
        else:
            super().__init__()
            now, self.ctor = 0x80B0E0, 0x409C70
            self.pump, self.remote = 0x486970, 0x3E6DF0
        calls = GodotCalls(self)
        calls.hook(None, now, self.now)
        self.decoder = self.pick("::GraphwarEvent>::deserialize") if path else 0x4691A4

    def entry_moves(self, address):
        """Collect register moves up to the first direct call."""
        dis = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
        dis.detail = True
        moves = []
        for op in dis.disasm(self.rd(address, 160), address):
            if op.mnemonic == "bl":
                return moves, op.operands[0].imm
            if op.mnemonic == "mov" and op.op_str.startswith("x"):
                moves.append(op.op_str)
        raise ValueError(f"no direct call at entry {address:#x}")

    @cached_property
    def client_result_first(self):
        moves, target = self.entry_moves(self.ctor)
        if any(move.endswith(", x8") for move in moves):
            return False
        check(not self.reference, "original client sret")
        check((target, "__rustc::__rust_no_alloc_shim_is_unstable_v2") in self.names, "client allocation")
        check(moves in (["x29, sp", "x19, x2", "x24, x1", "x22, x0"], ["x22, x1", "x21, x0"]),
              ("unknown client entry", moves))
        return True

    @cached_property
    def decoder_result_first(self):
        moves, target = self.entry_moves(self.decoder)
        if self.reference:
            check(target == 0x837850 and moves == ["x19, x8"], "original UTF-8 conversion")
        else:
            check((target, "core::str::converts::from_utf8") in self.names, "player UTF-8 conversion")
        check(moves in (["x19, x8"], ["x19, x0", "x0, x1", "x1, x2"]), ("decoder entry", moves))
        return moves[0] == "x19, x0"

    def decode_event(self, dest, wire, n):
        if self.decoder_result_first:
            self.invoke(self.decoder, dest, wire, n)
        else:
            self.call(self.decoder, (wire, n), sret=dest, max_steps=1_000_000)
            check(self.uc.reg_read(a64c.UC_ARM64_REG_PC) == MAGIC, "decoder return")

    def open_client(self):
        self.client = self.alloc(72)
        addr = self.alloc(64)
        self.wr(addr, REPLAY_ENDPOINT)
        if self.client_result_first:
            self.call(self.ctor, (self.client, addr, 0, 0, 0), max_steps=4_000_000)
        else:
            self.call(self.ctor, (addr, 0, 0, 0), sret=self.client, max_steps=4_000_000)
        check(self.uc.reg_read(a64c.UC_ARM64_REG_PC) == MAGIC)
        self.handler, self.queue, self.modules = (
            self.client + 8,
            self.rq(self.client),
            self.client + 64,
        )
        check(self.rq(self.handler) == self.queue and self.rq(self.queue) == 24)
        check(
            self.rq(self.rq(self.modules) + 48) == 22 and self.rq(self.queue + 48) == 1
        )
        self.invoke(self.pump, self.handler)
        check(self.rq(self.queue + 48) == 0)

    now = ArmClient.now
    u32 = LinuxOracle.u32


class LinuxRoom(RoomSymbols, PlayerRoom):
    HEAP_SIZE = 128 << 20

    def __init__(self, path):
        self.seed = 77
        Machine.__init__(
            self, path or REF_DIR / "game/libgraphwarrust.so", reference=path is None
        )
        self.names = self.symbols
        if path is None:
            self.hooks[0x418170] = lambda u: u.reg_write(DX, 0xFFFFFFFF) or 0
            self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=0x418170, end=0x418170)
            self.constructor, self.remote, self.pump, self.decoder = (
                0x517690,
                0x3E2830,
                0x3D3630,
                0x5041B0,
            )
        else:
            self.constructor = self.pick(PLAYER_CLIENT_CTOR)
            self.pump = self.pick("::GraphwarEventHandler>::process_events")
            self.remote = self.pick(
                "::GraphwarRemoteEventHandler>::handle_server_remote_event"
            )
            self.decoder = self.pick("::GraphwarEvent>::deserialize")
        self.ctor = self.constructor

    def open_client(self):
        self.client = self.alloc(72)
        addr = self.alloc(64)
        self.wr(addr, REPLAY_ENDPOINT)
        self.invoke(self.constructor, self.client, addr, 0, 0, 0)
        self.handler, self.queue, self.modules = (
            self.client + 8,
            self.rq(self.client),
            self.client + 64,
        )
        check(self.rq(self.handler) == self.queue and self.rq(self.queue) == 24)
        check(
            self.rq(self.rq(self.modules) + 48) == 22 and self.rq(self.queue + 48) == 1
        )
        self.invoke(self.pump, self.handler)
        check(self.rq(self.queue + 48) == 0)


class History:
    def __init__(self, arm, path):
        self.arm = arm
        self.none = HIGH if not path or rustc_196(path) else HIGH * 2 - 1
        self.g = ArmRoom(path) if arm else LinuxRoom(path)
        self.controlled = set()
        self.listener = None
        self.callback = None
        self.arg = a64c.UC_ARM64_REG_X1 if arm else SI
        self.pc = a64c.UC_ARM64_REG_PC if arm else IP

    def begin(self):
        g = self.g
        if self.listener is not None:
            g.uc.hook_del(self.listener)
        g.open_client()
        found = []
        count = 0
        for b in LinuxOracle.buckets(g, g.handler + 8, 56):
            for v in LinuxOracle.buckets(g, b + 8, 24):
                count += 1
                if g.rq(b) == 35:
                    found.append((g.rq(g.rq(v + 8)) + 24, g.rq(g.rq(v + 16) + 32)))
        [(self.h, address)] = found
        h = self.h
        check(
            count == 69
            and g.rq(h + 24) == h - 24
            and g.rq(h + 32) == g.queue
            and g.rq(h + 40) == g.rq(g.client + 64)
        )
        check(g.rd(h, 24) == pack("<3Q", 0, 8, 0))
        self.sent = []
        self.pub = []
        if self.callback is None:
            self.callback = address
            g.uc.hook_add(UC_HOOK_CODE, self.delivered, begin=address, end=address)
        self.listener = g.uc.hook_add(
            UC_HOOK_MEM_WRITE, self.commit, begin=self.h + 16, end=self.h + 16
        )
        g.uc.ctl_flush_tb()
        check(self.callback == address)

    def delivered(self, uc, pc, n, _):
        g = self.g
        ptr = uc.reg_read(self.arg)
        check(g.rq(ptr) == HIGH + 35)
        raw = self.text(ptr + 8)
        corrected = None if g.rq(ptr + 32) == self.none else self.text(ptr + 32)
        self.sent.append((g.u32(ptr + 56), raw, corrected))

    def commit(self, uc, op, addr, n, val, _):
        g = self.g
        if addr != self.h + 16:
            return
        check(
            n == 8 and g.rq(self.h + 16) == val - 1 and g.rq(self.h - 8) == HIGH * 2 - 1
        )
        self.pub.append(
            (uc.reg_read(self.pc), self.entry(g.rq(self.h + 8) + (val - 1) * 32))
        )

    def text(self, p):
        cap, buf, n = unpack("<3Q", self.g.rd(p, 24))
        check(n <= cap < 65536)
        return self.g.rd(buf, n).decode() if n else ""

    def entry(self, p):
        return self.text(p), self.g.u32(p + 24), self.g.u32(p + 28)

    def step(self, tag, evt):
        g = self.g
        body = json.dumps(evt, ensure_ascii=False, separators=(",", ":")).encode()
        buf = g.alloc(72)
        wire = g.alloc(len(body))
        g.wr(wire, body)
        if self.arm:
            g.decode_event(buf, wire, len(body))
        else:
            g.invoke(g.decoder, buf, wire, len(body))
        check(g.rq(buf) == HIGH + tag, ("decode", tag))
        g.invoke(g.remote, buf, g.client, g.client + 64)
        g.invoke(g.pump, g.handler)
        check(g.rq(g.queue + 48) == g.rq(g.queue + 72) == 0)
        check(g.rq(self.h - 8) == 0 and g.rq(self.h - 24) == 1)

    def run(self, file, negative):
        self.begin()
        g = self.g
        owners = {}
        seen = []
        sent = []
        count = Counter()
        prefix = b""
        before_removal = 0
        raw_only = []
        with gzip.open(SNAPSHOT / file, "rt") as lines:
            for ix, line in enumerate(lines):
                evt = json.loads(line)
                if not isinstance(evt.get("event"), dict):
                    continue
                name, data = next(iter(evt["event"].items()))
                if name == "SoldierInfo":
                    k, v = data["soldier_id"], data["player_id"]
                    owners[k] = v
                    self.step(15, evt["event"])
                elif name == "EntityRemoved":
                    k = data["entity_id"]
                    before_removal += len(
                        {sid for _, pid, sid in seen if pid == k and sid in owners}
                    )
                    owners = {s: p for s, p in owners.items() if k not in (s, p)}
                    self.step(14, evt["event"])
                elif name == "FunctionFire":
                    self.step(33, evt["event"])
                elif name == "GameStateInfo":
                    self.step(30, evt["event"])
                elif name == "FunctionInfo":
                    k, raw, corrected = (
                        data["owner_id"],
                        data["function"],
                        data["corrected_function"],
                    )
                    self.step(35, evt["event"])
                    sent.append((k, raw, corrected))
                    if corrected is not None and k in owners:
                        item = (corrected, owners[k], k)
                        raw_only.append((raw, owners[k], k))
                        if raw != corrected:
                            count["changed"] += 1
                        if not corrected:
                            count["empty"] += 1
                        if item in seen:
                            count["repeat"] += 1
                        seen.append(item)
                    elif corrected is None and k not in owners:
                        count["unknown"] += 1
                    elif corrected is None and any(s == k for t, p, s in seen):
                        count["draft_after"] += 1
                else:
                    continue
                count[name] += 1
                check(
                    len(self.sent) == len(sent)
                    and (not sent or self.sent[-1] == sent[-1]),
                    (ix, name, "delivered"),
                )
                check(
                    g.rq(self.h + 16) == len(self.pub) == len(seen),
                    (ix, name, "count", len(self.pub), len(seen)),
                )
                check(not seen or seen[-1] == self.pub[-1][1], (ix, name, "last"))
                if seen:
                    buf = g.rq(self.h + 8)
                    check(g.rd(buf, len(prefix)) == prefix, (ix, name, "prior"))
                    if len(prefix) < len(seen) * 32:
                        prefix = g.rd(buf, len(seen) * 32)
        final = [self.entry(g.rq(self.h + 8) + i * 32) for i in range(len(seen))]
        check_history(final, seen)
        check(self.sent == sent and [data for pc, data in self.pub] == seen)
        count["appended"] = len(seen)
        count["orphaned"] = before_removal
        if negative:
            mutations = {
                "raw": raw_only,
                "dedup": list(dict.fromkeys(seen)),
                "skip_empty": [item for item in seen if item[0]],
                "prune_removed": [(t, p, s) for t, p, s in seen if owners.get(s) == p],
            }
            if file == "1782762445":
                mutations["skip_sync"] = []
            if file == "1784121825":
                mutations["clear_on_disconnect"] = []
            if file == "1782714918":
                mutations["fire_without_info"] = [("", 0, 0)]
            for key, expected in mutations.items():
                if expected == seen:
                    continue
                try:
                    check_history(final, expected)
                except AssertionError:
                    self.controlled.add(key)
                else:
                    raise AssertionError(key)
        return count


def check_history(actual, expected):
    check(actual == expected, "history rows")


# FI, Fire, history rows. One replay stops immediately after Fire, and
# another has a correction but never enters ExecutingResults.
FILES = {
    "1782714918": (6, 1, 0),
    "1782762445": (12, 1, 1),
    "1782764906": (167, 12, 12),
    "1784121825": (27, 1, 1),
    "1782642102": (54, 2, 2),
    "1793031021": (22, 4, 4),
    "1782642131": (5, 0, 0),
}


def scan():
    count = Counter()
    files = sorted(SNAPSHOT.glob("[0-9]*"))
    check(len(files) == 401)
    for file in files:
        corrections = fires = 0
        with gzip.open(file, "rt") as rows:
            for row in rows:
                event = json.loads(row).get("event")
                if not isinstance(event, dict):
                    continue
                if "FunctionInfo" in event:
                    count["info"] += 1
                    txt = event["FunctionInfo"]["corrected_function"]
                    if txt is not None:
                        corrections += 1
                        count["empty"] += int(txt == "")
                if "FunctionFire" in event:
                    fires += 1
        check(fires - corrections in (0, 1))
        count.update(
            fires=fires,
            corrections=corrections,
            extra=int(fires != corrections),
            with_rows=int(corrections > 0),
        )
    check(
        count
        == Counter(
            info=29091, fires=1302, corrections=1291, extra=11, with_rows=283, empty=2
        ),
        count,
    )
    print("Frozen inventory only, 401 files:", dict(count))


def check_late_slot(writes):
    """Each paired ARM store generates two writes at the same PC."""
    check(
        writes == [(8, 0, 8), (8, 8, 8), (12, 16, 8), (16, 24, 4), (16, 28, 4)],
        ("length-first history stores", writes),
    )


class LengthFirst(History):
    """Watch a length increment, then validate the new slot while still borrowed."""

    def __init__(self, arm, path):
        check(arm and path is not None and rustc_196(path), "expected ARM64 rustc 1.96")
        super().__init__(arm, path)
        self.pending = None
        self.g.uc.hook_add(
            UC_HOOK_MEM_WRITE, self.observe, begin=HEAP_LO, end=HEAP_HI - 1
        )

    def commit(self, uc, op, addr, n, val, _):
        g, h = self.g, self.h
        check(addr == h + 16 and n == 8 and self.pending is None, "history length")
        check(g.rq(addr) == val - 1 and g.rq(h - 8) == HIGH * 2 - 1, "history borrow")
        check(len(self.pub) + 1 == val <= g.rq(h), "history capacity")
        slot = g.rq(h + 8) + (val - 1) * 32
        check(HEAP_LO <= slot <= HEAP_HI - 32, "history slot")
        self.pending = (uc.reg_read(self.pc), slot, [])

    def observe(self, uc, op, addr, n, val, _):
        if self.pending is None:
            return
        pc, slot, writes = self.pending
        if slot <= addr < slot + 32:
            writes.append((uc.reg_read(self.pc) - pc, addr - slot, n))
        elif addr == self.h - 8:
            check(n == 8 and val == 0 and self.g.rq(addr) == HIGH * 2 - 1, "history release")
            check_late_slot(writes)
            self.pub.append((pc, self.entry(slot)))
            self.pending = None

    def step(self, tag, evt):
        super().step(tag, evt)
        check(self.pending is None, "incomplete history append")


def run(arm, path, negative, *, length_first=False):
    m = (LengthFirst if length_first else History)(arm, path)
    total = Counter()
    sites = set()
    for key, want in FILES.items():
        rows = m.run(key, negative)
        total.update(rows)
        check(
            tuple(rows[k] for k in ("FunctionInfo", "FunctionFire", "appended"))
            == want,
            key,
        )
        sites.update(pc for pc, _ in m.pub)
    check(len(sites) == 1)
    (site,) = sites
    if path is None:
        check(
            (m.callback, site)
            == ((0x49D970, 0x49D8B8) if arm else (0x3F1080, 0x3F0FC2))
        )
    check(
        (total["GameStateInfo"], total["SoldierInfo"], total["EntityRemoved"])
        == (101, 89, 39)
    )
    check(
        (total["empty"], total["repeat"], total["changed"], total["orphaned"])
        == (2, 3, 7, 1)
    )
    check((total["draft_after"], total["unknown"]) == (137, 4))
    check(len(m.controlled) == (7 if negative else 0), sorted(m.controlled))
    print(
        "Android" if arm else "Linux",
        path or "reference",
        "callback",
        hex(m.callback),
        "length before slot" if length_first else "publish",
        hex(site),
    )
    print(
        "Seven projections", dict(total), "rejected bad expectations", len(m.controlled)
    )
    return total


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    p.add_argument("--player", action="append", type=Path, default=[])
    p.add_argument("--length-first", action="append", type=Path, default=[])
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    machines = player_elf_machines(args.player, args.length_first)
    if any(machines[p] != 183 or not rustc_196(p) for p in args.length_first):
        p.error("--length-first requires a rustc 1.96 Android ARM64 library")
    require_snapshot(SNAPSHOT)
    scan()
    guests = [(False, None), (True, None)]
    guests.extend((machine == 183, path) for path, machine in machines.items())
    expected = None
    for arm, path in guests:
        counts = run(arm, path, args.negative, length_first=path in args.length_first)
        if expected is None:
            expected = counts
        else:
            check(expected == counts, "projection counts")
        gc.collect()
    if not machines:
        print("SKIP player comparison, no player library specified")


if __name__ == "__main__":
    main()

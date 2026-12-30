#!/usr/bin/env python3
"""Check Linux event registration, temporary payloads and constructor name reads.

Run Linux 2.0.60 and optional unstripped optimized players under Unicorn.
With --platforms also check Android, Windows and both macOS originals.
The handler gets a fresh map. Only prototypes seen entering the event destructor
in the original are checked for payload equality. No live rooms or sockets.
Use --previous for b1aa6b29, before changing the discriminant and forwarding loop.
"""

import argparse
import struct
from pathlib import Path

from unicorn import (
    UC_HOOK_CODE,
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_WRITE,
    arm64_const as arm,
    x86_const as x86,
)
from crossarch_emu import SO_ANDROID, MAGIC

import event_tags
from event_pump_pair import Build, Bus, HIGH, words
from linux_oracle import REF_DIR, LinuxOracle, _require as check
from player_machine import DI, DX, IP, SI, SP
from server_constructor_loans import Loans

DROPPED = (3, 4, 22, 29, 34, 35, 50, 51, 52, 53, 54, 55, 59, 60, 62, 64, 70, 71)
GAME_INFO = (
    b'{"GameInfo":{"game_info":{"room_name":"","game_state":"Disconnected",'
    b'"current_player_count":0,"address":"127.0.0.1:8080","axis_mode":"EveryUnit",'
    b'"function_mode":"NormalFunction","turn_mode":"SequentialTurns",'
    b'"time_mode":"Timer1m","locked":false}}}'
)


class Prototypes:
    """Take a copy at destructor entry, tracking writes in this registration only."""

    def __init__(self, vm, subscribe, original):
        self.vm, self.original = vm, original
        self.writes = []
        self.samples = {}
        vm.uc.hook_add(UC_HOOK_CODE, lambda *_: self.writes.clear(), begin=subscribe, end=subscribe)
        self.writer = vm.uc.hook_add(UC_HOOK_MEM_WRITE, self.write)

    def write(self, _u, _op, addr, size, *_):
        self.writes.append((addr, size))

    def take(self, tag, ptr):
        check(tag not in self.samples, tag)
        written = {
            i - ptr
            for addr, size in self.writes
            for i in range(max(addr, ptr), min(addr + size, ptr + 72))
        }
        if self.original and tag in (62, 64):
            check(written == set(range(66 if tag == 62 else 40)), (tag, written))
        self.samples[tag] = self.vm.rd(ptr, 72), written

    def encode(self, call):
        vm = self.vm
        vm.uc.hook_del(self.writer)
        check(tuple(self.samples) == DROPPED)
        event, buf = vm.alloc(72), vm.alloc(24)
        reads = set()

        def read(_u, _op, addr, size, *_):
            reads.update(range(addr - event, addr - event + size))

        hook = vm.uc.hook_add(UC_HOOK_MEM_READ, read, begin=event, end=event + 71)
        result = {}
        for tag, (data, written) in self.samples.items():
            # First replay the actual copy. Vary bytes never written by this registration.
            for fill in (None, 0xA5, 0x5A):
                reads.clear()
                vm.wr(
                    event,
                    data
                    if fill is None
                    else bytes(b if i in written else fill for i, b in enumerate(data)),
                )
                vm.wr(buf, bytes(24))
                call(buf, event)
                check(reads and reads <= written, ("read outside prototype", tag, reads - written))
                cap, ptr, n = struct.unpack("<3Q", vm.rd(buf, 24))
                check(0 < n <= cap <= 4096, ("serialized event", tag, cap, n))
                wire = vm.rd(ptr, n)
                check(result.setdefault(tag, wire) == wire, ("padding affects payload", tag))
        vm.uc.hook_del(hook)
        return result


def registrations(path, previous, names, sites):
    vm = Bus(Build(path, None) if path else None)
    vm.handler = vm.new_handler()
    vm.wr(vm.queue, words(vm.rq(vm.queue) + 1))
    start = vm.s.subscribe
    if vm.orig:
        drops = {0x3E6830, 0x5093F0}
        helpers = set()
        end = start + 0x16A7
    else:
        drops = {
            pc
            for pc, name in vm.symbols
            if name.startswith(
                ("core::ptr::drop_glue::", "core::ptr::drop_in_place::", "core::ptr::drop_in_place<")
            )
            and name.endswith("<gw2_rebuild::graphwar_event::GraphwarEvent>")
        }
        helpers = {
            pc
            for pc, name in vm.symbols
            if name.endswith(
                (
                    "::graphwar_event_handler::subscription_key",
                    "::GraphwarEventHandler>::get_event_discriminant",
                    "::GraphwarEventHandler::get_event_discriminant",
                )
            )
        }
        end = min(pc for pc, _ in vm.symbols if pc > start)
    check(drops and bool(helpers) == previous, ("prototype sites", drops, helpers))
    seen, calls = [], []
    samples = Prototypes(vm, start, vm.orig)

    def drop(u):
        check(not vm.orig or u.reg_read(IP) == 0x3E6830)
        ptr = u.reg_read(DI)
        check(vm.u32(vm.s.ident) == seq and vm.rq(ptr) == (0 if tag == 62 else HIGH | tag), tag)
        seen.append((tag, vm.rq(u.reg_read(SP))))
        if tag in DROPPED:
            samples.take(tag, ptr)

    for pc in drops:
        vm.at(pc, drop)
    for pc in helpers:
        vm.at(pc, lambda u: calls.append((tag, vm.rq(u.reg_read(SP)))))
    vm.uc.ctl_flush_tb()
    vt, cb = vm.alloc(40), vm.alloc(16)
    vm.wr(cb, b"\xc3")
    vm.wr(vt, words(0, 8, 8, 0, cb))
    expected = {}
    tags = tuple(k for k, _ in names)
    for seq, (tag, name) in enumerate(names, 3):
        raw = name.encode()
        text, data = vm.alloc(len(raw)), vm.new(8, 8)
        vm.wr(text, raw)
        vm.wr(data, words(seq))
        expected[seq] = (tag, data, vt)
        vm.invoke(start, vm.handler, text, len(raw), data, vt)
        check(vm.u32(vm.s.ident) == seq + 1)
    actual = [
        (vm.u32(v), (vm.rq(bucket), vm.rq(v + 8), vm.rq(v + 16)))
        for bucket in LinuxOracle.buckets(vm, vm.handler + 8, 56)
        for v in LinuxOracle.buckets(vm, bucket + 8, 24)
    ]
    check(len(actual) == 72 and dict(actual) == expected, "subscription map")
    check(tuple(t for t, _ in seen) == (tags if previous else DROPPED), seen)
    check([t for t, _ in calls] == (list(tags) if previous else []), calls)
    if vm.orig:
        check(seen == [(tag, sites[tag]) for tag in DROPPED], seen)
    returns = {pc for _, pc in seen}
    check(len(returns) == (1 if previous else 18), returns)
    check(all(start <= pc < end for pc in returns) == (not previous), returns)
    check(all(start <= pc < end for _, pc in calls), calls)
    print(
        f"  subscribe={start:#x} registrations=72 helpers={len(calls)} drops={len(seen)} sites={len(returns)}"
    )
    site = (
        0x504500 if vm.orig else vm.pick(("::GraphwarEvent>::serialize", "::GraphwarEvent::serialize"))
    )
    return samples.encode(lambda buf, ptr: vm.invoke(site, buf, ptr))


class Forwarding(Loans):
    """Capture constructor arguments and the stack table before the seventh call returns."""

    def __init__(self, path):
        super().__init__(path, False)
        self.lookups, self.pairs, self.returns, self.reads = [], [], [], []
        for pc, name in self.symbols:
            if name.endswith("::graphwar_event_handler::dispatch_name"):
                self.uc.hook_add(UC_HOOK_CODE, self.lookup, begin=pc, end=pc)
        self.uc.hook_add(
            UC_HOOK_MEM_READ,
            self.read_stack,
            begin=self.STACK_BASE,
            end=self.STACK_BASE + self.STACK_SIZE - 1,
        )

    def read_stack(self, _u, _op, address, width, *_):
        if 6 <= len(self.subs) < 43:
            self.reads.append((len(self.subs), address, width))

    def lookup(self, *_):
        self.lookups.append(len(self.subs))

    def subscribe(self, u):
        result = super().subscribe(u)
        self.pairs.append(words(u.reg_read(SI), u.reg_read(DX)))
        self.returns.append(self.rq(u.reg_read(SP)))
        if len(self.subs) == 7:
            self.floor = u.reg_read(SP)
            self.stack = self.rd(self.floor, self.STACK_BASE + self.STACK_SIZE - self.floor)
        return result

    def verify(self, previous):
        self.case()
        check(
            len(set(self.returns[:6])) == 6
            and len(set(self.returns[6:])) == 1
            and len(set(self.returns)) == 7
        )
        tail = b"".join(self.pairs[6:])
        count = self.stack.count(tail)
        check(count == self.stack.count(words(0, 37) + tail) == int(not previous), "forwarding table")
        check(self.lookups == (list(range(6, 43)) if previous else []), self.lookups)
        if previous:
            print("  forwarding=37 reverse lookups")
            return
        where = self.floor + self.stack.index(tail)
        check(not self.original or where == self.sp + 0x148)
        reads = [(k, a - where, n) for k, a, n in self.reads if where <= a < where + len(tail)]
        check(sorted(reads) == [(6 + i // 2, 8 * i, 8) for i in range(74)], reads)
        print(f"  forwarding=37 pairs at sp{where - self.sp:+#x} reads={len(reads)}")


def verify_fields(router, drops, arg, names, payloads, base=0):
    """Read the event while owned by subscribe_to_event, before taking the ID."""
    vm = router.vm
    hits = []
    samples = Prototypes(vm, router.register, True)
    arm64 = arg == arm.UC_ARM64_REG_X0

    def capture(u, pc, *_):
        seq = router.u32(router.counter)
        ret = u.reg_read(arm.UC_ARM64_REG_LR) if arm64 else vm.rq(u.reg_read(x86.UC_X86_REG_RSP))
        check(1 <= seq <= len(names), seq)
        tag = names[seq - 1][0]
        samples.take(tag, u.reg_read(arg))
        hits.append((tag, pc, ret))

    check(drops)
    for pc in set(drops):
        vm.uc.hook_add(UC_HOOK_CODE, capture, begin=pc, end=pc)
    vm.uc.ctl_flush_tb()
    router.check_registration(names)
    check(tuple(t for t, *_ in hits) == DROPPED, (router.platform, [h[:3] for h in hits]))
    check(len({ret for _, _, ret in hits}) == len(DROPPED))

    def invoke(buf, event):
        if router.platform == "Android":
            vm.call(router.encode, (event,), sret=buf, max_steps=1000000)
            check(vm.uc.reg_read(arm.UC_ARM64_REG_PC) == MAGIC)
        elif arm64:
            vm.uc.reg_write(arm.UC_ARM64_REG_X8, buf)
            vm.invoke(router.encode, event)
        else:
            vm.invoke(router.encode, buf, event)

    fields = samples.encode(invoke)
    for tag, site, ret in hits:
        check(fields[tag] == payloads[tag], (tag, fields[tag], payloads[tag]))
        if tag == 62:
            print(
                f"{router.platform} payloads=18/18 subscribe={router.register - base:#x} drop={site - base:#x} return={ret - base:#x} serialize={router.encode - base:#x}"
            )
    check(len(hits) == len(DROPPED))


def other_references(names, payloads):
    from event_handler_oracle import MachRouter, Router
    from event_tags_arm64 import Elf
    from macos_symbols import images

    suffix = "drop_in_place$LT$graphwarrust..graphwar_event..GraphwarEvent$GT$17h"
    android = Router("Android")
    drops = {pc for name, pc, _ in Elf(SO_ANDROID).symbols() if suffix in name}
    verify_fields(android, drops, arm.UC_ARM64_REG_X0, names, payloads)
    windows = Router("Windows")
    vm = windows.vm
    drops = {pc for pc, aliases in vm.text.items() if any(suffix in name for name in aliases)}
    verify_fields(windows, drops, x86.UC_X86_REG_RCX, names, payloads, vm.pe.image_base)
    macs = images()
    check({image.arch for image in macs.values()} == {"x86_64", "arm64"})
    for image in macs.values():
        mac = MachRouter("2.0.60", image)
        mac.encode = image.one("<graphwarrust::graphwar_event::GraphwarEvent>::serialize")
        drops = image.names["core::ptr::drop_glue::<graphwarrust::graphwar_event::GraphwarEvent>"]
        verify_fields(mac, drops, mac.vm.args[0], names, payloads)


def reference():
    rows = event_tags.Decoder(event_tags.Image(REF_DIR / "game/libgraphwarrust.so")).decode()
    names = sorted((r["disc"], r["name"]) for r in rows)
    check([tag for tag, _ in names] == [t for t in range(74) if t not in (63, 65)])
    check(len({name for _, name in names}) == 72)
    sites = {r["disc"]: r["disc_at"] for r in rows}
    original = registrations(None, False, names, sites)
    check(original[62] == GAME_INFO, original[62])
    return names, sites, original


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--previous", type=Path, action="append", default=[])
    parser.add_argument(
        "--platforms", action="store_true", help="compare Windows, Android and both macOS originals"
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("Machine-code oracles need assertions; run without -O")
    names, sites, original = reference()
    Forwarding(None).verify(False)
    if args.platforms:
        other_references(names, original)
    for previous, paths in ((False, args.player), (True, args.previous)):
        for path in paths:
            print(path)
            sample = registrations(path, previous, names, sites)
            expected = original.copy()
            if previous:
                expected[62] = (
                    GAME_INFO.replace(b"Disconnected", b"Connecting")
                    .replace(b"EveryUnit", b"NoAxis")
                    .replace(b"Timer1m", b"Timer30s")
                )
            for tag, payload in expected.items():
                check(sample[tag] == payload, (tag, payload, sample[tag]))
            print(f"  matching prototype payloads={sum(sample[t] == original[t] for t in DROPPED)}/18")
            Forwarding(path).verify(previous)


if __name__ == "__main__":
    main()

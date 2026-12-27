#!/usr/bin/env python3
"""Observe graphics setter and resend ownership and removal key lifetimes.
Only synthetic queue state, maps and events are supplied to the original callbacks.
"""

import argparse
from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86_const import X86_OP_IMM
from unicorn.x86_const import UC_X86_REG_EBP
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ, UC_HOOK_CODE
from unicorn.arm64_const import UC_ARM64_REG_PC, UC_ARM64_REG_SP
from appearance_queries import methods, WindowsMachine
from appearance_sync import Probe, GRAPHICS, COLOR, KINDS, bindings
from linux_oracle import _require as check, REF_DIR, LinuxOracle
from macos_machine import MachMachine, mac_imports
from macos_symbols import images
from module_container_oracle import AndroidOracle
from player_machine import Machine, SP, IP, DI, CX

REF = REF_DIR / "game/libgraphwarrust.so"
MAX = (1 << 64) - 1
K = 0x81DF7732
OTHER = 0x77B53A8D


class Guest(Machine):
    def wq(self, addr, value):
        self.wr(addr, pack("<Q", value))


def handlers(m, owner):
    def method(name):
        return m.pick(f"{owner}>::{name}")

    pairs = {
        op: method(f"subscribe_to_events_event_handler::{{closure#{i}}}")
        for i, op in enumerate(("send", "remove"))
    }
    if owner == COLOR:
        return pairs, {}
    if any(n.endswith("GraphwarGraphicsManager>::set_graphics") for _, n in m.symbols):
        return pairs, {"merged": method("set_graphics")}
    labels = [f"set_{kind}_graphics" for kind in KINDS]
    return pairs, {n: method(n) for n in labels}


def replacement_sites(m):
    """One 1.96 build moves capacity and pointer first on occupied entries."""
    signature = "HashMap<u32, alloc::string::String, std::hash::random::RandomState>>::insert"
    # movups [r14] to xmm0 to [r10-24], then [r14+16] to rax to [r10-8].
    body = bytes.fromhex("410f1006 410f1142e8 498b4610 498942f8")
    sites = []
    for pc, name in m.symbols:
        if not name.endswith(signature):
            continue
        end = min(p for p, _ in m.symbols if p > pc)
        code = m.rd(pc, end - pc)
        if body in code:
            check(code.count(body) == 1, "ambiguous string move")
            sites.append((pc, pc + code.index(body)))
    check(len(sites) <= 1, "duplicate insert bodies")
    return sites[0] if sites else None


def inline_keys(m):
    """The video build can hold a second copy in EBP across all three lookups."""
    start = m.pick("GraphwarGraphicsManager>::handle_entity_removed_event")
    end = min(pc for pc, _ in m.symbols if pc > start)
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True
    seq = list(cs.disasm(m.rd(start, end - start), start))
    by_reg = [
        i
        for i in seq
        if i.mnemonic == "cmp" and i.op_str == "ebp, dword ptr [rdi - 0x20]"
    ]
    if not by_reg:
        return {}
    inputs = [
        i for i in seq if i.mnemonic == "mov" and i.op_str == "ebp, dword ptr [rsi + 8]"
    ]
    hashes = [
        i.address
        for i in seq
        if i.mnemonic == "call"
        and i.operands[0].type == X86_OP_IMM
        and (
            i.operands[0].imm,
            "<std::hash::random::RandomState as core::hash::BuildHasher>::hash_one::<&u32>",
        )
        in m.symbols
    ]
    check(len(inputs) == 1 and len(by_reg) == len(hashes) == 3, "register key sites")
    floor = inputs[0].address
    for h, cmp in zip(hashes, by_reg):
        check(floor < h < cmp.address, "hash and register key order")
        floor = cmp.address
    return {i.address: idx for idx, i in enumerate(by_reg)}


class Appearance(Probe):
    """Watch queue ownership, source reads, table writes and stack ID reuse."""

    def __init__(self, linux, m, owner, arch, image):
        if arch == "windows":
            setters = methods(m, owner)
            pairs = {
                "send": setters["send_all_info_events"],
                "remove": setters["handle_entity_removed_event"],
            }
        else:
            pairs, setters = (
                handlers(m, owner) if arch == "player" else bindings(owner, arch, image)
            )
        setters.pop("set_color", None)
        super().__init__(linux, m, owner, pairs, setters)
        if arch == "windows":
            self.env = self.rc + 24
        self.arm = arch in ("android", "arm64")
        self.pc = UC_ARM64_REG_PC if self.arm else IP
        self.sp = UC_ARM64_REG_SP if self.arm else SP
        self.ranges = []
        self.inline = inline_keys(m) if arch == "player" and owner == GRAPHICS else {}
        self.stride = 8 if owner == COLOR else 32
        for base in self.tables:
            self.ranges.append(m.rq(base) - self.stride * 32)
        self.trace = []
        self.mem_hook = m.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.mem)
        self.active = False
        self.key = None
        self.arch = arch
        self.panic = None
        self.alter = False

    def input_string(self, text):
        cap = len(text) + 19
        vm = self.vm
        if isinstance(vm, Guest):
            ptr = vm.new(cap, 1)
        else:
            ptr = vm.alloc(cap)
            if self.allocated is not None:
                self.allocated[ptr] = (
                    (cap, 1) if isinstance(vm, WindowsMachine) else cap
                )
        vm.wr(ptr, text.ljust(cap, b"!"))
        vm.wr(self.event, pack("<3Q", cap, ptr, len(text)))
        return cap, ptr

    def mem(self, u, op, p, n, v, _):
        if not self.active:
            return
        m = self.vm

        def mark(name):
            self.trace.append((name, u.reg_read(self.pc)))

        rd = op == UC_MEM_READ
        if p == self.q + 16:
            if rd:
                if m.rq(self.q + 16) != MAX:
                    mark("check")
            else:
                check(n == 8 and (v & MAX) in (0, MAX), "queue borrow")
                mark("borrow" if v else "release")
        if p == self.q + 80 and rd:
            check(m.rq(self.q + 16) == MAX, "push without queue")
            mark("push")
        if rd and self.event <= p < self.event + 24:
            mark(f"in{p - self.event}/{n}")
        if self.op == "remove":
            # A hash may take a second copy. Only report reads from the first stack address.
            sp = u.reg_read(self.sp)
            if not rd and n == 4 and v & 0xFFFFFFFF == self.k and sp <= p < sp + 2048:
                if self.key is None:
                    self.key = p
                    if self.alter:
                        check(m.rd(self.event + 8, 4) == pack("<I", self.k))
                        m.wr(self.event + 8, pack("<I", OTHER))
                        self.alter = False
                mark("copy" if self.key == p else "hash_copy")
            if rd and self.inline and (pc := u.reg_read(self.pc)) in self.inline:
                idx = self.inline[pc]
                check(n == 4 and u.reg_read(UC_X86_REG_EBP) == self.k, "register key")
                check(
                    p in set(LinuxOracle.buckets(m, self.tables[idx], 32)),
                    "wrong table",
                )
                mark(f"compare{idx}")
            if rd and self.key == p:
                mark("local")
            return
        if self.op == "send" and rd:
            for i, start in enumerate(self.ranges):
                if start <= p < start + 32 * self.stride:
                    mark(f"b{i}.{(p - start) % self.stride}/{n}")
        if self.op in KINDS and not rd:
            for i, start in enumerate(self.ranges):
                if start <= p < start + 32 * self.stride:
                    if not self.trace or not self.trace[-1][0].startswith("set"):
                        mark(f"set{i}")

    def trial(self, op, k, text=None):
        self.trace.clear()
        self.op, self.k = op, k
        self.active = True
        self.key = None
        m = self.vm
        if op in KINDS:
            raw = text.encode()
            cap, ptr = self.input_string(raw)
            i = KINDS.index(op)
            if "merged" in self.setters:
                m.invoke(self.setters["merged"], self.rc + 24, i, k, self.event)
            else:
                m.invoke(
                    self.setters[f"set_{op}_graphics"], self.rc + 24, k, self.event
                )
            if self.panic is None:
                self.graphics[i, k] = cap, ptr, raw
        else:
            tag = 5 if op == "send" else 14
            m.wr(self.event, pack("<QI", (1 << 63) + tag, k).ljust(72, b"\0"))
            m.invoke(self.pairs[op], self.env, self.event)
            if op == "remove":
                for i in range(3):
                    self.graphics.pop((i, k), None)
        self.active = False
        if self.owner == GRAPHICS:
            self.check_strings()
        if self.panic is not None:
            check(
                m.rq(self.q + 16) == 1 and m.rq(self.q + 48) == 0, "busy queue changed"
            )
            return []
        check(
            m.rq(self.q + 16) == 0 and m.rd(self.rc, 24) == pack("<3Q", 1, 5, 0),
            "borrow leak",
        )
        return self.emissions()


def copied_key_control(linux, m, arch, owner, image, allocated, previous):
    """After the ID's first stack copy, replace it in the synthetic event only."""
    p = Appearance(linux, m, owner, arch, image)
    try:
        p.allocated = allocated
        key = K if owner == GRAPHICS else 17
        if owner == GRAPHICS:
            for kind in KINDS:
                p.trial(kind, key, "held")
        p.op, p.k = "remove", key
        m.wr(p.event, pack("<QI", (1 << 63) + 14, key).ljust(72, b"\0"))
        p.alter = True
        p.active = True
        m.invoke(p.pairs["remove"], p.env, p.event)
        p.active = False
        check(
            not p.alter and m.rd(p.event + 8, 4) == pack("<I", OTHER),
            "control not exercised",
        )
        for base in p.tables:
            found = {
                unpack("<I", m.rd(addr, 4))[0]
                for addr in LinuxOracle.buckets(m, base, p.stride)
            }
            check(
                (key in found) == previous and OTHER not in found,
                ("modified event", owner, key, found),
            )
        check(m.rq(p.q + 16) == m.rq(p.q + 48) == 0, "unexpected emission")
        print(
            owner,
            "after synthetic input change:",
            "retained" if previous else "removed",
        )
    finally:
        m.uc.hook_del(p.mem_hook)


def busy(linux, m, arch, previous):
    panic = 0x9252F0 if arch == "linux" else m.one("core::cell::panic_already_borrowed")

    def stop(u, pc, *_):
        loc = u.reg_read(DI)
        address, n, line, col = unpack("<QQII", m.rd(loc, 24))
        check(m.relative_slots[loc] == address and n < 100)
        check(
            m.rd(address, n) == b"src/graphwar_graphics_manager.rs",
            "queue conflict file",
        )
        p.panic = line, col
        u.reg_write(IP, m.RET_SENTINEL)

    hook = m.uc.hook_add(UC_HOOK_CODE, stop, begin=panic, end=panic)
    try:
        positions = []
        for kind in KINDS:
            for resend in (False, True):
                p = Appearance(linux, m, GRAPHICS, arch, None)
                try:
                    if resend:
                        p.trial(kind, K, "abc")
                    m.wq(p.q + 16, 1)
                    p.trial("send", 0) if resend else p.trial(kind, K, "changed")
                    check(p.panic, "missing conflict")
                    seq = [name for name, _ in p.trace]
                    check(
                        "check" in seq and not {"push", "borrow", "release"} & set(seq),
                        ("busy", seq),
                    )
                    if not previous:
                        check(seq == ["check"], ("busy read", seq))
                    positions.append(p.panic)
                finally:
                    m.uc.hook_del(p.mem_hook)
    finally:
        m.uc.hook_del(hook)
    print("busy setter/resend locations", positions)
    if arch == "linux":
        check(
            positions == [(60, 26), (88, 30), (69, 26), (92, 30), (78, 26), (96, 30)],
            "reference borrow sites",
        )
    check(
        len(set(positions)) == (1 if previous else 6), "setter and resend borrow sites"
    )


def expected(owner, op, sent, key, text, previous, merged, arch, inline, hit):
    if op == "remove":
        count = 3 if owner == GRAPHICS else 1
        # The previous implementation passed a reference into the input event.
        # The hash still made its own copy, but remove re-read event + 8.
        if previous:
            return ["in0/8"] + ["in8/4", "copy", "local", "in8/4"] * count
        if inline:
            check(arch == "player" and count == 3, "unexpected register key")
            result = ["in0/8", "in8/4", "copy"]
            for idx in range(count):
                result += ["local", "hash_copy"]
                if hit:
                    result.append(f"compare{idx}")
            return result
        return ["in0/8", "in8/4", "copy"] + ["local", "hash_copy", "local"] * count
    if op in KINDS:
        i = KINDS.index(op)
        check(sent == [[51 + i * 2, key, text]], "setter value")
        if previous:
            head = (
                ["in8/8", "check", "in16/8", "borrow"]
                if merged
                else ["in8/8", "in16/8", "check", "borrow"]
            )
        else:
            head = ["check", "borrow", "in16/8"] + (["in8/8"] if text else [])
        moved = (
            ["in0/8", "in8/8", "in16/8"]
            if arch == "arm64"
            else ["in16/8", "in0/8", "in8/8"]
        )
        return head + ["push", "release"] + moved + [f"set{i}"]
    result = []
    for tag, _, *payload in sent:
        if tag == 61:
            fields = {"arm64": (0, 4, 6), "android": (6, 4, 0)}.get(arch, (0, 6, 4))
            sizes = {0: 4, 4: 2, 6: 1}
            result += ["check", "borrow"] + [f"b0.{f}/{sizes[f]}" for f in fields]
        else:
            check(tag in (51, 53, 55))
            i = (tag - 51) // 2
            length, number, pointer = f"b{i}.24/8", f"b{i}.0/4", f"b{i}.16/8"
            if previous:
                result += ["check", number, pointer, length, "borrow"]
            else:
                result += ["check", "borrow", length, number] + (
                    [pointer] if payload[0] else []
                )
        result += ["push", "release"]
    return result


def compare(actual, wanted):
    check(actual == wanted, ("order", actual, wanted))


def negatives(seq):
    count = 0
    for i in range(len(seq)):
        for changed in (seq[:i] + seq[i + 1 :], seq[:i] + [seq[i]] + seq[i:]):
            try:
                compare(changed, seq)
            except AssertionError:
                count += 1
            else:
                raise AssertionError("incorrect trace accepted")
        if i and seq[i] != seq[i - 1]:
            changed = seq[:]
            changed[i], changed[i - 1] = changed[i - 1], changed[i]
            try:
                compare(changed, seq)
            except AssertionError:
                count += 1
            else:
                raise AssertionError("swap accepted")
    return count


def sample(linux, m, arch, image=None, *, previous=False, negative=False, trace=False):
    allocated = (
        mac_imports(m) if image else m.memory_imports() if arch == "windows" else None
    )
    workload = [("send", 0)]
    for value in ("彩\0衣", "", "🧢"):
        workload.extend((kind, K, value) for kind in KINDS)
        workload.append(("send", 0))
    workload.extend([("remove", OTHER), ("remove", K), ("remove", K), ("send", 0)])
    colors = [
        ("send", 0),
        ("remove", OTHER),
        ("remove", 17),
        ("remove", 17),
        ("send", 0),
    ]
    results = []
    mutations = 0
    for owner, ops in ((GRAPHICS, workload), (COLOR, colors)):
        p = Appearance(linux, m, owner, arch, image)
        p.allocated = allocated
        split = replacement_sites(m) if arch == "player" and owner == GRAPHICS else None
        if split:
            entry, copy = split
            def insert(u, *_):
                ptr = u.reg_read(CX)
                check(m.rd(ptr, 24) == m.rd(p.event, 24), "string header at insert")
                check(p.forwarded is None, "duplicate insert")
                p.forwarded = ptr == p.event
            hook = m.uc.hook_add(UC_HOOK_CODE, insert, begin=entry, end=entry)
        try:
            for op, key, *args in ops:
                hit = (0, key) in p.graphics
                p.forwarded = None
                occupied = op in KINDS and (KINDS.index(op), key) in p.graphics
                before = set(ptr for _, ptr, _ in p.graphics.values())
                sent = p.trial(op, key, *args)
                after = {ptr for _, ptr, _ in p.graphics.values()}
                blocks = m.blocks if isinstance(m, Guest) else allocated
                if blocks is not None:
                    check(
                        after <= blocks.keys() and not (before - after) & blocks.keys(),
                        "old buffer lifetime",
                    )
                if owner == GRAPHICS and op == "send":
                    check(
                        sent
                        == [
                            [51 + 2 * i, k, v[2].decode()]
                            for (i, k), v in p.graphics.items()
                        ],
                        "resend category order",
                    )
                if owner == COLOR:
                    data = [
                        list(unpack("<IBBB", m.rd(addr, 7)))
                        for addr in LinuxOracle.buckets(m, p.tables[0], 8)
                    ]
                    if op == "send":
                        check(sent == [[61, *row] for row in data], "colors")
                tags = [name for name, _ in p.trace]
                wanted = expected(
                    owner,
                    op,
                    sent,
                    key,
                    args[0] if args else None,
                    previous,
                    "merged" in p.setters,
                    arch,
                    p.inline,
                    hit,
                )
                if split and op in KINDS:
                    check(p.forwarded is not None, "missing string insert")
                if split and occupied and p.forwarded:
                    print("occupied direct move", op, hex(copy))
                    mark = "set" + str(KINDS.index(op))
                    wanted = wanted[:-4] + ["in0/8", "in8/8", mark, "in16/8", mark]
                    check(
                        [pc - copy for _, pc in p.trace[-5:]] == [0, 0, 4, 9, 13],
                        "occupied slot did not follow the two-store branch",
                    )
                if trace:
                    print(
                        owner,
                        op,
                        sent,
                        " ".join(f"{name}:{pc:x}" for name, pc in p.trace),
                    )
                compare(tags, wanted)
                if negative and arch == "linux":
                    mutations += negatives(tags)
                results.append(sent)
        finally:
            if split:
                m.uc.hook_del(hook)
            m.uc.hook_del(p.mem_hook)
        if negative:
            copied_key_control(linux, m, arch, owner, image, allocated, previous)
    if isinstance(m, Guest):
        busy(linux, m, arch, previous)
    print(
        arch,
        "previous" if previous else "match",
        len(results),
        "steps",
        sum(map(len, results)),
        "events",
    )
    if negative and arch == "linux":
        print(mutations, "trace mutations rejected")
    return results


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--previous", action="append", type=Path, default=[])
    p.add_argument("--player", action="append", type=Path, default=[])
    p.add_argument("--negative", action="store_true")
    p.add_argument("--trace", action="store_true")
    args = p.parse_args()
    if not __debug__:
        p.error("upstream machine helpers require assertions")
    check(not set(args.previous) & set(args.player), "duplicate input")
    linux = Guest(REF, reference=True)
    truth = sample(linux, linux, "linux", negative=args.negative, trace=args.trace)
    for old, files in [(True, args.previous), (False, args.player)]:
        for file in files:
            check(
                sample(
                    linux,
                    Guest(file),
                    "player",
                    previous=old,
                    negative=args.negative,
                    trace=args.trace,
                )
                == truth,
                str(file),
            )
    check(
        sample(
            linux, WindowsMachine(), "windows", negative=args.negative, trace=args.trace
        )
        == truth,
        "windows",
    )
    check(
        sample(
            linux, AndroidOracle(), "android", negative=args.negative, trace=args.trace
        )
        == truth,
        "android",
    )
    for arch, image in images().items():
        check(
            sample(
                linux,
                MachMachine(image, lse=True),
                arch,
                image,
                negative=args.negative,
                trace=args.trace,
            )
            == truth,
            arch,
        )


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Exercise precisely the 16 setup slots shared with graphwar_game_client.rs.
Check both closure slots against the registration tables and run each in Unicorn.
"""

import csv
import io
import subprocess
from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
from pathlib import Path
from struct import iter_unpack, pack, unpack
from unittest.mock import patch

from unicorn import (
    UC_HOOK_BLOCK,
    UC_HOOK_CODE,
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_WRITE,
    UC_MEM_WRITE,
)
from unicorn import arm64_const as a
from unicorn import x86_const as x

from button_callbacks import refs, slots
from crossarch_emu import A64
from linux_oracle import LinuxOracle, emu
from linux_oracle import _require as check
from macos_machine import MachMachine
from macos_symbols import Mach, slices
from module_container_oracle import AndroidOracle
from player_machine import player_elf_machines, rustc_196
from windows_machine import WindowsMachine

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
ROW, MODE = "connect_entry_buttons", "ready"
TAGS = (11, 12, 16, 17, 18, 19, 20, 21)
# In the same order as TAGS, Windows RVAs. Also verify actual references and symbols.
WIN = (
    0x14D6750,
    0x14D67A8,
    0x14D67F8,
    0x14D6850,
    0x14D6EE0,
    0x14D6F20,
    0x14D6F58,
    0x14D6F90,
)
S, B, Q, T, SP, END = [0x30100000 + i * 0x1000 for i in (0, 1, 2, 3, 8, 9)]
KEYS = {
    B: "strong",
    B + 8: "weak",
    B + 16: "backend",
    Q: "queue strong",
    Q + 8: "queue weak",
    Q + 16: "queue",
}
HI = 1 << 63
MASK = HI * 2 - 1


def rows():
    def read(name):
        return csv.DictReader(
            io.StringIO((FIXTURES / f"{name}.tsv").read_text(encoding="utf-8")),
            delimiter="\t",
        )

    shared = {
        (int(q["addr"], 16), q["role"], q["detail"])
        for q in read("shared_entries")
        if q["location_module"] == "graphwar_game_client.rs"
        and q["recorded_parent"] in ["GraphwarSetupControl::" + m for m in (ROW, MODE)]
    }
    rows = sorted(
        [
            r
            for r in read("button_callbacks")
            if r["owner"] == "GraphwarSetupControl"
            and r["method"] in (ROW, MODE)
            and int(r["ordinal"]) < 4
        ],
        key=lambda r: (r["method"], r["ordinal"]),
    )
    check(len(rows) == 8 and len(shared) == 16, "scope")
    for r in rows:
        for col, role in (("linux_once", "fn-once"), ("linux_body", "fn-mut")):
            check(
                (int(r[col], 16), role, r["consumer"] + " @ " + r["linux_vt"])
                in shared,
                r,
            )
    return rows


def sources():
    linux = LinuxOracle()
    check(
        [linux.rq(g) for g in (0x9BAC98, 0x9BAC80, 0x9BA6D0, 0x9BA7A0)]
        == [0x3C2530, 0x3D3530, 0x9252F0, 0x525F60],
        "Linux relocations",
    )
    yield "linux", linux, False, (0x3D3530, 0x9252F0, 0x525F60), None
    yield "android", AndroidOracle(), True, (0x3D7A40, 0x836C70, 0x41ACAC), None
    w = WindowsMachine()
    win = tuple(w.pe.image_base + r for r in (0x18C9C0, 0x135F430, 0x141F10))
    for pc, s in zip(
        win, ("GraphwarEventQueue9add_event", "panic_already_borrowed", "9drop_slow")
    ):
        check(any(s in n for n in w.text[pc]), s)
    yield "windows", w, False, win, None
    for arch, blob in slices().items():
        m = Mach(arch, blob, extra_crates=[b"panic_already_borrowed"])
        yield (
            "mac_" + arch,
            MachMachine(m),
            arch == "arm64",
            targets(m.one, "graphwarrust"),
            m.one,
        )


def targets(one, crate):
    return (
        one(f"<{crate}::graphwar_event_queue::GraphwarEventQueue>::add_event"),
        one("core::cell::panic_already_borrowed"),
        one(
            f"<alloc::rc::Rc<core::cell::RefCell<{crate}::graphwar_backend::GraphwarBackend>>>::drop_slow"
        ),
    )


class LegacyTables:
    """Resolve erased Rust 1.96 names from the consumer and the actual relocations."""

    def __init__(self, path, vm, arm, symbols, one):
        from method_boundaries import decode, transfers

        check(rustc_196(path), "unverified legacy setup compiler")
        self.vm, self.arm, self.symbols = vm, arm, symbols
        sizes = {}
        data = subprocess.check_output(["nm", "-S", "--defined-only", path], text=True)
        for row in data.splitlines():
            parts = row.split(maxsplit=3)
            if len(parts) == 4 and parts[2] in ("t", "T"):
                sizes.setdefault(int(parts[0], 16), set()).add(int(parts[1], 16))

        def code(pc):
            (size,) = sizes[pc]
            return decode(arm, vm.rd(pc, size), pc)

        def edges(pc):
            return [t for _, _, t, _ in transfers(arm, code(pc), vm.rel)]

        # The backend destructor calls both methods and releases its typed Weak.
        stop = one("gw2_rebuild::graphwar_game_server::GraphwarGameServer::stop")
        disconnect = one(
            "gw2_rebuild::graphwar_game_client::GraphwarGameClient::disconnect"
        )
        weak = one(
            "core::ptr::drop_in_place<alloc::rc::Weak<core::cell::RefCell<"
            "gw2_rebuild::graphwar_backend::GraphwarBackend>,&alloc::alloc::Global>>"
        )
        drops = symbols["alloc::rc::Rc<T,A>::drop_slow"]
        (self.final,) = [
            pc
            for pc in drops
            if [p for p in edges(pc) if p in (disconnect, stop, weak)]
            == [disconnect, stop, weak, weak]
        ]

        def drop_calls(pc):
            return [p for p in edges(pc) if p in drops]

        self.drop_calls = drop_calls
        owner = "gw2_rebuild::graphwar_setup_control::GraphwarSetupControl"
        names = {
            ROW: owner + "::" + ROW,
            MODE: "<"
            + owner
            + " as godot_core::gen::classes::control::re_export::IControl>::ready",
        }
        self.parents = {
            m: (s + "::{{closure}}", code(one(s))) for m, s in names.items()
        }

    def find(self, row):
        from capstone import CS_OP_IMM, CS_OP_MEM, CS_OP_REG
        from macos_grid_check import references
        from method_boundaries import transfers

        vm, arm = self.vm, self.arm
        parent = row["method"]
        closure, code = self.parents[parent]
        label = row["consumer"].encode()
        # Preserve repeated references. Never assume the symbol order matches the UI.
        addresses = [
            (i, ptr)
            for i in range(len(code))
            for ptr in references(code[max(0, i - int(arm)) : i + 1], arm)
        ]
        [(index, load, vt)] = [
            (i, j, v)
            for (i, p), (j, v) in zip(addresses, addresses[1:])
            if 0 < p < len(vm.data) - len(label) and vm.rd(p, len(label)) == label
        ]
        arg, _, length, call = code[index : index + 4]
        value_reg, length_reg = ("x2", "w3") if arm else ("rcx", "r8d")
        check(arg.reg_name(arg.operands[0].reg) == value_reg, label)
        check(
            length.mnemonic == "mov"
            and length.reg_name(length.operands[0].reg) == length_reg
            and length.operands[1].type == CS_OP_IMM
            and length.operands[1].imm == len(label),
            label,
        )
        get = "gw2_rebuild::graphwar_nodes::GraphwarNodes::get_node_by_name"
        if parent == ROW:
            get += "_rec"
        [(_, op, target, _)] = transfers(arm, [call], vm.rel)
        check(op == ("bl" if arm else "call") and target in self.symbols[get], label)
        # The next reference is the vtable stored in the second pointer of the callback.
        store = code[load + (3 if arm else 1)]
        check(store.mnemonic == ("stp" if arm else "mov"), label)
        mem, source = store.operands[2 if arm else 0], store.operands[1]
        check(mem.type == CS_OP_MEM and mem.mem.disp == (0 if arm else 8), label)
        check(
            source.type == CS_OP_REG and source.reg == code[load].operands[0].reg, label
        )
        # Compare the two slots to the same table and its own destruction path.
        _, once, body = slots(vm.rd, vt)
        glue = vm.rq(vt)
        check([glue, once, body] == [vm.rel[vt + i] for i in (0, 24, 32)], label)
        check(body in self.symbols[closure], label)
        check(
            once
            in self.symbols["core::ops::function::FnOnce::call_once{{vtable.shim}}"],
            label,
        )
        check(glue in self.symbols[f"core::ptr::drop_in_place<{closure}>"], label)
        check(
            self.drop_calls(glue) == [self.final]
            and self.drop_calls(once) == [self.final] * 2,
            label,
        )
        return vt, once, body

    def negative(self, probe, ledger):
        """Exercise both static and execution checks on plausible wrong slots."""

        def reject(fn, reason, exc=AssertionError):
            try:
                fn()
            except exc as e:
                check(reason in str(e), e)
                return
            raise RuntimeError(("legacy mutation accepted", reason))

        first, second = ledger[:2]
        label = first["consumer"]
        vt, once, body = self.find(first)
        other, once2, body2 = self.find(second)
        prefix = label[:-1]
        reject(lambda: self.find(dict(first, consumer=prefix)), prefix)
        parent = first["method"]
        closure, code = self.parents[parent]
        with patch.dict(self.parents, {parent: (closure, code + code)}):
            reject(lambda: self.find(first), "too many", ValueError)
        wrong = next(
            p for p in self.symbols["alloc::rc::Rc<T,A>::drop_slow"] if p != self.final
        )
        with patch.object(self, "final", wrong):
            reject(lambda: self.find(first), label)
        vm = self.vm
        with patch.dict(vm.rel, {vt + 24: once2}):
            reject(lambda: self.find(first), label)

        # Swapping both equal-sized tables preserves the set of callback
        # addresses. The emulated event and both borrow sites must catch it.
        def assign(p, a, b):
            for offset, target in ((24, a), (32, b)):
                vm.rel[p + offset] = target
                vm.wq(p + offset, target)

        try:
            assign(vt, once2, body2)
            assign(other, once, body)
            pairs = list(tables(probe.name, vm, self, ledger))
            check(len(set(pc for pair in pairs for pc in pair)) == 16, "slot collision")
            for pc, consume in zip(pairs[0], (True, False)):
                case = (True, 0, 0, 1, 37)
                trace = probe.execute(0, pc, case)
                reject(
                    lambda: verify(trace, expected(0, consume, case)), "trace mismatch"
                )
                reject(
                    lambda: probe.execute(0, pc, (True, 1, 0, 4, 37)),
                    "src/graphwar_setup_control.rs",
                )
                reject(
                    lambda: probe.execute(0, pc, (True, 0, 1, 4, 37)),
                    "src/graphwar_game_client.rs",
                )
        finally:
            assign(vt, once, body)
            assign(other, once2, body2)
        print(
            "   rejected legacy label, duplicate, drop, relocation and swapped callback pairs"
        )


def player(path, machine):
    arm = machine == 183
    if arm:
        vm = A64(path)
        rela = vm.secmap[".rela.dyn"]
        raw = vm.data[rela["off"] : rela["off"] + rela["size"]]
        rel = {p: value for p, tag, value in iter_unpack("<QQQ", raw) if tag == 1027}
    else:
        from loc_xrefs import Elf

        with patch.object(emu, "SO", str(path)):
            vm = emu.Emu()
        rel = Elf(path).relative_relocs()
    symbols = {}
    for row in subprocess.check_output(
        ["nm", "-C", "--defined-only", path], text=True
    ).splitlines():
        addr, _, name = row.split(maxsplit=2)
        symbols.setdefault(name, set()).add(int(addr, 16))
    check(path.read_bytes() == vm.data, "player changed")

    def one(name):
        (pc,) = symbols[name]
        return pc

    vm.rel = rel
    name = "player-" + sha256(vm.data).hexdigest()[:16]
    queue = "gw2_rebuild::graphwar_event_queue::GraphwarEventQueue"
    if queue + "::add_event" in symbols:
        check("<" + queue + ">::add_event" not in symbols, "mixed setup symbols")
        legacy = LegacyTables(path, vm, arm, symbols, one)
        pcs = (
            one(queue + "::add_event"),
            one("core::cell::panic_already_borrowed"),
            legacy.final,
        )
        return name, vm, arm, pcs, legacy
    return name, vm, arm, targets(one, "gw2_rebuild"), one


def tables(name, vm, one, rows):
    rebuilt = name.startswith("player-")
    if name == "windows":
        lookups = {}
        for method, start, end in ((ROW, 0xD5110, 0xD60C0), (MODE, 0xDA9E0, 0xDD060)):
            pc = vm.pe.image_base + start
            lookups[method] = refs(False, pc, vm.rd(pc, end - start))
    for j, r in enumerate(rows):
        method = r["method"]
        if one and not isinstance(one, LegacyTables):
            crate = "gw2_rebuild" if rebuilt else "graphwarrust"
            recv = crate + "::graphwar_setup_control::GraphwarSetupControl"
            if method == MODE:
                recv += " as godot_core::gen::classes::control::re_export::IControl"
            sym = f"<{recv}>::{method}::{{closure#{r['ordinal']}}}"
            body = one(sym)
            once = one(
                "<"
                + sym
                + " as core::ops::function::FnOnce<(&str,)>>::call_once::{shim:vtable#0}"
            )
        if isinstance(one, LegacyTables):
            vt, once, body = one.find(r)
        elif rebuilt:
            (vt,) = [
                p - 32
                for p, v in vm.rel.items()
                if v == body and vm.rel.get(p - 8) == once
            ]
        elif name == "windows":
            vt = vm.pe.image_base + WIN[j]
            check(vt in lookups[method], (method, hex(vt)))
            _, once, body = slots(vm.rd, vt)
            check(
                any(
                    method + "28_" in s and "GraphwarSetupControl" in s
                    for s in vm.text[body]
                ),
                hex(body),
            )
            check(any("vtable" in s for s in vm.text[once]), hex(once))
        else:
            vt = int(r[name + "_vt"], 16)
            pair = tuple(int(r[name + "_" + s], 16) for s in ("once", "body"))
            if one:
                check(pair == (once, body), pair)
            once, body = pair
        check(
            slots(vm.rd, vt) == (int(r["capture_bytes"]), once, body),
            (name, r["consumer"]),
        )
        yield once, body


def cases():
    # present, outstanding backend guard, outstanding queue guard, strong count, captured ID
    for present in (False, True):
        for owner in (1, 4):
            for value in (0, 0x86543210, 0xFFFFFFFF):
                yield present, 0, 0, owner, value
        for guard in (-1, 2):
            yield present, guard, 0, 4, 37
            yield present, 0, guard, 4, 37
            yield present, guard, -guard, 4, 37


def expected(j, consume, case):
    present, b, q, strong, pid = case
    if b:
        return [("panic", "backend")]
    seq = [("backend", -1)]
    if present:
        if q:
            return seq + [("panic", "queue")]
        seq += [
            ("queue", -1),
            ("push", HI + TAGS[j], pid if j < 4 else None),
            ("queue", 0),
        ]
    seq += [("backend", 0)]
    if consume:
        seq += [("strong", strong - 1)]
        if strong == 1:
            return seq + [("final",)]
    return seq + [("return",)]


def request_site(lines, line, method):
    """Match the complete request, with or without a trailing argument comma."""
    variant = "".join(part.title() for part in method.split("_")) + "Request"
    fields = "{}" if method.endswith("_mode_change") else "{ player_id }"
    event = f"GraphwarEvent::{variant}(ge::{variant}Event {fields})"
    call = "self.event_queue.borrow_mut().add_event("
    if lines[line].strip() == call:
        check([s.strip() for s in lines[line + 1:line + 4]] == [event + ",", ");", "}"], method)
    else:
        check([s.strip() for s in lines[line:line + 2]] == [call + event + ");", "}"], method)


def player_locations(root):
    """Read the expected panic sites from the caller-supplied source, never from the ELF."""
    setup, client = (
        (root / f"graphwar_{module}.rs").read_text(encoding="utf-8").splitlines()
        for module in ("setup_control", "game_client")
    )
    pairs = []
    for method in (
        "team_change",
        "remove_player",
        "add_soldier",
        "remove_soldier",
        "axis_mode_change",
        "function_mode_change",
        "turn_mode_change",
        "time_mode_change",
    ):
        forward = "change_team" if method == "team_change" else method
        (i,) = [
            i
            for i, text in enumerate(setup)
            if text.strip().startswith(f"backend.borrow_mut().request_{method}(")
        ]
        (j,) = [
            j + 1
            for j, text in enumerate(client)
            if text.strip().startswith(f"pub fn request_{forward}(")
        ]
        request_site(client, j, forward)
        pairs.append(
            tuple(
                (n + 1, lines[n].index("borrow_mut") + 1)
                for lines, n in ((setup, i), (client, j))
            )
        )
    return pairs


class Probe:
    def __init__(self, name, vm, arm, targets, expected_sites):
        self.vm = vm
        self.targets = targets
        self.expected_sites = expected_sites
        check((expected_sites is not None) == name.startswith("player-"), name)
        self.arm = arm
        self.name = name
        self.offset = 0x200 if name == "windows" else 0x1F8
        self.pc = a.UC_ARM64_REG_PC if arm else x.UC_X86_REG_RIP
        self.sp = a.UC_ARM64_REG_SP if arm else x.UC_X86_REG_RSP
        self.args = (
            (a.UC_ARM64_REG_X0, a.UC_ARM64_REG_X1, a.UC_ARM64_REG_X2)
            if arm
            else (
                vm.ARGS[:3]
                if name == "windows"
                else (x.UC_X86_REG_RDI, x.UC_X86_REG_RSI, x.UC_X86_REG_RDX)
            )
        )
        uc = vm.uc
        uc.mem_map(S, 0x10000)
        for pc, fn in zip(targets, (self.push, self.panic, self.final)):
            uc.hook_add(UC_HOOK_CODE, fn, begin=pc, end=pc)
        uc.hook_add(UC_HOOK_MEM_WRITE, self.write, begin=S, end=T + 128)
        uc.hook_add(UC_HOOK_MEM_READ, self.read, begin=S, end=T + 128)
        uc.hook_add(UC_HOOK_BLOCK, self.block)
        self.locations = {}

    def block(self, uc, pc, size, _):
        # The largest observed setup body ends before +0x150 on either ISA.
        check(
            self.start <= pc < self.start + 0x150 or pc in self.targets,
            (self.name, "outside callback", hex(pc)),
        )

    def write(self, uc, kind, ptr, size, value, _):
        check(
            kind == UC_MEM_WRITE and ptr in KEYS and size == 8,
            ("unexpected write", hex(ptr), size),
        )
        self.trace.append((KEYS[ptr], -1 if value & MASK == MASK else value))

    def read(self, uc, kind, ptr, size, value, _):
        check(ptr + size <= T, ("unexpected button text read", hex(ptr), size))
        if Q <= ptr < T:
            self.queue_read = True
        if B + self.offset <= ptr < B + self.offset + 8:
            self.client_read = True

    def push(self, uc, *_):
        q, event = [uc.reg_read(r) for r in self.args[:2]]
        check(
            q == Q + 24 and self.vm.rq(Q + 16) == MASK and self.vm.rq(B + 16) == MASK,
            "push under two guards",
        )
        tag, payload = unpack("<QI", self.vm.rd(event, 12))
        self.trace.append(("push", tag, payload if self.j < 4 else None))
        if self.arm:
            uc.reg_write(self.pc, uc.reg_read(a.UC_ARM64_REG_LR))
        else:
            sp = uc.reg_read(self.sp)
            uc.reg_write(self.pc, self.vm.rq(sp))
            uc.reg_write(self.sp, sp + 8)

    def final(self, uc, *_):
        check(self.vm.rq(uc.reg_read(self.args[0])) == B, "drop_slow receiver")
        check(self.vm.rq(B) == self.vm.rq(B + 16) == 0, "drop order")
        self.trace.append(("final",))
        uc.emu_stop()

    def panic(self, uc, *_):
        addr = uc.reg_read(self.args[0])
        p, n, line, col = unpack("<QQII", self.vm.rd(addr, 24))
        check(0 < n < 128, ("location size", n))
        src = self.vm.rd(p, n).decode()
        k = self.j
        if self.expected_sites is not None:
            lines, cols = zip(*self.expected_sites[k])
        else:
            lines = (263, 270, 277, 284, 669, 678, 687, 696)[k], 190 + k * 4
            cols = (72 if k < 4 else 76, 26)
        srcs = ("src/graphwar_setup_control.rs", "src/graphwar_game_client.rs")
        which = srcs.index(src)
        check(
            (line, col) == (lines[which], cols[which]),
            (self.name, k, src, line, col, lines, cols),
        )
        self.locations[k, which] = (line, col)
        self.trace.append(("panic", ("backend", "queue")[which]))
        uc.emu_stop()

    def execute(self, j, pc, case):
        self.trace = []
        self.j = j
        self.start = pc
        self.queue_read = self.client_read = False
        present, b, q, strong, pid = case
        vm = self.vm
        uc = vm.uc
        vm.wr(S, pack("<QII", B, pid, 0x12345678))
        vm.wr(B, pack("<QQq", strong, 6, b))
        vm.wq(B + self.offset, Q if present else 0)
        vm.wr(Q, pack("<QQq", 7, 5, q))
        text = "↺\0init".encode() if pid else b""
        vm.wr(T, text or b"!")
        for reg, value in zip(self.args, (S, T, len(text))):
            uc.reg_write(reg, value)
        if self.arm:
            uc.reg_write(self.sp, SP)
            uc.reg_write(a.UC_ARM64_REG_LR, END)
        else:
            uc.reg_write(self.sp, SP - 8)
            vm.wq(SP - 8, END)
        uc.emu_start(pc, END, count=180)
        if uc.reg_read(self.pc) == END:
            check(uc.reg_read(self.sp) == SP, "stack")
            self.trace.append(("return",))
        else:
            check(
                self.trace and self.trace[-1][0] in ("panic", "final"),
                ("early stop", self.trace),
            )
        check(
            self.queue_read == (present and not b) and self.client_read == (not b),
            ("reads", j, case, self.client_read, self.queue_read),
        )
        return self.trace


def verify(got, want):
    check(got == want, ("trace mismatch", got, want))


def run(item, rows, negative, expected_sites=None):
    name, vm, arm, targets, one = item
    probe = Probe(name, vm, arm, targets, expected_sites)
    counts = Counter()
    records = []
    addresses = list(tables(name, vm, one, rows))
    check(len({pc for pair in addresses for pc in pair}) == 16, "slot collision")
    for j, pair in enumerate(addresses):
        for pc, consume in zip(pair, (True, False)):
            for case in cases():
                trace = probe.execute(j, pc, case)
                verify(trace, expected(j, consume, case))
                records.append(trace)
                counts.update(r[0] for r in trace)
    check(len(probe.locations) == 16, "locations")
    check(
        counts
        == Counter(
            backend=480,
            strong=112,
            final=48,
            **{"return": 176},
            panic=160,
            queue=192,
            push=96,
        ),
        counts,
    )
    print(name, "pairs", [(hex(p), hex(q)) for p, q in addresses], flush=True)
    print(
        "   cases",
        len(list(cases())) * 16,
        dict(counts),
        "locations",
        sorted(probe.locations.values()),
        flush=True,
    )
    if negative:
        case = (True, 0, 0, 1, 37)
        trace = probe.execute(0, addresses[0][0], case)
        variants = [
            probe.execute(1, addresses[1][0], case),
            probe.execute(0, addresses[0][1], case),
            probe.execute(0, addresses[0][0], (*case[:-1], 38)),
            probe.execute(0, addresses[0][0], (False, 0, 0, 1, 37)),
            probe.execute(0, addresses[0][0], (True, 0, 0, 4, 37)),
            trace[:3] + [trace[4], trace[3]] + trace[5:],
            trace[:5] + [("weak", 0)] + trace[6:],
        ]
        for wrong in variants:
            try:
                verify(trace, wrong)
            except AssertionError:
                continue
            raise RuntimeError(("accepted wrong result", wrong))
        conflict = probe.execute(0, addresses[0][0], (True, 1, 1, 4, 37))
        queue_only = probe.execute(0, addresses[0][0], (True, 0, 1, 4, 37))
        try:
            verify(conflict, queue_only)
        except AssertionError:
            print("   rejected", len(variants) + 1, "wrong traces")
        else:
            raise RuntimeError("accepted wrong conflict")
        if isinstance(one, LegacyTables):
            one.negative(probe, rows)
    return records


if __name__ == "__main__":
    ap = ArgumentParser(description=__doc__)
    ap.add_argument("--check", required=True, action="store_true")
    ap.add_argument("--negative", action="store_true")
    ap.add_argument("--player", type=Path, action="append", default=[])
    ap.add_argument(
        "--source-dir",
        type=Path,
        default=FIXTURES.parents[1] / "src",
        help="src directory used to build all --player images",
    )
    args = ap.parse_args()
    if not __debug__:
        ap.error("run with oracle assertions enabled")
    ledger = rows()
    original = sources()
    baseline = run(next(original), ledger, args.negative)
    for item in original:
        verify(run(item, ledger, args.negative), baseline)
    sites = player_locations(args.source_dir) if args.player else None
    for path, machine in player_elf_machines(args.player).items():
        verify(run(player(path, machine), ledger, args.negative, sites), baseline)
    print(
        "PASS 384 projected traces per image, Linux baseline, 5 originals,",
        len(args.player),
        "players",
    )

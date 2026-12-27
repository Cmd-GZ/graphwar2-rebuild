#!/usr/bin/env python3
"""Follow both GraphwarAdSwitch getter registrations in Linux and Android ELFs.

Run local project initializers, the registration thunk, and the method callback
with synthetic StringName/signature metadata. Execute the registered wrappers
on guest storage through their zero-argument checks and exclusive borrows.
Inspect the bool return or its Variant input. Compare GString inputs in memory,
then return a token and follow its handoff after release. No plugins are loaded.
"""

import argparse
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
import struct
import subprocess

import capstone as cs
from unicorn import (
    Uc,
    UC_ARCH_ARM64,
    UC_ARCH_X86,
    UC_MODE_ARM,
    UC_MODE_64,
    UC_MEM_READ,
    UC_MEM_WRITE,
    UC_HOOK_CODE,
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_WRITE,
    arm64_const as a,
    x86_const as x,
)

import gdext_registration as reg
from crossarch_emu import A64, elf_phdrs, elf_sections
from gdext_layout import player_layout
from gdext_symbols import player_initializers, player_binding
from module_container_oracle import AndroidOracle

CLASS, MODULE = "GraphwarAdSwitch", "graphwar_ad_switch"
ENABLED, UNIT = "are_ads_enabled", "get_ad_unit_id"
OWNER = f"gw2_rebuild::{MODULE}::{CLASS}"
STRING = "godot_core::builtin::strings::gstring::GString"
# Names for unstripped players. Original PCs are pinned to the images
# verified by LinuxOracle and AndroidOracle, in the same role order.
HELPERS = {
    "intern": "<godot_core::builtin::strings::string_name::StringName as core::convert::From<&str>>::from",
    "register": "<godot_core::registry::method::ClassMethodInfo>::register_extension_class_method",
    "count": "<godot_core::meta::error::call_error::CallError>::check_arg_count",
    "args": "<() as godot_core::meta::param_tuple::InParamTuple>::from_varcall_args",
    "borrow": f"<godot_cell::cell::GdCellInner<{OWNER}>>::borrow_mut",
    "acquire": "<godot_cell::borrow_state::BorrowState>::increment_mut",
    "release": "<godot_cell::borrow_state::BorrowState>::decrement_mut",
    "variant": "<bool as godot_core::meta::traits::GodotFfiVariant>::ffi_to_variant",
    "string": f"<{STRING} as core::convert::From<&str>>::from",
    "ptrcall": f"godot_core::meta::signature::ptrcall_return::<{STRING}>",
    "varcall": f"godot_core::meta::signature::varcall_return::<{STRING}>",
}
GET_MUT = (
    f"<godot_core::storage::single_threaded::InstanceStorage<{OWNER}> as "
    "godot_core::storage::instance_storage::Storage>::get_mut"
)
REFERENCE = {
    "linux": (
        0x8A47A0,
        0x8A0B80,
        0x8A4F40,
        0x8B9920,
        0x4B1000,
        0x8CAAE0,
        0x8CA920,
        0x8B40F0,
        0x896310,
        0x40A7D0,
        0x40A890,
    ),
    "android": (
        0x7BFA8C,
        0x7C7978,
        0x7CA8E8,
        0x7D83D8,
        0x4B50F8,
        0x7EA27C,
        0x7EA0F8,
        0x7BA258,
        0x7BFAD8,
        0x386D6C,
        0x386E50,
    ),
}
END, SP = 0x4000100, 0x401F000
STORE, CELL, OBJECT, OUT = 0x4000800, 0x4001000, 0x4001100, 0x4001200
STATE = CELL + 16
TOKEN, ERROR, COPY = 0x4000500, 0x4000600, 0x4000700


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def pack(*v):
    return struct.pack(f"<{len(v)}Q", *v)


def addr(symbols, name):
    values = symbols.get(name, set())
    require(len(values) == 1, "expected one address for " + name)
    return next(iter(values))


class AndroidPlayer(A64):
    invoke = AndroidOracle.invoke


def player(path, arm):
    path = path.resolve()
    if not arm:
        target = reg.player(path)
    else:
        symbols = defaultdict(set)
        nm = subprocess.check_output(["nm", "-C", "--defined-only", path], text=True)
        for line in nm.splitlines():
            pc, _, name = line.split(" ", 2)
            symbols[name].add(int(pc, 16))
        vm = AndroidPlayer(str(path))
        target = reg.Target(
            "android",
            vm,
            addr(symbols, "godot_core::private::__GODOT_SHARD_REGISTRY") + 16,
            addr(symbols, "godot_core::meta::class_id::CLASS_ID_CACHE") + 24,
            symbols,
        )
        sec = vm.secmap[".init_array"]
        target.selected = player_initializers(
            symbols, [vm.rq(sec["va"] + i) for i in range(0, sec["size"], 8)]
        )
    require(target.vm.data == path.read_bytes(), "player changed during inspection")
    return target


def registered(target, original):
    rows, vectors = reg.initialize(target, target.initializers())
    row = rows[CLASS]
    if original:
        (fixture,) = [
            line.split("\t")
            for line in reg.OUT.read_text().splitlines()
            if line.startswith(f"{target.system}\t{MODULE}\t{CLASS}\t")
        ]
        drivers = {int(pc, 16) for pc in fixture[9:11]}
    else:
        symbols = target.symbols
        owner, entries = player_binding(symbols, MODULE, CLASS, row[0])
        drivers = {
            p
            for name, pcs in symbols.items()
            if name.startswith("<" + owner + " as ")
            and name.endswith(("::__register_methods", "::__register_constants"))
            for p in pcs
        }
    writer, storage, methods, constants, callback, empty = reg.dispatch(
        target, CLASS, row, vectors, drivers
    )
    if original:
        got = (
            row[0],
            row[1],
            row[2],
            writer,
            storage,
            row["register_user_methods_constants"],
            methods,
            constants,
            callback,
            empty,
        )
        require(
            got == tuple(int(pc, 16) for pc in fixture[3:13]),
            "changed reference registration",
        )
    else:
        require(
            entries == {writer, row[0], row[1], row[2]} and owner == OWNER,
            "wrong initializer scope",
        )
        require(
            storage == addr(symbols, f"<{OWNER}>::__registration_storage::STORAGE"),
            "wrong storage",
        )
    return callback


class Probe:
    def __init__(self, target, original):
        data = target.vm.data
        self.arm = arm = target.system == "android"
        require(
            struct.unpack_from("<HH", data, 16) == (3, 183 if arm else 62),
            "expected shared ELF for platform",
        )
        require(
            arm == any(s["name"] == ".note.android.ident" for s in elf_sections(data)),
            "wrong Android note",
        )
        self.callback = registered(target, original)
        self.indirect = not original and not target.symbols.get(HELPERS["borrow"])
        required = dict(HELPERS)
        if self.indirect:
            required["borrow"] = GET_MUT
        self.inline = not original and not target.symbols.get(HELPERS["ptrcall"])
        if self.inline:
            del required["ptrcall"]
            required["varcall"] = (
                f"<{STRING} as godot_core::meta::traits::GodotFfiVariant>::ffi_to_variant"
            )
        self.helpers = (
            dict(zip(HELPERS, REFERENCE[target.system], strict=True))
            if original
            else {k: addr(target.symbols, v) for k, v in required.items()}
        )
        if self.inline:
            self.helpers["ptrcall"] = COPY
        self.symbols = None if original else target.symbols
        self.roles = {pc: name for name, pc in self.helpers.items()}
        require(len(self.roles) == len(HELPERS), "ambiguous helper roles")
        # New CPU to avoid intercepts in the initializer emulator. Copy the
        # relocated LOAD images, including initialized class IDs.
        self.uc = cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM) if arm else Uc(UC_ARCH_X86, UC_MODE_64)
        cpu.mem_map(0, 0x1000000)
        cpu.mem_map(0x4000000, 0x20000)
        for seg in elf_phdrs(data):
            if seg["type"] == 1:
                cpu.mem_write(seg["va"], bytes(target.vm.uc.mem_read(seg["va"], seg["memsz"])))
        if not original:
            layout = player_layout(data, arch="aarch64" if arm else "x86_64")
            if self.inline:
                # Observe the first string-copy boundary, without invoking it.
                cpu.mem_write(layout.binding + layout.live, b"\1")
                cpu.mem_write(layout.binding + 0x11D8, pack(COPY))
        self.pc = a.UC_ARM64_REG_PC if arm else x.UC_X86_REG_RIP
        self.sp = a.UC_ARM64_REG_SP if arm else x.UC_X86_REG_RSP
        self.ret = a.UC_ARM64_REG_X0 if arm else x.UC_X86_REG_RAX
        self.args = (
            [a.UC_ARM64_REG_X0 + i for i in range(6)]
            if arm
            else [
                x.UC_X86_REG_RDI,
                x.UC_X86_REG_RSI,
                x.UC_X86_REG_RDX,
                x.UC_X86_REG_RCX,
                x.UC_X86_REG_R8,
                x.UC_X86_REG_R9,
            ]
        )
        self.md = (
            cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM) if arm else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
        )
        self.md.detail = True
        self.digest = sha256(data).hexdigest()

    def arg(self, n):
        return self.uc.reg_read(self.args[n])

    def word(self, p):
        return int.from_bytes(self.uc.mem_read(p, 8), "little")

    def run(self, entry, hook, *args):
        cpu = self.uc
        cpu.mem_write(SP - 0x4000, bytes(0x4000))
        if self.arm:
            cpu.reg_write(a.UC_ARM64_REG_X30, END)
            cpu.reg_write(self.sp, SP)
        else:
            cpu.mem_write(SP - 8, pack(END))
            cpu.reg_write(self.sp, SP - 8)
        for r, v in zip(self.args, args):
            cpu.reg_write(r, v)
        h = cpu.hook_add(UC_HOOK_CODE, hook)
        try:
            cpu.emu_start(entry, END, count=650)
        finally:
            cpu.hook_del(h)
        return cpu.reg_read(self.pc)

    def call_target(self, op):
        if op.operands[0].type == cs.CS_OP_IMM:
            return op.operands[0].imm
        require(
            not self.arm and op.operands[0].mem.base == cs.x86_const.X86_REG_RIP,
            "unknown call form",
        )
        return self.word(op.address + op.size + op.disp)

    def calls(self, entry):
        for op in self.md.disasm(bytes(self.uc.mem_read(entry, 0x500)), entry):
            if op.mnemonic == "ret":
                return
            if op.mnemonic in ("call", "bl"):
                yield op.address, self.call_target(op)
        raise ValueError("unterminated callback")

    def slots(self):
        calls = dict(self.calls(self.callback))
        # from_signature may be a separate body. Enter it and skip only
        # metadata helpers shared with the inlined form.
        for ty in ("bool", STRING):
            name = (
                f"<godot_core::registry::method::ClassMethodInfo>::from_signature::<{OWNER}, (), {ty}>"
            )
            for entry in (self.symbols or {}).get(name, ()):
                if entry in calls.values():
                    calls.update(self.calls(entry))
                    calls = {site: pc for site, pc in calls.items() if pc != entry}
        seen, slots = [], {}

        def capture(cpu, pc, size, _):
            if pc not in calls:
                return
            step = len(seen) % 6
            dst = calls[pc]
            if step == 0:
                require(dst == self.helpers["intern"], "unexpected name interner")
                name = (ENABLED, UNIT)[len(seen) // 6]
                require(
                    self.arg(1) == len(name) and cpu.mem_read(self.arg(0), len(name)) == name.encode(),
                    "wrong registration name",
                )
                cpu.reg_write(self.ret, TOKEN + len(seen))
            elif step == 4:
                require(dst == self.helpers["register"], "wrong registration sink")
                info = self.arg(0)
                name = (ENABLED, UNIT)[len(seen) // 6]
                require(
                    self.word(info + 0x70) == TOKEN + len(seen) - 4 and self.word(info + 0x50) == 0,
                    "wrong method metadata",
                )
                for role, off in (("ptrcall", 0x80), ("varcall", 0x78)):
                    slots[name, role] = self.word(info + off)
            else:
                # No engine data is needed. Stub signature metadata, empty
                # Vec allocation, and two drops in each registration.
                require(dst not in self.roles, "unexpected metadata call")
                if step in (1, 3):
                    result = cpu.reg_read(a.UC_ARM64_REG_X8) if self.arm else self.arg(0)
                    require(SP - 0x4000 <= result <= SP - 48, "invalid metadata destination")
                    cpu.mem_write(result, bytes(48) if step == 1 else pack(0, 8, 0))
            seen.append(dst)
            cpu.reg_write(self.pc, pc + size)

        require(
            self.run(self.callback, capture) == END and len(seen) == 12 and seen[:6] == seen[6:],
            "registration sequence",
        )
        require(
            len(set(slots.values())) == 4 and all(slots.values()),
            "missing or shared wrappers",
        )
        return slots

    def getter(self, wrapper, method, role, bit):
        var = role == "varcall"
        boolean = method == ENABLED
        cpu = self.uc
        _, dispatch = next(self.calls(wrapper))
        cpu.mem_write(STORE, pack(CELL - 32))
        cpu.mem_write(CELL, pack(0, OBJECT, 0, 0, 0, 0))
        cpu.mem_write(OBJECT, bytes(24) + bytes([bit]) + bytes(7))
        cpu.mem_write(OUT - 1, b"\x55" + b"\xaa" * 24 + b"\xbb")
        args = (0, STORE, 0x4000300, 0, OUT, ERROR) if var else (0, STORE, 0x4000300, OUT)
        seen, updates, reads, writes, context = [], [], [], [], []
        result = None

        def step(uc, pc, size, _):
            nonlocal result
            action = "dispatch" if pc == dispatch else self.roles.get(pc)
            if not action:
                return
            seen.append(action)
            arg = self.arg
            count = self.word(STATE + 8)
            if action == "dispatch":
                context.append(arg(0))
                for off, label in ((8, CLASS), (24, method)):
                    base = arg(0) + off
                    require(
                        self.word(base + 8) == len(label)
                        and uc.mem_read(self.word(base), len(label)) == label.encode(),
                        "wrong dispatch context",
                    )
            elif action in ("args", "count"):
                require(arg(1) == 0, "expected zero arguments")
            elif action == "borrow":
                require(
                    arg(0 if self.arm else 1) == (STORE if self.indirect else CELL - 32),
                    "unexpected storage",
                )
            elif action in ("acquire", "release"):
                require(
                    arg(0 if self.arm else 1) == STATE and count == int(action == "release"),
                    "wrong borrow state",
                )
            elif action == "string":
                require(arg(1) == 38 and count == 1, "expected borrowed string input")
                result = arg(0), bytes(uc.mem_read(arg(0), 38))
                uc.reg_write(self.ret, TOKEN)
                if self.arm:
                    uc.reg_write(self.pc, uc.reg_read(a.UC_ARM64_REG_X30))
                else:
                    rsp = uc.reg_read(self.sp)
                    uc.reg_write(self.sp, rsp + 8)
                    uc.reg_write(self.pc, self.word(rsp))
            elif action in ("ptrcall", "varcall"):
                require(
                    action == role and count == 0,
                    "conversion before release or wrong ABI",
                )
                if self.inline:
                    operand = arg(0 if self.arm else 1) if var else self.word(arg(1))
                    require(self.word(operand) == TOKEN, "inline string handoff")
                else:
                    require(
                        arg(0) == TOKEN
                        and arg(1) == OUT
                        and arg(2 if var else 3) == (ERROR if var else 0)
                        and arg(3 if var else 2) == context[0],
                        "string handoff",
                    )
                uc.emu_stop()
            elif action == "variant":
                require(count == 0, "conversion before release")
                result = uc.mem_read(arg(0 if self.arm else 1), 1)[0]
                uc.emu_stop()

        def record(uc, access, p, n, v, _):
            if p >= OBJECT:
                if access == UC_MEM_READ:
                    reads.append((p - OBJECT, n, self.word(STATE + 8)))
                else:
                    writes.append((p, n))
            elif access == UC_MEM_WRITE:
                updates.append((p - STATE, n, v))

        h = cpu.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, record, begin=STATE, end=OBJECT + 31)
        try:
            last = self.run(wrapper, step, *args)
        finally:
            cpu.hook_del(h)
        expected = ["dispatch"] + (["count", "args"] if var else []) + ["borrow", "acquire"]
        expected += ([] if boolean else ["string"]) + ["release"]
        expected += (["variant"] if var else []) if boolean else [role]
        require(seen == expected, f"getter order {seen}")
        require(
            updates == [(8, 8, 1), (8, 8, 0)] and not writes and self.word(STATE + 8) == 0,
            "borrow did not balance",
        )
        require(
            reads == ([(24, 1, 1)] if self.arm and boolean else []),
            "unexpected field access",
        )
        if boolean and not var:
            require(last == END and cpu.reg_read(self.sp) == SP, "wrapper did not return")
            result = cpu.mem_read(OUT, 1)[0]
        else:
            require(last == self.helpers[expected[-1]], "wrong conversion boundary")
        marker = bytes([result]) if boolean and not var else b"\xaa"
        require(
            cpu.mem_read(OUT - 1, 26) == b"\x55" + marker + b"\xaa" * 23 + b"\xbb",
            "return buffer guard",
        )
        if boolean:
            require(result == int(self.arm and not bit), "wrong boolean")
        return dispatch, result


def literal(actual, expected):
    require(actual == expected, "string input mismatch")


def controls(probe, slots, pointer, reference):
    rejected = 0
    for (method, role), wrapper in slots.items():
        other = ENABLED if method == UNIT else UNIT
        try:
            probe.getter(wrapper, other, role, 0)
        except ValueError as e:
            if str(e) != "wrong dispatch context":
                raise
            rejected += 1
        else:
            raise ValueError("mislabelled getter accepted")

    # Change a single byte only in guest memory. Check that the comparison
    # rejects it and succeeds again after restoring the original byte.
    def compare():
        _, (p, actual) = probe.getter(slots[UNIT, "ptrcall"], UNIT, "ptrcall", 1)
        require(p == pointer, "string source changed")
        literal(actual, reference)

    try:
        probe.uc.mem_write(pointer, bytes([reference[0] ^ 1]))
        compare()
    except ValueError as e:
        if str(e) != "string input mismatch":
            raise
        rejected += 1
    else:
        raise ValueError("different string accepted")
    finally:
        probe.uc.mem_write(pointer, reference)
    compare()
    return rejected


def check(target, reference, negative):
    original = reference is None
    probe = Probe(target, original)
    slots = probe.slots()
    mode = "inline" if probe.inline else "helper"
    print(
        "android" if probe.arm else "linux",
        "reference" if original else "player",
        probe.digest,
        f"callback={probe.callback:#x}",
        mode,
    )
    edges = {}
    sources = set()
    for (method, role), wrapper in slots.items():
        results = [probe.getter(wrapper, method, role, bit) for bit in (0, 1)]
        (dispatch, one), (again, two) = results
        require(dispatch == again, "changed typed dispatch")
        edges[method, role] = wrapper, dispatch
        if not original:
            scope = f"gw2_rebuild::{MODULE}::_::__init::__inner_init::"
            suffix = "::" + role + "_fn"
            require(
                any(
                    wrapper in pcs and name.startswith(scope) and name.endswith(suffix)
                    for name, pcs in probe.symbols.items()
                ),
                "wrong wrapper symbol",
            )
            require(
                any(
                    dispatch in pcs
                    and name.startswith("godot_core::private::handle_fallible_call::<" + scope)
                    and suffix + "::" in name
                    for name, pcs in probe.symbols.items()
                ),
                "wrong dispatch symbol",
            )
        if method == ENABLED:
            result = f"bits={one},{two}"
        else:
            require(one == two, "field-dependent string argument")
            pointer, raw = one
            sources.add(pointer)
            if reference is None:
                reference = raw
            literal(raw, reference)
            result = f"bytes={len(raw)}"
        print(f"  {method} {role} {wrapper:#x} -> {dispatch:#x} {result}")
    require(len({pc for _, pc in edges.values()}) == 4, "ambiguous typed dispatches")
    if original and not probe.arm:
        expected = {
            (name, role): (int(pc, 16), int(dst, 16))
            for line in reg.classdb_sites.OUT.read_text().splitlines()
            for pc, owner, role, name, dst, _ in [line.split("\t")]
            if owner == CLASS and role in ("ptrcall", "varcall")
        }
        require(edges == expected, "reference ClassDB ledger mismatch")
    if negative:
        require(len(sources) == 1, "expected one literal source for controls")
        require(
            controls(probe, slots, next(iter(sources)), reference) == 5,
            "missing control",
        )
    return reference


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--player",
        type=Path,
        action="append",
        required=True,
        help="unstripped Linux x86_64 player ELF",
    )
    parser.add_argument(
        "--android",
        type=Path,
        action="append",
        required=True,
        help="unstripped Android ARM64 player ELF",
    )
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    images = reg.targets(reg.Elf(reg.find_so()), [])
    refs = [check(next(images), None, args.negative) for _ in range(2)]
    require(refs[0] != refs[1], "expected distinct platform string inputs")
    total = 2
    for arm, paths in enumerate((args.player, args.android)):
        for path in paths:
            check(player(path, bool(arm)), refs[arm], args.negative)
            total += 1
    print(f"{total} images, {8 * total} successful getter paths, balanced mutable borrows")
    if args.negative:
        print(f"{4 * total} wrong method labels and {total} mutated string inputs rejected")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Check observable registry lifetimes, explicit lookup calls and panic locations.

Require the supplied 2.0.60 Linux, Android and universal Mach-O files.
No rebuilt implementation supplies the expected results. For replacements
we pass live, non-final Rc headers. The code under test does every insertion,
lookup, type check and release. No fake payload is ever destroyed.
"""

import argparse
from collections import Counter
import struct
import subprocess

from capstone import (
    Cs,
    CS_ARCH_ARM64,
    CS_ARCH_X86,
    CS_MODE_ARM,
    CS_MODE_64,
    CS_GRP_JUMP,
    CS_OP_IMM,
    CS_OP_MEM,
)
from capstone.x86_const import X86_REG_RIP
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm64_const import UC_ARM64_REG_X0 as X0, UC_ARM64_REG_PC as APC
from unicorn.x86_const import UC_X86_REG_RDI as DI, UC_X86_REG_RIP as IP
from linux_oracle import REF_DIR, _require as check
from v2_task_d12_calls import LinuxElf
from macos_module_check import Modules, specializations
from macos_symbols import images
from module_container_oracle import AndroidOracle, LinuxOracle, targets

TICK, RECORDER = "GraphwarTickHandler", "GraphwarGameRecorder"
MUT, MAX = 2**64 - 1, 2**63 - 1
MC = "src/graphwar_module_container.rs"
GC = "src/graphwar_game_client.rs"


def configurations():
    linux = LinuxOracle()
    linux.wk_sizes = {}
    elf = LinuxElf(REF_DIR / "game/libgraphwarrust.so")
    for _, _, _, _, pc in targets("x86"):
        if pc:
            linux.wk_sizes[pc] = elf.fde_map[pc] - pc
    check(
        set(linux.wk_sizes.values()) == {532},
        "Linux FDE sizes, excluding alignment padding",
    )
    check(
        [linux.rq(slot) for slot in (0x9BAC98, 0x9BA878, 0x9BA870)]
        == [0x3C2530, 0x925320, 0x925410],
        "GOT positive controls",
    )
    yield (
        "Linux",
        linux,
        False,
        list(targets("x86")),
        {TICK: 0x516450, RECORDER: 0x5164B0},
        0x443BC0,
        0x47E490,
        0x925320,
        0x925410,
    )
    android = AndroidOracle()
    android_table = list(targets("arm64"))
    symbols = subprocess.check_output(
        ["nm", "-S", "-nC", android.so], text=True
    ).splitlines()
    for index, method in enumerate(("add_module", "get_module", "get_module_wk"), 2):
        suffix = (
            " graphwarrust::graphwar_module_container::GraphwarModuleContainer::"
            + method
        )
        named = {int(row.split()[0], 16) for row in symbols if row.endswith(suffix)}
        check(
            named == {r[index] for r in android_table if r[index]},
            ("Android symbols", method),
        )
    android.wk_sizes = {
        int(row.split()[0], 16): int(row.split()[1], 16)
        for row in symbols
        if row.endswith(
            "graphwar_module_container::GraphwarModuleContainer::get_module_wk"
        )
    }
    check(set(android.wk_sizes.values()) == {644}, "Android symbol sizes")
    yield (
        "Android",
        android,
        True,
        android_table,
        {TICK: 0x408994, RECORDER: 0x40891C},
        0x465068,
        0x3EBA44,
        0x836CA0,
        0x836D74,
    )
    for arch, image in images().items():
        owner = "graphwar_module_container::GraphwarModuleContainer"
        add, get, wk = [
            specializations(image, owner, m)
            for m in ("add_module", "get_module", "get_module_wk")
        ]
        wrappers = specializations(
            image, "graphwar_game_client::GraphwarGameClient", "get_module"
        )
        check(set(get) <= set(add) and set(wk) <= set(add), "Mac module types")
        table = [
            (n, 4096, pc, get.get(n, 0), wk.get(n, 0)) for n, pc in sorted(add.items())
        ]
        arm = arch == "arm64"
        addresses = (
            (0xAC898, 0x11331C, 0x4E2A5C, 0x4E2ABC)
            if arm
            else (0x10A090, 0x136150, 0x5B1B90, 0x5B1C00)
        )
        yield ("Mac " + arch, Modules(image), arm, table, wrappers, *addresses)


def body_edges(e, arm, start):
    """Resolve static calls and external jumps. Preserve every indirect operand."""
    n = len(e.image.span(start)) if isinstance(e, Modules) else e.wk_sizes[start]
    cs = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True
    total = 0
    for i in cs.disasm(e.rd(start, n), start):
        total += i.size
        if i.mnemonic not in ("bl", "blr", "br", "call", "jmp", "b") and not i.group(
            CS_GRP_JUMP
        ):
            continue
        op = i.operands[-1]
        if op.type == CS_OP_IMM:
            if start <= op.imm < start + n:
                continue
            yield op.imm
        elif not arm and op.type == CS_OP_MEM and op.mem.base == X86_REG_RIP:
            yield e.rq(i.address + i.size + op.mem.disp)
        else:
            yield i.op_str
    check(total == n, ("incomplete decoding", hex(start), total, n))


class Halt(Exception):
    pass


def run(label, e, arm, table, wrappers, insert, hash_fn, panic, unwrap, *, trace):
    adds = {pc: name for name, _, pc, _, _ in table}
    gets = {pc: name for name, _, _, pc, _ in table if pc}
    wks = {pc: name for name, _, _, _, pc in table if pc}
    check([len(d) for d in (adds, gets, wks, wrappers)] == [25, 23, 20, 2], label)
    check(set(wrappers) == {TICK, RECORDER}, label)
    signatures = [Counter(body_edges(e, arm, pc)) for pc in wks]
    edges = signatures[0]
    check(all(s == edges for s in signatures), ("different wk branches", label))
    check(not gets.keys() & edges.keys(), ("explicit wk -> get", label))
    check(edges[hash_fn] == edges[panic] == 1 and not edges[unwrap], label)
    check(
        [s for s in edges if isinstance(s, str)]
        == ["x10" if arm else "qword ptr [rbx + 0x18]"],
        edges,
    )
    check(
        sum(edges.values()) == 10
        and edges["x10" if arm else "qword ptr [rbx + 0x18]"] == 1,
        edges,
    )
    print(
        label,
        "wk x20 external branch targets",
        {hex(p) if isinstance(p, int) else p: k for p, k in edges.items()},
    )
    c = e.module_container()
    weak, client = e.alloc(8), e.alloc(72)
    e.wq(weak, c)
    e.wq(client + 64, c)
    e.wq(c + 8, 2)  # one external Weak plus the implicit one
    roles = {c: "owner", c + 16: "guard"}
    tape = []
    write_sites = []

    def write(u, kind, p, n, v, _):
        if p in roles:
            check(n == 8, ("width", hex(p), n))
            tape.append((roles[p], v & MUT))
            write_sites.append(hex(u.reg_read(APC if arm else IP)))

    e.uc.hook_add(UC_HOOK_MEM_WRITE, write)

    def watch(u, pc, n, role):
        if role == "hash" and tape and tape[-1] == ("insert", insert):
            return
        if role in ("panic", "unwrap"):
            a = u.reg_read(X0 if arm else DI)
            buf, n, line, col = struct.unpack("<QQII", e.rd(a, 24))
            check(0 < n < 128, ("path length", n))
            tape.append((role, e.rd(buf, n).decode(), line, col))
            raise Halt()
        tape.append((role, pc))

    observed = set()

    def observe(pc, role):
        if pc in observed:
            return
        observed.add(pc)
        e.uc.hook_add(UC_HOOK_CODE, watch, user_data=role, begin=pc, end=pc)

    for pc, role in [
        (insert, "insert"),
        (hash_fn, "hash"),
        (panic, "panic"),
        (unwrap, "unwrap"),
    ]:
        observe(pc, role)
    for pc in gets:
        observe(pc, "get")

    cases = Counter()

    def call(kind, entry, arg, value, want, rc=None):
        tape.clear()
        write_sites.clear()
        try:
            got = e.invoke(entry, arg) if rc is None else e.invoke(entry, arg, rc)
        except Halt:
            got = "panic"
        if value is not None:
            check(got == value, (label, kind, hex(entry), got, value, tape))
        check(tape == want, (label, kind, hex(entry), tape, want))
        if trace:
            print(label, kind, hex(entry), tape, write_sites)
        cases[kind] += 1

    # Install, replace with another allocation, then replace by the same Rc.
    # For aliasing restore a caller-owned reference first. Directly set counts
    # outside the guest so only the add_module body appears in each trace.
    handles = {}
    for name, size, add, get, wk in table:
        # The next key is genuinely absent, no mutation of hash metadata.
        e.wq(c + 16, 2)
        digest = [("hash", hash_fn)] if handles else []
        if get:
            call("get-absent", get, c + 24, 0, [("get", get)] + digest)
        if wk:
            call(
                "wk-absent",
                wk,
                weak,
                0,
                [("owner", 9), ("guard", 3)] + digest + [("guard", 2), ("owner", 8)],
            )
        if name in wrappers:
            call(
                "client-absent",
                wrappers[name],
                client,
                "panic",
                [("guard", 3), ("get", get)] + digest + [("unwrap", GC, 152, 49)],
            )
            check(e.rq(c + 16) == 3, "unwinding must not have started")
            e.wq(c + 16, 2)
        check(e.rq(c + 16) == 2 and e.rq(c) == 8, name)
        old, new = e.rc(size), e.rc(size)
        e.wq(c + 16, MUT)
        roles[old] = "old"
        roles[new] = "new"
        call(
            "initial",
            add,
            c + 24,
            None,
            [("old", 9), ("insert", insert), ("old", 8)],
            old,
        )
        call(
            "replace",
            add,
            c + 24,
            None,
            [("new", 9), ("insert", insert), ("old", 7), ("new", 8)],
            new,
        )
        check(e.rq(old) == 7 and e.rq(new) == 8, name)
        # The table and the owner both have a reference to new.
        call(
            "alias",
            add,
            c + 24,
            None,
            [("new", 9), ("insert", insert), ("new", 8), ("new", 7)],
            new,
        )
        check(e.rq(old) == e.rq(new) == 7, name)
        del roles[old]
        roles[new] = "module"
        e.wq(c + 16, 0)
        handles[name] = new
        check(e.rq(c + 48) == len(handles), name)
    slots = {e.rq(p + 16): p for p in e.buckets(c + 24, 32)}
    check(slots.keys() == set(handles.values()), label)
    tables = {p: e.rq(s + 24) for p, s in slots.items()}
    for v in tables.values():
        observe(e.rq(v + 24), "type_id")
    check(
        len({e.rq(v + 24) for v in tables.values()}) == 25,
        "25 concrete type_id methods",
    )
    e.uc.ctl_flush_tb()

    for i, (name, _, _, get, wk) in enumerate(table):
        p = handles[name]
        field = slots[p] + 24
        right = tables[p]
        wrong = tables[handles[table[i - 1][0]]]
        e.wq(p + 16, MUT)  # retrieving the handle must not borrow the manager
        for v in (right, wrong):
            e.wq(field, v)
            middle = [("hash", hash_fn), ("module", 8), ("type_id", e.rq(v + 24))]
            if v != right:
                middle.append(("module", 7))
            suffix = "hit" if v == right else "wrong"
            expected = p if v == right else 0
            if get:
                e.wq(c + 16, 2)
                call("get-" + suffix, get, c + 24, expected, [("get", get)] + middle)
                check(e.rq(c + 16) == 2 and e.rq(p + 16) == MUT, name)
                e.wq(p, 7)
            if wk:
                for readers in (2, MAX - 1):
                    e.wq(c + 16, readers)
                    prefix = [("owner", 9), ("guard", readers + 1)]
                    tail = [("guard", readers), ("owner", 8)]
                    call("wk-" + suffix, wk, weak, expected, prefix + middle + tail)
                    check(
                        (e.rq(c), e.rq(c + 8), e.rq(c + 16), e.rq(p + 16))
                        == (8, 2, readers, MUT),
                        name,
                    )
                    e.wq(p, 7)
            if name in wrappers:
                e.wq(c + 16, 2)
                head = [("guard", 3), ("get", get)]
                tail = [("guard", 2)] if expected else [("unwrap", GC, 152, 49)]
                call(
                    "client-" + suffix,
                    wrappers[name],
                    client,
                    expected or "panic",
                    head + middle + tail,
                )
                check(e.rq(c + 16) == (2 if expected else 3), name)
                e.wq(p, 7)
        e.wq(field, right)
        e.wq(p + 16, 0)
        for held in (MUT, MAX):
            e.wq(c + 16, held)
            if wk:
                call(
                    "wk-conflict",
                    wk,
                    weak,
                    "panic",
                    [("owner", 9), ("panic", MC, 30, 28)],
                )
                # Stopped before panic machinery and unwinding.
                check(e.rq(c) == 9 and e.rq(c + 16) == held, name)
                e.wq(c, 8)
            if name in wrappers:
                call(
                    "client-conflict",
                    wrappers[name],
                    client,
                    "panic",
                    [("panic", GC, 152, 22)],
                )
                check(e.rq(c) == 8 and e.rq(c + 16) == held, name)
        e.wq(c + 16, 0)
    print(label, dict(cases))
    return cases


def main():
    if not __debug__:
        raise RuntimeError("run without -O")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--trace", action="store_true")
    args = ap.parse_args()
    rows = [run(*cfg, trace=args.trace) for cfg in configurations()]
    check(len(rows) == 4 and all(row == rows[0] for row in rows), "four targets")
    print("PASS", sum(rows[0].values()), "calls per target")


if __name__ == "__main__":
    main()

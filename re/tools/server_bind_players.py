"""Check the constructor call targets for v0 players, no native execution."""

from pathlib import Path
from argparse import ArgumentParser
from hashlib import sha256
import subprocess
import re
from capstone.x86_const import X86_OP_MEM, X86_REG_RIP, X86_OP_REG
from server_bind_history import NEW, THREAD, CYCLIC
from listener_paths import each_addr
from naming_android import Elf64, rela_entries
from v3_gap_b6_backend_drop import (
    resolve_x64_call,
    resolve_arm64_call,
    disasm_arm64,
    disasm_x64,
)
from itch_reference import require as check


def player(role, path, new):
    elf = Elf64(path)
    check(elf.em == (183 if role == "arm99" else 62), "architecture")
    raw = subprocess.check_output(["nm", "-nCS", "--defined-only", path], text=True)
    rows = [
        (int(a, 16), int(size, 16), name)
        for a, size, name in re.findall(
            r"^([a-f0-9]+) ([a-f0-9]+) [tT] (.+)$", raw, re.M
        )
    ]
    rel = {
        at: value for at, ty, sym, value in rela_entries(elf, ".rela.dyn") if ty == 8
    }

    def calls(p, n):
        code = elf.read(p, n)
        out = {}
        if elf.em == 183:
            for i in disasm_arm64(code, p):
                if i.mnemonic == "bl":
                    out[i.address] = resolve_arm64_call(i)
        else:
            for i in disasm_x64(code, p):
                if i.mnemonic == "call" and (x := resolve_x64_call(i, rel)):
                    out[i.address] = x[0]
        return out

    def own(n):
        return n.replace("graphwarrust", "gw2_rebuild")

    worker = own(THREAD)
    ctor = own(NEW)
    cyclic = own(CYCLIC)
    if not new:
        caller = (
            "gw2_rebuild::graphwar_game_server::run_server<std::net::tcp::TcpListener, "
            + worker
            + "::{closure#0}>::{closure#0}"
        )
        ctor += "::<" + caller + ">"
        cyclic = cyclic.replace(
            ">::new::{closure#0}", ">::new<" + caller + ">::{closure#1}"
        )
    formatter = (
        "<std::io::error::Error as core::fmt::Display>::fmt"
        if role == "linux96v0"
        else "<core::io::error::Error as core::fmt::Display>::fmt"
    )

    def find(n):
        matches = [(pc, size) for pc, size, name in rows if name == n]
        check(len(matches) == 1, (role, n, matches))
        return matches[0]

    # The older &str closure can survive as a separate function.
    borrowed = each_addr("&str")
    closure = worker + "::{closure#0}"
    if not new and any(name == closure for _, _, name in rows):
        borrowed = closure
        pc, size = find(borrowed)
        edges = calls(pc, size)
        # The 1.99 Linux closure caches bind::inner in a callee-saved
        # register outside the address iteration loop.
        check(elf.em == 62, "unexpected out-of-line closure")
        saved = {}
        for i in disasm_x64(elf.read(pc, size), pc):
            ops = i.operands
            if i.mnemonic == "call" and ops[0].type == X86_OP_REG:
                if ops[0].reg in saved:
                    edges[i.address] = saved[ops[0].reg]
            for reg in i.regs_access()[1]:
                saved.pop(reg, None)
            if (
                i.mnemonic == "mov"
                and ops[0].type == X86_OP_REG
                and ops[1].type == X86_OP_MEM
                and ops[1].mem.base == X86_REG_RIP
            ):
                slot = i.address + i.size + ops[1].mem.disp
                if slot in rel:
                    saved[ops[0].reg] = rel[slot]
        for method in (
            "<str as std::net::socket_addr::ToSocketAddrs>::to_socket_addrs",
            "<std::sys::net::connection::socket::TcpListener>::bind::inner",
        ):
            check(list(edges.values()).count(find(method)[0]) == 1, (role, method))
    sites = {}
    for owner, targets in [
        (worker, [ctor] + ([formatter] if new else [])),
        (
            ctor,
            [
                cyclic,
                borrowed,
                each_addr("alloc::string::String") if new else formatter,
            ],
        ),
    ]:
        pc, n = find(owner)
        edges = calls(pc, n)
        for t in targets:
            p, _ = find(t)
            sites[t] = [a for a, d in edges.items() if d == p]
    if new:
        check(
            find(formatter)[0] not in calls(*find(ctor)).values(),
            (role, "early formatter"),
        )
    print(
        role,
        path.name,
        sha256(elf.data).hexdigest()[:16],
        [
            (k, [hex(x) for x in sites[t]])
            for k, t in [
                ("ctor", ctor),
                ("cyclic", cyclic),
                ("borrowed", borrowed),
                ("formatter", formatter),
            ]
            + ([("owned", each_addr("alloc::string::String"))] if new else [])
        ],
        flush=True,
    )
    for t, v in sites.items():
        check(len(v) == (2 if not new and t == borrowed else 1), (role, t, v))


def main():
    check(__debug__, "run without -O")
    p = ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--previous", type=Path)
    mode.add_argument("--players", type=Path)
    args = p.parse_args()
    for role in ("linux99", "linux96v0", "arm99"):
        if args.previous:
            player(role, args.previous / role / "candidate.so", False)
        else:
            player(role, args.players / role / "baseline.so", False)
            player(role, args.players / role / "candidate.so", True)


if __name__ == "__main__":
    main()

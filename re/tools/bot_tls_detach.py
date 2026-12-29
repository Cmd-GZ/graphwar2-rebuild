#!/usr/bin/env python3
"""Read-only Linux bot/TLS probe. Run from repo root with .reference/venv/bin/python -B.
Guest imports use synthetic addresses. No real game, threads, dlopen/dlclose or network.
"""

import argparse
import gc
from hashlib import sha256
from pathlib import Path
import subprocess

from player_machine import player_elf_machines
from bot_worker_entropy import Original, cases, LinuxOracle, emu, DI, SI, DX, SP, check
from host_exit import PINS, HOST, LIB
from v3_gap_b3_signal_handler import Elf64Image
from unicorn.x86_const import UC_X86_REG_RIP as IP

CXA = "__cxa_thread_atexit_impl"
STACK = emu.STACK + emu.STACK_SZ - 0x1008
INITIAL = bytes([3, 0, 0, 0, 0])


def recording(m, target, resolve=True):
    calls, lookups = [], []

    def dlsym(uc):
        text = m.rd(uc.reg_read(SI), len(CXA) + 1)
        check(uc.reg_read(DI) == 2**64 - 1 and text == CXA.encode() + b"\0")
        lookups.append(text)
        return target if resolve else 0

    def system(uc):
        calls.append(tuple(uc.reg_read(r) for r in (DI, SI, DX)))
        return 0

    for addr, name in list(m.imports.items()):
        if name == "dlsym":
            del m.imports[addr]
            m.hook(addr, dlsym)
    m.hook(target, system)
    return calls, lookups


def original(name, resolve=True):
    m = Original()  # Includes original ELF, relocation and fixture checks.
    check(m.rd(0x9C2E60, 5) == INITIAL)
    check(
        [m.rq(a) for a in (0x9BB858, 0x9BC1D8, 0x9BC1C0)]
        == [0x8DBCF0, 0x8DBC80, 0x908BA0]
    )
    # Stop before any host-dependent API. The actual release default executes.
    m.uc.reg_write(SP, STACK)
    m.uc.emu_start(0x4DC6E0, 0x436047, count=2000)
    check(m.uc.reg_read(IP) == 0x436047 and m.rd(0x9C2E60, 5) == bytes(5))
    # The base oracle stubs the dynamic symbol. Route this GOT slot through
    # the actual guest export, retain a fake system target for RTLD_NEXT.
    calls, lookups = recording(m, m.rq(0x9BA558), resolve)
    m.wq(0x9BA558, 0x4DC6D0)
    events = []
    register = [0x74FE1C, 0x908BA0, 0x4DC6D0, 0x8DBC80]
    main = [0x478FC0] + register + [0x479520, 0x438D20]
    worker = [0x438780, 0x47A300, 0x51D080 if name.startswith("diff") else 0x51B440]
    if name != "normal_empty_zero":
        worker += register
    for p in set(main + worker):
        m.trace(p, lambda uc, pc: events.append(pc))
    m.setup(next(c for c in cases() if c.name == name))
    check(events == main and len(calls) == int(resolve), (name, events, calls))
    # Existing oracle saves the main TLS and uses a fresh zeroed guest TLS
    # at the same virtual address for the worker. No real threads.
    m.execute()
    n = 1 if name == "normal_empty_zero" else 2
    check(m.delivered and events == main + worker and len(lookups) == 1, events)
    check(calls == [(0x74FEA0, emu.TLS + 0xE0, 0x9C2EB0)] * (n if resolve else 0))
    print(
        "Linux 2.0.60",
        name,
        "RTLD_NEXT",
        resolve,
        "guest export",
        n,
        "lookup",
        len(lookups),
        "system stub",
        len(calls),
    )


def compare(path, debug):
    # Independent control of just the hot-reload switch and the exported
    # forwarding function. No implied equivalence outside these two functions.
    root = "godot_ffi::linux_reload_workaround::"
    names = {root + "default_set_hot_reload", root + "HOT_RELOADING_ENABLED", CXA}
    sym = {}
    with subprocess.Popen(["nm", "-C", path], text=True, stdout=subprocess.PIPE) as p:
        for line in p.stdout:
            parts = line.rstrip().split(maxsplit=2)
            if len(parts) == 3 and parts[2] in names:
                check(parts[2] not in sym)
                sym[parts[2]] = int(parts[0], 16)
        check(p.wait() == 0 and set(sym) == names)
    prev = emu.SO
    try:
        emu.SO = str(path)
        m = LinuxOracle.__new__(LinuxOracle)
        emu.Emu.__init__(m)
    finally:
        emu.SO = prev
    (target,) = [addr for addr, name in m.imports.items() if name == CXA]
    del m.imports[target]
    calls, lookups = recording(m, target)
    flag = sym[root + "HOT_RELOADING_ENABLED"]
    check(m.rd(flag, 5) == INITIAL)
    m.invoke_sparse(sym[root + "default_set_hot_reload"], stack=STACK)
    check(m.rd(flag, 5) == bytes(4) + bytes([debug]))
    args = (0x111, 0x222, 0x333)
    m.invoke_sparse(sym[CXA], *args, stack=STACK)
    check(calls == ([] if debug else [args]) and len(lookups) == int(not debug))
    print(sha256(m.data).hexdigest(), "hot", int(debug), "system stub", len(calls))


def host():
    h = Elf64Image(Path(".reference/game") / HOST)
    check(sha256(h.data).hexdigest() == PINS[HOST])
    _, slots = h.parse_rela()
    check(slots[0x4A007E0] == "dlopen" and slots[0x4A004D0] == "dlclose")
    check(h.read_va(0x14A71EE, 10).hex() == "be0a000000e8f80df6fe")
    check(h.read_va(0x149BEA7, 5).hex() == "e824bbf6fe")
    for table in (0x3A72978, 0x3A72DA0):
        check(
            h.read_va(table, 24)
            == b"".join(
                n.to_bytes(8, "little") for n in (0x14A6FD0, 0x149BEA0, 0x149BEC0)
            )
        )
    for plt, slot in ((0x407FF0, 0x4A007E0), (0x4079D0, 0x4A004D0)):
        check(h.read_va(plt, 6) == b"\xff\x25" + (slot - plt - 6).to_bytes(4, "little"))
    print("host: adjacent open/close entries in two tables, open flags 0x0a")
    g = Elf64Image(Path(".reference/game") / LIB)
    check(sha256(g.data).hexdigest() == PINS[LIB])
    check((0x4DC6D0, CXA) in g.parse_symtab(".dynsym", ".dynstr"))
    check(g.parse_rela()[1][0x9BA558] == CXA)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    for kind in ("debug", "release"):
        parser.add_argument("--" + kind, action="append", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__ or set(player_elf_machines(args.debug, args.release).values()) != {
        62
    }:
        parser.error("requires assertions and x86-64 Linux players")
    host()
    for name in ("normal_empty_zero", "normal_empty_exact", "diff_none_exact"):
        original(name)
        gc.collect()
    original("normal_empty_exact", resolve=False)
    gc.collect()
    for debug, lst in ((True, args.debug), (False, args.release)):
        for path in lst:
            compare(path, debug)
            gc.collect()

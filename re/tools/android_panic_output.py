"""Run AArch64 GDExtension hook registration and route selection offline."""

from hashlib import sha256
from pathlib import Path
from struct import pack
import subprocess
import argparse

from player_machine import player_elf_machines
from module_container_oracle import ANDROID
from crossarch_emu import A64, STACK, STACK_SZ, SO_ANDROID
from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import (
    UC_ARM64_REG_PC as PC,
    UC_ARM64_REG_SP as SP,
    UC_ARM64_REG_X0 as X0,
    UC_ARM64_REG_X1 as X1,
    UC_ARM64_REG_X8 as X8,
    UC_ARM64_REG_LR as LR,
)

PRINT = "godot_core::global::print::print_custom"
EPRINT = "std::io::stdio::_eprint"
CURRENT = "std::thread::current::current"


def route(calls, tid, previous):
    first, second = calls
    assert first[0] == (PRINT if previous or tid == 17 else EPRINT), "panic output"
    assert second[0] == EPRINT and second[1] != first[1], "trace output"


def run(path, previous, negative, original=False):
    tag = "original" if original else "previous" if previous else "player"
    m = A64(path)
    digest = sha256(m.data).hexdigest()
    assert (digest == ANDROID) == original
    print(tag, digest)
    symbols = {}
    for row in subprocess.check_output(["nm", "-nSC", path], text=True).splitlines():
        fields = row.split(maxsplit=3)
        if len(fields) == 4 and fields[2] in ("t", "T"):
            symbols[int(fields[0], 16)] = (fields[3], int(fields[1], 16))
    (load,) = [
        addr
        for addr, (name, _) in symbols.items()
        if name.startswith("godot_core::init::__gdext_load_library")
    ]
    assert path.read_bytes() == m.data
    body = None
    u = m.uc
    th = m.alloc(32)
    ctrl = m.alloc(32)
    history = []

    def hook(uc, pc, size, data):
        if pc not in symbols:
            return
        name = symbols[pc][0]
        if pc in (load, body) or name == "godot_core::private::install_godot_rust_hook":
            return
        ret = 0
        history.append((name, uc.reg_read(LR) - 4))
        if (
            name == "std::panicking::set_hook"
            or "::Stderr as " in name
            and name.endswith("::flush")
        ):
            uc.emu_stop()
            return
        if name == CURRENT:
            ret = th
        elif name == "__rustc::__rust_alloc":
            ret = m.alloc(uc.reg_read(X0))
        elif name in (
            "godot_core::private::format_panic_message",
            "alloc::fmt::format::format_inner",
        ):
            m.wr(uc.reg_read(X8), pack("<QQQ", 0, 1, 0))
        elif name in (
            "godot_ffi::initialize",
            "__rustc::__rust_no_alloc_shim_is_unstable_v2",
            "std::io::stdio::stdout",
            "std::io::stdio::stderr",
            PRINT,
            EPRINT,
        ):
            pass
        elif "::Stdout as " in name and name.endswith("::flush"):
            pass
        else:
            raise AssertionError((hex(pc), name))
        uc.reg_write(X0, ret)
        uc.reg_write(PC, uc.reg_read(LR))

    u.hook_add(UC_HOOK_CODE, hook)

    def execute(entry, obj, tid):
        history.clear()
        m.wr(th, pack("<QQQ", 2, 1, tid))
        u.reg_write(SP, STACK + STACK_SZ - 0x2000)
        u.reg_write(X0, obj)
        u.reg_write(X1, ctrl)
        u.reg_write(LR, 0)
        u.emu_start(entry, 0, count=1024)

    execute(load, 0, 17)
    assert history[-1][0] == "std::panicking::set_hook"
    obj, vt = u.reg_read(X0), u.reg_read(X1)
    methods = [m.rq(vt + k) for k in (24, 32, 40)]
    body = methods[2]
    want_symbol = "install_godot_rust_hook" if previous else "set_gdext_hook"
    assert symbols[body][0].startswith("godot_core::private::" + want_symbol + "::")
    print(tag, f"load={load:#x} vt={vt:#x} callback={[hex(p) for p in methods]}")
    assert methods[1:] == [body, body] and m.rq(vt + 8) == (0 if previous else 8)
    assert sum(n == CURRENT for n, _ in history) == int(not previous)
    assert (obj == 1 and previous) or (not previous and m.rq(obj) == 17)
    sites = []
    for tid in (17, 18, (1 << 32) + 17):
        execute(methods[2], obj, tid)
        calls = [(name, site) for name, site in history if name in (PRINT, EPRINT)]
        print(
            " tid",
            tid,
            " ".join(f"{name.split('::')[-1]}@{site:#x}" for name, site in calls),
        )
        assert sum(n == CURRENT for n, _ in history) == int(not previous)
        assert history[-1][0].endswith("::flush")
        assert all(body <= site < body + symbols[body][1] for _, site in calls)
        route(calls, tid, previous)
        sites.append(tuple(p for _, p in calls))
        if negative:
            for index, failure in enumerate(("panic output", "trace output")):
                mutated = calls.copy()
                fn, site = mutated[index]
                mutated[index] = (EPRINT if fn == PRINT else PRINT, site)
                try:
                    route(mutated, tid, previous)
                except AssertionError as exc:
                    assert str(exc) == failure
                else:
                    raise AssertionError("accepted swapped stream")
    assert sites[1] == sites[2] and sites[0][1] == sites[1][1]
    assert (sites[0][0] == sites[1][0]) == previous
    if original:
        assert (body, sites[0], sites[1][0]) == (
            0x3B2F48,
            (0x3B302C, 0x3B307C),
            0x3B3058,
        )


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    for flag in ("--player", "--previous"):
        p.add_argument(flag, type=Path, action="append", default=[])
    args = p.parse_args()
    if not __debug__:
        p.error("Run without -O")
    machines = player_elf_machines(args.player, args.previous)
    if set(machines.values()) - {183}:
        p.error("expected Android ARM64 images")
    run(Path(SO_ANDROID), False, args.negative, original=True)
    for path in machines:
        run(path, path in args.previous, args.negative)
    print(
        len(machines) + 1,
        "images, 3 thread IDs each, rejected",
        6 * (len(machines) + 1) if args.negative else 0,
    )


if __name__ == "__main__":
    main()

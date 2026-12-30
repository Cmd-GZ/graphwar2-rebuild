"""C-38, pinned Steam Windows builds. Offline Unicorn, normal constructor paths only."""

import gc
import subprocess
from argparse import ArgumentParser
from pathlib import Path
from struct import pack, unpack_from

import capstone as cs
from desktop_history import RUST, release_path, releases
from turn_init_windows_player import calls, exercise, instructions, normalized
from windows_machine import WindowsMachine
from windows_pe_check import load_dll

TABLE = Path(__file__).resolve().parents[1] / "fixtures" / "windows_turn_history.tsv"
OLD = ("w45", "w47", "w48", "w50")
NEW = ("w53a", "w53b", "w54", "w56", "w57", "w60")
T = "graphwarrust::graphwar_turn_manager::"


def rip_target(i):
    assert any(
        o.type == cs.CS_OP_MEM and o.mem.base == cs.x86.X86_REG_RIP for o in i.operands
    )
    return i.address + i.size + i.disp


def verify(tag, row):
    if not __debug__:
        raise RuntimeError("run without -O")
    old = tag in OLD
    pe = load_dll(release_path(row, RUST), expect_sha=False)
    if pe.sha256 != row["rust_sha256"]:
        raise ValueError((tag, "Windows DLL digest"))
    assert pe.image_base == 0x180000000
    assert unpack_from("<H", pe.data, unpack_from("<I", pe.data, 60)[0] + 4) == (
        0x8664,
    )

    class Pinned(WindowsMachine):
        def specimen(self):
            return pe

    m = Pinned()
    names = {}
    for line in subprocess.check_output(
        ["nm", "-C", "--defined-only", pe.path], text=True
    ).splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[1] in ("t", "T"):
            names.setdefault(parts[2], []).append(int(parts[0], 16))
    assert pe.path.read_bytes() == pe.data

    def one(name):
        [v] = names[name]
        assert v in m.text
        return v

    def ins(pc):
        return next(instructions(m, False, pc))

    d = one(T + "GraphwarTurnData::new")
    u = one(T + "GraphwarTurnManager::new")
    c = calls(m, u)[0]
    assert (
        c
        in names[
            "alloc::rc::Rc<T>::new_cyclic"
            if old
            else "alloc::rc::Rc<T,A>::new_cyclic_in"
        ]
    )
    sub = one(
        "graphwarrust::graphwar_event_handler::GraphwarEventHandler::subscribe_to_event"
    )
    alloc = one("__rust_alloc" if old else "__rustc::__rust_alloc")
    [tls] = calls(m, d)
    get = one("TlsGetValue")
    [iat] = [
        v
        for dll, name, v in pe.imports()
        if dll.lower() == "kernel32.dll" and name == "TlsGetValue"
    ]
    assert ins(get).mnemonic == "jmp" and rip_target(ins(get)) == pe.image_base + iat
    assert calls(m, tls)[0] == get
    if old:
        assert one("std::hash::random::RandomState::new::KEYS::__getit") == tls
        assert calls(m, c) == [alloc, tls, alloc]
        assert calls(m, u) == [c, alloc, sub, alloc, sub]
        slot = rip_target(ins(tls + 0xF))
    else:
        shim = one("__rustc::__rust_no_alloc_shim_is_unstable_v2")
        assert ins(shim).mnemonic == "ret"
        keys = calls(m, c)[2]
        assert keys in names["core::ops::function::FnOnce::call_once"]
        assert tls in names["std::sys::thread_local::os::Storage<T,_>::get"]
        assert calls(m, c) == [shim, alloc, keys, shim, alloc]
        assert calls(m, u) == [c, shim, alloc, sub, shim, alloc, sub]
        desc = m.rq(rip_target(ins(d + 8)))
        assert desc == m.rq(rip_target(ins(keys + 3)))
        jump = ins(keys + 10)
        assert (
            jump.mnemonic == "jmp"
            and jump.operands[0].type == cs.CS_OP_IMM
            and jump.operands[0].imm == tls
        )
        slot = desc + 24
    assert m.rd(slot, 4) == bytes(4)
    m.wr(slot, pack("<I", 8))
    direct, staged, words, count = exercise(m, d, u, c, get, alloc, sub, early=old)

    def fmt(pcs):
        return "/".join(f"{pc - pe.image_base:x}" for pc in pcs)

    bodies = tuple(normalized(instructions(m, False, pc)) for pc in (d, u, c))
    return bodies, (
        tag,
        row["manifest"],
        pe.sha256[:12],
        fmt([d, u, c]),
        fmt(direct),
        fmt(staged),
        fmt([tls, get]),
        *words,
        str(count),
    )


HEADER = "build\tmanifest\tsha256_12\tD/U/C\tD_mode/tag\tC_tag/source/store/mode/read/copy\tTLS/GetValue\tD36/Arc60_A\tD36/Arc60_B\tpairs"


def check_bodies(tag, bodies, groups):
    early = tag in OLD
    sizes = (94, 250, 390) if early else (101, 241, 406)
    if tuple(map(len, bodies)) != sizes:
        raise ValueError((tag, "constructor lengths"))
    if groups.setdefault(early, bodies) != bodies:
        raise ValueError((tag, "normalized constructors"))


def check(rows, expected):
    if not __debug__:
        raise RuntimeError("run without -O")
    assert (
        tuple(rows) == OLD + NEW
        and len({r["rust_sha256"] for r in rows.values()}) == 10
    )
    groups = {}
    lines = [HEADER]
    for tag, row in rows.items():
        bodies, fields = verify(tag, row)
        check_bodies(tag, bodies, groups)
        lines.append("\t".join(fields))
        gc.collect()
    if "\n".join(lines) + "\n" != expected:
        raise ValueError("Windows turn history differs")


def main():
    cli = ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--check", action="store_true", required=True)
    cli.parse_args()
    if not __debug__:
        cli.error("run without -O")
    rows = {k: v for k, v in releases().items() if v["os"] == "windows"}
    check(rows, TABLE.read_text(encoding="ascii"))
    print("10 Windows DLLs, 280 constructor pairs, early 4 and late 6")


if __name__ == "__main__":
    main()

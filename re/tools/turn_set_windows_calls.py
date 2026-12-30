#!/usr/bin/env python3
"""Locate the fallibility argument in two Windows builds of set_turn.

Compare the entire normalized .pdata interval. In the separately invoked table
helper, mark the fourth argument, stub the allocator and stop on entry to
Fallibility. No inference about a reachable allocation failure in a game.
"""

import argparse
from hashlib import sha256
from pathlib import Path

from linux_history_contracts import normalized, relative
from turn_announce_windows import DEFAULT_DLL, Image, position

RESERVE = "hashbrown::raw::RawTable<T,A>::reserve_rehash"
ERROR = "<hashbrown::raw::Fallibility>::"
BRANCHES = ((0x23E, 0x44E), (0x449, 0x217), (0x45F, 0x244))
PARAM = b"\x41\xb1\x01"


def specialized(body):
    """Predict the single-output caller solely from its reference."""
    assert body[0x439:0x43C] == PARAM
    out = bytearray(body[:0x439] + body[0x43C:])
    for off, dest in BRANCHES:
        opcode = b"\x0f\x89" if off == 0x23E else b"\xe9"
        assert body[off : off + len(opcode)] == opcode
        end = off + len(opcode) + 4
        assert end + int.from_bytes(body[end - 4 : end], "little", signed=True) == dest
        end -= 3 * (off > 0x439)
        dest -= 3 * (dest > 0x439)
        out[end - 4 : end] = (dest - end).to_bytes(4, "little", signed=True)
    return bytes(out)


def caller(m, single):
    base = m.symbol("::GraphwarTurnManager::set_turn")
    ops = m.ops(base)
    body = normalized(ops)
    assert len(ops) == 291 - single and len(body) == m.pdata[base] == 1189 - 3 * single
    offsets = {op.address - base for op in ops}
    assert all(
        off - 3 * single * (off > 0x439) in offsets for pair in BRANCHES for off in pair
    )
    calls = {i.address - base: relative(i) for i in ops if i.mnemonic == "call"}
    assert len(calls) == 19 and None not in calls.values()
    reserve = calls[0x43C - 3 * single]
    assert m.symbols[reserve] == RESERVE
    assert m.symbols[calls[0x31F]].endswith("::GraphwarEventQueue::add_event")
    # ICF may expose an unrelated alias as nm's last name.
    for off, poison in [(0x475, True), (0x48F, False)]:
        aliases = m.text[calls[off - 3 * single]]
        assert any(
            "drop_in_place" in n
            and "graphwar_turn_manager..GraphwarTurnData" in n
            and ("PoisonError" in n) == poison
            for n in aliases
        )
    refs = {
        i.address - base: relative(i)
        for i in ops
        if i.mnemonic != "call" and relative(i) is not None
    }
    assert set(refs) == {0x3B, 0x32F, 0x37A, 0x3BF, 0x3CB, 0x3D2}
    assert refs[0x3B] == refs[0x32F] and m.rq(refs[0x3D2]) == calls[0x475 - 3 * single]
    assert m.rd(refs[0x3CB], 43) == b"called `Result::unwrap()` on an `Err` value"
    locations = [position(m, refs[off]) for off in (0x37A, 0x3BF)]
    assert locations[0][0] > locations[1][0] > 0
    signatures = tuple(
        (
            off + 3 * single * (off >= 0x439),
            m.symbols[addr].replace("gw2_rebuild::", "graphwarrust::"),
        )
        for off, addr in calls.items()
        if off not in (0x475 - 3 * single, 0x48F - 3 * single)
    )
    print(m.path.name, hex(base), len(ops), len(body), sha256(body).hexdigest())
    return body, reserve, signatures


class Stop(Exception):
    pass


def markers(m, base, single):
    ops = m.ops(base)
    assert (
        len(ops) == 389 - single
        and sum(i.size for i in ops) == m.pdata[base] == 1540 - 3 * single
    )

    sites = {i.address - base: i.bytes.hex() for i in ops}
    if single:
        assert sites[0x136] == sites[0x582] == "b101"
    else:
        assert sites[0x136] == "4489c9"
        assert sites[0x146] == "44884c2420"
        assert sites[0x582] == "0fb64c2420"

    def target(name):
        [t] = [
            relative(i)
            for i in ops
            if i.mnemonic == "call" and m.symbols[relative(i)] == name
        ]
        return t

    def capture(label, marker, align, size, _):
        if label == "alloc_err":
            assert (align, size) == (16, 180)
        raise Stop(label, marker & 255)

    for name in ("alloc_err", "capacity_overflow"):
        addr = target(ERROR + name)
        test, branch = m.ops(addr)[3:5]
        assert (test.mnemonic, test.op_str, branch.mnemonic) == (
            "test",
            "cl, cl",
            "jne",
        )
        m.hook(addr, lambda *args, n=name: capture(n, *args))
    m.hook(target("__rustc::__rust_no_alloc_shim_is_unstable_v2"), lambda *_: None)
    m.hook(target("__rustc::__rust_alloc"), lambda *_: 0)
    table = m.alloc(48)
    trace = []
    for marker in (1, 0):
        for label, items, additional in (
            ("alloc_err", 0, 1),
            ("capacity_overflow", 1, (1 << 64) - 1),
        ):
            m.wq(table + 24, items)
            try:
                m.invoke(base, table, additional, table + 32, marker)
            except Stop as err:
                assert err.args == (label, 1 if single else marker), err.args
                trace.append(err.args)
            else:
                raise AssertionError("missing Fallibility call")
    print(hex(base), len(ops), m.pdata[base], trace)


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--check", action="store_true", required=True)
    cli.add_argument("--negative", action="store_true")
    cli.add_argument("--dual", type=Path, required=True)
    cli.add_argument("--single", type=Path, required=True)
    args = cli.parse_args()
    if not __debug__:
        cli.error("run without -O")
    seen = set()
    for path, single in [(DEFAULT_DLL, False), (args.dual, False), (args.single, True)]:
        m = Image(path)
        assert m.pe.sha256 not in seen
        seen.add(m.pe.sha256)
        body, base, calls = caller(m, single)
        if path == DEFAULT_DLL:
            ref, expected_calls = body, calls
            assert base == 0x18008A330
        assert calls == expected_calls
        assert body == (specialized(ref) if single else ref)
        markers(m, base, single)
        assert sha256(path.read_bytes()).hexdigest() == m.pe.sha256
    if args.negative:
        for off in [0x43B, 0x240, 0x44A, 0x460]:
            altered = bytearray(ref)
            altered[off] ^= 1
            try:
                specialized(altered)
            except AssertionError:
                continue
            raise AssertionError(("accepted altered reference", off))
    print(
        "PASS 3 Windows images, 4 helper probes each, rejected edits",
        4 if args.negative else 0,
    )


if __name__ == "__main__":
    main()

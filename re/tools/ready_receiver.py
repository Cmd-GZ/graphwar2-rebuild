#!/usr/bin/env python3
"""Test executable counter changes and static identity separately, using only guest RAM."""

from pathlib import Path
from struct import pack
import ready_copies as rc
import ready_first as rf
from capstone import Cs, CS_ARCH_X86, CS_MODE_64
import argparse
import contextlib
import io
from player_machine import player_elf_machines


cs = Cs(CS_ARCH_X86, CS_MODE_64)


def dis(m, start, end):
    return list(cs.disasm_lite(m.rd(start, end - start), start))


def write(m, at, value):
    m.wr(at, value)
    m.uc.ctl_remove_cache(at, at + len(value))


def dynamic(m):
    if isinstance(m, rf.Early):
        rc.eq(m.run(had_rx=True), ("play",))
        rc.eq(m.rx_drops, 1)
    else:
        rc.eq(m.run(1), rc.expected(1, False))
    rc.eq(m.rq(m.old_channel + 0x188), 1)


def run(lib, source):
    tag = lib or "reference"
    with contextlib.redirect_stdout(io.StringIO()):
        early = rf.Early(lib, source=source)
        copies = rc.Ready(lib)
    (replay,) = [
        p
        for p, kind in copies.calls.items()
        if copies.enter <= p < copies.end and kind == "drop_receiver"
    ]
    sites = [early.rx_site, replay]
    dests = []
    for pc in sites:
        [(at, size, op, arg)] = dis(early, pc, pc + 5)
        rc.eq((at, size, op), (pc, 5, "call"))
        dests.append(int(arg, 0))
    rc.eq(dests[0] != dests[1], True)
    for n, m in enumerate([early, copies]):
        at, callee, other = sites[n], dests[n], dests[1 - n]
        field, saved = (0x90, early.stack_root) if n == 0 else (0xA0, copies.saved)
        dynamic(m)
        (dec,) = [
            pc
            for pc, _, op, arg in dis(m, callee, callee + 0x60)
            if op == "lock dec" and arg.endswith(" + 0x188]")
        ]
        print(
            f"{tag} {field:#x} {'inline' if m.inline_rx else 'direct'} None={m.empty_rx:#x} "
            f"call={at:#x} target={callee:#x} lock-dec={dec:#x}"
        )
        before = m.rd(dec, 8)
        rc.eq(before, bytes.fromhex("f048ff8b88010000"))
        write(m, dec, bytes.fromhex("f048ff8388010000"))
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                dynamic(m)
        except (ValueError, AssertionError) as e:
            rc.eq(e.args[0], (3, 1))
        else:
            raise AssertionError("increment accepted")
        print("rejected reversed counter", hex(dec))
        write(m, dec, before)
        dynamic(m)
        if not lib:
            continue
        ready = m.pick(
            "::GraphwarRootNode as godot_core::gen::classes::node::re_export::INode>::ready"
        )
        end = early.rx_site + 0x98 if n == 0 else copies.end

        def verify():
            return rc.receiver_call(
                m, dis(m, ready if n == 0 else copies.enter, end), field, saved
            )

        want = (at, m.inline_rx, m.empty_rx)
        rc.eq(verify(), want)

        def reject(pc, new, what, execute=False):
            before = m.rd(pc, len(new))
            write(m, pc, new)
            if execute:
                # Bypass the static pass on purpose. Both payloads have identical
                # non-final release effects, so a behavioral-only check is blind.
                dynamic(m)
            try:
                verify()
            except ValueError as exc:
                if execute:
                    rc.eq(exc.args[0], (0, 1))
            else:
                raise AssertionError(f"accepted {what}")
            print("rejected", what, hex(pc))
            write(m, pc, before)
            rc.eq(verify(), want)

        reject(
            at,
            b"\xe8" + pack("<i", other - (at + 5)),
            "wrong payload despite 2->1",
            True,
        )
        code = dis(m, ready, end)
        (i,) = [idx for idx, ins in enumerate(code) if ins[0] == at]
        guard = code[i - (8 if m.inline_rx else 3)]
        skip = code[i - (7 if m.inline_rx else 2)]
        arg = code[i - (6 if n == 0 else 5)] if m.inline_rx else code[i - 1]
        rc.eq((guard[2], skip[2], arg[2]), ("cmp", "je", "lea"))
        rc.eq(m.rd(guard[0] + guard[1] - 1, 1), bytes([m.empty_rx & 255]))
        reject(
            guard[0] + guard[1] - 1,
            b"\x03" if m.empty_rx != 3 else b"\xff",
            "wrong None",
        )
        branch = skip[0] + (skip[1] == 6)
        reject(branch, b"\x75" if skip[1] == 2 else b"\x85", "inverted branch")
        reject(
            arg[0] + arg[1] - 4,
            bytes([field if m.inline_rx else field + 8]),
            "wrong argument",
        )
        dynamic(m)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, action="append", default=[])
    ap.add_argument(
        "--source", type=Path, default=rf.REPO_ROOT / "src/graphwar_root_node.rs"
    )
    args = ap.parse_args()
    images = player_elf_machines(args.player)
    if any(machine != 62 for machine in images.values()):
        ap.error("expected Linux x86-64 players")
    for path in [None, *images]:
        run(path, args.source)

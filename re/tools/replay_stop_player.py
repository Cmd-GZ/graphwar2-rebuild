"""Compare Linux players with the original on voluntary exit and TCP EOF.

The supplied Linux room provides a controlled trace. The guest runs the real
client, recorder, backend constructor and exit helper. Supply a narrow scene
projection and stop at the GameClient::disconnect entry before teardown.
"""

import argparse
from hashlib import sha256
import gc
import json
from pathlib import Path
from struct import pack
from unicorn import UC_HOOK_CODE
from campaign_dispatch import callsite
from campaign_join import function_insns
from capstone.x86_const import X86_OP_REG, X86_OP_IMM, X86_OP_MEM, X86_REG_RDI
from game_client_oracle import PROFILE
from life_delivery_matrix import connect, state
from player_machine import Machine, DI, SI, DX, SP, IP, player_elf_machines
from replay_storage_pair import player_sites
from result_authority import frames
from room_recorder_pair import files
from replay_hole_delivery import pending
from replay_stop_boundary import (
    verify_cut,
    downstream,
    guest,
    unpack,
    projections,
    verify_projection,
    LOST,
)


def q(*n):
    return pack("<" + "Q" * len(n), *n)


def layout(m):
    fn = Machine.pick(m, "::CommandBusHost>::on_finish_play")
    ins = list(function_insns(m, fn))

    def mov(i):
        return i.mnemonic in ("mov", "movabs")

    [offset] = [
        i.operands[1].mem.disp
        for i in ins
        if mov(i)
        and i.operands[1].type == X86_OP_MEM
        and i.operands[1].mem.base == X86_REG_RDI
        and i.operands[1].mem.disp in (0x168, 0x1668)
    ]
    assert any(
        i.mnemonic == "movzx"
        and i.operands[1].type == X86_OP_MEM
        and i.operands[1].mem.disp == offset + 0x9C
        for i in ins
    )
    [ix] = [
        idx
        for idx, i in enumerate(ins)
        if mov(i)
        and i.operands[0].type == X86_OP_MEM
        and i.operands[0].mem.disp == 0xB0
        and i.operands[0].size == 8
    ]
    src = ins[ix].operands[1]
    if src.type == X86_OP_REG:
        [src] = [
            i.operands[1]
            for i in ins[:ix]
            if mov(i)
            and i.operands[0].type == X86_OP_REG
            and i.operands[0].reg == src.reg
            and i.operands[1].type == X86_OP_IMM
        ]
    assert src.type == X86_OP_IMM and src.imm in (-1, -(1 << 63))
    return offset, src.imm & ((1 << 64) - 1)


def finish(m, path, rec, state_after_tick, eof=False):
    def rc(size):
        p = m.alloc(24 + size)
        m.wr(p, q(1, 1, 0) + bytes(size))
        return p

    def suffix(name):
        return Machine.pick(m, name)

    # Use the real backend initializer and move the client into its empty slot.
    b, profile = rc(608), rc(176)
    for i, field in enumerate(PROFILE):
        raw = field.encode()
        p = m.alloc(len(raw) + 1)
        m.wr(p, raw)
        m.wr(profile + 24 + i * 24, q(len(raw), p, len(raw)))
    ctor = m.pick("::GraphwarBackend>::new")
    m.invoke(ctor, b + 24, profile)
    client = b + 0x1F8
    assert not m.rq(client) and m.rq(m.client)
    m.wr(client, m.rd(m.client, 72))
    m.wr(m.client, bytes(72))
    m.client = client
    # Projection of the host's optional scene and session fields.
    root = m.alloc(0x1710)
    m.wr(root, bytes(0x1710))
    off, empty = layout(m)
    m.wr(root + off, q(b))
    m.wr(root + off + 0x9C, b"\2")
    m.wr(root + 0xB0, q(empty, 0, 0))
    m.wr(root + 0xC8, q(empty, 0, 0))
    stop = m.pick("::GraphwarGameClient>::disconnect")
    save = player_sites(m, path).save
    method = suffix(
        "::GameStateTransitionHost>::on_disconnect"
        if eof
        else "::CommandBusHost>::on_finish_play"
    )
    count = m.rq(rec + 16)
    assert count > 0
    expected = state_after_tick()
    seen = []

    def check(u, pc, *_):
        assert m.rq(b + 16) == 2**64 - 1 and state_after_tick() == expected
        if pc == save:
            assert u.reg_read(DI) == rec and m.rq(rec + 16) == count
            assert m.rq(rec - 8) == 2**64 - 1 and m.rq(rec - 24) == 2
            assert m.rq(u.reg_read(SP)) == callsite(m, method, save)[1]
            seen.append("save")
        else:
            assert u.reg_read(DI) == client
            assert m.rq(rec + 16) == m.rq(rec - 8) == 0 and m.rq(rec - 24) == 1
            seen.append("stop")
            u.reg_write(IP, m.RET_SENTINEL)

    for pc in (stop, save):
        m.uc.hook_add(UC_HOOK_CODE, check, begin=pc, end=pc)
    m.uc.ctl_flush_tb()
    if eof:
        m.invoke(method, m.alloc(24), root)
    else:
        log = []

        def notify(u, pc, *_):
            assert u.reg_read(DI) == root and u.reg_read(SI) & 255 == 1
            log.append("finish")

        m.uc.hook_add(UC_HOOK_CODE, notify, begin=method, end=method)
        for name in ["on_start_lan_broadcaster", "on_start_server_broker_handler"]:
            pc = suffix("::CommandBusHost>::" + name)
            assert pc not in m.hooks
            m.hooks[pc] = lambda u, name=name: log.append(name) or 0
            m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=pc, end=pc)
        m.uc.ctl_flush_tb()
        key = m.alloc(10)
        m.wr(key, b"exit_play")
        m.invoke(m.pick("::GraphwarRootNode>::process_button_pressed"), root, key, 9)
        assert log == [
            "on_start_lan_broadcaster",
            "on_start_server_broker_handler",
            "finish",
        ], log
    assert seen == ["save", "stop"], seen
    return count


def run(path, stream, hole, cut, key, eof):
    gc.collect()
    m, rec, life = connect(path, key)
    saved, counts = files(m, path, rec)
    for t, data in enumerate(stream[:cut], 1):
        row = m.step_wire(data, None)
        assert row["tick"] == t + 2 and row["connected"] and row["id"] == 90
        assert [next(iter(e)) for e in row["remote"]] == [
            next(iter(e)) for e in frames(data)
        ]
        assert not m.rq(rec - 8) and not any(m.bufs.values())
    assert row["game"] == (4 if cut == 5 else 5) and not saved and not counts
    if eof:
        # The transport reads zero bytes. Let the guest produce Disconnected.
        recv = []
        host = m.host

        def adapter(u, name):
            if name == "recv":
                recv.append((u.reg_read(DI), u.reg_read(DX)))
                return 0
            if name == "write":
                fd = u.reg_read(DI)
                assert fd in (1, 2)
                msg = m.rd(u.reg_read(SI), u.reg_read(DX))
                assert len(msg) < 1024
                return len(msg)
            return host(u, name)

        m.host = adapter
        row = m.step_wire(b"", None)
        m.host = host
        assert row["tick"] == cut + 3 and row["game"] == 7 and recv == [(42, 2)], (
            row,
            recv,
        )
        assert not saved and not counts and LOST in row["events"]
    obstacle = m.manager("obstacle_manager")

    def snapshot():
        return state(m, life), pending(m, obstacle)

    verify_cut(hole, row["tick"], *snapshot())
    count = finish(m, path, rec, snapshot, eof)
    assert counts == [count]
    [blob] = saved
    lines = [json.loads(x) for x in unpack(blob).splitlines()]
    assert len(lines) == count
    print(
        "player",
        path.parent.name,
        "hole" if hole else "life",
        cut,
        key,
        "EOF" if eof else "button",
        count,
        len(blob),
        sha256(blob).hexdigest(),
    )
    return blob, lines


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", action="append", type=Path, required=True)
    args = p.parse_args()
    if not __debug__:
        p.error("assertions required")
    assert set(player_elf_machines(args.player).values()) == {62}
    for hole, due in ((False, 144), (True, 83)):
        stream = downstream(hole)
        cases = projections(due)
        ref = [
            guest(stream, hole, cut, "eof" if eof else "exit", key)
            for cut, key, eof in cases
        ]
        verify_projection(ref, hole, due)
        for lib in args.player:
            results = [run(lib, stream, hole, *case) for case in cases]
            verify_projection(results, hole, due)
            for case, actual, expected in zip(cases, results, ref, strict=True):
                assert actual == expected, ("file mismatch", hole, case)
            print("PASS", lib, "hole" if hole else "life", len(results), "saves")


if __name__ == "__main__":
    main()

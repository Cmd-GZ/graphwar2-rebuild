#!/usr/bin/env python3
"""Trace an owner's skin, face and hat when a soldier is removed and replaced in one tick.

Only the conflict case supplies a synthetic existing reader. Stop at panic entry.
"""

import gc
import struct
from hashlib import sha256
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE

from campaign_dispatch import calls
from legacy_room import RequestRoom, comparison_images
from linux_oracle import LinuxOracle, REF_DIR, SHA256, emu
from player_machine import DI, DX, IP, SI
from ring_join_timing import HELLO, HOST, V4, OriginalRoom, frame, frames
from team_choice import BOT


MAX = 2**64 - 1
SET = ("Skin", "Face", "Hat")
ADD = "GraphwarGameStateManager::add_soldier_to_player"


def sites(m):
    if isinstance(m, OriginalRoom):
        assert m.types[m.registry[15][1]][0] == "GraphwarGraphicsManager"
        assert [m.rq(slot) for slot in (0x9BA8F0, 0x9BA6D0, 0x9BA5A0)] == [
            0x91E260,
            0x9252F0,
            0x528070,
        ]
        return (
            m.managers[16],
            0x474A10,
            [
                (0x474D08, 0x474D0E),
                (0x474D47, 0x474D4D),
                (0x474E6C, 0x474E72),
                (0x474FAE, 0x474FB4),
            ],
            [0x468C70, 0x468B60, 0x468A50],
            0x528070,
            0x9252F0,
        )
    graphics = m.manager("graphics_manager")

    def resolve(owner):
        return m.pick("::" + (owner if m._legacy else owner.replace("::", ">::")))

    add = resolve(ADD)
    clone = m.pick("<alloc::string::String as core::clone::Clone>::clone")
    clones = [(pc, ret) for pc, ret, dst in calls(m, add) if dst == clone]
    assert len(clones) == 4, clones
    setters = [
        resolve(f"GraphwarGraphicsManager::set_{key.lower()}_graphics") for key in SET
    ]
    return (
        graphics,
        add,
        clones,
        setters,
        m.pick("__rustc::__rust_dealloc"),
        m.pick("core::cell::panic_already_borrowed"),
    )


def turn(m, i, data):
    accept = [(HOST, V4)] if i == 1 else []
    if isinstance(m, OriginalRoom):
        m.step(i, accept=accept, receive=[(HOST, data)])
    else:
        m.step_wire(i, accept, {HOST: data})
    assert not any(m.bufs.values())
    return m.writes[HOST]


def string(m, p):
    cap, buf, length = struct.unpack("<3Q", m.rd(p, 24))
    assert 0 < length <= cap <= 48
    return buf, m.rd(buf, length)


def lookup(m, graphics, index, entity):
    (slot,) = [
        p
        for p in LinuxOracle.buckets(m, graphics + 24 + index * 48, 32)
        if m.u32(p) == entity
    ]
    return string(m, slot + 8)


class Busy(Exception):
    pass


def run(path, old, bot, conflict):
    m = (
        OriginalRoom(78901, first=77)
        if path is None
        else RequestRoom(path, 78901, first=77)
    )
    g, add, calls_, setters, free, panic = sites(m)
    pid = 93 if bot else 90
    text = (b"bot_hatless" if bot else b"plain_blue", b"face_sample", b"hat_sample")
    style = b"".join(
        frame(k + "GraphicsRequest", entity_id=pid, graphics_str=t.decode())
        for k, t in zip(SET, text)
    )
    first = frame("NewPlayerRequest", connection_id=89)
    wire = [turn(m, i, msg) for i, msg in enumerate((HELLO, first, BOT, style), 1)]
    assert frames(wire[1])[0]["PlayerInfo"] == dict(player_id=90, connection_id=89)
    assert frames(wire[2])[-1]["BotAdded"] == dict(
        player_id=93, connection_id=89, level=3
    )
    sources = [lookup(m, g, i, pid) for i in range(3)]
    assert [v for p, v in sources] == list(text)
    assert m.rq(g - 8) == 0
    base = int(conflict)
    if conflict:
        m.wr(g - 8, struct.pack("<Q", base))
    trace, copies, offsets = [], [], []

    # Watch the two skin copies made by add_soldier_to_player and each
    # face/hat copy. The setters also clone into separate notifications.
    def note(what):
        trace.append((what, m.rq(g - 8)))
        offsets.append(f"{m.uc.reg_read(IP):x}")

    # The owner table, the first copy and the value moved into the
    # soldier table have different buffers, even with equal contents.
    def read_prefix(u, access, addr, size, value, _):
        if trace[-1][0] == "Hat":
            assert addr == copies[0][0] and size == 4
            assert m.rd(addr, 4) == text[0][:4]
            note("prefix")

    def entry(u, pc, _, kind):
        d, s, x = [u.reg_read(r) for r in (DI, SI, DX)]
        if kind == "add":
            assert d == m.gsm and s & 0xFFFFFFFF == pid
            note("add")
        elif kind == "panic":
            f, n, line, col = struct.unpack("<QQII", m.rd(d, 24))
            assert (
                conflict
                and n < 100
                and m.rd(f, n).endswith(b"src/graphwar_game_state_manager.rs")
            )
            if path is None:
                assert (line, col) == (518, 34)
            note("panic")
            print("conflict", (line, col))
            raise Busy()
        elif kind == "clone":
            a = string(m, s)
            i = len(copies)
            if i == 1:
                assert a == copies[0]
            else:
                assert a == sources[i - 1 if i else 0]
            note(f"copy{i}")
            dest.append(d)
        elif kind == "end":
            p, data = string(m, dest.pop(0))
            assert data == text[max(0, len(copies) - 1)]
            assert p not in [q for q, _ in sources + copies]
            copies.append((p, data))
            if len(copies) == 1:
                m.uc.hook_add(UC_HOOK_MEM_READ, read_prefix, begin=p, end=p + 3)
        elif kind == "free":
            if copies and d == copies[0][0]:
                assert (s, x) == (len(text[0]), 1)
                note("free")
        else:
            assert kind in SET
            assert d == g and s & 0xFFFFFFFF == 96
            assert string(m, x) == copies[SET.index(kind) + 1]
            note(kind)

    dest = []

    def hook(pc, kind):
        m.uc.hook_add(UC_HOOK_CODE, entry, kind, begin=pc, end=pc)

    hook(add, "add")
    hook(free, "free")
    hook(panic, "panic")
    for pc, ret in calls_:
        hook(pc, "clone")
        hook(ret, "end")
    for target, name in zip(setters, SET):
        hook(target, name)

    def write(u, access, addr, size, value, _):
        assert addr == g - 8 and size == 8
        if trace and trace[-1][0] not in ("free", "add"):
            if value & MAX == MAX:
                note("lock")

    m.uc.hook_add(UC_HOOK_MEM_WRITE, write, begin=g - 8, end=g - 1)
    m.uc.ctl_flush_tb()
    msg = frame("RemoveSoldierRequest", player_id=pid) + frame(
        "AddSoldierRequest", player_id=pid
    )
    try:
        wire.append(turn(m, 5, msg))
    except Busy:
        assert conflict
    else:
        assert not conflict
    print(
        "bot" if bot else "human",
        "reader" if conflict else "normal",
        " ".join(
            f"{pc}:{kind}@{v if v != MAX else -1}"
            for (kind, v), pc in zip(trace, offsets)
        ),
    )
    assert not dest and m.rq(g - 8) == base
    want = [("add", base), ("copy0", base + 1)]
    # In the old implementation the second copy requires the mutable
    # borrow, so the conflict prevents it from being made.
    if not old:
        want.append(("copy1", base))
    if conflict:
        want.append(("panic", 1))
    else:
        want.append(("lock", 0))
        if old:
            want.append(("copy1", MAX))
        want.extend(
            [
                ("Skin", MAX),
                ("copy2", 1),
                ("lock", 0),
                ("Face", MAX),
                ("copy3", 1),
                ("lock", 0),
                ("Hat", MAX),
                ("prefix", 0),
                ("free", 0),
            ]
        )
        assert [lookup(m, g, i, 96) for i in range(3)] == copies[1:]
        output = frames(wire[-1])
        assert [next(iter(ev)) for ev in output] == [
            "EntityRemoved",
            "SoldierInfo",
            "TeamInfo",
            "SkinGraphicsInfo",
            "FaceGraphicsInfo",
            "HatGraphicsInfo",
            "EntityEffectInfo",
            "RemoveTeam",
        ]
        assert output[0]["EntityRemoved"] == output[-1]["RemoveTeam"]
        assert output[0]["EntityRemoved"]["entity_id"] in (pid + 1, pid + 2)
        for i, category in enumerate(SET):
            assert output[3 + i][category + "GraphicsInfo"] == dict(
                entity_id=96, graphics_str=text[i].decode()
            )
        assert output[1]["SoldierInfo"] == dict(soldier_id=96, player_id=pid)
        assert output[-2]["EntityEffectInfo"] == dict(
            entity_id=96, effect_type="AshEffect" if bot else "DeathEffect"
        )
    assert trace == want, (trace, want)
    return wire


def main():
    args = comparison_images(__doc__)
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    assert sha256(Path(emu.SO).read_bytes()).hexdigest() == SHA256
    for bot in (True, False):
        for conflict in (False, True):
            expected = run(None, False, bot, conflict)
            for image, old in args.items():
                assert run(image, old, bot, conflict) == expected
                gc.collect()
    print("PASS", len(args), "players, 4 cases per image")


if __name__ == "__main__":
    main()

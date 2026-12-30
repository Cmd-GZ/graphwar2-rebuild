#!/usr/bin/env python3
"""Select the Level 12 recording and recover plausible draw words before firing.

No historical seed or unconstrained generator state is inferred. The source floats
are bracketed on the draw grid and passed through the original event codec.
"""

import gzip
import itertools
import json
import math
import struct
from struct import pack

from event_codec_oracle import replay
from prefire_positions import encode, pc, transfer
from recording_corpus import Native
from replay_function_oracle import HIGH, Event
from replay_hole_census import snapshot
from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from unicorn import UC_HOOK_CODE, x86_const as x86

D = 1 << 53


def radius_sites(room, path):
    """Refuse other instruction layouts before installing the extraction hook."""
    if not __debug__:
        raise ValueError("requires assertions")
    base = (
        room.pick("::GraphwarLevelManager>::setup_level_12::{closure#0}")
        if path
        else 0x4A5E80
    )
    end = min(a for a, _ in room.symbols if a > base) if path else 0x4A6020
    dis = Cs(CS_ARCH_X86, CS_MODE_64)
    dis.detail = True
    code = list(dis.disasm(room.rd(base, end - base), base))
    ops = [i.mnemonic + " " + i.op_str for i in code]
    [k] = [j for j, op in enumerate(ops) if op == "shr rbx, 0xb"]
    assert ops[k + 1] == "cvtsi2sd xmm0, rbx"
    for op, name, value in zip(
        code[k + 2 : k + 5],
        ("mulsd", "mulsd", "addsd"),
        (2.0**-53, 5.0, 3.0),
        strict=True,
    ):
        assert op.mnemonic == name and op.op_str.startswith("xmm0, qword ptr [rip ")
        assert room.rd(op.address + op.size + op.disp, 8) == pack("<d", value)
    assert ops[k + 5 : k + 10] == [
        "mov qword ptr [r14 + 0x10], 0xffffffffffffffff",
        "lea rdi, [r14 + 0x18]",
        "xorps xmm1, xmm1",
        "movaps xmmword ptr [rsp + 0x10], xmm1",
        "lea rsi, [rsp + 0x10]",
    ]
    site, call = code[k].address, code[k + 10]
    assert call.mnemonic == "call"
    if path:
        assert call.op_str.startswith("qword ptr [rip ")
        assert room.rq(call.address + call.size + call.disp) == room.pick(
            "::GraphwarObstacleManager>::add_obstacle"
        )
    else:
        assert (site, call.address, call.op_str) == (0x4A5F20, 0x4A5F5A, "0x3f17a0")
    return site, call.address


def radius_word(room, path, word):
    """Use a test u64 only after the RNG has advanced. Return intercepted words."""
    if type(word) is not int or not 0 <= word < 1 << 64:
        raise ValueError("expected a raw u64")
    site, call = radius_sites(room, path)
    seen = []

    def draw(u, pc, *_):
        seen.append(u.reg_read(x86.UC_X86_REG_RBX))
        u.reg_write(x86.UC_X86_REG_RBX, word)

    def circle(u, pc, *_):
        assert seen and room.rd(u.reg_read(x86.UC_X86_REG_RSI), 16) == bytes(16)
        radius = (word >> 11) * 2.0**-53 * 5.0 + 3.0
        assert u.reg_read(x86.UC_X86_REG_XMM0).to_bytes(16, "little")[:8] == pack(
            "<d", radius
        )

    for addr, callback in ((site, draw), (call, circle)):
        room.uc.hook_add(UC_HOOK_CODE, callback, begin=addr, end=addr)
    room.uc.ctl_flush_tb()
    return seen


def circle(value):
    return (value["pos_x"], value["pos_y"], value["radius"])


def candidates(value, kind):
    k = (
        round((value - 3) / 5 * D)
        if kind == "r"
        else round(((value + 14) / 28 if kind == "y" else (abs(value) - 1) / 23) * D)
    )
    for q in range(max(0, k - 128), min(D, k + 129)):
        u = q / D
        yield (
            q,
            u * 5 + 3
            if kind == "r"
            else (u + u) * 14 - 14
            if kind == "y"
            else math.copysign(u * 23 + 1, value),
        )


def prefix(path, b, rs):
    pre = rs[:b]
    assert (
        len(pre) == 82
        and pre[-1][1] == "FunctionInfo"
        and pre[-1][2]["corrected_function"] is None
    )
    assert pre[-2][2] == pre[-1][2] and pre[-1][0] - pre[-2][0] == 21
    assert not any(n in ("DestroyObstacle", "FunctionFire") for _, n, _ in pre)
    soldier = pre[-1][2]["owner_id"]
    (target,) = {v["target_id"] for _, n, v in pre if n == "TargetInfo"}
    (owner,) = {v["player_id"] for _, n, v in pre if n == "PlayerInfo"}
    soldiers = {
        v["soldier_id"]
        for _, n, v in pre
        if n == "SoldierInfo" and v["player_id"] == owner
    }
    removed = {v["entity_id"] for _, n, v in pre if n == "EntityRemoved"}
    assert soldiers - removed == {soldier} and len(soldiers) == 2
    assert [i for i, (_, n, _) in enumerate(pre) if n == "PosInfo"] == [
        29,
        30,
        31,
        32,
        33,
        34,
        48,
        49,
    ]
    assert [
        i for i, (_, n, _) in enumerate(pre) if n in ("AddObstacle", "ClearObstacles")
    ] == [27, 28]
    assert [pre[i][2] for i in (33, 34)] == [pre[i][2] for i in (48, 49)]
    for n, field, mode in [
        ("TurnModeInfo", "turn_mode", "SequentialTurns"),
        ("TimeModeInfo", "time_mode", "TimerInf"),
        ("FunctionModeInfo", "function_mode", "NormalFunction"),
        ("TurnLimitInfo", "turn_limit", 5),
        ("AxisModeInfo", "axis_mode", "OnlyMain"),
    ]:
        assert next(v[field] for _, k, v in reversed(pre) if k == n) == mode
    wire = Native()
    raw = list(itertools.islice(replay(path), b))
    assert raw[33:35] == raw[48:50]
    x, y, r = circle(pre[28][2])
    assert x == y == 0
    good = []
    for q, rad in candidates(r, "r"):
        ev = Event()
        ev[0] = HIGH + 40
        struct.pack_into("<ddd", ev, 8, 0.0, 0.0, rad)
        dec = wire.client.decode_event(encode(wire, ev), 40)
        if encode(wire, dec) == raw[28]:
            good.append((q, rad))
    assert len(good) == 2 and all(rad == r for q, rad in good)
    words = [min(good)[0] << 11]
    poss = [len(good)]
    moved = []
    for i in range(29, 35):
        event = pre[i][2]
        who = event["entity_id"]
        assert who == (soldier if i % 2 else target)
        x, y, rr = circle(event)
        assert (x < 0) == (who == soldier) and rr == 0.5
        xy = []
        for axis, obs in enumerate((x, y)):
            ((sent, num),) = wire.preimages(obs, bool(axis), check_position=True)
            choices = [q for q, val in candidates(obs, "xy"[axis]) if val == sent]
            assert len(choices) == num
            if sent != obs:
                moved.append((i, "xy"[axis], int((sent - obs) / math.ulp(obs))))
            words.append(min(choices) << 11)
            poss.append(num)
            xy.append(sent)
        _, _, saved = transfer(wire, who, tuple(map(pc.as_u64, xy)))
        assert saved == raw[i]
    assert moved == [(31, "y", 1)]
    assert len(words) == 13 and math.prod(poss) == 4
    assert poss == [2] + [1] * 8 + [2] + [1] * 3
    return {90: owner, 92: soldier, 93: target}, words


def choose(root):
    selected = []
    files = snapshot(root)
    assert len(files) == 401
    for path in files:
        title = None
        rs = []
        with gzip.open(path) as fp:
            for raw in fp:
                row = json.loads(raw)
                [(kind, value)] = row["event"].items()
                rs.append((row["tick"], kind, value))
                if kind == "GameNameInfo":
                    title = value["game_name"]
                if kind == "FunctionFire":
                    if title == "Level 12":
                        selected.append((path, rs))
                    break
    [(path, rows)] = selected
    mapping, words = prefix(path, len(rows) - 1, rows)
    assert rows[-1][0] == rows[-2][0] == 1155
    sid = mapping[92]
    assert rows[-1][2]["soldier_id"] == sid
    # Edits and the second submission are additional user inputs.
    entries = []
    with gzip.open(path) as fp:
        for raw in itertools.islice(fp, len(rows), None):
            row = json.loads(raw)
            [(kind, value)] = row["event"].items()
            if kind == "FunctionInfo" and value["corrected_function"] is None:
                assert value["owner_id"] == sid
                entries.append((row["tick"], value["function"]))
            if kind == "FunctionFire":
                assert row["tick"] == 1541 and value["soldier_id"] == sid
                break
        else:
            raise AssertionError("second submission absent")
    assert [t for t, _ in entries] == [1519, 1531, 1541]
    assert entries[1][1] == entries[2][1]
    shots = {1155: rows[-2][2]["function"], 1541: entries[-1][1]}
    return path.read_bytes(), mapping, (words, shots, dict(entries[:-1]))

"""Compare upstream lobby request lifetimes in the Linux original and player ELF."""

import argparse
import json
import re
import struct
from hashlib import sha256
from pathlib import Path

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from game_client_oracle import HIGH
from player_machine import DI, IP, SI, SP
from result_authority import CLIENTS, GUEST, LEADER, V6, frames
from result_authority_player import TCP, BuiltRoom, OriginalRoom, subscriber_maps
from server_connection_oracle import frame
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

KNOWN = "e482f90071eaaa1c0d20df3eca3edf42839a1f59e97c3f853020d99b8ad45d77"
OWNER = {32, 34, 50, 52, 54, 59, 66}
HELLO = frame("NewConnectionRequest", major_version="2.0", minor_version="60")


def repeated():
    yield [(LEADER, "127.0.0.1")], {}
    yield [], {LEADER: HELLO}
    yield [], {LEADER: frame("TickRequest") * 2}
    yield [], {LEADER: frame("NewPlayerRequest", connection_id=89)}
    yield [], {LEADER: frame("NewBotRequest", connection_id=89, level=3)}


def solo():
    yield [(LEADER, "127.0.0.1")], {LEADER: HELLO}
    yield [], {LEADER: frame("NewPlayerRequest", connection_id=89)}
    for part in ("Skin", "Face", "Hat"):
        yield [], {LEADER: frame(part + "GraphicsRequest", entity_id=90, graphics_str="aaa")}
    yield [], {LEADER: frame("NameRequest", entity_id=90, name="Alice")}
    for rank in (111, None):
        yield [], {LEADER: frame("RankRequest", entity_id=90, rank=rank)}
    yield [], {LEADER: frame("GameNameRequest", game_name="éüñαβγ中文字🚀🎯✨XY")}
    for locked in (True, False):
        yield [], {LEADER: frame("LockRequest", lock=locked)}
    for key in ("Axis", "Function", "Time", "Turn"):
        yield [], {LEADER: frame(key + "ModeChangeRequest")}
    for key in ("AddSoldier", "ChangeTeam", "RemoveSoldier"):
        yield [], {LEADER: frame(key + "Request", player_id=90)}
    yield [], {LEADER: frame("FunctionFireRequest", player_id=90)}
    yield [], {LEADER: frame("FunctionUpdateRequest", player_id=90, function="x")}
    yield [], {LEADER: frame("FunctionsCalculated")}
    yield [], {LEADER: frame("GameStartRequest")}
    yield [], {LEADER: frame("RemovePlayerRequest", player_id=90)}


def duo():
    yield [(LEADER, "127.0.0.1"), (GUEST, V6)], {fd: HELLO for fd in CLIENTS}
    yield [], {fd: frame("NewPlayerRequest", connection_id=fd + 81) for fd in CLIENTS}
    reject = []
    for target in (94, 999):
        reject.extend(
            [
                frame("FunctionUpdateRequest", player_id=target, function="0"),
                frame("FunctionFireRequest", player_id=target),
                frame("NameRequest", entity_id=target, name="Bob"),
                frame("RankRequest", entity_id=target, rank=333),
            ]
        )
        for part in ("Skin", "Face", "Hat"):
            reject.append(frame(part + "GraphicsRequest", entity_id=target, graphics_str="xyz"))
    reject.extend(frame(k + "ModeChangeRequest") for k in ("Function", "Time", "Axis", "Turn"))
    reject.append(frame("GameStartRequest"))
    yield [], {GUEST: b"".join(reject)}
    yield [], {LEADER: frame("GameStartRequest")}
    yield [], {}
    yield [], {LEADER: frame("FunctionUpdateRequest", player_id=94, function="0")}
    yield [], {}
    yield [], {LEADER: frame("FunctionFireRequest", player_id=94)}
    yield [], {}
    yield [], {LEADER: frame("FunctionsCalculated")}
    yield [], {GUEST: frame("FunctionsCalculated")}


class Room(BuiltRoom):
    def host(self, u, name):
        if name in ("shutdown", "close"):
            assert u.reg_read(DI) == LEADER
            return 0
        return super().host(u, name)


class Trace:
    def __init__(self, m, names):
        self.m = m
        self.active = False
        self.cases = []
        self.addr = {}
        built = isinstance(m, Room)
        for i, name in enumerate(names, 1):
            if i == 3:
                continue  # server transport is the caller
            key = name.removeprefix("Graphwar")
            slug = re.sub(r"(?<!^)([A-Z])", r"_\1", key).lower()
            ptr = m.manager(slug) if built else m.managers[i]
            self.addr[key.removesuffix("Manager")] = ptr - 24
        (self.tick_name,) = [key for key, addr in self.addr.items() if addr == m.tick - 24]
        self.addr["Queue"] = m.queue
        self.addr["Modules"] = m.rq(m.modules) if built else m.modules
        if built:
            entry = m.pick(f"::GraphwarRemoteEventHandler>::handle_client_remote_event::<{TCP}>")
            caller = m.pick("::GraphwarServerConnectionHandler>::tick")
            end = min(p for p, _ in m.symbols if p > caller)
            insns = Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(m.rd(caller, end - caller), caller)
            exits = [pc + sz for pc, sz, op, arg in insns if op == "call" and arg == hex(entry)]
            assert len(exits) == 2
            pc = m.one("std::io::stdio::_print")
            m.hooks[pc] = self.printer
            m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=pc, end=pc)
        else:
            entry, exits = 0x3DEE00, [0x45B485, 0x45B502]
            m.hook(0x906630, self.printer)
            (clock,) = (a for a, k in m.imports.items() if k.split("@")[0] == "clock_gettime")
            del m.imports[clock]
            m.hook(clock, self.clock)
        # Callers' return addresses also cover tail jumps (e.g. the player game name).
        for pc in [entry, *exits]:
            m.uc.hook_add(UC_HOOK_CODE, self.gate, user_data=pc == entry, begin=pc, end=pc)
        for k, addr in self.addr.items():
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.write, user_data=k, begin=addr, end=addr + 23)
        send = m.pick(f"::GraphwarStreamBuffer>::write_event::<{TCP}>") if built else 0x3D89E0
        m.uc.hook_add(UC_HOOK_CODE, self.reply, begin=send, end=send)
        m.uc.ctl_flush_tb()

    def reply(self, u, pc, *_):
        if self.active and self.tag == 1:
            assert self.m.rq(u.reg_read(SI)) == HIGH + 2
            state = self.state()
            clock = self.m.tick - 24
            assert self.m.rq(clock + 16) == state["Modules"][2] == 0
            assert self.m.u32(u.reg_read(SI) + 8) == 3
            self.ops.append([hex(pc), "Reply", "clock_strong", self.m.rq(clock)])

    def clock(self, u):
        self.m.wr(u.reg_read(SI), struct.pack("<QQ", 1767225600, 123000000))
        return 0

    def printer(self, u):
        assert self.active
        rc, _, borrow = self.state()["Player"]
        assert borrow == 0
        self.ops.append([hex(u.reg_read(IP)), "Print", "player_strong", rc])
        return 0

    def state(self):
        return {k: struct.unpack("<QQq", self.m.rd(a, 24)) for k, a in self.addr.items()}

    def gate(self, u, pc, size, enter):
        assert enter != self.active
        self.active = enter
        if enter:
            self.before = self.state()
            self.cid = u.reg_read(DI)
            self.tag = self.m.rq(u.reg_read(SI)) - HIGH
            self.ops = []
            self.stack = u.reg_read(SP)
            self.ret = self.m.rq(self.stack)
        else:
            assert (self.ret, self.stack + 8) == (pc, u.reg_read(SP))
            assert self.before == self.state()
            self.cases.append(dict(tag=self.tag, cid=self.cid, ops=self.ops))

    def write(self, u, kind, a, size, new, name):
        if not self.active:
            return
        delta = (new - self.m.rq(a) + HIGH) % (HIGH * 2) - HIGH
        off = a - self.addr[name]
        assert size == 8 and off in (0, 8, 16)
        field = {0: "rc", 8: "weak", 16: "borrow"}[off]
        self.ops.append([hex(u.reg_read(IP)), name, field, delta])

    def step(self, now, accept, up):
        m = self.m
        start = len(self.cases)
        if isinstance(m, Room):
            events = m.step_wire(now, accept, up)
        else:
            events = m.step(now, accept=accept, receive=up.items())["stream"]
        assert not self.active
        rows = self.cases[start:]
        assert len(rows) == sum(len(frames(data)) for data in up.values())
        return events, m.writes.copy(), m.waiting(), rows


def normalized(row):
    # Ignore stores which leave the same value.
    return [tuple(e[1:]) for e in row["ops"] if e[-1]]


def check_split_remove(ref, actual, machine):
    """Require the separate owner and leader reads seen in some release builds."""
    assert ref["tag"] == actual["tag"] == 12
    a, b = ref["ops"], actual["ops"]
    assert [row[0] for row in a[-8:-5]] == ["0x4755e8", "0x4756ad", "0x47575a"]
    assert [row[1:] for row in a[-8:-5]] == [["Player", "borrow", d] for d in (1, 0, -1)]
    assert [row[1:] for row in a[-5:]] == [
        ["Queue", "borrow", -1],
        ["Queue", "borrow", 1],
        ["Player", "rc", -1],
        ["GameState", "borrow", 1],
        ["GameState", "rc", -1],
    ]
    assert [row[1:] for row in b] == (
        [row[1:] for row in a[:-8]]
        + [["Player", "borrow", d] for d in (1, -1, 1, -1)]
        + [row[1:] for row in a[-5:]]
    )
    # No intervening call, queue access or successful-path branch between
    # returning the first borrow and taking the second.
    begin, end = int(b[-8][0], 16), int(b[-7][0], 16)
    assert 0 < end - begin <= 32
    ops = list(Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(machine.rd(begin, end - begin), begin))
    assert ops[-1][0] + ops[-1][1] == end
    assert ops[0][2] in {"mov", "dec"} and "+ 0x10]" in ops[0][3]
    for _, _, op, args in ops[1:]:
        assert op in {"mov", "cmp", "test", "lea", "jle", "jae"}, (op, args)
        if op.startswith("j"):
            assert int(args, 16) > end
        elif op == "mov":
            assert "[" not in args.split(",")[0]


def audit(path, flow, expect_old, expect_split=False):
    orig, built = OriginalRoom(78901), Room(path, 78901)
    assert subscriber_maps(orig) == subscriber_maps(built)
    names = [orig.types[a][0] for _, a, _, _ in orig.registry]
    a, b = Trace(orig, names), Trace(built, names)
    rows = []
    differs = printed = events = packets = wire = ticks = 0
    for now, (accept, up) in enumerate(flow(), 1):
        ev, data, waiting, lhs = a.step(now, accept, up)
        ev2, data2, waiting2, rhs = b.step(now, accept, up)
        assert (ev, data, waiting) == (ev2, data2, waiting2), (flow.__name__, now)
        if flow is repeated and now == 3:
            assert data[LEADER] == frame("TickReply", current_tick=3) * 2
        if flow is duo and now >= 8:
            assert waiting == ([89, 90] if now < 10 else [90] if now == 10 else [])
        events += len(ev)
        packets += sum(len(frames(v)) for v in data.values())
        wire += sum(map(len, data.values()))
        for ref, actual in zip(lhs, rhs, strict=True):
            assert (ref["tag"], ref["cid"]) == (actual["tag"], actual["cid"])
            lx, rx = normalized(ref), normalized(actual)
            if ref["tag"] in OWNER:
                assert lx[-1] == ("Player", "rc", -1)
            if ("Print", "player_strong", 2) in lx:
                printed += 1
            if ref["tag"] == 1:
                ticks += 1
                i = lx.index(("Reply", "clock_strong", 3))
                assert lx[i + 1] == (a.tick_name, "rc", -1)
                if expect_old:
                    assert rx == lx[:i] + [lx[i + 1], ("Reply", "clock_strong", 2)] + lx[i + 2 :]
                    differs += 1
                else:
                    assert lx == rx, (lx, rx)
            elif expect_split and flow is solo and now == 23:
                assert not expect_old and lx != rx
                check_split_remove(ref, actual, built)
                differs += 1
            elif lx != rx:
                assert expect_old and ref["tag"] in OWNER, (now, ref["tag"], lx, rx)
                i = rx.index(("Player", "rc", -1))
                assert rx[i - 1] == ("Player", "borrow", 1)
                # Only the order of the decrement and the count at print can differ.
                adjusted = rx[:i] + rx[i + 1 :] + [rx[i]]
                adjusted = [
                    ("Print", "player_strong", 2) if op == ("Print", "player_strong", 1) else op
                    for op in adjusted
                ]
                assert adjusted == lx
                differs += 1
            rows.append(
                dict(
                    tick=now,
                    conn=ref["cid"],
                    tag=ref["tag"],
                    equal=lx == rx,
                    original=ref["ops"],
                    player=actual["ops"],
                )
            )
    assert printed == (7 if flow is duo else 0)
    assert ticks == (2 if flow is repeated else 0)
    expected = {duo: 9, solo: 8, repeated: 2}[flow] if expect_old else int(expect_split and flow is solo)
    assert differs == expected
    print(
        flow.__name__,
        "dispatch",
        len(rows),
        "differences",
        differs,
        "print",
        printed,
        "events",
        events,
        "frames",
        packets,
        "bytes",
        wire,
    )
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, required=True)
    parser.add_argument("--previous", type=Path, help="50b5cc82 Linux player as a negative control")
    parser.add_argument("--trace", action="store_true")
    parser.add_argument(
        "--expect-split-remove", action="store_true",
        help="Require exactly one split owner/leader borrow in the player's solo removal",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O to retain oracle assertions")
    if args.previous:
        assert sha256(args.previous.read_bytes()).hexdigest() == KNOWN
    for binary, previous in ((args.previous, True), (args.player, False)):
        if binary:
            for flow in (repeated, solo, duo):
                rows = audit(binary, flow, previous, args.expect_split_remove and not previous)
                if args.trace:
                    print(json.dumps(rows, separators=(",", ":")))


if __name__ == "__main__":
    main()

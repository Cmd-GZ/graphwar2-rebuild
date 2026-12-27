#!/usr/bin/env python3
"""Bound C-27 in two Linux room ELFs, then test departure during a -skip vote.

Both missing-team controls are artificial. The vote rooms instead receive
ordinary frames or EOF through two memory streams with deterministic entropy.
"""

import argparse
from collections import Counter
import gc
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack

if not __debug__:
    raise SystemExit("turn_missing_team needs assertions. Run without -O or -OO.")

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.x86_const import UC_X86_REG_RAX as AX, UC_X86_REG_RSP as SP

from id_maker_oracle import LINUX
from linux_oracle import LinuxOracle, REF_DIR, SHA256, emu
from player_machine import DI, SI, IP
from result_authority_player import BuiltRoom, OriginalRoom, TCP, subscriber_maps
from server_connection_oracle import HIGH, V4, V6, frame
from turn_lifetime_oracle import read_roster
from turn_shuffle import observe_shuffle

HELLO = frame("NewConnectionRequest", major_version="2.0", minor_version="60")
BOOT = (
    {8: HELLO, 9: HELLO},
    {8: frame("NewPlayerRequest", connection_id=89)},
    {9: frame("NewPlayerRequest", connection_id=90)},
)
GO = frame("GameStartRequest")
HOME = frame("ChatMessageRequest", entity_id=89, message="-skip")
GUEST = frame("ChatMessageRequest", entity_id=90, message="-skip")
LEAVE = frame("ConnectionRemoved", connection_id=90, reason=None)
SCRIPTS = {
    "stay": [{8: HOME, 9: GUEST}],
    "vote-and-leave": [{8: HOME, 9: GUEST + LEAVE}],
    "voted": [{9: GUEST}, {8: HOME, 9: LEAVE}],
    "voted-eof": [{9: GUEST}, {8: HOME, 9: None}],
    "no-vote": [{8: HOME, 9: LEAVE}],
    "no-vote-eof": [{8: HOME, 9: None}],
}


class Limit(Exception):
    """Stop inside the eleventh locked get_team call; never resume this VM."""


class Candidate(BuiltRoom):
    def host(self, u, name):
        if name in ("close", "shutdown"):
            fd = u.reg_read(DI) & 0xFFFFFFFF
            assert fd == 9
            if name == "shutdown":
                assert u.reg_read(SI) & 0xFFFFFFFF == 2
                self.shutdowns.append(fd)
            else:
                self.closed.append(fd)
            return 0
        if name == "recv" and self.bufs.get(u.reg_read(DI), b"") is None:
            assert u.reg_read(DI) == 9
            return 0
        return super().host(u, name)


def vector(m, offset):
    p, n = unpack("<QQ", m.rd(m.gsm + offset + 8, 16))
    assert n <= 10
    return tuple(m.u32(p + 4 * i) for i in range(n))


class Room:
    def __init__(self, path, key):
        self.ref = path is None
        m = self.m = (
            OriginalRoom(78901, first=key)
            if self.ref
            else Candidate(path, 78901, first=key)
        )
        if not self.ref:
            m.calls, m.closed, m.shutdowns = [], [], []
            for i, name in (
                (4, "player_manager"),
                (5, "soldier_manager"),
                (10, "team_manager"),
                (13, "turn_manager"),
            ):
                m.managers[i] = m.manager(name)
        self.turn = m.rq(m.managers[13] + 24)
        self.ident = LINUX if self.ref else m.ident
        self.omitted = None
        self.pending = None
        self.clear()
        self.hook(0x3C2120, "::GraphwarTeamManager>::get_team", self.query)
        self.hook(
            0x473D00,
            "::GraphwarGameStateManager>::handle_chat_message",
            self.boundary,
            "vote",
        )
        self.hook(
            0x474490,
            "::GraphwarGameStateManager>::setup_and_start_game",
            self.boundary,
            "setup",
        )
        self.hook(
            0x46F690, "::GraphwarGameStateManager>::start_game", self.boundary, "start"
        )
        observe_shuffle(m, self.ref, self.shuffle)
        self.hook(0x463DA0, "::GraphwarTurnManager>::next_turn", self.advance)
        self.hook(0x3D3530, "::GraphwarEventQueue>::add_event", self.enqueue)
        if self.ref:
            self.hook(0x46FB2D, None, self.loop)
            self.hook(0x46FB20, None, self.retry)
            self.hook(0x46FBC0, None, self.side, 0)
            self.hook(0x46FCE4, None, self.side, 1)
            self.hook(0x474797, None, self.gate)
            self.hook(0x473E22, None, self.vote_start)
        else:
            method = "::GraphwarSoldierManager>::handle_entity_removed_event"
            removal = [pc for pc, name in m.symbols if name.endswith((method, method + "::{closure#0}>"))]
            self.owners = [range(start, min(pc for pc, _ in m.symbols if pc > start)) for start in removal]
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.commit, begin=m.queue + 16, end=m.queue + 16)
            self.hook(
                0,
                f"::GraphwarRemoteEventHandler>::handle_client_remote_event::<{TCP}>",
                self.dispatch,
            )
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.resize, begin=m.queue + 48, end=m.queue + 48)
        m.uc.ctl_flush_tb()

    def clear(self):
        m = self.m
        for seq in (m.calls, m.closed, m.shutdowns):
            seq.clear()
        self.sites, self.holes, self.lookups, self.before, self.rounds = (
            [],
            [],
            [],
            [],
            [],
        )
        self.popped = 0
        self.returns, self.retry_sizes, self.checks, self.vote_setup = [], [], [], 0

    def method(self, addr, name):
        return addr if self.ref else self.m.pick(name)

    def hook(self, addr, name, callback, label=None):
        pc = self.method(addr, name)
        self.m.uc.hook_add(UC_HOOK_CODE, callback, label, begin=pc, end=pc)

    def pairs(self, index):
        m = self.m
        table = m.managers[index] + 24
        if index == 10:
            return [
                (m.u32(p), m.rd(p + 4, 1)[0])
                for p in LinuxOracle.buckets(m, m.rq(table) + 24, 8)
            ]
        return [(m.u32(p), m.u32(p + 4)) for p in LinuxOracle.buckets(m, table, 8)]

    def missing(self):
        return tuple(sorted(dict(self.pairs(4)).keys() - dict(self.pairs(10)).keys()))

    def verify(self):
        assert self.missing() == (() if self.omitted is None else (self.omitted,))

    def interrupted(self, network):
        # No nested guest work: the handler still owns the turn lock. Read
        # only the live event fields, not pointers or inactive enum bytes.
        m = self.m
        cap, buf, head, n = unpack("<4Q", m.rd(m.queue + 24, 32))
        assert n == (38 if network else 11) and n <= cap and head < cap
        assert m.rq(m.queue + 72) == 0
        tags = tuple(m.rq(buf + 72 * ((head + i) % cap)) - HIGH for i in range(n))
        assert self.popped == (2 if network else 0)
        if network:
            assert m.calls == [[89, 31]] and not any(m.bufs.values())
            prefix = [(tag - HIGH, value) for tag, value in
                      (unpack("<QI", raw[:12]) for raw in m.delivered)]
            assert prefix == [(25, 91), (0, 4)]
            remove = frame("RemoveTeam", entity_id=91)
            assert m.writes == {8: remove, 9: remove}
        else:
            assert not m.calls and not m.writes
        return tags

    def query(self, u, *_):
        if self.m.u32(self.turn + 16):
            assert u.reg_read(DI) == self.m.managers[10]
            assert self.m.u32(self.turn + 16) == 1
            assert self.m.rq(self.m.managers[10] - 8) == 1
            self.verify()
            self.lookups.append(
                (u.reg_read(SI) & 0xFFFFFFFF, read_roster(self.m, self.turn)["order"])
            )
            if len(self.lookups) >= 11:
                raise Limit

    def loop(self, u, *_):
        n = u.reg_read(AX)
        assert 1 <= n <= 2
        p = self.m.rq(u.reg_read(SP) + 0x50)
        assert self.m.u32(self.turn + 16) == 1
        self.rounds.append(unpack(f"<{n}I", self.m.rd(p, 4 * n)))
        assert len(self.rounds) <= 5

    def side(self, u, pc, size, side):
        assert self.m.u32(self.turn + 16) == 1
        pid = self.lookups[len(self.returns)][0]
        team = u.reg_read(AX) & 255
        assert team == dict(self.pairs(10)).get(pid, 2)
        self.returns.append((side, team))

    def retry(self, u, *_):
        assert self.m.u32(self.turn + 16) == 1
        self.retry_sizes.append(self.m.rq(u.reg_read(SP)))

    def gate(self, u, *_):
        assert u.reg_read(AX) == self.m.gsm
        self.verify()
        self.checks.append(vector(self.m, 144))

    def vote_start(self, u, *_):
        assert u.reg_read(DI) == self.m.gsm
        self.verify()
        self.vote_setup += 1

    def advance(self, u, *_):
        assert u.reg_read(DI) == self.m.managers[13] and self.m.u32(self.turn + 16) == 0
        self.before.append(read_roster(self.m, self.turn))

    def shuffle(self, p, n, rng):
        assert n == 2 and rng
        assert unpack("<2I", self.m.rd(p, 8)) == tuple(dict(self.pairs(4)))
        self.record("shuffle")

    def boundary(self, u, pc, size, name):
        assert u.reg_read(DI) == self.m.gsm
        self.record(name)

    def record(self, name):
        m = self.m
        self.verify()
        self.sites.append(
            (
                name,
                m.rd(m.gsm + 288, 1)[0],
                vector(m, 24),
                vector(m, 120),
                vector(m, 144),
                tuple(self.pairs(4)),
                tuple(self.pairs(10)),
            )
        )

    def enqueue(self, u, *_):
        gap = self.missing()
        if gap:
            self.holes.append((self.m.rq(u.reg_read(SI)) - HIGH, gap))

    def resize(self, u, access, p, size, new, _):
        m, q = self.m, self.m.queue
        assert size == 8 and self.pending is None
        if new + 1 == m.rq(p):
            self.popped += 1
            self.verify()
        elif not self.ref and new == m.rq(p) + 1 and any(u.reg_read(IP) in r for r in self.owners):
            # Soldier removal can inline add_event and write the length first.
            assert m.rq(q + 16) == (1 << 64) - 1 and m.rd(q + 80, 1) == b"\0"
            self.pending = new, self.missing()

    def commit(self, u, access, p, size, new, _):
        if self.pending is None:
            return
        m = self.m
        assert size == 8 and new == 0 and m.rq(p) == (1 << 64) - 1
        n, gap = self.pending
        cap, base, head, count = unpack("<4Q", m.rd(m.queue + 24, 32))
        assert 0 < count == n <= cap and head < cap and gap == self.missing()
        assert any(u.reg_read(IP) in r for r in self.owners)
        tag = m.rq(base + 72 * ((head + n - 1) % cap)) - HIGH
        assert tag == 14
        if gap:
            self.holes.append((tag, gap))
        self.pending = None

    def dispatch(self, u, *_):
        self.m.calls.append([u.reg_read(DI), self.m.rq(u.reg_read(SI)) - HIGH])

    def step(self, now, up):
        self.clear()
        m = self.m
        accept = [(8, V4), (9, V6)] if now == 1 else []
        if self.ref:
            events = m.step(now, accept=accept, receive=list(up.items()))["stream"]
        else:
            events = m.step_wire(now, accept, up)
        self.verify()
        assert self.pending is None
        assert self.popped == len(events) > 0
        assert m.closed == m.shutdowns and not any(m.bufs.values())
        return (
            events,
            m.calls,
            m.writes,
            m.closed,
            self.sites,
            self.lookups,
            self.holes,
            self.before,
            self.pairs(4),
            self.pairs(5),
            self.pairs(10),
            read_roster(m, self.turn),
            m.u32(self.ident),
            m.rd(m.gsm + 288, 1),
        )


def control(path, network, gap, guarded):
    r = Room(path, 77)
    m = r.m
    if network:
        for tick, data in enumerate(BOOT, 1):
            r.step(tick, data)
        a, b = 91, 94
        assert dict(r.pairs(5)) == {92: a, 93: a, 95: b, 96: b}
    else:
        # Recreate IDs 1 and 2 after subscription setup. Never reset real rooms.
        m.wr(r.ident, pack("<I", 1))
        for owner in (89, 90):
            m.invoke(
                r.method(0x4739C0, "::GraphwarGameStateManager>::request_new_player"),
                m.gsm,
                owner,
            )
        a, b = 1, 2
        r.clear()
    assert r.pairs(4) == [(a, 89), (b, 90)]
    teams = {a: 0, b: 1}
    if network:
        teams.update({92: 0, 93: 0, 95: 1, 96: 1})
    assert dict(r.pairs(10)) == teams
    if gap:
        r.omitted = a
        m.invoke(
            r.method(0x3C1980, "::GraphwarTeamManager>::remove_from_team"),
            m.managers[10],
            a,
        )
        del teams[a]
        assert dict(r.pairs(10)) == teams
    stopped = False
    try:
        if network:
            events = r.step(4, {8: GO})[0]
        else:
            m.invoke(
                r.method(0x46F690, "::GraphwarGameStateManager>::start_game"), m.gsm
            )
    except Limit:
        stopped = True
    assert [s[0] for s in r.sites] == (["setup"] if network else []) + [
        "start",
        "shuffle",
    ]
    assert stopped == (gap and (r.ref or not guarded)), (stopped, r.lookups)
    if r.ref:
        assert r.rounds == [(b, a)] + [(a,)] * (4 if gap else 0)
        assert r.checks == ([()] if network else [])
        assert r.retry_sizes == [1] * (3 if gap else 0)
        if gap:
            # The fourth repetition is interrupted at get_team before its second result.
            assert r.returns == [(0, 1), (0, 2), (1, 1)] + [(0, 2), (1, 2)] * 3 + [
                (0, 2)
            ]
        else:
            assert r.returns == [(0, 1), (0, 0), (1, 1)]
    if gap:
        assert r.lookups == [(b, []), (a, []), (b, [])] + [(a, [b])] * (
            8 if stopped else 2
        )
    else:
        assert r.lookups == [(b, []), (a, []), (b, [a])]
    if stopped:
        assert not r.before and m.u32(r.turn + 16) == 1
    else:
        (before,) = r.before
        assert before["order"] == ([b] if gap else ([a, b] if network else [b, a])), (
            before
        )
        assert before["entries"] == [
            [a, [92, 93] if network else [], 0],
            [b, [95, 96] if network else [], 0],
        ]
        assert m.u32(r.turn + 16) == 0 and m.rd(m.gsm + 288, 1) == b"\x02"
        if network and gap:
            assert [e["TurnInfo"] for e in events if "TurnInfo" in e] == [
                {"player_id": b, "soldier_id": 96}
            ]
    print(
        "reference" if r.ref else "candidate",
        "direct" if not network else "request",
        "absent" if gap else "present",
        "stopped" if stopped else "returned",
        r.lookups,
    )
    return r.sites, r.lookups, r.before, r.interrupted(network) if stopped else None


def votes(path, key, name, totals):
    ref, player = Room(None, key), Room(path, key)
    assert subscriber_maps(ref.m) == subscriber_maps(player.m)
    script = (*BOOT, {8: GO}, *SCRIPTS[name])
    for tick, up in enumerate(script, 1):
        actual = ref.step(tick, up)
        assert actual == player.step(tick, up), (key, name, tick)
        totals.update(
            ticks=1,
            events=ref.popped,
            wire=sum(map(len, ref.m.writes.values())),
            starts=len(ref.before),
            attempts=sum(s[0] == "setup" for s in ref.sites),
        )
        assert ref.checks == [s[4] for s in ref.sites if s[0] == "setup"]
        assert ref.vote_setup == (len(ref.checks) if tick > 4 else 0)
        assert all(team != 2 for _, team in ref.returns)
        assert len(ref.returns) == len(ref.lookups)
        for tag, gap in ref.holes:
            assert tag in (13, 25, 14) and len(gap) == 1
            totals[f"tag{tag}"] += 1
        if tick == 4:
            assert [s[0] for s in ref.sites] == ["setup", "start", "shuffle"] and len(
                ref.before
            ) == 1
    stay = name == "stay"
    first_vote = key == 77
    expected = ["vote"] * (2 if name in ("stay", "vote-and-leave") else 1)
    blocked = not stay and not first_vote
    restart = stay or (first_vote and not name.startswith("no-vote"))
    if blocked or restart:
        expected += ["setup"]
        setup = next(s for s in ref.sites if s[0] == "setup")
        assert setup[1] == 2 and setup[4] == ((94,) if blocked else ())
        assert set(setup[2]) == ({89} if blocked else {89, 90})
        assert set(setup[3]) == ({89} if name.startswith("no-vote") else {89, 90})
        assert setup[5] == ((91, 89), (94, 90))
    if restart:
        expected += ["start", "shuffle"]
    assert [s[0] for s in ref.sites] == expected, (key, name, ref.sites)
    assert len(ref.before) == int(restart) and ref.m.closed == ([] if stay else [9])
    assert ref.pairs(4) == ([(91, 89), (94, 90)] if stay else [(91, 89)])
    dispatch = [[90, 70]] if name in ("stay", "vote-and-leave") else []
    if not stay:
        dispatch += [[90, 6]]
    host = [[89, 70]]
    assert ref.m.calls == (host + dispatch if first_vote else dispatch + host)
    totals.update(restarts=int(restart), blocked=int(blocked))
    print("votes", key, name, ref.m.calls, expected)
    return actual


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--player",
        type=Path,
        required=True,
        help="Unstripped production Linux x86_64 library",
    )
    parser.add_argument(
        "--guarded",
        action="store_true",
        help="Expect the reconstruction to break on no progress instead of repeating",
    )
    args = parser.parse_args()
    path = args.player.resolve(strict=True)
    digest = sha256(path.read_bytes()).hexdigest()
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    print("Linux reference", SHA256, "candidate", digest)
    for network in (False, True):
        for gap in (False, True):
            a = control(None, network, gap, False)
            b = control(path, network, gap, args.guarded)
            assert a[0] == b[0]
            if not gap or not args.guarded:
                assert a == b
            else:
                assert a[1][: len(b[1])] == b[1]
            gc.collect()
    totals = Counter()
    for key in (4, 77):
        paired = {}
        for name in SCRIPTS:
            actual = votes(path, key, name, totals)
            if name.endswith("-eof"):
                assert actual == paired[name.removesuffix("-eof")]
            else:
                paired[name] = actual
            gc.collect()
    assert totals["ticks"] == 64 and totals["starts"] == 17 and totals["attempts"] == 22
    assert totals["restarts"] == totals["blocked"] == 5
    assert (totals["tag13"], totals["tag25"], totals["tag14"]) == (24, 10, 10)
    assert (totals["events"], totals["wire"]) == (1802, 197439)
    assert sha256(path.read_bytes()).hexdigest() == digest
    print("Per ELF, 12 natural vote rooms", dict(totals))


if __name__ == "__main__":
    main()

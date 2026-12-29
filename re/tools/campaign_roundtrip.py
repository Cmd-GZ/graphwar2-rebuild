"""Drive a local level_0 game through its clients, rooms and automatic saves.

No shared packets between libraries. Each side queues its own connection,
fires through the client, runs the room, receives its own traffic and saves.
The host supplies level selection, transport, timing, entropy and file I/O.
"""

import argparse
import gc
import gzip
from hashlib import sha256
import json
from pathlib import Path
from typing import NamedTuple

from campaign_contacts import Contacts
from campaign_open_oracle import Campaign, OWNER
from campaign_readback import play
from campaign_transport import FD, open_client
from history_recording_pair import arm_owner
from linux_oracle import REF_DIR, SHA256, emu
from player_machine import player_elf_machines
from replay_window_playback import Reader
from result_authority import frames
from result_authority_player import OriginalRoom, subscriber_maps
from room_recorder_pair import RecorderRoom
from server_connection_oracle import V4

HIT = "-0.142*x"
DEAD = {"LifeInfo": {"entity_id": 93, "alive": False}}
TICK_ORDER = {
    75: ((79, 45678), [51, 54, 37, 50, 3, 60]),
    40: ((44, 45678), [3, 50, 37, 51, 54, 60]),
}
# Original Linux saves, keyed by shot count, client hash input and delay.
SAVES = {
    (1, 75, False): "bcd0fa8bf91fae59eb970d2aa7b250978a85bc188bed71fdac5c3fcc37aaabfc",
    (1, 75, True): "98617cc475f983d137b29ab7eb61238bcc8c38b01be7f0b3b0b99fcc0e46e71f",
    (1, 40, False): "99cab83dced329cb80e9cf551fb907d6f1483614d89fe923af12c020b48fefa0",
    (1, 40, True): "dcbef9fb456bf7144e35147b54da12dcc6cb930373b6503e62fa9a7c24780cb5",
    (2, 75, False): "37cfe5ed461875cab52f366bc58e3306d09b245159a1f796f7861e5a0521956a",
    (2, 75, True): "0974abe24e6c7537d5e7e453db5d87ebc7028b62f6fe58a9efd1b8d2f64c32e1",
    (2, 40, False): "a81cb00873c2e8f37a2d0049e1d090735696efd7b1384196043d4a614d45a363",
    (2, 40, True): "7d746c0e4d93f583274a5dd3eb8e8fcac9b96450fd5d9a5511aa2cba715af6a9",
}


class Case(NamedTuple):
    key: int
    inputs: tuple
    before: int = 0
    pending: int = 0

    @property
    def delay(self):
        return bool(self.before or self.pending)

    @property
    def copies(self):
        return 1 + (self.key == 75)

    @property
    def win(self):
        return self.inputs[-1] == HIT

    @property
    def end(self):
        return 270 if len(self.inputs) == 1 else 538


class Step(NamedTuple):
    up: bytes
    down: bytes
    room: list
    client: list
    clock: int
    phase: int
    count: int


class Game(NamedTuple):
    connection: list
    subscriptions: tuple
    steps: list
    save: bytes
    points: list


def pump(m, path):
    if path:
        m.invoke(m.pump, m.handler)
    else:
        m.process_events()


def events(m, path):
    if path:
        return [json.loads(m.serialize(e)) for e in m.delivered]
    return [m.wire(e) for e in m.delivered]


def setup(room, path, name="level_0"):
    assert room.rd(room.gsm + 288, 1) == b"\x01"
    if path:
        pc = (
            room.one(arm_owner("GraphwarLevelManager") + "::setup_level")
            if room._legacy
            else room.pick("::GraphwarLevelManager>::setup_level")
        )
        key = name.encode("ascii")
        p = room.alloc(len(key) + 1)
        room.wr(p, key)
        room.invoke(
            pc, p, len(key), OWNER, room.server + 88, room.server + 24, room.handler
        )
    else:
        # The caller at 0x452419 does not use the original return register.
        Campaign.dispatch(room, name)
    assert room.rd(room.gsm + 288, 1) == b"\x02"
    pump(room, path)


def submit(c, path, arg):
    data = arg.encode("ascii")
    ptr = c.alloc(len(data) + 1)
    c.wr(ptr, data + b"\0")
    c.invoke(c.fire_pc, c.client, ptr, len(data))
    pump(c, path)


def client_state(c, row):
    # Re-read after firing and draining the event pump, before the next step.
    current = (c.u32(c.tick + 64), c.rd(c.gsm + 288, 1)[0])
    expected = (row["tick"], row["game"])
    assert current == expected, ("client state after dispatch", current, expected)
    return current


def requests(text):
    return [
        {"FunctionUpdateRequest": {"player_id": 90, "function": text}},
        {"FunctionFireRequest": {"player_id": 90}},
    ]


def uplink(case):
    """Expected messages by room tick, including the idle intervals."""
    sync = {"TickRequest": {}}
    rows = {
        1: [{"NewConnectionRequest": {"major_version": "2.0", "minor_version": "60"}}],
        2: [sync, {"NewPlayerRequest": {"connection_id": OWNER}}],
        **{t: [sync] for t in range(61, case.end + 1, 60)},
    }
    for t, arg in zip((3, 271)[: len(case.inputs)], case.inputs, strict=True):
        rows[t] = requests(arg)
        rows[t + 1] = [{"FunctionsCalculated": {}}]
    return rows


def game(path, case):
    c, trace = open_client(path, case.key, case.before, case.pending)
    r = RecorderRoom(path, 78901, first=77) if path else OriginalRoom(78901, first=77)
    maps = subscriber_maps(r), subscriber_maps(c)
    assert (
        maps[0][0] == ((84, 78901), [2, 65, 64, 68, 51])
        and maps[1][0] == TICK_ORDER[case.key]
    )
    hits = Contacts(r, c, path, case)
    registry = c.rq(c.client + 64)
    steps = []
    expected_up = uplink(case)
    shots = dict(zip((2, 270)[: len(case.inputs)], case.inputs, strict=True))
    for t in range(1, case.end + 1):
        accept = [(8, V4)] if t == 1 else []
        assert c.writes.keys() <= {FD}
        up = c.writes.get(FD, b"")
        assert frames(up) == expected_up.get(t, []), ("uplink", t, up)
        if path:
            sent = r.step_wire(t, accept, {8: up})
        else:
            sent = r.step(t, accept=accept, receive=[(8, up)] if up else ())["stream"]
        if t == 2:
            setup(r, path)
            body = events(r, path)
            assert body[: len(sent)] == sent and len(body) > len(sent)
            sent = body
        assert r.writes.keys() <= {8}
        down = r.writes.get(8, b"")
        row = c.step_wire(down, None) if path else c.step(data=down)
        assert not any(c.bufs.values()) and not any(r.bufs.values())
        assert row["connected"] and row["id"] == OWNER and row["remote"] == frames(down)
        assert c.rq(c.conn + 80) == 0 and c.rd(c.conn + 104, 1) == b"\1"
        assert (
            c.rq(c.client + 64) == registry
            and c.rq(registry + 48) == 23
            and not c.rq(c.rec - 8)
        )
        received = row["events"]
        if t in shots:
            assert row["game"] == 2 and not c.writes
            submit(c, path, shots[t])
            received = received + requests(shots[t])
            assert events(c, path) == received and frames(c.writes[FD]) == requests(
                shots[t]
            )
        hits.step(t)
        steps.append(
            Step(up, down, sent, received, *client_state(c, row), c.rq(c.rec + 16))
        )
        assert len(c.saved) == len(c.counts) == int(case.win and t == case.end)
    assert not c.writes
    if case.win:
        assert c.counts == [(66 if case.end == 270 else 79) + case.copies]
    points = hits.finish(maps[1][0][1])
    observed = Game(trace, maps, steps, c.saved[0] if c.saved else b"", points)
    verify(case, observed)
    return observed


def verify(case, run):
    steps = run.steps
    assert len(steps) == case.end and steps[0].up == run.connection[-1].packet
    assert [s.clock for s in steps] == [2 + case.delay, *range(2, case.end + 1)]
    states = [
        (n, s.phase)
        for n, s in enumerate(steps, 1)
        if n == 1 or s.phase != steps[n - 2].phase
    ]
    opening = [(1, 1), (2, 2), (3, 4), (4, 5)]
    again = [(270, 2), (271, 4), (272, 5)] if case.end == 538 else []
    assert states == opening + again + [(case.end, 6 if case.win else 2)]
    assert steps[0].count == 7 and steps[1].count == 54 and steps[2].count == 60
    down = [(t, e) for t, s in enumerate(steps, 1) for e in frames(s.down)]
    assert [(t, e["FunctionActive"]) for t, e in down if "FunctionActive" in e] == [
        (t, {"owner_id": 92, "active_tick": t + 60})
        for t in (4, 272)[: len(case.inputs)]
    ]
    due = case.end - 129
    assert [(t, e["LifeQueuedDeath"]) for t, e in down if "LifeQueuedDeath" in e] == (
        [(due - 137, {"entity_id": 93, "tick": due})] if case.win else []
    )
    confirmed = [due] if case.win else []
    assert [t for t, e in down if e == DEAD] == confirmed
    for field, n in (("room", 1), ("client", case.copies)):
        assert [
            t for t, s in enumerate(steps, 1) for e in getattr(s, field) if e == DEAD
        ] == confirmed * n
    if not case.win:
        assert steps[-1].count == 80 and not run.save
        return
    assert steps[-1].count == 0
    assert sha256(run.save).hexdigest() == SAVES[len(case.inputs), case.key, case.delay]
    saved = [json.loads(line) for line in gzip.decompress(run.save).splitlines()]
    assert [r["tick"] for r in saved if r["event"] == DEAD] == confirmed * case.copies


def compare(case, actual, expected):
    assert actual.connection == expected.connection, ("connection", case)
    assert actual.subscriptions == expected.subscriptions, ("subscribers", case)
    for t, (a, b) in enumerate(zip(actual.steps, expected.steps, strict=True), 1):
        for name in Step._fields:
            assert getattr(a, name) == getattr(b, name), ("step", case, t, name)
    assert actual.points == expected.points, ("points", case)
    assert actual.save == expected.save, ("save", case)


def controls(games):
    """Cross-check the original controls, separately from library comparisons."""
    for inputs in ((HIT,), ("0", HIT)):
        first = games[Case(75, inputs)]
        for delay in (0, 1):
            a, b = (games[Case(key, inputs, delay)] for key in (75, 40))
            for item in (a, b):
                assert [s[:3] for s in item.steps] == [s[:3] for s in first.steps]
            for t, (left, right) in enumerate(zip(a.steps, b.steps, strict=True), 1):
                due = len(a.steps) - 129
                if t == due:
                    assert left.client == right.client + [DEAD]
                else:
                    assert left.client == right.client
                assert left.count == right.count + int(due <= t < len(a.steps))
            left, right = (gzip.decompress(g.save).splitlines() for g in (a, b))
            index = 64 if len(inputs) == 1 else 77
            assert (
                left[index] == left[index + 1]
                and left[:index] + left[index + 1 :] == right
            )
        for key in TICK_ORDER:
            early, late = (games[Case(key, inputs, d)] for d in (0, 1))
            assert early.subscriptions == late.subscriptions
            x, y = (
                [json.loads(r) for r in gzip.decompress(g.save).splitlines()]
                for g in (early, late)
            )
            assert [r["event"] for r in x] == [r["event"] for r in y]
            assert [
                (i, left_row["tick"], right_row["tick"])
                for i, (left_row, right_row) in enumerate(zip(x, y, strict=True), 1)
                if left_row != right_row
            ] == [(i, 2, 3) for i in range(2, 8)]
    late, pending = (games[Case(40, ("0", HIT), b, p)] for b, p in ((1, 0), (0, 1)))
    assert late.connection != pending.connection
    assert late[1:] == pending[1:]


def trial(path, reference=None):
    source = Reader(path)
    failures = []
    for before, pending in ((0, 0), (0, 1), (2, 2)):
        failures.append(open_client(path, 40, before, pending, False)[1])
        gc.collect()
    if reference is not None:
        assert failures == reference[0], "failure control"
    games, playback = {}, {}
    cases = [
        Case(key, inputs, delay)
        for inputs in ((HIT,), ("0", HIT))
        for delay in (0, 1)
        for key in TICK_ORDER
    ]
    for case in cases + [Case(40, ("0", HIT), pending=1), Case(75, ("0", "0"))]:
        try:
            run = game(path, case)
            games[case] = run
            gc.collect()
            if reference is not None:
                compare(case, run, reference[1][case])
            print(
                "room",
                case,
                "ticks",
                len(run.steps),
                "bytes",
                sum(len(s.up) for s in run.steps),
                sum(len(s.down) for s in run.steps),
                "save",
                len(run.save),
                flush=True,
            )
            if case not in cases:
                continue
            for seek in (False, True):
                actual = play(
                    path,
                    source,
                    run.save,
                    len(case.inputs),
                    case.delay,
                    case.copies,
                    seek,
                    run.points,
                )
                playback[case, seek] = actual
                if reference is not None:
                    assert actual == reference[2][case, seek], (
                        "playback",
                        seek,
                        actual,
                    )
                print("seek" if seek else "linear", *actual, flush=True)
                gc.collect()
        except Exception as cause:
            raise RuntimeError(f"failed on {path or 'original'} {case}") from cause
    controls(games)
    assert len(playback) == 16 and len({g.save for g in games.values() if g.save}) == 8
    return failures, games, playback


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", action="append", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__:
        parser.error("requires assertions")
    assert set(player_elf_machines(args.player).values()) == {62}
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    print("Linux", SHA256)
    reference = trial(None)
    for path in args.player:
        trial(path, reference)
        gc.collect()
        print(
            "PASS",
            path,
            "10 games, 3 failed connections, 8 saves played twice",
            flush=True,
        )


if __name__ == "__main__":
    main()

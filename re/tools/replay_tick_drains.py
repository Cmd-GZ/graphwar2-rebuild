"""Compare two room drains with actual request writes in a synthetic catch-up.

Generate wire data in memory, then drive only the guest client. No room
frame schedule is inferred from the observed drain gap. All times are input.
"""

import argparse
import contextlib
import gc
from hashlib import sha256
import io
import json
from pathlib import Path

from unicorn import UC_HOOK_MEM_WRITE
from unicorn.x86_const import UC_X86_REG_RIP

from campaign_transport import open_client
from linux_oracle import REF_DIR, SHA256, emu
from player_machine import player_elf_machines
from replay_save_collision import records, state, title
from replay_tick_stream import ASK, room, stream
from replay_tick_window import END, SETUP, WAIT, process
from ring_join_timing import FD, START, TICK, frames


FIRST = 62 * TICK + 1
GAP = 641_000_000
SLOTS = 36
# Step exposing the 50 reply, cut, first payload step, ending step.
CASES = (
    (14, 187, 84, 100),
    (60, 187, 84, 100),
    (14, 187, 83, 99),
    (14, 75, 82, 100),
    (60, 75, 82, 100),
)
SAVED = "6aede06ae5151effbc356167972d491cc39d230aae6c5fe16b1bf5cfbfdd31eb"


def run(path, data, sync, cut, payload, end):
    with contextlib.redirect_stdout(io.StringIO()):
        m, _ = open_client(path, 4)
    m.writes.clear()
    # One entry per actual partial write, including its elapsed step, current
    # clock and pump time relative to the first drain.
    sent, schedule, ticks = [], [], []
    given = {8: SETUP, sync: WAIT, payload: data[:cut], end: END}
    if cut == 75:
        given[91] = data[75:]

    class Tap:
        def append(self, value):
            frame.append((step, value, m.timer - START - FIRST))

    pc = process(m, path, Tap())
    step = logical = 1
    correcting = False

    def tick(uc, _access, address, size, value, _):
        nonlocal step, logical, correcting
        assert address == m.tick + 64 and size == 4
        if not path:
            assert uc.reg_read(UC_X86_REG_RIP) == (0x3E28E3 if correcting else 0x51987D)
        if correcting:
            logical = 50 if step == sync else 61
            correcting = False
        else:
            step += 1
            logical += 1
            assert not m.bufs[FD]
            if step in given:
                m.bufs[FD] = given[step]
            correcting = step in (sync, payload if cut == 187 else 91)
        assert logical == value, (step, logical, value)
        ticks.append((step, value))

    m.uc.hook_add(UC_HOOK_MEM_WRITE, tick, begin=m.tick + 64, end=m.tick + 67)
    m.uc.ctl_flush_tb()
    frame = []
    room_buffer = bytearray()
    # Steps 14..62 all fall inside one guest invocation. The only change in
    # each pair is the step on which WAIT becomes readable in that invocation.
    pumps = [i * TICK + 1 for i in range(2, 14)]
    pumps.extend(FIRST + i * GAP // SLOTS for i in range(SLOTS + 1))
    for now in pumps:
        m.delivered.clear()
        m.writes.clear()
        frame.clear()
        m.timer = START + now
        m.invoke(pc, m.client)
        assert not correcting and step == now // TICK and m.u32(m.tick + 64) == logical
        assert m.rq(m.tick + 16) * 10**9 + m.u32(m.tick + 24) == step * TICK
        assert not m.bufs[FD] and not m.rq(m.queue + 48) and not m.rq(m.queue + 72)
        assert len(m.saved) == int(step >= end)
        packet = m.writes.get(FD, b"")
        if packet:
            assert packet == ASK and len(set(frame)) == 1
            sent.append(frame[0])
            room_buffer.extend(packet)
        else:
            assert not frame
        if now in (FIRST, FIRST + GAP):
            schedule.append((now - FIRST, bytes(room_buffer)))
            room_buffer.clear()

    assert step == 100 and len(ticks) == 101
    assert m.counts == [7] and m.rq(m.rec + 16) == 0
    [blob] = m.saved
    rows = records(blob)
    one, _, two = frames(data)
    events = [
        state("Connecting"),
        state("Setup"),
        title("test"),
        state("WaitingForFunctions"),
        one,
        two,
        state("EndingGame"),
    ]
    assert json.dumps([r["event"] for r in rows], sort_keys=True) == json.dumps(
        events, sort_keys=True
    )
    stamps = [r["tick"] for r in rows]
    return blob, schedule, sent, ticks, stamps


def verify(case, result):
    sync, cut, payload, _ = case
    blob, drains, sent, _, stamps = result
    one = payload == 83
    assert drains == [(0, ASK), (GAP, b"" if one else ASK)], "room drains"
    if sync == 60:
        expected = [(60, 50, 0), (70, 60, 142_444_444)]
    else:
        expected = [(24, 60, 0)]
        if not one:
            expected.append((84, 61 if cut == 187 else 120, 373_916_666))
    assert sent == expected, "actual requests"
    if cut == 187:
        assert len(blob) == 200 and sha256(blob).hexdigest() == SAVED, "full save"
        tail = [61, 61, 77]
    else:
        tail = [118 if sync == 14 else 72, 61, 70]
    assert stamps == [1, 8, 8, 50, *tail], "record times"


def controls(results):
    blob, drains, sent, ticks, stamps = results[0]
    # Keep room observations fixed while swapping only the actual writes,
    # then test an incorrect drain and a wrong file independently.
    for bad, message in (
        ((blob, drains, results[1][2], ticks, stamps), "actual requests"),
        ((blob, results[2][1], sent, ticks, stamps), "room drains"),
        ((results[3][0], drains, sent, ticks, stamps), "full save"),
    ):
        try:
            verify(CASES[0], bad)
        except AssertionError as e:
            assert str(e) == message, e
        else:
            raise AssertionError(message)


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    p.add_argument("--player", type=Path, action="append", default=[])
    opt = p.parse_args()
    if not __debug__:
        p.error("requires assertions")
    assert all(v == 62 for v in player_elf_machines(opt.player).values())
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    assert sha256(Path(emu.SO).read_bytes()).hexdigest() == SHA256
    data = stream(room(None))
    assert len(ASK) == 20 and TICK == 16_666_666
    reference = None
    for path in [None, *opt.player]:
        print("Linux", sha256(path.read_bytes()).hexdigest() if path else SHA256)
        results = []
        for case in CASES:
            result = run(path, data, *case)
            verify(case, result)
            blob, drains, sent, _, stamps = result
            print(
                case,
                "writes",
                sent,
                "drains",
                [len(s) for _, s in drains],
                "ticks",
                stamps,
                "gzip",
                len(blob),
                sha256(blob).hexdigest(),
                flush=True,
            )
            results.append(result)
            gc.collect()
        a, b, c, d, e = results
        assert a[0] == b[0] == c[0] and a[1] == b[1] == d[1] == e[1]
        assert a[2] != b[2] and c[1] != a[1] and d[0] != e[0]
        if reference is None:
            reference = results
        else:
            assert results == reference
        if opt.negative:
            controls(results)
    print(
        "PASS",
        len(opt.player) + 1,
        "libraries",
        len(CASES),
        "cases each",
        "negative",
        opt.negative,
    )


if __name__ == "__main__":
    main()

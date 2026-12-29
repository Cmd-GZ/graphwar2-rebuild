"""Vary two reply boundaries in the 187-byte replay scene, offline.

Run the Linux client pump, recorder and wire codec. The virtual host controls
which bytes are readable at each step, not actual engine frames or TCP delay.
"""

import argparse
import contextlib
import gc
from hashlib import sha256
import io
import json
from pathlib import Path
import struct

from unicorn import UC_HOOK_MEM_WRITE
from unicorn.x86_const import UC_X86_REG_RIP

from campaign_transport import open_client
from linux_oracle import REF_DIR, SHA256, emu
from player_machine import DI, SI, client_process_receiver, player_elf_machines
from replay_save_collision import records, state, title
from replay_tick_stream import ASK, room, stream
from ring_join_timing import FD, START, TICK, frame, frames

SETUP = frame("GameStateInfo", game_state="Setup") + frame(
    "GameNameInfo", game_name="test"
)
WAIT = frame("GameStateInfo", game_state="WaitingForFunctions") + frame(
    "TickReply", current_tick=50
)
END = frame("GameStateInfo", game_state="EndingGame")

# First reply, function stream, steps after EndingGame. Each expected request
# gives the elapsed step, the clock before polling the stream, and at write.
CASES = {
    (14, 44, 0): [(24, 60, 60)],
    (59, 89, 0): [(69, 60, 60)],
    (60, 89, 0): [(60, 60, 50), (70, 60, 60)],
    (60, 80, 0): [(60, 60, 50), (70, 60, 60)],
    (61, 80, 0): [(60, 60, 60), (71, 60, 60)],
    (14, 83, 0): [(24, 60, 60)],
    (14, 84, 0): [(24, 60, 60), (84, 120, 61)],
    (14, 85, 0): [(24, 60, 60), (84, 120, 120)],
    (14, 44, 42): [(24, 60, 60)],
    (14, 44, 43): [(24, 60, 60), (103, 120, 120)],
}


def process(m, path, writes):
    """Capture the game clock at each partial write, after the handshake."""

    def sending():
        writes.append(m.u32(m.tick + 64))

    if not path:
        target = m.rq(0x9BAFC0)
        write = m.hook_funcs[target]

        def tap(uc):
            sending()
            return write(uc)

        m.hook_funcs[target] = tap
        pc = 0x518400
    else:
        saved = m.host

        def host(uc, name):
            if name == "clock_gettime":
                m.wr(uc.reg_read(SI), struct.pack("<QQ", *divmod(m.timer, 10**9)))
                return 0
            if name == "send":
                sending()
            return saved(uc, name)

        m.host = host
        pc = m.pick("::GraphwarGameClient>::process")
    assert client_process_receiver(m, pc) == DI
    return pc


def run(path, data, case):
    sync, payload, tail = case
    end = payload + 16
    given = {8: SETUP, sync: WAIT, payload: data, end: END}
    with contextlib.redirect_stdout(io.StringIO()):
        m, _ = open_client(path, 4)
    requests, clock, writes = [], [], []

    def tick(uc, access, address, size, value, _):
        assert address == m.tick + 64 and size == 4
        if not path:
            assert uc.reg_read(UC_X86_REG_RIP) == (0x3E28E3 if clock else 0x51987D)
        clock.append(value)

    pc = process(m, path, writes)
    m.uc.hook_add(UC_HOOK_MEM_WRITE, tick, begin=m.tick + 64, end=m.tick + 67)
    m.uc.ctl_flush_tb()
    expected = 1
    for step in range(2, end + tail + 1):
        clock.clear()
        writes.clear()
        m.writes.clear()
        m.delivered.clear()
        m.bufs[FD] = given.get(step, b"")
        m.timer = START + step * TICK + 1
        m.invoke(pc, m.client)
        assert not m.bufs[FD] and not m.rq(m.queue + 48) and not m.rq(m.queue + 72)
        assert m.rq(m.tick + 16) * 10**9 + m.u32(m.tick + 24) == step * TICK
        expected += 1
        update = [expected]
        if step in (sync, payload):
            expected = 50 if step == sync else 61
            update.append(expected)
        assert clock == update and m.u32(m.tick + 64) == expected
        packet = m.writes.get(FD, b"")
        if packet:
            assert packet == ASK and writes and set(writes) == {expected}
            requests.append((step, clock[0], writes[0]))
        else:
            assert not writes
        assert len(m.saved) == int(step >= end)
    assert requests == CASES[case], (case, requests)
    assert m.counts == [7] and m.rq(m.rec + 16) == 0
    [blob] = m.saved
    rows = records(blob)
    assert [r["tick"] for r in rows] == [1, 8, 8, 50, 61, 61, 77]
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
    return blob


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", action="append", type=Path, default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("requires assertions")
    if args.player:
        assert set(player_elf_machines(args.player).values()) == {62}
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    print("Linux", SHA256)
    data = stream(room(None))
    reference = None
    for path in [None, *args.player]:
        for case, requests in CASES.items():
            blob = run(path, data, case)
            if reference is None:
                reference = blob
            assert reference == blob
            if not path:
                print(case, requests)
            gc.collect()
        print(
            "PASS",
            path or "original",
            len(CASES),
            len(blob),
            sha256(blob).hexdigest(),
            flush=True,
        )


if __name__ == "__main__":
    main()

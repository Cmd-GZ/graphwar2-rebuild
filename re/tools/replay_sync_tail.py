#!/usr/bin/env python3
"""Read the sole pre-execution EOF from the frozen corpus in a Linux replay client.

The four controls are in-memory contrasts, not reconstructed history. No display
or audio callbacks. Query both function lists directly after each observation.
"""

import argparse
from contextlib import redirect_stdout
from functools import partial
import gc
import gzip
from hashlib import sha256
import io
import json
from pathlib import Path
from struct import unpack

from function_replay_active import collector
from linux_oracle import LinuxOracle
from player_machine import player_elf_machines, rustc_196
from removal_replays import read
from replay_catchup import math_bind
from replay_execution_tail import Trial, checkpoints
from replay_hole_census import snapshot
from replay_window_playback import Reader, T, TAGS

END = 187
# A deliberately chosen synthetic start. The file itself has no active tick.
ACTIVE = END + 60
SYNC = "SynchronizingResults"
EXEC = "ExecutingResults"
POINTS = "285b7fe93ebf18663a47b3310d39690bf477a9fd634620ef2bba66b7f62f7e1a"


def sample(folder):
    files = snapshot(folder)
    windows = executed = 0
    unfinished = []
    for file in files:
        events = list(read(file))
        begin = None
        for i, (_, name, event) in enumerate(events):
            if name != "GameStateInfo":
                continue
            state = event["game_state"]
            if state == "CalculatingResults":
                assert begin is None
                windows += 1
                begin = i
            elif state == EXEC:
                assert begin is not None
                executed += 1
                begin = None
        if begin is not None:
            unfinished.append((file.read_bytes(), events, begin))
    assert (len(files), windows, executed) == (401, 1089, 1088)
    [(packed, rows, start)] = unfinished
    assert (len(rows), start, len(packed)) == (226, 222, 2544)
    assert rows[-1][2]["game_state"] == SYNC
    assert checkpoints(rows) == ([END], [15, END])
    assert rows[-6][0] == 185 and all(t < END for t, _, _ in rows[:-5])
    assert [TAGS[k] for t, k, _ in rows if t == END] == [33, 30, 35, 37, 30]
    assert not any(key == "FunctionActive" for _, key, _ in rows)
    owner = rows[-2][2]["owner_id"]
    assert rows[-5][2]["soldier_id"] == rows[-3][2]["owner_id"] == owner
    return packed, owner


def cases(packed, owner):
    yield "original", packed, True, False, False
    raw = gzip.decompress(packed)
    assert raw.endswith(b"\n")
    lines = raw.splitlines(keepends=True)
    execute = lines[-1].replace(SYNC.encode(), EXEC.encode())
    assert lines[-1] != execute
    active = (
        json.dumps(
            dict(
                tick=END,
                event={"FunctionActive": dict(owner_id=owner, active_tick=ACTIVE)},
            ),
            separators=(",", ":"),
        ).encode()
        + b"\n"
    )
    for key, points, a, x in [
        ("only_state", True, False, True),
        ("only_activation", True, True, False),
        ("both", True, True, True),
        ("both_no_points", False, True, True),
    ]:
        prefix = raw if points else b"".join(lines[:-2] + lines[-1:])
        modified = prefix + active * a + execute * x
        yield key, gzip.compress(modified, mtime=0), points, a, x


def table(machine, fm, owner, none):
    arc = machine.rq(fm + 24)
    assert machine.u32(arc + 16) == 0
    [slot] = [b for b in LinuxOracle.buckets(machine, arc + 24, 120) if machine.u32(b) == owner]
    cap, base, n = unpack("<3Q", machine.rd(slot + 80, 24))
    if cap == none:
        data = None
    else:
        assert n == 3873 and n <= cap <= 32768
        data = machine.rd(base, n * 16)
        assert sha256(data).hexdigest() == POINTS
    tag = machine.u32(slot + 112)
    assert tag in (0, 1)
    return data, machine.u32(slot + 116) if tag else None


def queued(machine, q):
    capacity, ptr, head, n = unpack("<4Q", machine.rd(q + 24, 32))
    assert n <= min(capacity, 7) and machine.rq(q + 72) == 0
    return [machine.rq(ptr + (head + i) % capacity * 72) - (1 << 63) for i in range(n)]


def replay(path, reader, owner, packed, has_path, activated, exec_state):
    size = 225 + has_path + activated + exec_state
    final = [33, 30, 35] + [37] * has_path + [30] + [36] * activated + [30] * exec_state
    assert 221 + len(final) == size
    game = Trial(path)
    m = game.m
    math_bind(m, path)
    game.call = partial(game.call, timeout_us=300_000_000)
    game.load_expected(reader, packed, size, [END], [15, END])
    fm = m.manager("function_manager") if path else m.registry[7][-1] + 24
    none = 1 << 63 if path is None or rustc_196(path) else (1 << 64) - 1
    output = m.alloc(24)
    method = "::GraphwarFunctionManager>::get_active_functions_on_tick"
    pc = (m.pick(method + "_no_fade"), m.pick(method)) if path else (0x456F80, 0x456DF0)
    trace = []
    stored = None

    def inspect(cmd, clock, *, step=0, reset=False, tail=False, pending=False):
        nonlocal stored
        if cmd != "open":
            game.step(cmd, step * (T + 1))
        row = game.logs[-1]
        assert (row["tick"], row["clock"]) == (clock - step, clock)
        assert row["cursor"] == (220 if reset else size - 1)
        assert row["state"] == (2 if reset else (5 if exec_state else 4))
        assert row["winner"] is None and not row["decisions"]
        assert row["ranges"] == ([(0, END)] if reset else [])
        assert queued(m, game.queue) == (final if pending else [])
        expected = list(range(221)) if reset else (list(range(221, size)) if tail else [])
        assert [(i, tag) for i, tag, _ in row["events"]] == [(i, reader.loaded[i][0]) for i in expected]
        data, active = table(m, fm, owner, none)
        if active != (ACTIVE if activated and not reset else None):
            raise ValueError("different activation tick")
        assert (data is not None) == (has_path and not reset)
        if data is not None:
            if stored is None:
                stored = data
            assert data == stored
        for target, last in zip(pc, (376, 436), strict=True):
            actual = collector(m, game.call, fm, output, target, clock)
            present = active is not None and data is not None and ACTIVE < clock <= last
            assert actual == ((owner,) if present else ())
        trace.append((row, active))

    inspect("open", END, reset=True)
    inspect("frame", END, tail=True, pending=True)
    inspect("previous", END, reset=True)
    inspect("frame", END, tail=True, pending=True)
    inspect("next", END, pending=True)
    inspect("toggle", END, pending=True)
    old = END
    for clock in [188, 247, 248, 376, 377, 436, 437]:
        inspect("frame", clock, step=clock - old)
        old = clock
    inspect("frame", old)
    inspect("next", old)
    inspect("previous", END, reset=True)
    inspect("frame", END, tail=True, pending=True)
    assert sum(len(r["events"]) for r, _ in trace) == size * 3
    return trace, stored


def negative(packed, owner):
    """Preserve length and event types while changing only the activation."""
    ((_, data, *flags),) = (row for row in cases(packed, owner) if row[0] == "only_activation")
    raw = gzip.decompress(data)
    field = f'"active_tick":{ACTIVE}'.encode()
    assert raw.count(field) == 1
    changed = raw.replace(field, f'"active_tick":{ACTIVE + 1}'.encode())
    assert sum(a != b for a, b in zip(raw, changed, strict=True)) == 1
    try:
        with redirect_stdout(io.StringIO()):
            replay(None, Reader(None), owner, gzip.compress(changed, mtime=0), *flags)
    except ValueError as error:
        if str(error) != "different activation tick":
            raise
        print("Rejected a one-byte change to the activation tick")
    else:
        raise AssertionError("wrong activation tick accepted")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("use without -O")
    if args.player:
        assert set(player_elf_machines(args.player).values()) == {62}
    source, owner = sample(args.snapshot)
    reference = {}
    for path in [None, *args.player]:
        reader = Reader(path)
        for name, *data in cases(source, owner):
            gc.collect()
            with redirect_stdout(io.StringIO()):
                result = replay(path, reader, owner, *data)
            if path is None:
                reference[name] = result
            else:
                assert reference[name] == result, name
        print(
            "Linux",
            "player" if path else "original",
            "sync EOF, 4 controls, 17 observations each",
            flush=True,
        )
    print("401 files, 1089 starts, 1088 executions. 226 rows, 3873 points, no activation.")
    if args.negative:
        negative(source, owner)
    if not args.player:
        print("Player comparison NOT RUN")


if __name__ == "__main__":
    main()

"""Decode client requests, run the Android leader check and dispatch the queued events."""

from argparse import ArgumentParser
from hashlib import sha256
from json import dumps, loads
from pathlib import Path
from guest_random import attach
from roster_room import (
    Room,
    AND,
    registry,
    methods,
    serialize_queue,
    serializer,
    symbols,
)
from history_recording_pair import arm_targets
from ending_room import deliver
from desktop_history_vm import HIGH
from itch_reference import require
from setup_modes_history import variants

EVENTS = Path(__file__).resolve().parents[1] / "fixtures/setup_modes_room.jsonl"
ROTATIONS = dict(
    Axis=("EveryFive", "OnlyMain", "NoAxis", "EveryUnit"),
    Function=("DiffEqFunction", "NormalFunction"),
    Turn=("SimultaneousTurns", "SequentialTurns"),
    Time=("Timer2m", "Timer3m", "Timer5m", "TimerInf", "Timer30s", "Timer1m"),
)


def setup(path, mode):
    m = Room(path)
    m.open_client()
    roles = {n: p for p, n in registry(m, path).items()}
    require(len(roles) == 22, "registry")
    g = roles["GameStateManager"]
    mm = roles["ModeManager"]
    turn = m.rq(roles["TurnManager"] + 24)
    syms = methods(path or AND)[0]
    counter, table = symbols(path or AND)
    direct = serializer(syms, table, mode)
    [thread] = [pc for pc, v in table.items() if "rand::rngs::thread::thread_rng" in v]
    attach(m, thread, True, bytes(range(32)))
    [remote] = arm_targets(
        ((pc, n) for pc, v in table.items() for n in v),
        "::GraphwarRemoteEventHandler>::handle_client_remote_event::<std::net::tcp::TcpStream>",
    )
    deliver(m, 30, "GameStateInfo", dict(game_state="Setup"))
    m.invoke(m.pump, m.handler)
    m.wr(g + 284, b"\x01")
    for conn in (11, 22):
        m.invoke(syms["GameStateManager::request_new_player"].start, g, conn)
        m.invoke(m.pump, m.handler)
    require(m.u32(counter) == 72, "room cursor")
    request, text, stream = m.alloc(72), m.alloc(128), m.alloc(32)

    def send(conn, tag, kind, data):
        msg = dumps({kind: data}, separators=(",", ":")).encode("ascii")
        require(len(msg) <= 128, "request length")
        m.wr(text, msg)
        m.decode_event(request, text, len(msg))
        require(m.rq(request) == HIGH + tag, ("decode", kind))
        m.invoke(remote, conn, request, stream, g + 216, g + 224)

    def state():
        return tuple(m.rd(mm + 24, 3) + m.rd(turn + 112, 1) + m.rd(g + 286, 3))

    initial = state()
    require(initial[:5] == (1, 3, 0, 0, 0) and initial[-1] == 1, "initial modes")
    result = []
    for i in range(12):
        lock = bool(i // 2 % 2)
        for conn in (22, 11):
            before = state()
            for tag, k in enumerate(ROTATIONS, 18):
                send(conn, tag, k + "ModeChangeRequest", {})
            send(conn, 68, "LockRequest", {"lock": lock})
            raw = serialize_queue(m, syms, direct)
            if conn == 22:
                require(not raw and state() == before, "non-leader")
                continue
            events = [
                {k + "ModeInfo": {k.lower() + "_mode": vals[i % len(vals)]}}
                for k, vals in ROTATIONS.items()
            ]
            if mode != "same" or lock != before[4]:
                events.append({"LockInfo": {"lock": lock}})
            require(list(map(loads, raw)) == events, ("queue", mode, i, raw))
            result.extend(raw)
            now = (
                (i + 2) % 6,
                (2 - i) % 4,
                (i + 1) % 2,
                (i + 1) % 2,
                int(lock),
                initial[-2],
                1,
            )
            require(state() == now and not m.rq(m.queue + 72), "mode fields")
            m.invoke(m.pump, m.handler)
            require(
                state() == now and not m.rq(m.queue + 48) and not m.rq(m.queue + 72),
                "subscriber state",
            )
    return result, initial[-2]


def verify(dump=False):
    ref, w = setup(None, "original")
    digest = sha256(b"\n".join(ref)).hexdigest()

    require(
        w == 3
        and digest
        == "3e3b630a7833bfe1db42555c5332319c91c61695143b4c206e991718f5a1604b",
        "mode events",
    )
    rows = b"\n".join(ref) + b"\n"
    if dump:
        print(rows.decode("ascii"), end="")
    else:
        require(EVENTS.read_bytes() == rows, "room fixture")
        print("original", len(ref), w, digest)
    return ref


def players(profile, root, ref):
    require(profile in ("arm96", "arm99"), "profile")
    for mode in variants(profile):
        got, w = setup(root / (mode + ".so"), mode)
        want = ref
        if mode == "same":
            want = [
                packet
                for j, packet in enumerate(ref)
                if j % 5 != 4 or j // 5 in (2, 4, 6, 8, 10)
            ]
        require(
            got == want and w == (3 if profile == "arm96" else 255), (profile, mode, w)
        )
        print(profile, mode, len(got), w)


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    g = cli.add_mutually_exclusive_group(required=True)
    g.add_argument("--dump", action="store_true")
    g.add_argument("--check", action="store_true")
    g.add_argument("--players", nargs=2, metavar=("PROFILE", "FOLDER"))
    opt = cli.parse_args()
    ref = verify(opt.dump)
    if opt.players:
        players(opt.players[0], Path(opt.players[1]), ref)

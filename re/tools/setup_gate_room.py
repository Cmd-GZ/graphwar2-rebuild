"""Drive the Android registry up to the terrain and turn calls, stopping at their entries."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from unicorn import (
    UC_HOOK_CODE,
    UC_HOOK_MEM_WRITE,
    UC_HOOK_MEM_READ,
    arm64_const as arm,
)
from guest_random import attach
from roster_room import Room, AND, registry, methods, symbols
from history_recording_pair import arm_targets
from ending_room import deliver
from desktop_history_vm import HIGH, MASK
from itch_reference import require
from setup_gate_history import (
    STANDARD,
    plan,
    variants,
    cases,
    BUCKETS,
    q,
    init,
    init_table,
)


def setup(path, mode):
    m = Room(path)
    m.open_client()
    roles = {n: p for p, n in registry(m, path).items()}
    require(len(roles) == 22, "registry")
    g = roles["GameStateManager"]
    syms = methods(path or AND)[0]
    counter, table = symbols(path or AND)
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

    msg = b'{"GameStartRequest":{}}'
    m.wr(text, msg)

    def send(conn):
        m.decode_event(request, text, len(msg))
        require(m.rq(request) == HIGH + 31, "decode")
        m.invoke(remote, conn, request, stream, g + 216, g + 224)

    team, sol, tgt = [roles[name + "Manager"] for name in ("Team", "Soldier", "Target")]
    data = m.rq(team + 24)
    sc, tc, mc = [m.alloc(512) + 256 for _ in range(3)]
    rm = m.alloc(16)
    m.wr(rm, q(989))

    # Keep the client registry live and replace only the three entity tables.
    def seed(row):
        ss, ts = row["soldiers"], row["targets"]
        m.wr(g + 288, bytes((row["phase"],)))
        m.wr(g + 144, q(2, rm, row["pending"]))
        mapping = {
            10: 0,
            11: 1,
            **{
                i: t
                for seq, base in ((ss, 50), (ts, 100))
                for i, t in enumerate(seq, base)
                if t is not None
            },
        }
        init(m.uc, data + 24, mc, mapping)
        for rc, ctrl, width, seq, base in ((sol, sc, 8, ss, 50), (tgt, tc, 4, ts, 100)):
            init_table(
                m.uc,
                rc - 24,
                ctrl,
                width,
                [(BUCKETS[i], base + i) for i in range(len(seq))],
            )

    gen = "LevelGenerator::generate_level" + ("_custom" if mode == "only" else "")
    points = {
        "entry": "GameStateManager::setup_and_start_game",
        "query": "TeamManager::get_team",
        "terrain": gen,
        "start": "GameStateManager::start_game",
    }
    root = m.rq(g + 224)
    require((m.rq(g + 216), m.rq(m.queue), m.rq(root + 8)) == (m.queue, 24, 20), "host")
    events = []

    def hook(u, p, n, key):
        a = u.reg_read(arm.UC_ARM64_REG_X0)
        b = u.reg_read(arm.UC_ARM64_REG_X1)
        require(m.rq(g - 8) == (MASK if conn else 0), (key, "state borrow"))
        late = key in ("terrain", "start")
        live = int(late and (mode != "scope" or key != "start"))
        add = int(mode == "only" and key == "terrain")
        require(
            m.rq(m.queue) == 24 + live and m.rq(root + 8) == 20 + live + add,
            (key, "generator references"),
        )
        if key == "query":
            require(a == team and m.rq(team - 8) == 1, "query")
            key += str(b & 0xFFFFFFFF)
        elif key == "terrain":
            require(m.rq(a) == root and m.rq(a + 8) == m.queue, "terrain host")
        else:
            require(a == g, "root")
        events.append(key + str(live) if late else key)
        if late:
            u.reg_write(arm.UC_ARM64_REG_PC, u.reg_read(arm.UC_ARM64_REG_LR))

    for label, name in points.items():
        pc = syms[name].start
        m.uc.hook_add(UC_HOOK_CODE, hook, label, begin=pc, end=pc)

    def strong(u, t, p, n, v, role):
        require(n == 8 and (m.rq(p), v & MASK) in ((1, 2), (2, 1)), ("handle", role, v))
        events.append(("get" if v == 2 else "drop") + role)

    def read(u, t, p, n, v, _):
        if p == g + 160:
            require(n == 8, "pending read")
            events.append("pending")
        else:
            require(n == 4, "id width")
            events.append("id" + str(m.u32(p)))

    for addr, end in ((sc - 256, sc - 1), (tc - 128, tc - 1), (g + 160, g + 167)):
        m.uc.hook_add(UC_HOOK_MEM_READ, read, begin=addr, end=end)

    def loan(u, t, p, n, v, k):
        require(n == 8 and (m.rq(p), v & MASK) in ((0, 1), (1, 0)), ("borrow", k, v))
        events.append(("+" if v else "-") + k)

    for k, addr in zip("MST", (team, sol, tgt)):
        m.uc.hook_add(UC_HOOK_MEM_WRITE, strong, k, begin=addr - 24, end=addr - 17)
        m.uc.hook_add(UC_HOOK_MEM_WRITE, loan, k, begin=addr - 8, end=addr - 1)
    m.uc.ctl_flush_tb()

    totals = []
    # Direct call, second connection, then room leader.
    for conn in (0, 22, 11):
        admitted = started = queries = pending = 0
        records = []
        for row in cases():
            seed(row)
            before = m.rd(g, 296)
            events.clear()
            if conn:
                send(conn)
            else:
                m.invoke(syms[points["entry"]].start, g)
            require(
                m.rd(g, 296) == before
                and not m.rq(m.queue + 48)
                and not m.rq(m.queue + 72),
                "side effect before terrain",
            )
            require(
                m.rq(m.queue) == 24 and m.rq(root + 8) == 20 and not m.rq(g - 8),
                "retain",
            )
            require(
                all(m.rq(x - 24) == 1 and not m.rq(x - 8) for x in (team, sol, tgt)),
                "final handles",
            )
            expected = []
            if conn == 0 or (conn == 11 and row["phase"] == 1):
                seq = plan(
                    row["soldiers"],
                    row["targets"],
                    mode,
                    row["pending"],
                    mode == "only",
                )
                expected = ["entry"] + [
                    k + str(int(mode != "scope" or k != "start"))
                    if k in ("terrain", "start")
                    else k
                    for k in seq
                    if not k.startswith("team") and k[1:] not in ("Q", "W")
                ]
            require(events == expected, (mode, conn, row, events, expected))
            admitted += "entry" in events
            started += any(k.startswith("start") for k in events)
            queries += sum(e.startswith("query") for e in events)
            pending += "pending" in events
            records.append(" ".join(events))
        digest = sha256("\n".join(records).encode()).hexdigest()
        print(mode, conn, admitted, started, queries, pending, digest)
        totals.append((admitted, started, queries, pending, digest))
    return totals


def compare(ref, actual, mode):
    for index, (before, after) in enumerate(zip(ref, actual, strict=True)):
        unchanged = index == 1 or mode in STANDARD
        require((before[-1] == after[-1]) == unchanged, (mode, index, "ordering"))
        require((before[1] == after[1]) == (mode != "pending" or index == 1), "result")


def main(options):
    ref = setup(None, "original")
    require(
        [row[:4] for row in ref] == [(192, 48, 496, 96), (0, 0, 0, 0), (24, 6, 62, 12)],
        "original counts",
    )
    require(
        [row[-1] for row in ref]
        == [
            "889ca8ea5473cfac2c7ff580cddedc20e188d7aadc5f11c5065eb55a742d5ce3",
            "7d8a02e41395f634fbfac5da0f174f17e6726b6ffc965a3581d8d59ed3cb6028",
            "d671e1c1f6073bd66db1b9eea974513588ccc2672a252bdc69e965465c7e22f2",
        ],
        "original traces",
    )
    if options.players:
        profile, folder = options.players
        require(profile in ("arm96", "arm99"), "profile")
        for mode in variants(profile):
            actual = setup(Path(folder) / (mode + ".so"), mode)
            compare(ref, actual, mode)


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    group = cli.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true")
    group.add_argument("--players", nargs=2, metavar=("PROFILE", "FOLDER"))
    main(cli.parse_args())

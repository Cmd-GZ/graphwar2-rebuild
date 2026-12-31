"""Interleave soldier-count writes before pumping the real Android subscribers."""

from argparse import ArgumentParser
from hashlib import sha256
from json import loads
from pathlib import Path
from unicorn import arm64_const as arm
from crossarch_emu import MAGIC
from ending_room import deliver
from guest_random import attach
from itch_reference import require
from linux_oracle import LinuxOracle
from opening_action_layout import symbols
from opening_player import AND, Room, registry, methods
from roster_room import serialize_queue, serializer

BATCHES = ((7,), (2, 2, 5), (2, 5), (0, 0), (7,), (2,), (2,), (2,), (0,))
REMAINING = (5, 4, 4, 3, 5, 4, 3, 2, 1)


def run(path=None, mode="original"):
    m = Room(path)
    m.open_client()
    roles = {name: p for p, name in registry(m, path).items()}
    require(len(roles) == 22, "registry")
    g = roles["GameStateManager"]
    sm = roles["SoldierManager"]
    counter, table = symbols(path or AND)
    syms = methods(path or AND)[0]
    direct = serializer(syms, table, mode)
    [thread] = [p for p, v in table.items() if "rand::rngs::thread::thread_rng" in v]
    attach(m, thread, True, bytes(range(32)))

    def invoke(pc, *args):
        m.invoke(pc, *args)
        require(m.uc.reg_read(arm.UC_ARM64_REG_PC) == MAGIC, "guest return")

    def drain():
        invoke(m.pump, m.handler)
        require(
            not any(m.rq(p) for p in (g + 160, m.queue + 48, m.queue + 72)),
            "pending entries",
        )

    def army():
        order = [(m.u32(p), m.u32(p + 4)) for p in LinuxOracle.buckets(m, sm + 24, 8)]
        require(
            all(p == 70 for _, p in order) and len(dict(order)) == len(order),
            "soldier table",
        )
        return [k for k, _ in order]

    deliver(m, 30, "GameStateInfo", dict(game_state="Setup"))
    drain()
    m.wr(g + 284, b"\x01")
    require(m.u32(counter) == 70, "opening cursor")
    invoke(syms["GameStateManager::request_new_player"].start, g, 123)
    drain()
    cursor = 71
    require(not army() and m.u32(counter) == cursor, "initial roster")
    packets = []
    for batch, count in zip(BATCHES, REMAINING, strict=True):
        pending = []
        expected = []
        for want in batch:
            before = army()
            target = set(before)
            if len(before) > want:
                for _ in range(len(before) - want):
                    pending.append(before[-1])
                    expected.append(dict(EntityRemoved=dict(entity_id=before[-1])))
            for _ in range(len(before), min(5, want)):
                target.add(cursor)
                expected.extend(
                    [
                        dict(SoldierInfo=dict(soldier_id=cursor, player_id=70)),
                        dict(TeamInfo=dict(entity_id=cursor, team="Team1")),
                        dict(
                            EntityEffectInfo=dict(
                                entity_id=cursor, effect_type="DeathEffect"
                            )
                        ),
                    ]
                )
                cursor += 1
            invoke(syms["GameStateManager::set_player_num_soldiers"].start, g, 70, want)
            removed = [m.u32(m.rq(g + 152) + 4 * i) for i in range(m.rq(g + 160))]
            require(
                removed == pending
                and set(army()) == target
                and m.u32(counter) == cursor,
                "request state",
            )
            require(
                not m.rq(m.queue + 72) and m.rq(m.queue + 48) == len(expected),
                "queue lengths",
            )
        raw = serialize_queue(m, syms, direct)
        require(
            list(map(loads, raw)) == expected, ("event bytes", batch, raw, expected)
        )
        packets.extend(raw)
        drain()
        require(
            set(army()) == target.difference(pending)
            and len(army()) == count
            and m.u32(counter) == cursor,
            "dispatch",
        )
    return packets


def verify():
    ref = run()
    digest = sha256(b"\n".join(ref)).hexdigest()
    print("original", len(ref), digest)
    require(
        digest == "f05af92eebf5e606ee64c8ac1c5ee57447187606a948c5294e8130bff623242f",
        "Android count events",
    )
    return ref


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    g = cli.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true")
    g.add_argument("--players", nargs=2, metavar=("PROFILE", "FOLDER"))
    opt = cli.parse_args()
    ref = verify()
    if opt.players:
        profile, root = opt.players
        require(profile in ("arm96", "arm99"), "profile")
        modes = ["baseline", "candidate"]
        if profile == "arm96":
            modes += [
                "unit7",
                "only",
                "grouped",
                "range",
                "elif",
                "short",
                "cap",
                "narrow",
            ]
        for mode in modes:
            require(run(Path(root) / (mode + ".so"), mode) == ref, (profile, mode))
            print(profile, mode, len(ref))

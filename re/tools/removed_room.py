"""Drive real EntityRemoved subscriptions in the Android client module registry."""

from argparse import ArgumentParser
from dataclasses import dataclass
from struct import unpack, pack
from unicorn import UC_HOOK_CODE, arm64_const as arm
from crossarch_emu import MAGIC
from desktop_history_vm import HIGH, MASK
from ending_room import deliver
from opening_player import AND, Room, registry, methods
from itch_reference import require

WATCH = ("GameState", "Player", "PlanePos", "Soldier", "Life")
ROSTER = (47, 48, 47, 47, 47, 47)


def setup():
    yield 30, "GameStateInfo", dict(game_state="Setup")
    for i in (47, 48):
        yield 13, "PlayerInfo", dict(player_id=i, connection_id=i + 100)
    for j, owner in enumerate(ROSTER, 57):
        yield 15, "SoldierInfo", dict(soldier_id=j, player_id=owner)
        if j != 60:
            yield 27, "LifeInfo", dict(entity_id=j, alive=j != 59)
        if j != 61:
            yield (
                26,
                "PosInfo",
                dict(entity_id=j, pos_x=j + 0.5, pos_y=-j - 0.25, radius=1.25),
            )


@dataclass(frozen=True)
class Run:
    direct: tuple
    reason: tuple
    rounds: tuple


def observe(path=None):
    m = Room(path)
    m.open_client()
    roles = {k: p for p, k in registry(m, path).items()}
    require(len(roles) == 22, "registry")
    syms = methods(path or AND)[0]
    g = roles["GameStateManager"]

    def pump():
        m.invoke(m.pump, m.handler)
        require(
            m.uc.reg_read(arm.UC_ARM64_REG_PC) == MAGIC
            and m.rq(m.queue + 48) == m.rq(m.queue + 72) == m.rq(m.queue + 16) == 0,
            "drain",
        )
        require(
            all(m.rq(roles[key + "Manager"] - 8) == 0 for key in WATCH),
            "subscriber returned",
        )

    for row in setup():
        deliver(m, *row)
        pump()
    require(m.rd(g + 284, 1) == b"\x00" and m.rd(g + 288, 1) == b"\x01", "Setup client")
    trace = []
    reason = []

    def hit(u, p, n, key):
        a, b = u.reg_read(arm.UC_ARM64_REG_X0), u.reg_read(arm.UC_ARM64_REG_X1)
        tag = m.rq(b) - HIGH
        if key != "queue":
            require(a == roles[key + "Manager"] and tag == 14, "subscription")
            trace.append((key, unpack("<I", m.rd(b + 8, 4))[0]))
        elif tag == 44:
            trace.append(("death", m.rd(b + 8, 25)))
        elif tag == 14:
            trace.append(("remove", unpack("<I", m.rd(b + 8, 4))[0]))
        else:
            require(tag == 6, "extra event")
            reason.append(m.rq(b + 8))
            trace.append(("disconnect", unpack("<I", m.rd(b + 32, 4))[0]))

    for key in (*WATCH, "queue"):
        name = (
            "EventQueue::add_event"
            if key == "queue"
            else key + "Manager::handle_entity_removed_event"
        )
        addr = syms[name].start
        m.uc.hook_add(UC_HOOK_CODE, hit, key, begin=addr, end=addr)
    m.uc.ctl_flush_tb()
    direct = []
    rounds = []
    for who in (47, 47, 48, 57):
        trace.clear()
        deliver(m, 14, "EntityRemoved", dict(entity_id=who))
        require(
            m.rq(m.queue + 48) == 1 and m.rq(m.queue + 72) == 0, "input queue length"
        )
        slot = m.rq(m.queue + 32) + 72 * m.rq(m.queue + 40)
        require(m.rd(slot, 12) == pack("<QI", HIGH + 14, who), "queued owner")
        require(trace in ([], [("remove", who)]), "remote dispatch")
        direct.append(bool(trace))
        trace.clear()
        pump()
        rounds.append(tuple(trace))
    return Run(tuple(direct), tuple(reason), tuple(rounds))


def death(j, effect):
    return ("death", pack("<ddIIB", j + 0.5, -j - 0.25, effect, 0, 1))


def expected():
    def group(owner, deaths=(), soldiers=()):
        result = [("GameState", owner), *deaths, ("Player", owner)]
        if soldiers:
            result.append(("disconnect", owner + 100))
        result.extend((("PlanePos", owner), ("Soldier", owner)))
        result.extend(("remove", j) for j in soldiers)
        result.append(("Life", owner))
        result.extend((key, j) for j in soldiers for key in WATCH)
        return tuple(result)

    return (
        group(47, (death(62, 70), death(57, 71)), (61, 60, 62, 57, 59)),
        group(47),
        group(48, (death(58, 72),), (58,)),
        group(57),
    )


def reference():
    original = observe()
    require(
        original == Run((False,) * 4, (HIGH,) * 2, expected()),
        ("room reference", original),
    )
    return original


def check_room(ref, other, profile, label):
    require(other.rounds == ref.rounds, "callback order or payload")
    require(other.direct == (label != "only",) * 4, "input enqueue call")
    require(
        other.reason == ((MASK if profile.startswith("arm99") else HIGH),) * 2,
        "None sentinel",
    )


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--check", required=True, action="store_true")
    cli.parse_args()
    reference()
    print("22 modules, four removals and three death events.")

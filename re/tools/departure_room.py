"""Run removals through the Android client registry, with controlled local inputs."""

from argparse import ArgumentParser
from dataclasses import dataclass
from json import dumps
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, arm64_const as arm
from crossarch_emu import MAGIC
from desktop_history_vm import HIGH, MASK
from ending_room import deliver
from itch_reference import require
from opening_player import Room, registry, methods, AND
from removed_room import setup
from departure_history import METHODS


@dataclass(frozen=True)
class Round:
    added: tuple
    callbacks: tuple
    pending: tuple
    counts: tuple


def observe(path=None):
    """Add three local disconnects and invoke both removals directly.

    Record the new packets at queue release, excluding each input itself.
    These are client subscriptions, not the server-to-client wire dispatcher.
    """
    m = Room(path)
    m.open_client()
    roles = {label: p for p, label in registry(m, path).items()}
    require(len(roles) == 22, "registry")
    g, q = roles["GameStateManager"], m.queue
    players = roles["PlayerManager"]
    soldiers = roles["SoldierManager"]

    def pump():
        m.invoke(m.pump, m.handler)
        require(
            m.uc.reg_read(arm.UC_ARM64_REG_PC) == MAGIC
            and not any(
                m.rq(p)
                for p in (
                    q + 48,
                    q + 72,
                    q + 16,
                    g - 8,
                    g + 160,
                    players - 8,
                    soldiers - 8,
                )
            ),
            "module return",
        )

    for row in setup():
        deliver(m, *row)
        pump()
    for who, owner in [(49, 147), (50, 155), (51, 156)]:
        deliver(m, 13, "PlayerInfo", dict(player_id=who, connection_id=owner))
        pump()
    require(
        m.rd(g + 284, 1) == bytes(1) and m.rd(g + 288, 1) == bytes([1]), "Setup client"
    )
    syms = methods(path or AND)[0]
    entry = {k: syms["GameStateManager::" + fn].start for k, fn in METHODS.items()}
    entry["removed"] = syms["GameStateManager::handle_entity_removed_event"].start
    add = syms["EventQueue::add_event"].start
    appended, seen = [], []
    last = None

    def packet(p):
        tag = m.rq(p) - HIGH
        if tag == 6:
            return tag, m.u32(p + 32)
        if tag == 14:
            return tag, m.u32(p + 8)
        if tag == 44:
            return tag, m.u32(p + 24)
        require(tag == 73, ("unexpected", tag))
        return (tag,)

    def watch(u, t, p, n, v, _):
        nonlocal last
        require(n == 8 and p == q + 16, "loan")
        size = m.rq(q + 48)
        if v & MASK == MASK:
            require(last is None, "nested loan")
            last = size
        elif v == 0 and last is not None:
            require(abs(size - last) <= 1 and m.rq(q + 72) == 0, "queue")
            if size > last:
                idx = (m.rq(q + 40) + size - 1) % m.rq(q + 24)
                appended.append(packet(m.rq(q + 32) + 72 * idx))
            last = None

    def enter(u, p, n, k):
        a, b = u.reg_read(arm.UC_ARM64_REG_X0), u.reg_read(arm.UC_ARM64_REG_X1)
        require(a == g and k != "execute", "client callback")
        if k in ("leave", "removed"):
            seen.append(packet(b))
        else:
            seen.append(k)

    m.uc.hook_add(UC_HOOK_MEM_WRITE, watch, begin=q + 16, end=q + 16)
    for k, addr in entry.items():
        m.uc.hook_add(UC_HOOK_CODE, enter, k, begin=addr, end=addr)
    m.uc.ctl_flush_tb()
    result = []
    for k, i in (
        ("last", 47),
        ("last", 100),
        ("leave", 147),
        ("leave", 147),
        ("leave", 156),
        ("all", 0),
        ("all", 0),
    ):
        appended.clear()
        seen.clear()
        if k == "leave":
            buf = dumps(
                {"ConnectionRemoved": dict(connection_id=i, reason=None)},
                separators=(",", ":"),
            ).encode("ascii")
            p = m.alloc(len(buf))
            m.wr(p, buf)
            event = m.alloc(72)
            m.decode_event(event, p, len(buf))
            require(packet(event) == (6, i), "connection")
            m.invoke(add, q + 24, event)
        else:
            m.invoke(entry[k], g, i)
        require(m.uc.reg_read(arm.UC_ARM64_REG_PC) == MAGIC, "direct return")
        before = tuple(m.u32(m.rq(g + 152) + 4 * j) for j in range(m.rq(g + 160)))
        pump()
        require(last is None, "released")
        result.append(
            Round(
                tuple(appended),
                tuple(seen),
                before,
                (m.rq(players + 48), m.rq(soldiers + 48)),
            )
        )
    return result


def expected():
    gone = tuple((14, i) for i in (61, 60, 62, 57))
    players = ((14, 49), (14, 47))
    empty = Round((), ("all",), (), (0, 0))
    return [
        Round(((14, 59),), ("last", (14, 59)), (59,), (5, 5)),
        Round((), ("last",), (), (5, 5)),
        Round(
            (*players, (73,), (44, 70), (44, 71), (6, 147), *gone),
            ((6, 147), *players, (6, 147), *gone),
            (),
            (3, 1),
        ),
        Round((), ((6, 147),), (), (3, 1)),
        Round(((14, 51), (6, 156)), ((6, 156), (14, 51), (6, 156)), (), (2, 1)),
        Round(
            ((14, 50), (14, 48), (6, 155), (44, 72), (6, 148), (14, 58)),
            ("all", (14, 50), (14, 48), (6, 155), (6, 148), (14, 58)),
            (50, 48),
            (0, 0),
        ),
        empty,
    ]


def reference():
    original = observe()
    require(original == expected(), ("reference room", original))
    return original


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--check", required=True, action="store_true")
    cli.parse_args()
    reference()
    print(
        "22 client modules, seven inputs, 19 derived packets, five players and six soldiers removed."
    )

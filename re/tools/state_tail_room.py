"""Follow three GameState subscriptions using real decoded messages in an Android client."""

from argparse import ArgumentParser
from dataclasses import dataclass
from struct import unpack
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, arm64_const as arm
from crossarch_emu import MAGIC
from desktop_history_vm import HIGH, MASK
from ending_room import deliver
from itch_reference import require
from opening_player import Room, registry, methods, AND
from removed_room import setup
from state_tail_history import MEMBERS, TAGS


@dataclass(frozen=True)
class RoomTrace:
    additions: tuple
    callbacks: tuple
    calls: tuple


def feeds():
    for name in ("bot_A", "Bot_", "bot_"):
        yield 51, "SkinGraphicsInfo", dict(entity_id=47, graphics_str=name)
    yield 71, "ChatMessage", dict(entity_id=47, message="-skip")
    yield 24, "TeamInfo", dict(entity_id=57, team="Team1")
    yield 35, "FunctionInfo", dict(owner_id=57, function="x", corrected_function=None)
    for state in (None, "CalculatingResults", "SynchronizingResults"):
        if state:
            yield 30, "GameStateInfo", dict(game_state=state)
        yield (
            37,
            "FunctionPoints",
            dict(owner_id=57, start_x=0.0, start_y=0.0, end_x=0.5),
        )


def packet(m, p):
    tag = m.rq(p) - HIGH
    if tag in (51, 71):
        n = m.rq(p + 24)
        require(0 < n <= 5, "text size")
        return tag, m.u32(p + 32), m.rd(m.rq(p + 16), n)
    if tag == 37:
        return tag, m.u32(p + 32), m.rd(p + 8, 24)
    if tag == 56:
        return tag, *unpack("<IB", m.rd(p + 8, 5))
    require(tag in (38, 24, 35, 30), ("unexpected tag", tag))
    return (tag,)


def observe(path=None):
    m = Room(path)
    m.open_client()
    roles = {k: p for p, k in registry(m, path).items()}
    require(len(roles) == 22, "module count")
    g = roles["GameStateManager"]
    q = m.queue
    for row in setup():
        deliver(m, *row)
        m.invoke(m.pump, m.handler)
    require(m.rd(g + 284, 1) == b"\0" and not m.rq(g + 136), "client")
    syms = methods(path or AND)[0]
    additions, callbacks, calls = [], [], []
    last = None

    def watch(u, t, p, n, v, _):
        nonlocal last
        require(n == 8 and p == q + 16, "queue loan")
        size = m.rq(q + 48)
        if v & MASK == MASK:
            require(last is None, "nested queue write")
            last = size
        elif v == 0 and last is not None:
            require(abs(size - last) <= 1 and m.rq(q + 72) == 0, "primary queue only")
            if size > last:
                idx = (m.rq(q + 40) + size - 1) % m.rq(q + 24)
                additions.append(packet(m, m.rq(q + 32) + 72 * idx))
            last = None

    def enter(u, p, n, k):
        a, b = u.reg_read(arm.UC_ARM64_REG_X0), u.reg_read(arm.UC_ARM64_REG_X1)
        if k == "queue":
            require(a == q + 24, "queue receiver")
            calls.append(m.rq(b) - HIGH)
        else:
            require(a == g and m.rq(b) == HIGH + TAGS[k], "callback receiver")
            callbacks.append((m.rd(g + 288, 1)[0], packet(m, b)))

    m.uc.hook_add(UC_HOOK_MEM_WRITE, watch, begin=q + 16, end=q + 16)
    for k in (*TAGS, "queue"):
        label = (
            "EventQueue::add_event"
            if k == "queue"
            else "GameStateManager::" + MEMBERS[k]
        )
        addr = syms[label].start
        m.uc.hook_add(UC_HOOK_CODE, enter, k, begin=addr, end=addr)
    m.uc.ctl_flush_tb()
    for row in feeds():
        deliver(m, *row)
        require(m.rq(q + 48) == 1, "one queued input")
        m.invoke(m.pump, m.handler)
        require(
            m.uc.reg_read(arm.UC_ARM64_REG_PC) == MAGIC
            and last is None
            and not any(m.rq(p) for p in (q + 48, q + 72, q + 16, g - 8, g + 136)),
            "return and drain",
        )
    return RoomTrace(tuple(additions), tuple(callbacks), tuple(calls))


def expected():
    effects = [(56, i, 3) for i in (61, 60, 62, 57, 59)]
    a, b, c = [(51, 47, t) for t in (b"bot_A", b"Bot_", b"bot_")]
    vote = (71, 47, b"-skip")
    shot = (37, 57, bytes(16) + bytes.fromhex("dcccccccccccdf3f"))
    return (
        (
            a,
            *effects,
            b,
            c,
            *effects,
            vote,
            (24,),
            (35,),
            shot,
            (30,),
            shot,
            (38,),
            (30,),
            shot,
            (38,),
        ),
        ((1, a), (1, b), (1, c), (1, vote), (1, shot), (3, shot), (4, shot)),
    )


def reference():
    ref = observe()
    require((ref.additions, ref.callbacks) == expected(), ("subscription trace", ref))
    require(
        ref.calls == tuple(row[0] for row in ref.additions if row[0] != 71),
        "reference queue entries",
    )
    return ref


def check_room(ref, other, direct):
    require(
        other.additions == ref.additions and other.callbacks == ref.callbacks,
        "room payload or callback",
    )
    targets = ref.calls if direct else tuple(row[0] for row in ref.additions)
    require(other.calls == targets, "room queue entry")


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--check", action="store_true", required=True)
    cli.parse_args()
    reference()
    print("22 modules, 11 messages, 23 releases after a push and seven callbacks.")

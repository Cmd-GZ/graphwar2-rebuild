"""Deliver local connection events in the real Android client registry.

The input uses the in-memory event queue. This does not simulate a socket.
"""

from argparse import ArgumentParser
from json import dumps
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, arm64_const as arm
from crossarch_emu import MAGIC
from desktop_history_vm import HIGH, MASK
from ending_room import deliver
from itch_reference import require
from opening_player import Room, registry, methods, AND
from pending_state_history import q
from admission_history import TEXT


def observe(path=None):
    m = Room(path)
    m.open_client()
    roles = {label: p for p, label in registry(m, path).items()}
    require(len(roles) == 22, "registry")
    g, queue = roles["GameStateManager"], m.queue
    players = roles["PlayerManager"]

    def pump():
        m.invoke(m.pump, m.handler)
        require(
            m.uc.reg_read(arm.UC_ARM64_REG_PC) == MAGIC
            and not any(
                m.rq(p)
                for p in (queue + 48, queue + 72, queue + 16, g - 8, players - 8)
            ),
            "registry returned",
        )

    def fill(i):
        deliver(m, 13, "PlayerInfo", dict(player_id=i, connection_id=i + 100))
        pump()

    def state(phase):
        deliver(m, 30, "GameStateInfo", dict(game_state=phase))
        pump()

    def name(p):
        return bytes(m.rd(m.rq(p + 8), m.rq(p + 16))) if m.rq(p + 16) else b""

    def roster():
        return tuple(m.u32(m.rq(g + 32) + 4 * j) for j in range(m.rq(g + 40)))

    state("Setup")
    for i in range(1, 10):
        fill(i)
    require(
        m.rd(g + 284, 1) == bytes(1) and m.rd(g + 288, 1) == bytes([1]), "Setup client"
    )
    syms = methods(path or AND)[0]
    entry = {
        k: syms["GameStateManager::" + fn].start
        for k, fn in (
            ("join", "handle_new_connection_event"),
            ("set", "set_name"),
            ("leave", "handle_connection_removed_event"),
        )
    }
    add = syms["EventQueue::add_event"].start
    seen, appended = [], []
    last = None

    def packet(p):
        tag = m.rq(p) - HIGH
        if tag == 5:
            return tag, m.u32(p + 8)
        if tag == 13:
            return tag, m.u32(p + 8), m.u32(p + 12)
        if tag == 6:
            return tag, m.u32(p + 32)
        if tag in (30, 45, 46, 47, 48):
            return tag, m.rd(p + 8, 1)[0]
        if tag == 29:
            return tag, name(p + 8)
        raise ValueError(("unexpected", tag))

    def watch(u, t, p, n, v, _):
        nonlocal last
        size = m.rq(queue + 48)
        if v & MASK == MASK:
            require(last is None, "nested loan")
            last = size
        elif v == 0 and last is not None:
            require(abs(size - last) <= 1 and m.rq(queue + 72) == 0, "queue length")
            if size > last:
                idx = (m.rq(queue + 40) + size - 1) % m.rq(queue + 24)
                appended.append((packet(m.rq(queue + 32) + 72 * idx), roster()))
            last = None

    def enter(u, p, n, k):
        a, b = u.reg_read(arm.UC_ARM64_REG_X0), u.reg_read(arm.UC_ARM64_REG_X1)
        require(a == g, "callback")
        seen.append((k, name(b) if k == "set" else packet(b)))

    m.uc.hook_add(UC_HOOK_MEM_WRITE, watch, begin=queue + 16, end=queue + 16)
    for k, pc in entry.items():
        m.uc.hook_add(UC_HOOK_CODE, enter, k, begin=pc, end=pc)
    m.uc.ctl_flush_tb()
    result = []
    for k, i in (
        ("set", TEXT),
        ("join", 301),
        ("join", 301),
        ("set", TEXT),
        ("lock", 303),
        ("set", b""),
        ("join", 302),
        ("full", 304),
        ("phase", 305),
        ("lock", 301),
    ):
        if k == "full":
            fill(10)
        if k == "phase":
            state("WaitingForFunctions")
        if k == "lock":
            state("Setup")
        m.wr(g + 286, bytes([k == "lock"]))
        seen.clear()
        appended.clear()
        if k == "set":
            ptr = m.alloc(18)
            if i:
                m.wr(ptr, i)
            arg = m.alloc(24)
            m.wr(arg, q(18, ptr, len(i)))
            m.invoke(entry[k], g, arg)
        else:
            raw = dumps(
                {"NewConnection": dict(connection_id=i)}, separators=(",", ":")
            ).encode()
            ptr = m.alloc(len(raw))
            m.wr(ptr, raw)
            ev = m.alloc(72)
            m.decode_event(ev, ptr, len(raw))
            require(packet(ev) == (5, i), "connection")
            m.invoke(add, queue + 24, ev)
        require(m.uc.reg_read(arm.UC_ARM64_REG_PC) == MAGIC, "input return")
        pump()
        require(last is None, "queue released")
        result.append(
            (tuple(seen), tuple(appended), roster(), name(g), m.rq(players + 48))
        )
    return result


def expected():
    # Fixed registry salt and insertion order for this offline experiment.
    order = (1, 6, 2, 3, 8, 10, 5, 4, 9, 7)
    modes = ((47, 0), (45, 3), (46, 0), (48, 1))
    result = []
    members = ()
    name = TEXT

    def set_name(value):
        result.append(((("set", value),), (((29, value), members),), members, value, 9))

    def join(i, n, action):
        nonlocal members
        calls = [("join", (5, i))]
        posts = [((13, j, j + 100), members) for j in order if j <= n]
        if action == "admit":
            posts.extend([((30, 1), members), ((29, name), members)])
            members += (i,)
        elif action == "reject":
            posts.append(((6, i), members))
            calls.append(("leave", (6, i)))
        posts.extend((mode, members) for mode in modes)
        if action == "reject":
            members = tuple(j for j in members if j != i)
        result.append((tuple(calls), tuple(posts), members, name, n))

    set_name(name)
    join(301, 9, "admit")
    join(301, 9, "admit")
    set_name(name)
    join(303, 9, "reject")
    name = b""
    set_name(name)
    join(302, 9, "admit")
    join(304, 10, "full")
    join(305, 10, "reject")
    join(301, 10, "reject")
    return result


def reference():
    original = observe()
    require(original == expected(), "Android registry trace")
    return original


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--check", action="store_true", required=True)
    cli.parse_args()
    result = reference()
    print(
        f"22 client modules, {len(result)} inputs, {sum(len(row[1]) for row in result)} notifications."
    )

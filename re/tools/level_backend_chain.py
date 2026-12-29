#!/usr/bin/env python3
"""Follow a campaign button into the real 2.0.60 Linux / Android backends.

Use an in-memory root slot initialized exactly once. Exercise a first attempt
and a retry after an unavailable port. Script thread launches, the port
response and a ready player at the entrance to wait_for_players. No engine,
listener, worker thread, socket or filesystem access by either guest.
"""

import argparse
from collections import Counter
from struct import pack
from types import SimpleNamespace

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from unicorn.arm64_const import UC_ARM64_REG_PC as PC
from unicorn.x86_const import UC_X86_REG_RIP as RIP

from android_grid import symbols
from backend_connect_paths import ROLES, SITES
from client_connection_oracle import JOIN
from client_wait_oracle import HANDLER, PLAYERS, Wait
from game_client_oracle import ClientRuntime, PROFILE, SP
from level_key_sites import BUTTON, MASK, eq
from manager_constructor_oracle import ArmClient
from plane_state_oracle import GodotCalls
from server_lifetime_oracle import EMPTY, Server

PORT = 35245
KEY = b"level_1"
LOADS = ((0x3B2B31, 0x3B2B66, 0x3B2B8E), (0x3A8DAC, 0x3A8DDC, 0x3A8E04))
CHAIN = "start_server start local port report".split()
SUCCESS = "new send recorder install connect handler spawn refresh install_proxy install_proxy send setup wait collect level".split()
FAILED = "now print now print setup".split()


def validate(arm, rc, ok, events, reads, receivers, loans, writes):
    eq(events, CHAIN + (SUCCESS if ok else FAILED))
    eq(reads, [(pc, rc) for pc in LOADS[arm]])
    eq(receivers, [rc + 24] * 3)
    eq(loans, [MASK, 0] * 3)
    # Sum stores by receiver phase and byte. Port bookkeeping writes some
    # bytes in the freshly assigned server slot a second time.
    expected = [(1, 0x60, 128), (2, 0x80, 8)]
    if ok:
        expected.extend([(2, 0xD4, 4), (2, 0x1E0, 72), (2, 0xF8, 24)])
    eq(
        Counter(writes),
        Counter((turn, x) for turn, off, n in expected for x in range(off, off + n)),
    )


def controls(*args):
    # Replay corrupt *records*, never change a live guest.
    for index, change in (
        (3, lambda a: [*a[:2], "dispatch", *a[2:]]),
        (4, lambda a: [*a[:1], (a[1][0], a[1][1] + 24), *a[2:]]),
        (5, lambda a: [a[0], a[1] + 0x1E0, a[2]]),
        (6, lambda a: a[:-1]),
        (7, lambda a: a[:-1]),
    ):
        altered = list(args)
        altered[index] = change(args[index])
        try:
            validate(*altered)
        except AssertionError:
            continue
        raise AssertionError(("accepted altered observation", index))


class Threads(Server):
    def __init__(self, m):
        GodotCalls.__init__(self, m)
        self.captured = []
        self.steps = []
        self.hook(0x43A460, 0x48F80C, self.spawn)
        self.hook(0x45FCA0, 0x493BEC, self.detach)
        self.result = m.alloc(32)
        for site, name in m.imports.copy().items():
            if name == "pthread_detach":
                m.imports.pop(site)
                self.hook(site, site, self.on_detach)


def run(arm, retry, negative, frame_type=None):
    m = ArmClient() if arm else ClientRuntime(12345, None, True)
    z = Threads(m)
    s = "Android" if arm else "Linux"
    entry, *targets = SITES[s]
    t = dict(zip(ROLES, targets, strict=True))
    pc_reg = PC if arm else RIP
    if arm:
        names = {pc: name for pc, _, name in symbols(m)}
        for pc, name in (
            (0x3A6D48, "GraphwarRootNode::process_button_pressed"),
            (0x406C64, "GraphwarBackend::start_server"),
            (entry, "GraphwarBackend::start_client_to_local_server"),
            (0x406B4C, "GraphwarBackend::setup_level"),
            (0x407688, "GraphwarBackend::subscribe_to_event_with_id::{{closure}}"),
            (0x486970, "GraphwarEventHandler::process_events"),
        ):
            eq(names[pc].endswith("::" + name), True)
        profile = m.rc(176)
        for i, text in enumerate(PROFILE):
            val = text.encode()
            ptr = m.alloc(len(val))
            m.wr(ptr, val)
            m.wr(profile + 24 * (i + 1), pack("<3Q", len(val), ptr, len(val)))
    else:
        eq(m.rq(0x9BAC98), 0x3C2530)
        eq([m.rq(0x9BAA88 + i * 8) for i in range(3)], [0x5148A0, entry, 0x5147B0])
        profile = m.profile

    root = m.alloc(0x1800)
    m.wr(root, bytes(0x1800))
    field = root + 0x1668
    rc = m.rc(608)
    b = rc + 24
    m.wr(b, bytes(608))
    m.wq(field, rc)
    client, server = b + 0x1E0, b + 0x60
    z.slot = server

    def call(pc, *args):
        if arm:
            return m.call(pc, args, max_steps=2000000)
        return m.invoke_sparse(pc, *args)

    if arm:
        m.call(0x407D08, (profile,), sret=b, max_steps=2000000)
    else:
        call(0x515B30, b, profile)
    table = m.rq(b + 0x1D8)
    eq(m.rq(b + 0x1D0), profile)
    eq(m.u32(server), 4)
    eq(m.rq(client), 0)
    # The two normal PlayScreen subscriptions carry empty Weak receivers.
    # Their proxies are installed, never invoked on either startup path.
    subs = (0x84D408, 0x84D448) if arm else (0x953A68, 0x953AA8)
    for name, vt in zip((b"function_info_event", b"function_fire_event"), subs):
        arg = m.alloc(19)
        m.wr(arg, name)
        env = m.alloc(8)
        m.wq(env, MASK)
        call(0x406E80 if arm else 0x514B40, b, arg, 19, env, vt)
    eq(m.rq(table + 48), 2)
    button = m.alloc(len(BUTTON))
    m.wr(button, BUTTON)
    key = KEY
    data = m.alloc(len(key))
    m.wr(data, key)
    m.wr(root + 0xB0, pack("<3Q", len(key), data, len(key)))
    m.wr(field + 0x90, pack("<HH", 1, PORT))
    frame = frame_type(m, arm, root, rc, button) if frame_type else None
    initial = m.rd(root, 0x1800)
    ident = 0x8B4378 if arm else 0x9C10C0
    eq(m.u32(ident), 3)
    events, writes, reads, loans, receivers, tags, queues = [], [], [], [], [], [], []

    def read(u, kind, addr, n, value, _):
        if kind == UC_MEM_READ:
            eq((addr, n), (field, 8))
            reads.append((u.reg_read(pc_reg), m.rq(addr)))
        elif root <= addr < root + 0x1800:
            raise AssertionError(("root write", hex(addr - root)))
        elif addr == rc + 16:
            eq(n, 8)
            loans.append(value & MASK)
        else:
            eq((m.rq(rc + 16), len(loans) % 2), (MASK, 1))
            writes.extend((len(receivers), x - b) for x in range(addr, addr + n))

    m.uc.hook_add(UC_HOOK_MEM_READ, read, begin=field, end=field + 7)
    m.uc.hook_add(UC_HOOK_MEM_WRITE, read, begin=root, end=root + 0x17FF)
    m.uc.hook_add(UC_HOOK_MEM_WRITE, read, begin=rc, end=b + 607)

    def modules():
        return {m.types[add][0]: rcval for _, add, _, rcval in m.registry}

    def observe(name):
        events.append(name)
        eq((m.rq(field), m.rq(rc + 16)), (rc, MASK))
        if name in ("start_server", "local", "setup"):
            receivers.append(z.arg(0))
            eq(z.arg(0), b)
        if name == "start_server":
            eq((z.arg(1) & 65535, z.arg(2) & 65535), (1, PORT))
        if name == "local":
            eq((m.u32(server), m.rq(client)), (1, 0))
        if name == "refresh":
            eq(z.arg(0), b)
            eq(m.rq(client), queues[0] - 24)
        if name == "install_proxy":
            eq((z.arg(0), z.arg(1), m.rq(table + 16)), (table, client, 1))
        if name == "setup":
            eq((z.arg(1), z.arg(2)), (data, len(key)))
            eq(bool(m.rq(client)), port)
        if name == "port":
            eq(z.arg(0), server)
            z.check_capture()
        if name == "report":
            out = z.out()
            eq(m.rd(z.arg(0 if arm else 1), 16), m.rd(z.captured[-1], 16))
            if port:
                m.wr(out, pack("<QH", EMPTY, PORT))
            else:
                msg = b"Address already in use"
                ptr = m.alloc(len(msg))
                m.wr(ptr, msg)
                m.wr(out, pack("<3Q", len(msg), ptr, len(msg)))
            return out
        if name == "now":
            m.wr(z.out(), bytes(12))
        if name == "spawn":
            conn = modules()[HANDLER] + 24
            env = z.arg(5) if arm else m.rq(m.uc.reg_read(SP) + 8)
            eq(m.rd(env, 32), m.rd(conn + 8, 32))
            eq(m.rd(env + 32, 8), m.rd(conn + 48, 8))
            eq(m.rd(env + 40, 8), m.rd(conn + 72, 8))
            eq((m.rq(m.rq(env + 32)), m.rq(m.rq(env + 40))), (2, 2))
            m.wr(z.out(), JOIN)
            return z.out()
        if name == "handler":
            handler = modules()[HANDLER]
            eq((z.arg(0), m.rq(handler + 16)), (handler + 24, MASK))
        if name == "wait":
            # The third backend receiver is established before we supply
            # one ordinary connection and one of its players for collection.
            eq(z.arg(0), client)
            ids = modules()
            snapshot = SimpleNamespace(
                e=m,
                handler=ids[HANDLER],
                players=ids[PLAYERS],
                ctrl=m.alloc(16 * 8 + 32) + 16 * 8,
            )
            Wait.state(snapshot, 1, 7, [(70, 7)])
        if name == "send":
            tags.append(m.rq(z.arg(1)) - EMPTY)
            queues.append(z.arg(0))
        if name == "level":
            eq(z.arg(0), server)
            eq((z.arg(1), z.arg(2)), (data, len(key)))

    def trace(pc, name):
        m.uc.hook_add(UC_HOOK_CODE, lambda *_: observe(name), begin=pc, end=pc)

    def stub(linux, android, name):
        z.hook(linux, android, lambda: observe(name))

    trace(0x406C64 if arm else 0x5148A0, "start_server")
    trace(entry, "local")
    trace(0x406B4C if arm else 0x5147B0, "setup")
    trace(0x48297C if arm else 0x44F1F0, "level")
    trace(0x407688 if arm else 0x5153F0, "dispatch")
    trace(0x486970 if arm else 0x3D3630, "pump")
    trace(0x407580 if arm else 0x515320, "install_proxy")
    for name in ("new", "recorder", "install", "drop", "refresh", "send"):
        trace(t[name], name)
    trace(0x483090 if arm else 0x44F990, "start")
    trace(t["port"], "port")
    stub(0x3F8830, 0x42B5DC, "report")
    trace(t["connect"], "connect")
    trace(0x48B8A4 if arm else 0x45A340, "handler")
    stub(0x439E80, 0x48ED80, "spawn")
    trace(0x4094EC if arm else 0x516FD0, "wait")
    trace(0x3B478C if arm else 0x3BF230, "collect")
    stub(t["now"], t["now"], "now")
    stub(t["print"], t["print"], "print")
    for i, port in enumerate((False, True) if retry else (True,)):
        for seq in (events, writes, reads, loans, receivers, tags, queues):
            seq.clear()
        first = m.rq(server + 8)
        before_refs = m.rd(rc, 16)
        if frame is None:
            call(0x3A6D48 if arm else 0x3B0830, root, button, len(BUTTON))
        else:
            frame.process()
        record = (arm, rc, port, events, reads, receivers, loans, writes)
        validate(*record)
        if negative:
            controls(*record)
        eq(m.rd(root, 0x1800), initial)
        eq(m.rd(rc, 16), before_refs)
        eq((m.rq(field), m.rq(rc + 16)), (rc, 0))
        eq(
            (m.rq(b + 0x1D8), m.rq(table), m.rq(table + 16)),
            (table, 3 if port else 1, 0),
        )
        eq(m.u32(ident), 106 if port else 3)
        eq(m.u32(server), 1)
        eq(m.rq(server + 32), 3)
        eq(m.rd(server + 116, 2), pack("<H", int(port)))
        if port:
            eq(m.rd(server + 118, 2), pack("<H", PORT))
            eq(queues, [m.rq(client) + 24] * 2)
            eq(z.string(b + 0xF8), "Graphwar Game")
        eq(tags, [30, 22] if port else [])
        eq((len(m.registry), len(m.subscriptions)), (23, 103) if port else (0, 0))
        eq(m.rq(server + 8) != first, True)
        eq(
            z.steps,
            [["spawn", "room-35245"]] * (i + 1)
            + ([["pthread_detach", 1]] if i else []),
        )
        command = z.read()
        eq(command, key.decode() if port else EMPTY)
        eq(z.read(), EMPTY)
        print(
            s,
            "retry" if retry else "single",
            i + 1,
            "Rc",
            hex(rc),
            "backend",
            list(map(hex, receivers)),
            "loan_pairs",
            len(loans) // 2,
            "body_bytes",
            len(writes),
            "queue_tags",
            tags,
            "commands",
            [command] if port else [],
            "rejected",
            5 if negative else 0,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    opts = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    for arm in (False, True):
        for retry in (False, True):
            run(arm, retry, opts.negative)

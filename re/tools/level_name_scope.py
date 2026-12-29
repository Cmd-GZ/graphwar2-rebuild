"""Watch Linux campaign title ownership up to the first event pump or a borrow failure."""

import argparse
import gc
import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

from campaign_setup_order import MASK, SOURCE, Stopped, build, rows
from linux_oracle import _require as check
from player_machine import AX, DI, DX, IP, SI, SP

STATE = b"src/graphwar_game_state_manager.rs"
ACTIONS = "state+ allocate drop queue+ clone copy event queue- state- pump".split()


def validate(order, hold):
    expected = (
        ACTIONS if not hold else (ACTIONS[:3] if hold == "queue" else []) + ["conflict"]
    )
    check(order == expected, (hold, order, expected))


def run(level, hold):
    m, refs, start, (pump, *_) = build(None, "present")
    title = f"Level {level}".encode()
    old = m.rq(m.gsm + 8)
    check(m.rd(old, m.rq(m.gsm + 16)) == b"Graphwar Game")
    flags = {"state": refs[7] + 16, "queue": m.queue + 16}
    check(m.gsm == flags["state"] + 8 and m.rq(m.gsm + 216) == m.queue)
    check(m.rq(m.queue + 48) == 0 and all(m.rq(b) == 0 for b in flags.values()))
    if hold:
        m.wq(flags[hold], 1)
    log = {}
    buffers = []
    event = None
    failure = None
    setter = None

    def note(key, pc):
        check(key not in log, (level, hold, key, log))
        log[key] = pc

    def borrow(uc, _, address, width, value, tag):
        check(width == 8 and address == flags[tag] and value in (-1, 0), value)
        if tag == "queue" and value:
            same(m.gsm, buffers[0])
        note(tag + ("+" if value else "-"), uc.reg_read(IP))

    def same(ptr, buf):
        check(m.rd(ptr, 24) == struct.pack("<3Q", len(title), buf, len(title)))
        check(m.rd(buf, len(title)) == title)

    original = m._do_import

    def host(addr):
        uc = m.uc
        pc = m.rq(uc.reg_read(SP))
        op = m.imports[addr].split("@")[0]
        a, b, c = (uc.reg_read(r) for r in (DI, SI, DX))
        result = original(addr)
        if op == "malloc" and a == len(title):
            note("clone" if buffers else "allocate", pc)
            check(m.rq(flags["state"]) == MASK)
            if buffers:
                check(m.rq(flags["queue"]) == MASK)
                same(m.gsm, buffers[0])
            buffers.append(uc.reg_read(AX))
        if op == "free":
            check(a not in buffers, "released live name")
        if op == "free" and a == old:
            note("drop", pc)
            check(m.rq(flags["state"]) == MASK)
        if op == "memcpy" and c == len(title):
            check(buffers == [b, a] and a != b and old not in buffers)
            note("copy", pc)
        return result

    def observe(uc, pc, _, tag):
        nonlocal event, failure, setter
        if tag == "standalone":
            check(
                setter is None and list(log) == ACTIONS[:2] and uc.reg_read(DI) == m.gsm
            )
            same(uc.reg_read(SI), buffers[0])
            setter = m.rq(uc.reg_read(SP))
            return
        note(tag, m.rq(uc.reg_read(SP)))
        arg = uc.reg_read(DI)
        if tag == "conflict":
            src, n, line, col = struct.unpack("<QQII", m.rd(arg, 24))
            failure = m.rd(src, n), line, col
            raise Stopped
        if tag == "pump":
            check(arg == m.handler and m.rq(m.queue + 48) == 1)
            head = m.rq(m.queue + 32) + 72 * m.rq(m.queue + 40)
            check(event == m.rd(head, 32))
            raise Stopped
        check(tag == "event" and arg == m.queue + 24)
        check(all(m.rq(b) == MASK for b in flags.values()))
        p = uc.reg_read(SI)
        check(m.rq(p) == (1 << 63) + 29)
        same(p + 8, buffers[1])
        event = m.rd(p, 32)

    m._do_import = host
    for name, b in flags.items():
        m.uc.hook_add(UC_HOOK_MEM_WRITE, borrow, name, begin=b, end=b)
    check(m.rq(0x9BAC80) == 0x3D3530)
    for tag, pc in (
        ("pump", pump),
        ("conflict", 0x9252F0),
        ("event", 0x3D3530),
        ("standalone", 0x478010),
    ):
        m.uc.hook_add(UC_HOOK_CODE, observe, tag, begin=pc, end=pc)
    key = f"level_{level}".encode()
    buf = m.alloc(len(key))
    m.wr(buf, key)
    try:
        m.invoke_sparse(
            start, buf, len(key), 89, m.server + 88, m.server + 24, m.handler
        )
    except Stopped:
        pass
    else:
        raise AssertionError("missed first name or conflict")
    validate(list(log), hold)
    if hold == "state":
        check(
            m.rq(m.gsm + 8) == old and not buffers and m.rd(old, 13) == b"Graphwar Game"
        )
        check(m.rq(flags["state"]) == 1 and m.rq(flags["queue"]) == 0)
    else:
        same(m.gsm, buffers[0])
        if hold == "queue":
            check(m.rq(flags["state"]) == MASK and m.rq(flags["queue"]) == 1)
        else:
            check(all(m.rq(b) == 0 for b in flags.values()) and len(buffers) == 2)
    check(m.rq(m.queue + 48) == int(not hold))
    return log, failure, setter


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--negative", action="store_true")
    args = ap.parse_args()
    if not __debug__:
        ap.error("keep guest assertions enabled")
    negatives = 0
    print("level", *ACTIONS, "borrow_location setter_return")
    for level, (ids, first) in rows().items():
        normal, _, setter = run(level, None)
        _, state, early = run(level, "state")
        _, queue, late = run(level, "queue")
        check(early is None and late == setter)
        check(setter == (0x49BD28 if level == 3 else None), (level, setter))
        check(state == (SOURCE, first + len(ids) + 4, 27), (level, state))
        check(queue == (STATE, 203, 26), (level, queue))
        if args.negative:
            for i in (0, 3, 7):
                bad = list(normal)
                bad[i], bad[i + 1] = bad[i + 1], bad[i]
                try:
                    validate(bad, None)
                except AssertionError:
                    negatives += 1
                else:
                    raise AssertionError(("accepted swap", level, i))
        print(
            level,
            *[f"{p:x}" for p in normal.values()],
            f"{state[1]}:{state[2]}",
            f"{setter:x}" if setter else "-",
        )
        gc.collect()
    check(negatives == (63 if args.negative else 0), negatives)
    print(f"PASS Linux, 21 arms, 42 controlled conflicts, {negatives} rejected swaps")


if __name__ == "__main__":
    main()

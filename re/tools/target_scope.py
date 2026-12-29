#!/usr/bin/env python3
"""Trace add_target until return, a missing manager or a borrow conflict.

Use a wrapped queue and empty maps. Original images use supplied weak lookups.
Players use their server registry. Inject failures only at the lookup return or
the borrow check. Stop on entering panic, before unwinding or dispatch."""

from struct import pack, unpack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as arm, x86_const as x86

from campaign_dispatch import calls, callsite
from entity_setup_platforms import (
    AndroidOracle,
    MachMachine,
    WindowsMachine,
    buckets,
    event,
    hook_registry,
    sites,
)
from game_state_platforms import platforms
from legacy_room import RequestRoom, comparison_images

# Call and return of the 6-byte allocation, setter and borrow failure.
PCS = {
    "Linux": (0x46F44A, 0x46F450, 0x468C70, 0x9252F0),
    "Android": (0x4A5834, 0x4A5838, 0x49DD00, 0x836C70),
    "Windows": (0x180054BA4, 0x180054BA9, 0x180102AA0, 0x18135F430),
    "macOS x86_64 2.0.60": (0x17FDAA, 0x17FDAF, 0x82E20, 0x5B1B60),
    "macOS arm64 2.0.60": (0x86874, 0x86878, 0x32AEC, 0x4E2A2C),
}
# Return PCs for weak target, graphics, effect and team lookups. The last
# address is the failure destination of the four Option checks.
OPTION = {
    "Linux": (0x46F332, 0x46F347, 0x46F35D, 0x46F3E8, 0x925410),
    "Android": (0x4A572C, 0x4A573C, 0x4A574C, 0x4A57DC, 0x836D74),
    "Windows": (0x180054A92, 0x180054AA8, 0x180054ABE, 0x180054B44, 0x18135F6B0),
    "macOS x86_64 2.0.60": (0x17FC85, 0x17FC9E, 0x17FCB3, 0x17FD48, 0x5B1C00),
    "macOS arm64 2.0.60": (0x86774, 0x86784, 0x86794, 0x8681C, 0x4E2ABC),
}
CLONES = {
    "Linux": 0x91E260,
    "Android": 0x82FDA8,
    "Windows": 0x1813535D0,
    "macOS x86_64 2.0.60": 0x571160,
    "macOS arm64 2.0.60": 0x4A9724,
}
MAX = 2**64 - 1
KEY = 310
ORDER = [0, 2, 3, 1]
BEFORE = ["0000", "1000", "1100", "1110", "1111"]
ENQUEUE = ["1000", "1100", "1100", "1110"]
TRACE = [
    ["lock0", "q0"],
    ["lock1", "q1"],
    ["lock2", "alloc", "set", "q2"],
    ["lock3", "q3"],
]
# The slot numbers identify target, team, skin and effect, respectively.
LOC = {
    "manager": [(597, 44), (600, 22), (602, 26), (603, 31)],
    "queue": [(65, 26), (91, 26), (60, 26), (57, 26)],
    "absent": [(593, 109), (599, 105), (594, 113), (595, 122)],
}


class Panic(Exception):
    pass


def exercise(name, m, push):
    mac = isinstance(m, MachMachine)
    a64 = isinstance(m, AndroidOracle) or (mac and m.arm)
    player = isinstance(m, RequestRoom)
    if a64:
        regs = (arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1, arm.UC_ARM64_REG_X2)
        ip, ret = arm.UC_ARM64_REG_PC, regs[0]
    else:
        regs = (x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI, x86.UC_X86_REG_RDX)
        if isinstance(m, WindowsMachine):
            regs = m.ARGS[:3]
        ip, ret = x86.UC_X86_REG_RIP, x86.UC_X86_REG_RAX

    seen = []
    if player:

        def resolve(owner, method):
            return m.pick("::" + owner + ("::" if m._legacy else ">::") + method)

        target = resolve("GraphwarGameStateManager", "add_target")
        call, end = callsite(m, target, m.pick("__rustc::__rust_alloc"))
        setter = resolve("GraphwarGraphicsManager", "set_skin_graphics")
        weak = {
            pc
            for pc, label in m.symbols
            if "GraphwarModuleContainer" in label and "::get_module_wk" in label
        }
        lookups = [ret for _, ret, called in calls(m, target) if called in weak]
        assert len(lookups) == 4
        missing = m.pick("core::option::unwrap_failed")
        panic = m.pick("core::cell::panic_already_borrowed")
        clone = m.pick("<alloc::string::String as core::clone::Clone>::clone")
        root, q, cursor = m.gsm, m.queue, m.ident
        refs = [
            m.manager(k + "_manager") - 24
            for k in ("target", "team", "graphics", "entity_effect")
        ]
    else:
        entries, slots, cursor = sites(m, push)
        target = entries["target"]
        call, end, setter, panic = PCS[name]
        clone = CLONES[name]
        *lookups, missing = OPTION[name]
        root, q = m.alloc(296), m.alloc(88)
        m.wr(root, bytes(296))
        m.wr(root + 216, pack("<Q", q))
        managers = [m.alloc(208) for _ in slots]
        hook_registry(m, slots, root, managers, a64, seen)
        refs = [managers[i] for i in (4, 1, 2, 3)]

    locks = [p + 16 for p in refs]
    queue_lock = q + 16
    buf, team = m.alloc(8 * 72), m.alloc(96)
    data = [refs[0] + 48, team + (32 if mac else 24), refs[2] + 48, refs[3] + 48]
    widths = [4, 8, 32, 8]

    def prep():
        # Leave one free slot before ring wrap. No queue growth or subscribers.
        m.wr(q, pack("<11Q", 7, 1, 0, 8, buf, 7, 0, 0, 8, 0, 0))
        m.wr(buf, bytes(8 * 72))
        for p in refs:
            m.wr(p, pack("<6Q", 1, 4, 0, p, q, 0))
        m.wr(refs[1] + 48, pack("<Q", team))
        m.wr(team, pack("<2Q", 2, 1) + bytes(80))
        m.wr(cursor, pack("<I", KEY))
        for table, width in zip(data, widths):
            ctrl = m.alloc(32 * width + 48) + 32 * width
            m.wr(ctrl, b"\xff" * 48)
            m.wr(table, pack("<6Q", ctrl, 31, 28, 0, 11, 22))
        seen.clear()

    def snapshot():
        return "".join(str(int(KEY in buckets(m, p, w))) for p, w in zip(data, widths))

    def locked():
        return [i for i, p in enumerate(locks) if m.rq(p) == MAX]

    def busy(u, _, a, n, value, user):
        # Model one retained reader before the selected borrow test.
        if (
            not injected
            and a == blocker
            and m.rq(a) == 0
            and (a != queue_lock or m.rq(q + 48) == stage)
        ):
            assert n == 8
            m.wr(a, pack("<Q", 1))
            injected.append(u.reg_read(ip))

    def write(u, _, a, n, value, user):
        if a in locks and value & MAX == MAX:
            assert n == 8 and m.rq(a) == 0 and not locked() and m.rq(queue_lock) == 0
            assert m.rq(q + 48) == locks.index(a)
            assert snapshot() == BEFORE[locks.index(a)]
            log.append("lock" + str(locks.index(a)))
        elif a == queue_lock and not value:
            # At release the frame must also be complete on an inlined append.
            i = m.rq(q + 48) - 1
            assert (
                0 <= i < 4
                and len(commits) == i
                and m.rq(queue_lock) == MAX
                and locked() == [i]
            )
            assert event(m, buf + (7 + i) % 8 * 72) == expected[i]
            assert snapshot() == ENQUEUE[i]
            log.append("q" + str(i))
            commits.append(u.reg_read(ip))

    for p in locks + [queue_lock]:
        m.uc.hook_add(UC_HOOK_MEM_READ, busy, begin=p, end=p)
        m.uc.hook_add(UC_HOOK_MEM_WRITE, write, begin=p, end=p)

    def observe(u, pc, n, user):
        x, y, z = [u.reg_read(r) for r in regs]
        if pc in lookups:
            idx = ORDER[lookups.index(pc)]
            ptr = refs[idx]
            assert u.reg_read(ret) == ptr and m.rq(ptr) == 2
            assert m.rq(q + 48) == int(idx == 1) and not locked()
            observed.append(idx)
            # Replace the returned Some and undo only its Rc clone.
            if scope == "absent" and idx == stop:
                m.wr(ptr, pack("<Q", 1))
                u.reg_write(ret, 0)
        elif pc == call:
            assert (x, y) == (6, 1) and locked() == [2] and m.rq(queue_lock) == 0
            log.append("alloc")
        elif pc == end:
            raw.append(u.reg_read(ret))
            assert len(raw) == 1 and raw[0] and locked() == [2]
        elif pc == setter:
            assert x == refs[2] + 24 and (y & 0xFFFFFFFF) == KEY
            assert unpack("<3Q", m.rd(z, 24)) == (6, raw[0], 6)
            assert (
                m.rd(raw[0], 6) == b"target"
                and locked() == [2]
                and m.rq(queue_lock) == 0
            )
            log.append("set")
        elif pc == clone:
            assert locked() == [2] and m.rq(queue_lock) == MAX and m.rq(q + 48) == 2
            assert unpack("<3Q", m.rd(x if a64 else y, 24)) == (6, raw[0], 6)
            copies.append(u.reg_read(arm.UC_ARM64_REG_X8) if a64 else x)
        elif pc == push:
            i = m.rq(q + 48)
            assert x == q + 24 and m.rq(queue_lock) == MAX and locked() == [i]
            assert snapshot() == ENQUEUE[i], (i, snapshot())
            assert event(m, y) == expected[i]
            if i == 2:
                assert m.rq(y + 16) != raw[0]
                assert len(copies) == 1 and m.rq(copies[0] + 8) == m.rq(y + 16)
                raw.append(m.rq(y + 16))
            direct.append(i)
        elif pc in (panic, missing):
            assert (pc == missing) == (scope == "absent")
            p, n, line, col = unpack("<QQII", m.rd(x, 24))
            assert n <= 90
            loc.append((m.rd(p, n).decode(), line, col))
            raise Panic()

    for pc in (*lookups, call, end, setter, clone, push, panic, missing):
        m.uc.hook_add(UC_HOOK_CODE, observe, begin=pc, end=pc)
    m.uc.ctl_flush_tb()
    print(
        f"{name} add_target={target:x} allocation={call:x} setter={setter:x} push={push:x}"
    )
    for stop, scope in [(4, "ok"), (4, "alt")] + [
        (i, k) for i in range(4) for k in ("manager", "queue", "absent")
    ]:
        stage = int(stop == 1) if scope == "absent" else stop
        observed, direct, commits, copies = [], [], [], []
        prep()
        a = int(scope == "alt")
        expected = [
            dict(TargetInfo=dict(target_id=KEY)),
            dict(TeamInfo=dict(entity_id=KEY, team=f"Team{a + 1}")),
            dict(SkinGraphicsInfo=dict(entity_id=KEY, graphics_str="target")),
            dict(EntityEffectInfo=dict(entity_id=KEY, effect_type="SparkEffect")),
        ]
        log, loc, raw, injected = [], [], [], []
        blocker = (
            queue_lock
            if scope == "queue"
            else locks[stage]
            if scope == "manager"
            else None
        )
        try:
            m.invoke(target, root, a)
        except Panic:
            assert stage < 4
        else:
            assert stage == 4
        assert m.rq(q + 40) == 7 and m.rq(q + 48) == stage
        slots = [buf + (7 + i) % 8 * 72 for i in range(stage)]
        assert [event(m, p) for p in slots] == expected[:stage]
        assert bool(injected) == bool(blocker) and bool(loc) == (stage < 4)
        if blocker:
            assert len(injected) == 1 and m.rq(blocker) == 1
        if blocker != queue_lock:
            assert m.rq(queue_lock) == 0
        assert locked() == ([stage] if scope == "queue" else [])
        num = ORDER.index(stop) + 1 if scope == "absent" else 3 if stage == 0 else 4
        assert observed == ORDER[:num]
        if not player:
            assert seen == [(4, 1, 2, 3)[i] for i in observed]
        if loc:
            module = (
                ("target", "team", "graphics", "entity_effect")[stage]
                if scope == "queue"
                else "game_state"
            )
            assert loc[0][0] == f"src/graphwar_{module}_manager.rs", loc
            if not player:
                assert loc[0][1:] == LOC[scope][stop]
        else:
            assert all(m.rq(rc) == 1 and m.rq(rc + 16) == 0 for rc in refs)
            assert m.rq(queue_lock) == 0
        prefix = sum(TRACE[:stage], [])
        if scope == "queue":
            prefix += TRACE[stage][:-1]
        assert log == prefix and len(commits) == stage, log
        assert len(raw) == int("alloc" in prefix) + int("q2" in prefix)
        assert len(copies) == int("q2" in prefix)
        # Windows and some players do not enter the separate append for Spark.
        if player:
            assert direct in (list(range(stage)), list(range(min(stage, 3)))), direct
        elif name == "Windows":
            assert direct == list(range(min(stage, 3))), direct
        else:
            assert direct == list(range(stage)), direct
        if scope == "ok":
            print("  release", *[f"{p:x}" for p in commits], "direct", direct)
        mask = ENQUEUE[stage] if scope == "queue" else BEFORE[stage]
        assert snapshot() == mask
        assert unpack("<I", m.rd(cursor, 4))[0] == KEY + int(mask[0])
        if mask[1] == "1":
            assert m.rd(buckets(m, data[1])[KEY] + 4, 1) == bytes([a])
        if mask[2] == "1":
            h = buckets(m, data[2], 32)[KEY]
            assert unpack("<3Q", m.rd(h + 8, 24)) == (6, raw[0], 6)
            assert m.rd(raw[0], 6) == b"target" and m.rq(slots[2] + 16) == raw[1]
        if mask[3] == "1":
            assert m.rd(buckets(m, data[3])[KEY] + 4, 1) == b"\x02"
        print(
            " ",
            stop,
            scope,
            mask,
            stage,
            *[f"{line}:{col}" for _, line, col in loc],
            *[f"{p:x}" for p in injected],
        )


def main():
    players = comparison_images(__doc__)
    if any(players.values()):
        raise SystemExit("Only --player is supported here")
    checked = []
    for name, m, _, _, targets in platforms(False, lse=True):
        checked.append(name)
        exercise(name, m, targets[0])
    assert len(checked) == len(PCS) and set(checked) == set(PCS)
    for path in players:
        room = RequestRoom(path, 78901, first=77)
        exercise("Player", room, room.qadd)
    print(f"PASS 5 originals, {len(players)} players, 14 add_target cases per image")


if __name__ == "__main__":
    main()

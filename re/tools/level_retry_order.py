#!/usr/bin/env python3
"""Observe the Linux, Android, Windows and macOS generate_level_custom loops in guest memory.

Supply both callbacks and replace place_entity at entry. Keep real module lookup,
Rc/RefCell, Mutex, table reset, queue and callback disposal. Stop at each panic
entry. Do not exercise panic unwind or abort.
"""

import argparse
import gc
import hashlib
import struct
from copy import deepcopy
from pathlib import Path

from android_grid import symbols
from campaign_setup_order import Stopped, build, hide
from crossarch_emu import A64
from level_generation_loans import q
from level_place_sites import generator_refs
from linux_oracle import REPO_ROOT, SHA256
from linux_oracle import _require as check
from macos_machine import mac_imports
from macos_module_check import Modules, specializations
from macos_symbols import Mach, slices
from module_container_oracle import ANDROID, AndroidOracle, a64c, targets
from ordinary_layout_sites import load, resolve
from player_machine import AX, DI, DX, IP, R8, SI, SP, player_elf_machines
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from windows_pe_check import ORIGINAL_SHA256

P, S, T = 6, 5, 9
M = (P, S, T)
PANICS = (
    ("core::cell::panic_already_borrowed", 0x9BA6D0, 0x836C70),
    ("core::cell::panic_already_mutably_borrowed", 0x9BA878, 0x836CA0),
    ("core::option::unwrap_failed", 0x9BA870, 0x836D74),
    ("core::result::unwrap_failed", 0x9BA678, 0x836D90),
)
TICK = 2**63
CASES = """
    poison ok p_missing s_missing t_missing p_busy s_busy t_busy
    q_start q_reterrain q_send q_final q_reused s_reader t_reader
    accept_5 roster_replaced s_fifth t_fifth
""".split()


class AndroidPlayer(AndroidOracle):
    def __init__(self, path):
        # Load the supplied ELF instead of the pinned original. Keep the same
        # registry setup and real ARM64 module inserts on both sides.
        A64.__init__(self, path)
        self.names = [(pc, name) for pc, _, name in symbols(self)]

    def pick(self, suffix, part=""):
        matches = {a for a, s in self.names if s.endswith(suffix) and part in s}
        check(len(matches) == 1, ("ARM symbol", part, suffix, matches))
        return matches.pop()


def android_room(mode, path):
    m = AndroidPlayer(path) if path else AndroidOracle()

    reg = m.module_container()
    refs = {0: reg}
    rows = list(targets("arm64"))
    for name, code, i, address in zip(
        ("PlanePos", "Soldier", "Target"), "pst", M, (0x4A25AC, 0x4A2D38, 0x4A4158)
    ):
        [(_, size, add, _, wk)] = [
            r for r in rows if r[0] == "Graphwar" + name + "Manager"
        ]
        check(wk == address, name)
        if path:
            add = m.pick(f"::Graphwar{name}Manager>", "::add_module::<")
        refs[i] = m.rc(size)
        if mode != code + "_missing":
            m.add_module(reg, add, refs[i])
    arc = m.alloc(80)
    m.wr(arc, q(1, 1))
    m.wr(refs[P] + 40, q(arc))
    m.queue = m.rc(64)
    return m, refs


class DarwinLock(dict):
    """Normalize pthread imports, not writes to the lazy lock pointer."""

    def __init__(self, m, pos, changes):
        super().__init__()
        self.m = m
        self.pos = pos
        self.changes = changes

    def __setitem__(self, ptr, held):
        if ptr in self:
            check(self[ptr] != held and self.m.rq(self.pos + 16) == ptr, "Darwin mutex")
            self.changes.append(["M", int(held)])
        else:
            check(not self and not held, "unexpected mutex initialization")
        super().__setitem__(ptr, held)

    def state(self):
        ptr = self.m.rq(self.pos + 16)
        check(bool(ptr) == bool(self), "unexpected mutex pointer")
        return int(self[ptr]) if ptr else 0


def mac_room(mode, mach):
    m = Modules(mach, lse=True)
    reg = m.module_container()
    refs = {0: reg}
    add = specializations(
        mach, "graphwar_module_container::GraphwarModuleContainer", "add_module"
    )
    for name, code, i in zip(("PlanePos", "Soldier", "Target"), "pst", M):
        refs[i] = m.rc(4096)
        if mode != code + "_missing":
            m.add_module(reg, add[f"Graphwar{name}Manager"], refs[i])
    arc = m.alloc(80)
    m.wr(arc, q(1, 1))
    m.wq(refs[P] + 40, arc)
    m.queue = m.rc(64)
    return m, refs


def windows_room(mode, path):
    """Install the three real registry entries; PE argument five lives on the stack."""
    from campaign_layout_edges import open_player
    from linux_oracle import LinuxOracle
    from windows_history_registration import ROWS, WindowsMachine, registration_sites

    if path:
        tag, m, names = open_player(path)
        check(tag == "windows" and m.pe.sha256 != ORIGINAL_SHA256, "PE player")
    else:
        m = WindowsMachine()
        m.blocks = m.memory_imports()
        ctor = m.method(("graphwar_game_client", "GraphwarGameClient"), "new", 0x1325D0)
        adds = {
            a
            for a, group in m.text.items()
            if any("GraphwarModuleContainer10add_module17h" in n for n in group)
        }
        order = registration_sites(m, ctor, adds)
        inserts = {row["name"]: a for row, (_, a) in zip(ROWS, order)}
        check(
            [inserts[f"Graphwar{k}Manager"] for k in ("PlanePos", "Soldier", "Target")]
            == [0x18004EBF0, 0x18004F690, 0x18004F2D0],
            "PE manager insertions",
        )

    def pick(suffix, part=""):
        matches = {pc for pc, name in names if name.endswith(suffix) and part in name}
        check(len(matches) == 1, ("COFF symbol", part, suffix, matches))
        return matches.pop()

    rows = {row["name"]: row["size"] for row in ROWS}
    empty = m.alloc(32)
    m.wr(empty, b"\xff" * 32)
    reg = LinuxOracle.rc(m, 48)
    m.wr(reg + 24, q(empty, 0, 0, 0, 12345, 67890))
    refs = {0: reg}
    for code, i, k in zip("pst", M, ("PlanePos", "Soldier", "Target")):
        name = f"Graphwar{k}Manager"
        add = pick(f"::{name}>", "::add_module::<") if path else inserts[name]
        refs[i] = LinuxOracle.rc(m, rows[name])
        if mode != code + "_missing":
            LinuxOracle.add_module(m, reg, add, refs[i])
    check(m.rq(reg + 48) == 3 - mode.endswith("_missing"), "PE registry length")
    arc = m.alloc(80)
    m.wr(arc, q(1, 1))
    m.wq(refs[P] + 40, arc)
    m.queue = LinuxOracle.rc(m, 64)
    if path:
        sites = (
            pick("::GraphwarLevelGenerator>::generate_level_custom"),
            pick("::GraphwarLevelGenerator>::place_entity"),
            pick("::GraphwarEventQueue>::send_buffer"),
        )
        panic = {label: pick(label) for label, _, _ in PANICS}
    else:
        level = ("graphwar_level_generator", "GraphwarLevelGenerator")
        sites = (
            m.method(level, "generate_level_custom", 0xD7840),
            m.method(level, "place_entity", 0xD63D0),
            m.method(
                ("graphwar_event_queue", "GraphwarEventQueue"), "send_buffer", 0x18C860
            ),
        )
        panic = dict(
            zip(
                (name for name, _, _ in PANICS),
                (0x18135F430, 0x18135F470, 0x18135F6B0, 0x18135F6D0),
            )
        )
        for label, addr in panic.items():
            suffix = "".join(str(len(part)) + part for part in label.split("::"))
            check(any(n.endswith(suffix) for n in m.text[addr]), ("COFF panic", label))
    return m, refs, sites, panic


def run(path, mode, tag, *, mach=None, boxes=None, arm_stores=None):
    android = tag == "android"
    pe = tag == "windows"
    if pe:
        m, refs, (entry, place_pc, send_pc), panic = windows_room(mode, path)
        arg, ident, result, guard = m.ARGS[0], DX, AX, R8
    elif mach:
        check(not path and not android, "expected an original Mach-O slice")
        m, refs = mac_room(mode, mach)
        gen_name = "<graphwarrust::graphwar_level_generator::GraphwarLevelGenerator>::"
        entry = mach.one(gen_name + "generate_level_custom")
        place_pc = mach.one(gen_name + "place_entity")
        send_pc = mach.one(
            "<graphwarrust::graphwar_event_queue::GraphwarEventQueue>::send_buffer"
        )
        arg, ident, guard, _, loc = m.args[:5]
        result = m.result
    elif android:
        m, refs = android_room(mode, path)
        entry, place_pc, send_pc = 0x3DC29C, 0x3DAFC0, 0x3D793C
        if path:
            entry = m.pick("::GraphwarLevelGenerator>::generate_level_custom")
            place_pc = m.pick("::GraphwarLevelGenerator>::place_entity")
            send_pc = m.pick("::GraphwarEventQueue>::send_buffer")
        arg, ident, result = (
            a64c.UC_ARM64_REG_X0,
            a64c.UC_ARM64_REG_X1,
            a64c.UC_ARM64_REG_X0,
        )
        loc, guard = a64c.UC_ARM64_REG_X4, a64c.UC_ARM64_REG_X2
    else:
        m, refs, _, pcs = build(path, "present")
        entry = pcs[1]
        if path:

            def method(owner, name):
                return m.pick("::" + owner + ("::" if m._legacy else ">::") + name)

            place_pc = method("GraphwarLevelGenerator", "place_entity")
            send_pc = method("GraphwarEventQueue", "send_buffer")
        else:
            place_pc, send_pc = 0x465A70, m.rq(0x9BAEE0)
        arg, ident, result, loc, guard = DI, SI, AX, R8, DX

    arm64 = m.arm if mach else android
    tail = 8 if arm64 else 16
    reg, qrc, pos = refs[0], m.queue, m.rq(refs[P] + 40)
    counts = {i: m.rq(refs[i]) for i in M}
    check(not any(m.rq(refs[i] + 16) for i in M), "unexpected initial loan")
    gen = m.alloc(16)
    m.wr(gen, q(reg, qrc))
    out = {"observations": [], "changes": []}
    positions = pos + (32 if mach else 24)
    if mach:
        mutexes = DarwinLock(m, pos, out["changes"])
        blocks = mac_imports(m, mutexes=mutexes)

    def begin(ptr, fn, what):
        m.uc.hook_add(UC_HOOK_CODE, fn, what, begin=ptr, end=ptr)

    def loan(ptr):
        return struct.unpack("<q", m.rd(ptr + 16, 8))[0]

    # P, S and T record the strong count delta and RefCell state.
    def snapshot():
        return [[m.rq(refs[i]) - counts[i], loan(refs[i])] for i in M] + [
            mutexes.state() if mach else m.rd(pos + 16, 1)[0],
            m.rq(positions + 24),
        ]

    # Use synthetic Tick records as markers. The main queue wraps at the next push.
    def tick(n):
        return q(TICK, n) + bytes(56)

    main = m.alloc(64 * 72)
    staged = m.alloc(64 * 72)
    m.wr(main + 63 * 72, tick(1000))
    m.wr(staged, tick(1001))
    m.wr(qrc + 24, q(64, main, 63, 1, 64, staged, 1, int(mode == "q_reused")))

    def queue():
        check((m.rq(qrc + 32), m.rq(qrc + 64)) == (main, staged), "queue pointers")

        def ids(buf, head, n):
            check(head < 64 and n <= 64, "queue shape")
            ret = []
            for k in range(n):
                e = buf + 72 * ((head + k) % 64)
                check(m.rq(e) == TICK, ("tick", hex(m.rq(e))))
                ret.append(struct.unpack("<I", m.rd(e + 8, 4))[0])
            return ret

        return [
            loan(qrc),
            m.rd(qrc + 80, 1)[0],
            ids(main, m.rq(qrc + 40), m.rq(qrc + 48)),
            ids(staged, 0, m.rq(qrc + 72)),
        ]

    def push(x):
        n = m.rq(qrc + 72)
        check(n < 64, "staged")
        m.wr(staged + 72 * n, tick(x))
        m.wr(qrc + 72, q(n + 1))

    # Occupied buckets straddle a control-group boundary. Only iteration and
    # clearing are exercised. These artificial h2 bytes do not support lookup.
    def table(ptr, sz, ids):
        ctrl = m.alloc(sz * 32 + 48) + sz * 32
        tags = bytearray([255]) * 32
        for idx, x in zip((3, 19), ids):
            tags[idx] = idx
            m.wr(ctrl - (idx + 1) * sz, struct.pack("<I", x))
        m.wr(ctrl, bytes(tags + tags[:tail]))
        m.wr(ptr, q(ctrl, 31, 28 - len(ids), len(ids)))
        return ctrl

    table(refs[S] + 48, 8, (7, 8))
    table(refs[T] + 48, 4, (19, 20))
    ctrl = table(positions, 32, (65,))

    # Leave a nonempty position table for the next retry.
    def dirty():
        m.wr(positions + 16, q(27, 1))
        m.wr(ctrl + 3, b"\x03")
        m.wr(ctrl + 35, b"\x03")

    # Keep the write cursor as well as the snapshot to check interleaving.
    def observe(label):
        out["observations"].append([label, snapshot(), queue(), len(out["changes"])])

    def stop(u, pc, n, what):
        poison = what.endswith("result::unwrap_failed")
        if pe and poison:
            ptr = m.rq(u.reg_read(SP) + 0x28)
        else:
            ptr = u.reg_read(loc if poison else arg)
        src, length, line, col = struct.unpack("<QQII", m.rd(ptr, 24))
        check(length < 100, "location")
        out["panic"] = [what, m.rd(src, length).decode(), line, col]
        if poison:
            check(m.rq(u.reg_read(guard)) == pos + 16, "mutex guard")
        observe("panic")
        raise Stopped()

    for label, slot, arm in PANICS:
        if pe:
            begin(panic[label], stop, label)
        elif mach:
            begin(mach.one(label), stop, label)
        elif path:
            begin(m.pick(label) if android else m.one(label), stop, label)
        else:
            begin(arm if android else m.rq(slot), stop, label)
    if mode == "poison":
        # The futex word is one byte on PE, four on ELF. Darwin uses a pointer.
        offset = 17 if pe else 24 if mach else 20
        m.wr(pos + offset, b"\x01")
    if mode == "q_start":
        m.wr(qrc + 16, q(1))
    for prefix, i in zip("pst", M):
        if mode == prefix + "_reader":
            m.wr(refs[i] + 16, q(1))
        if tag == "linux" and mode == prefix + "_missing":
            hide(m, reg, refs[i])
        if mode == prefix + "_busy":
            m.wr(refs[i] + 16, q(1 if i == P else -1))

    # R tracks strong reference counts, B tracks RefCell borrows. The queue
    # labels Q, buffer, B are its borrow flag, staged length and buffering flag.
    notes = {refs[i]: (j + "R", counts[i]) for i, j in zip(M, "PST")}
    notes.update({refs[i] + 16: (j + "B", 0) for i, j in zip(M, "PST")})
    notes.update(
        {
            positions + 24: ("len", 0),
            qrc + 16: ("Q", 0),
            qrc + 72: ("buffer", 0),
            qrc + 80: ("B", 0),
        }
    )

    if not mach:
        notes[pos + 16] = ("M", 0)

    def write(u, access, a, size, v, ud):
        if a in notes:
            k, d = notes[a]
            if k == "M":
                check(size == (1 if pe else 4), ("futex word width", tag, size))
            if v >= 2**63:
                v -= 2**64
            if arm_stores is not None and k in ("buffer", "Q"):
                check(android, "ARM64 writer only")
                arm_stores[len(out["changes"])] = u.reg_read(a64c.UC_ARM64_REG_PC), size
            out["changes"].append([k, v - d])

    m.uc.hook_add(UC_HOOK_MEM_WRITE, write, begin=min(notes), end=max(notes) + 1)
    turn = terrains = 0

    def cb(u, pc, n, kind):
        nonlocal terrains
        if kind == "terrain":
            terrains += 1
            check(terrains <= 3, "terrain overflow")
            observe("terrain")
            push(1001 + terrains)
        elif kind == "accept":
            observe("accept")
            if turn == 5 and mode == "q_reterrain":
                m.wr(qrc + 16, q(1))
            if turn == 6 and mode == "q_send":
                m.wr(qrc + 16, q(1))
            if turn == 5 and mode == "roster_replaced":
                table(refs[S] + 48, 8, (27, 28))
                table(refs[T] + 48, 4, (39, 40))
            u.reg_write(result, int(turn == (5 if mode == "accept_5" else 6)))
        else:
            observe(kind)

    def place(u, pc, n, kind):
        nonlocal turn
        who = u.reg_read(ident) & 0xFFFFFFFF
        check(u.reg_read(arg) == gen, "generator")
        if who in (7, 27):
            turn += 1
            check(m.rq(positions + 24) == 0 and m.rq(positions + 16) == 28, "clear")
            check(
                m.rd(ctrl, 32 + tail) == b"\xff" * (32 + tail), "empty control groups"
            )
        observe(str(who))
        if who in (7, 27):
            dirty()
        fail = (turn, who) in ((1, 7), (2, 20), (3, 19), (4, 8))
        if turn == 5:
            fail = (mode == "s_fifth" and who == 7) or (mode == "t_fifth" and who == 20)
        if not fail:
            push(turn * 100 + who)
        u.reg_write(result, int(fail))
        if arm64:
            u.reg_write(a64c.UC_ARM64_REG_PC, u.reg_read(a64c.UC_ARM64_REG_X30))
        else:
            sp = u.reg_read(SP)
            u.reg_write(SP, sp + 8)
            u.reg_write(IP, m.rq(sp))

    def sent(u, pc, n, kind):
        observe("sent")
        # The next borrow-flag increment will leave one synthetic live reader.
        if mode == "q_final":
            m.wr(qrc + 16, q(0))

    def send(u, pc, n, kind):
        check(u.reg_read(arg) == qrc + 24, "send argument")
        observe("send")
        pc = u.reg_read(a64c.UC_ARM64_REG_X30) if arm64 else m.rq(u.reg_read(SP))
        begin(pc, sent, "sent")

    begin(place_pc, place, None)
    begin(send_pc, send, "send")
    if boxes:
        gen = boxes.bind(m, gen, entry, begin, cb, observe, blocks if mach else None)
    else:
        args = []
        for kind in ("terrain", "accept"):
            ptr = m.alloc(16)
            ret = bytes.fromhex("c0035fd6" if arm64 else "c3")
            m.wr(ptr, ret * 2)
            begin(ptr, cb, kind)
            begin(ptr + len(ret), cb, "drop_" + kind)
            vt = m.alloc(40)
            m.wr(vt, q(ptr + len(ret), 0, 1, ptr, ptr))
            args.extend([1, vt])
    m.uc.ctl_flush_tb()
    try:
        if boxes:
            boxes.invoke()
        elif pe:
            m.wq(m.SP + 0x28, args[-1])
            m.invoke(entry, gen, *args[:-1])
        elif arm64 or mach:
            m.invoke(entry, gen, *args)
        else:
            (m.invoke if path else m.invoke_sparse)(
                entry, gen, *args, timeout_us=20_000_000
            )
        observe("return")
    except Stopped:
        pass
    return out


GEN = "src/graphwar_level_generator.rs"
POS = "src/graphwar_plane_pos_manager.rs"
READER = "core::cell::panic_already_mutably_borrowed"
WRITER = "core::cell::panic_already_borrowed"
MISSING = "core::option::unwrap_failed"
SITES = {
    "q_start": [WRITER, GEN, 49, 26],
    "q_reterrain": [WRITER, GEN, 54, 30],
    "q_send": [WRITER, GEN, 86, 26],
    "q_final": [WRITER, GEN, 87, 26],
    "p_missing": [MISSING, GEN, 174, 108],
    "p_busy": [WRITER, GEN, 175, 21],
    "poison": ["core::result::unwrap_failed", POS, 124, 26],
    "s_missing": [MISSING, GEN, 184, 111],
    "s_busy": [READER, GEN, 185, 47],
    "t_missing": [MISSING, GEN, 196, 109],
    "t_busy": [READER, GEN, 197, 45],
}


def source(mode, key, location, sources):
    """Use the player's checkout, without imposing original line breaks or local names."""
    kind, file, line, col = location
    rows = sources[file]
    method = {WRITER: "borrow_mut(", READER: "borrow("}.get(kind, "unwrap(")
    check(
        1 <= line <= len(rows)
        and col > 0
        and rows[line - 1][col - 1 :].startswith(method),
        (key, "source token", location),
    )
    if mode == "poison":
        # Reject an unrelated lock().unwrap(), e.g. in set_position.
        before = "".join(
            ("".join(rows[: line - 1]) + rows[line - 1][: col - 1]).split()
        )
        after = "".join((rows[line - 1][col - 1 :] + "".join(rows[line:])).split())
        check(
            before.endswith(".lock().")
            and after.startswith("unwrap().positions.clear()"),
            (key, "position clear", location),
        )


def verify(mode, sample, base, role, sources=None):
    key = (role, mode)
    panic = sample.get("panic")
    if mode in SITES:
        original = SITES[mode]
        owner = GEN if role == "previous" else original[1]
        check(
            panic and panic[:2] == [original[0], owner],
            (key, "panic owner or kind", panic, owner),
        )
        check(min(panic[2:]) > 0, (key, "invalid panic site", panic))
        if role == "original":
            check(panic == original, (key, "reference location", panic, original))
        elif role == "player":
            source(mode, key, panic, sources)
    else:
        check(panic is None, (key, "unexpected panic", panic))
    for label in ("observations", "changes"):
        a, b = base[label], sample[label]
        check(len(a) == len(b), (key, label, len(a), len(b)))
        for i, (x, y) in enumerate(zip(a, b)):
            check(x == y, (key, label, i, x, y))
    tail = [x[0] for x in sample["observations"]]
    if panic:
        check(tail[-1] == "panic", (key, "stop", tail[-1]))
    else:
        check(
            tail[-5:] == ["send", "sent", "drop_accept", "drop_terrain", "return"],
            (key, "callback order", tail[-5:]),
        )


def terrain_sites(role, tag, path):
    """The callbacks in the retry loop are stubs. Inspect generate_terrain independently."""
    m = load(tag, path)
    entry = resolve(tag, m, path).make
    if tag == "linux" and not path:
        size = 0x466D20 - entry
    else:
        size = min(pc for pc, _ in m.symbols if pc > entry) - entry
    arch = {"mac_arm": "arm64", "mac_x86": "x86_64"}.get(tag, tag)
    points = sorted(generator_refs(arch, m, entry, size).values())
    (first, a), (second, b) = points
    if role == "original":
        check(first == 179, ("reference generate_terrain", points))
    cols = (11, 19) if role == "previous" else (108, 26)
    check((a, b) == cols and second == first + 1, ("generate_terrain", role, points))
    print("generate_terrain", hex(entry), points)


def exercise(rows, role, tag, path=None, sources=None, *, mach=None):
    if mach:
        stamp = hashlib.sha256(mach.data).hexdigest()
    elif path:
        stamp = hashlib.sha256(path.read_bytes()).hexdigest()
    else:
        stamp = {"linux": SHA256, "android": ANDROID, "windows": ORIGINAL_SHA256}[tag]
    print(role, tag, stamp)
    terrain_sites(role, tag, path)
    snapshots = stores = 0
    sites = {}
    for mode in CASES:
        sample = run(path, mode, tag, mach=mach)
        if tag == "linux" and not path:
            rows[mode] = sample
        verify(mode, sample, rows[mode], role, sources)
        if "panic" in sample:
            _, file, line, col = sample["panic"]
            sites[mode] = (file, line, col)
        snapshots += len(sample["observations"])
        stores += len(sample["changes"])
        gc.collect()
    check((snapshots, stores) == (291, 1074), (tag, snapshots, stores))
    check(len(set(sites.values())) == len(SITES), (tag, "shared panic sites", sites))
    if role == "player":
        for key, (_, _, _, col) in SITES.items():
            check(sites[key][2] == col, (tag, key, "source column", sites[key], col))
    if role == "previous":
        # The historical expression put the lock on the same statement as the
        # mutable borrow. Do not use the current source to label an older build.
        _, line, col = sites["p_busy"]
        check(
            sites["poison"] == (GEN, line, col + len("borrow_mut().data.lock().")),
            (tag, "expected historical clear", sites["poison"]),
        )
    if path:
        check(
            hashlib.sha256(path.read_bytes()).hexdigest() == stamp,
            ("changed image", path),
        )
    print(
        f"{len(CASES)} cases {snapshots} observations {stores} selected changes (Darwin M records pthread calls) {len(sites)} panic sites"
    )
    print(
        " ".join(
            f"{k}:{'pos' if f == POS else 'gen'}@{r}:{c}"
            for k, (f, r, c) in sites.items()
        )
    )


def queue_markers(rows):
    """Check terrain and placement markers before using the original as a baseline."""
    first = [1002, 207, 208, 219, 307, 308, 407, 507, 508, 519, 520]
    second = [1003, 607, 608, 619, 620]
    for mode, expected in {
        "q_start": [1, 0, [1000], [1001]],
        "q_reterrain": [1, 1, [1000], first],
        "q_send": [1, 1, [1000], second],
        "q_final": [1, 1, [1000, *second], []],
        "ok": [0, 0, [1000, *second], []],
        "accept_5": [0, 0, [1000, *first], []],
        "roster_replaced": [0, 0, [1000, 1003, 627, 628, 639, 640], []],
    }.items():
        actual = rows[mode]["observations"][-1][2]
        check(actual == expected, (mode, "queue tail", actual, expected))


def negatives(rows):
    def reject(mode, field, sample, role="original", sources=None):
        try:
            verify(mode, sample, rows[mode], role, sources)
        except AssertionError as exc:
            check(exc.args[0][:2] == ((role, mode), field), ("unrelated failure", exc))
            print("rejected", role, mode, field)
            return
        raise AssertionError(("accepted mutation", role, mode, field))

    old = deepcopy(rows["poison"])
    old["panic"][1] = GEN
    reject("poison", "panic owner or kind", old, "player")
    reject("poison", "panic owner or kind", rows["poison"], "previous")
    wrong = deepcopy(rows["poison"])
    wrong["panic"][3] += 1
    reject("poison", "reference location", wrong)
    # Distinguish the actual clear from a different valid unwrap at the same column.
    clear = "    self.data.lock().unwrap().positions.clear();"
    other = clear.replace("clear()", "insert(id, pos)")
    valid = deepcopy(rows["poison"])
    valid["panic"][2:] = [1, clear.index("unwrap") + 1]
    verify("poison", valid, rows["poison"], "player", {POS: [clear]})
    reject("poison", "position clear", valid, "player", {POS: [other]})
    valid["panic"][3] += 1
    reject("poison", "source token", valid, "player", {POS: [clear]})
    wrong = deepcopy(rows["ok"])
    wrong["observations"][1][1][1][1] += 1
    reject("ok", "observations", wrong)
    wrong = deepcopy(rows["q_start"])
    wrong["observations"][0][-1] += 1
    reject("q_start", "observations", wrong)
    wrong = deepcopy(rows["q_final"])
    wrong["observations"][-1][2][1] = 0
    reject("q_final", "observations", wrong)
    wrong = deepcopy(rows["roster_replaced"])
    wrong["observations"][-1][2][2][-1] = 620
    reject("roster_replaced", "observations", wrong)
    wrong = deepcopy(rows["s_fifth"])
    data = wrong["changes"]
    i = data.index(["M", 0])
    check(data[i + 1 : i + 3] == [["PB", 0], ["PR", 0]], "release control")
    data[i + 1 : i + 3] = data[i + 1 : i + 3][::-1]
    reject("s_fifth", "changes", wrong)


def player_images(paths):
    """Validate inputs across both roles before opening a guest."""
    seen = {ORIGINAL_SHA256}
    tags = {}
    elfs = []
    for path in paths:
        with path.open("rb") as src:
            header = src.read(64)
            if header[:2] != b"MZ":
                elfs.append(path)
                continue
            src.seek(int.from_bytes(header[60:64], "little"))
            coff = src.read(26)
        check(
            coff[:6] == b"PE\0\0\x64\x86"
            and coff[24:] == b"\x0b\x02"
            and coff[23] & 0x20,
            ("expected x64 PE32+ DLL", path),
        )
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        check(digest not in seen, ("duplicate or original image", path))
        seen.add(digest)
        tags[path] = "windows"
    for path, machine in player_elf_machines(elfs).items():
        tags[path] = "android" if machine == 183 else "linux"
    return tags


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--originals-only", action="store_true")
    parser.add_argument(
        "--player",
        type=Path,
        action="append",
        default=[],
        help="current player: Linux x86-64/Android AArch64 ELF or Windows x64 DLL",
    )
    parser.add_argument(
        "--previous",
        type=Path,
        action="append",
        default=[],
        help="840109e8 control, clear performed in the generator",
    )
    parser.add_argument(
        "--source-root",
        type=Path,
        help="player checkout containing src/ (default: this repository)",
    )
    args = parser.parse_args()
    if args.source_root and not args.player:
        parser.error("--source-root is only for --player images")
    if not __debug__:
        parser.error("run without -O")
    if args.originals_only == bool(args.player or args.previous):
        parser.error(
            "supply --player or --previous, or explicitly use --originals-only"
        )
    machines = player_images((*args.player, *args.previous))
    root = args.source_root or REPO_ROOT
    sources = (
        {p: (root / p).read_text(encoding="utf-8").splitlines() for p in (GEN, POS)}
        if args.player
        else None
    )
    rows = {}
    exercise(rows, "original", "linux")
    queue_markers(rows)
    for tag in ("android", "windows"):
        exercise(rows, "original", tag)
    data = slices()
    check(set(data) == {"arm64", "x86_64"}, "Mach-O slice set")
    for arch, tag in (("x86_64", "mac_x86"), ("arm64", "mac_arm")):
        mach = Mach(arch, data[arch], extra_crates=(b"core",))
        exercise(rows, "original", tag, mach=mach)
    if args.negative:
        negatives(rows)
    for role, paths in (("previous", args.previous), ("player", args.player)):
        for path in paths:
            exercise(rows, role, machines[path], path, sources)
    print(
        f"PASS originals=5 players={len(args.player)} historical_controls={len(args.previous)}"
    )


if __name__ == "__main__":
    main()

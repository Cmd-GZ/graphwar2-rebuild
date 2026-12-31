"""Exercise the clear method and inlined generator block on local x86-64 images.

Enter the generator just after the manager lookup, with a live Rc. Stop
after decrementing that Rc, or at the diagnostic site before unwinding.
The clear probe stubs only memset. Other checks also supply a cyclic Rc,
a synthetic ID snapshot, event sink and snapshot deallocator. Keep real
map updates and lookups. Stop before any diagnostic unwind.
"""

import gc
import re
import subprocess
from argparse import ArgumentParser
from hashlib import sha256
from itertools import chain
from pathlib import Path
from struct import pack, unpack
from types import SimpleNamespace

import capstone as cs
from addr_probe import Ctx
from capstone.x86_const import X86_OP_MEM, X86_REG_RIP
from desktop_history import RUST, release_path, releases
from desktop_history_vm import (
    elf_machine,
    images,
    local_image,
    source_locations,
    source_references,
    target,
)
from desktop_methods import mac_inputs, ms
from effect_replacement_history import AND, machine
from itch_reference import require as check
from naming_android import Elf64
from parser_boundaries import pe_machine
from pending_state_history import check_platform, check_producer
from plane_clear_history import (
    EXPECTED,
    GEN,
    GFILE,
    PFILE,
    POS,
    coff,
    decode,
    normalized,
    rip,
)
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn import x86_const as x
from win_names import PE

OWNERS = [
    ("graphwar_plane_pos_manager", "GraphwarPlanePosManager"),
    ("graphwar_level_generator", "GraphwarLevelGenerator"),
]
FULL = (1 << 64) - 1
DATA = 0x41000000
RC = DATA + 0x100
ARC = DATA + 0x200
CTRL = DATA + 0x3000
SP = DATA + 0xA000
RETURN = DATA + 0xC000
REG = x.UC_X86_REG_RSP
IP = x.UC_X86_REG_RIP


def words(*items):
    return pack("<" + "Q" * len(items), *items)


def load(tag, path, old):
    player = path is not None
    win = tag.startswith("w")
    if not player:
        row = releases()[tag]
        path = release_path(row, RUST)
        check(sha256(path.read_bytes()).hexdigest() == row["rust_sha256"], tag)
    if player:
        im = local_image(path, owners=OWNERS)
        vm = im.vm
        (g,) = im.names[(*OWNERS[1], "generate_level_custom")]
        m = im.names.get((*OWNERS[0], "clear_all_positions"), ())
        (method,) = m if m else (0,)
        check(bool(method) == win, ("unexpected clear boundary", tag))
        check(win == im.win and not im.arm, tag)
    if win:
        pe = PE(path)
        if not player:
            symbols = dict(coff(pe))

            def unique(prefix):
                return [
                    p for p, n in symbols.items() if re.fullmatch(prefix + "17h[a-f0-9]{16}E", n)
                ]

            (g,) = unique(GEN + "21generate_level_custom")
            m = unique(POS + "19clear_all_positions")
            check(bool(m) == (tag in ("w53a", "w53b", "w54", "w56", "w57")), tag)
            (method,) = m if m else (0,)
            vm = pe_machine(pe)
        sizes = {pe.image_base + b: e - b for b, e in pe.pdata_funcs()}
        section = pe.sec(".text")
        (fill,) = {
            pe.image_base + section["vaddr"] + v
            for n, v, s, *_ in pe.symbols()
            if n == "memset" and s == section["idx"]
        }
    else:
        ctx = Ctx(path)
        sizes = dict(ctx.fde_ranges)
        if not player:
            refs, _ = source_references(tag, PFILE)
            (g,) = [p for p, keys in refs.items() if (124, 26) in keys]
            file = Elf64(path)
            vm = elf_machine(ctx, file, file.data)
            method = 0
        rel = subprocess.check_output(["readelf", "-Wr", path], text=True)
        (fill,) = [
            int(s.split()[0], 16) for s in rel.splitlines() if "GLOB_DAT" in s and " memset@" in s
        ]
    im = SimpleNamespace(tag=tag, vm=vm)
    data = source_locations(im, {PFILE: 0, GFILE: 1})
    validate_sites(data[0], old)
    wanted = data[0][129 if old else 124, 26]
    return vm, g, method, sizes, fill, wanted, data[1], win


def pick_site(ins, slots):
    return {
        i.address: slots[rip(i)]
        for i in ins
        if i.mnemonic == "lea"
        and any(op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP for op in i.operands)
        and rip(i) in slots
    }


def plan(vm, entry, n, method, win, fill, wanted, level):
    body = bytes(vm.mem_read(entry, n))
    code = decode(body, entry)
    ins = list(code.values())
    if method:
        check(normalized(body, entry, code) == EXPECTED["manager"], "standalone fingerprint")
        start, stop, reg = entry, RETURN, x.UC_X86_REG_RCX
        busy = 0
    else:
        (index,) = [k for k, i in enumerate(ins) if i.mnemonic == "lock cmpxchg"]
        scan = [
            k
            for k, i in enumerate(ins[:index])
            if i.mnemonic == "cmp" and i.op_str.endswith(" + 0x10], 0")
        ]
        a = scan[-1]
        reg = ins[a].operands[0].mem.base
        prev = ins[a - 1]
        check(
            prev.mnemonic == "mov"
            and prev.operands[0].mem.base == REG
            and prev.operands[1].reg == reg,
            "loan spill",
        )
        start = prev.address
        after = next(k for k in range(index, len(ins)) if ins[k].mnemonic == "xchg")
        j = next(k for k in range(after, len(ins)) if ins[k].mnemonic == "dec")
        stop = ins[j + 1].address
        busy = ins[a + 1].operands[0].imm
        lev = pick_site(ins, {addr: loc for loc, addr in level.items()})
        check(busy in lev, ("guard", hex(busy), lev))
    poison_pcs = pick_site(ins, {wanted: 1})
    check(len(poison_pcs) == 1, ("clear poison site", hex(wanted), poison_pcs))
    (poison,) = poison_pcs

    def match(i):
        if i.mnemonic != "call":
            return False
        if win:
            return i.operands[0].type == cs.CS_OP_IMM and i.operands[0].imm == fill
        return "rip" in i.op_str and rip(i) == fill

    (call,) = [i for i in ins if match(i)]
    return start, stop, reg, busy, poison, call.address, call.size


def cases(method):
    # Markers model already deleted slots, not a natural sequence of deletions.
    for bins in (4, 8, 16, 32, 64):
        yield bins, 1, 0, 0, False
    yield 32, 2, 3, 0, False
    yield 32, 0, 0, 0, False
    yield 32, 0, 3, 0, False
    yield 32, 0, 3, 0, True
    yield 32, 2, 0, 0, True
    if not method:
        yield 32, 2, 0, 1, False
        yield 32, 2, 0, FULL, True


def run(vm, mode, tag, win, spec):
    start, stop, reg, busy, poison, call, size = spec
    method = mode == "independent"
    guard = ARC + 16
    width = 1 if win else 4
    arg = (
        (x.UC_X86_REG_RCX, x.UC_X86_REG_RDX, x.UC_X86_REG_R8)
        if win
        else (x.UC_X86_REG_RDI, x.UC_X86_REG_RSI, x.UC_X86_REG_RDX)
    )

    def before(u, pc, n, _):
        if pc == call:
            p, b, width_arg = (u.reg_read(a) for a in arg)
            check(
                (p, b & 255, width_arg, n) == (CTRL, 255, bins + 16, size),
                ("memset", hex(pc), hex(p), b & 255, width_arg),
            )
            log.append("fill")
            u.mem_write(CTRL, bytes([255]) * width_arg)
            u.reg_write(x.UC_X86_REG_RAX, p)
            u.reg_write(IP, call + n)
        else:
            check(pc in (busy, poison), hex(pc))
            log.append("busy" if pc == busy else "poison")
            u.emu_stop()

    def write(u, op, loc, n, val, _):
        val &= FULL
        name = {
            (guard, width, 1): "lock",
            (guard, width, 0): "unlock",
            (RC + 16, 8, FULL): "loan",
            (RC + 16, 8, 0): "return",
            (RC, 8, 2): "release",
            (ARC + 48, 8, 0): "items",
            (ARC + 40, 8, cap): "growth",
        }.get((loc, n, val))
        check(name, (hex(loc), n, hex(val)))
        log.append(name)

    hooks = [
        vm.hook_add(UC_HOOK_CODE, before, begin=pc, end=pc) for pc in [busy, poison, call] if pc
    ]
    hooks.append(vm.hook_add(UC_HOOK_MEM_WRITE, write, begin=RC, end=CTRL + 128))
    vm.ctl_flush_tb()
    count = 0
    for bins, used, gone, loan, bad in cases(method):
        cap = bins - 1 if bins <= 8 else bins * 7 // 8
        full = used > 0 and not loan and not bad
        desc = tag, mode, bins, used, gone, loan, bad
        vm.mem_write(RC, words(3, 4, FULL if method else loan, RC, DATA + 0x400, ARC))
        entries = b"\x42" * used + b"\x80" * gone + b"\xff" * (bins - used - gone)
        ctrl = entries + b"\xff" * max(0, 16 - bins) + entries[:16]
        check(len(ctrl) == bins + 16, desc)
        vm.mem_write(CTRL - 2048, bytes([121]) * 2048 + ctrl + b"1234")

        def table(locked, reset):
            return words(
                2,
                1,
                (int(bad) << (8 * width)) | locked,
                CTRL,
                bins - 1,
                cap if reset else cap - used - gone,
                0 if reset else used,
                513,
                751,
            )

        vm.mem_write(ARC, table(0, False))
        vm.mem_write(SP, words(RETURN) + bytes(1024))
        vm.reg_write(REG, SP + 8 if method else SP)
        if method:
            vm.mem_write(SP + 8, words(RETURN))

        # Older Windows images retain the panic counter mask in RBX.
        vm.reg_write(x.UC_X86_REG_RBX, (1 << 63) - 1)
        vm.reg_write(reg, RC + 24 if method else RC)
        log = []
        vm.emu_start(start, stop, count=1024)
        end = busy if loan else poison if bad else stop
        want = ["busy"] if loan else [] if method else ["loan"]
        if not loan:
            want += ["lock"]
            if bad:
                want += ["poison"]
            else:
                if used:
                    want += ["fill", "items", "growth"]
                want += ["unlock"]
                if not method:
                    want += ["return", "release"]
        check(vm.reg_read(IP) == end, (desc, hex(vm.reg_read(IP)), hex(end)))
        check(log == want, (desc, log, want))
        check(bytes(vm.mem_read(ARC, 72)) == table(int(not loan and bad), full), ("metadata", desc))
        body = bytes([255]) * len(ctrl) if full else ctrl
        check(
            bytes(vm.mem_read(CTRL - 2048, 2048 + len(body) + 4))
            == bytes([121]) * 2048 + body + b"1234",
            ("markers", desc),
        )
        count += 1
    for h in hooks:
        vm.hook_del(h)
    return count


LINUX_METHODS = {
    "new": 0x3C6D30,
    "get_position": 0x3C62B0,
    "set_position": 0x3C64C0,
    "get_all_positions": 0x3C66A0,
    "send_all_info_events": 0x3C6A10,
    "handle_entity_removed_event": 0x3C6B40,
}


def entries(tag, path):
    if tag in ("w60", "l60"):
        row = releases()[tag]
        path = release_path(row, RUST)
        check(sha256(path.read_bytes()).hexdigest() == row["rust_sha256"], tag)
        if tag == "l60":
            ctx = Ctx(path)
            elt = Elf64(path)
            check(ctx.rel[0x9BAC98] == 0x3C2530, tag)
            return elf_machine(ctx, elt, elt.data), LINUX_METHODS, dict(ctx.fde_ranges), False
        pe = PE(path)
        names = dict(coff(pe))
        symbols = {
            s: p
            for p, n in names.items()
            for s in LINUX_METHODS
            if re.fullmatch(POS + str(len(s)) + s + r"17h[0-9a-f]{16}E", n)
        }
        return (
            pe_machine(pe),
            symbols,
            {pe.image_base + b: e - b for b, e in pe.pdata_funcs()},
            True,
        )

    img = local_image(path, owners=OWNERS)
    if img.win:
        pe = PE(path)
        sizes = {pe.image_base + b: e - b for b, e in pe.pdata_funcs()}
    else:
        sizes = dict(Ctx(path).fde_ranges)
    entries_by_name = {}
    for key in LINUX_METHODS:
        (entries_by_name[key],) = img.names[(*OWNERS[0], key)]
    return img.vm, entries_by_name, sizes, img.win


M = RC + 24
Q = DATA + 0x400
V = DATA + 0x500
E = DATA + 0x600
H = DATA + 0x700
OUT = DATA + 0x800
IDS = DATA + 0x900
HIGH = 1 << 63
RAW = words(HIGH, 0x400921FB54442D18, 0x3FEFFFFFFFFFFEFF)
NEXT = words(0x7FF8000000000345, 0x4008000000000000, 0x3FF0000000000000)
KEY = 0x82000003
RKEY = 0xFFFFFFFF
FKEY = 0x11111337


def methods(tag, path, old):
    """Check the remaining eight sites and their success and failure paths."""
    vm, pcs, sizes, win = entries(tag, path)
    locs = source_locations(SimpleNamespace(tag=tag, vm=vm), {PFILE: 0})[0]
    sites = validate_sites(locs, old)
    by_pc = {}
    named_calls = {}
    profiles = {}
    for name, p in pcs.items():
        data = bytes(vm.mem_read(p, sizes[p]))
        code = decode(data, p)
        by_pc.update(pick_site(code.values(), {v: k for k, v in locs.items()}))
        named_calls[name] = [
            target(vm, i)
            for i in code.values()
            if i.mnemonic == "call" and (i.op_str.startswith("0x") or "rip" in i.op_str)
        ]
        if win and name not in ["handle_entity_removed_event", "set_position"]:
            profiles[name] = normalized(data, p, code)
    check(set(by_pc.values()) == set(sites) and len(by_pc) == 8, (tag, by_pc))
    print(tag, "sites", [(hex(a), b) for a, b in by_pc.items()])
    cyc = named_calls["new"][0]
    snap, get, add, free = named_calls["send_all_info_events"][:4]
    check(
        snap == pcs["get_all_positions"]
        and get == pcs["get_position"]
        and add in named_calls["set_position"],
        (tag, named_calls),
    )
    vm.mem_map(DATA, 0x10000)
    argregs = (
        (x.UC_X86_REG_RCX, x.UC_X86_REG_RDX, x.UC_X86_REG_R8)
        if win
        else (x.UC_X86_REG_RDI, x.UC_X86_REG_RSI, x.UC_X86_REG_RDX)
    )

    def rd(p, n):
        return bytes(vm.mem_read(p, n))

    def rq(p):
        return unpack("<Q", rd(p, 8))[0]

    def put(p, word):
        vm.mem_write(p, words(word))

    def count():
        return rq(ARC + 48)

    def reset():
        vm.mem_write(RC, words(1, 2, 0, RC, Q, ARC))
        vm.mem_write(ARC, words(2, 1, 0, CTRL, 31, 28, 0, 0x0123456789ABCDEF, 0xFEDCBA9876543210))
        vm.mem_write(CTRL - 1024, bytes(1024) + b"\xff" * 48)
        vm.mem_write(Q, words(3, 2, 0))
        vm.mem_write(V, RAW)
        vm.mem_write(E, words(HIGH + 14, KEY) + bytes(56))

    def ret(value=0):
        s = vm.reg_read(REG)
        vm.reg_write(x.UC_X86_REG_RAX, value)
        vm.reg_write(IP, rq(s))
        vm.reg_write(REG, s + 8)

    def before(u, pc, n, _):
        # Calls made by send_all_info_events identify the sink used by set_position.
        a, b, c = (u.reg_read(r) for r in argregs)
        if pc in by_pc:
            seen.append(by_pc[pc])
            u.emu_stop()
        elif pc == cyc:
            check(a == Q, ("rc", hex(a)))
            ret(RC)
        elif pc == add:
            check(
                a == Q + 24 and rq(Q + 16) == FULL and not rd(ARC + 16, 1)[0],
                ("enqueue", hex(a), hex(b)),
            )
            check(rq(b) == HIGH + 26, ("tag", hex(rq(b))))
            events.append((unpack("<I", rd(b + 32, 4))[0], rd(b + 8, 24)))
            ret()
        elif pc == snap and fake:
            check(b == M, (tag, hex(b)))
            u.mem_write(IDS, pack("<3I", KEY, FKEY, RKEY))
            u.mem_write(a, words(3, IDS, 3))
            ret(a)
        elif pc == get:
            check(b == M and not rd(ARC + 16, 1)[0], ("get", tag))
            reads.append(c & 0xFFFFFFFF)
        elif pc == free:
            check((a, b, c) == (IDS, 12, 4), (hex(a), b, c))
            ret()

    for pc in (*by_pc, cyc, snap, get, add, free):
        vm.hook_add(UC_HOOK_CODE, before, begin=pc, end=pc)

    def watch(u, op, loc, n, v, _):
        check(n == (1 if win else 4) and v in (0, 1), ("lock", loc, n, v))
        locks.append(v)

    vm.hook_add(UC_HOOK_MEM_WRITE, watch, begin=ARC + 16, end=ARC + 16)
    fake = False
    reached = set()

    def invoke(name, *args, failure=None, cycles=None):
        nonlocal seen, events, reads, locks
        seen = []
        events = []
        reads = []
        locks = []
        put(SP + 8, RETURN)
        vm.reg_write(REG, SP + 8)
        for reg, value in zip(argregs, args):
            vm.reg_write(reg, value)
        try:
            vm.emu_start(pcs[name], RETURN, count=20000)
        except Exception:
            print(
                "issue",
                tag,
                name,
                hex(vm.reg_read(IP)),
                hex(rq(vm.reg_read(REG))),
                locks,
                reads,
                events,
                seen,
            )
            raise
        check(
            seen == ([] if failure is None else [sites[failure]]), (tag, name, seen, failure, locks)
        )
        check((vm.reg_read(IP) == RETURN) == (failure is None), (tag, name, hex(vm.reg_read(IP))))
        if cycles is not None:
            check(locks == cycles, (tag, name, locks, cycles))
        reached.update(seen)

    seen = events = reads = locks = []

    # The synthetic cyclic helper returns an already borrowed Rc to force
    # the constructor guard before any subscription can be registered.
    for loan in (1, FULL):
        reset()
        put(RC + 16, loan)
        invoke("new", H, Q, failure=0, cycles=[])
        reset()
        put(Q + 16, loan)
        invoke("set_position", M, KEY, V, failure=2, cycles=[1, 0])
        check(not events and count() == 1 and rq(Q + 16) == loan, tag)
        invoke("get_position", OUT, M, KEY, cycles=[1, 0])
        check(rq(OUT) & 0xFF == 1 and rd(OUT + 8, 24) == RAW, tag)
        fake = True
        invoke("send_all_info_events", M, failure=5, cycles=[1, 0])
        check(reads == [KEY] and not events, tag)
        fake = False
    # The wrong event is paired with a poisoned table, so tag validation
    # must win before any lock acquisition.
    for case, name, args in (
        (1, "set_position", (M, KEY, V)),
        (3, "get_position", (OUT, M, KEY)),
        (4, "get_all_positions", (OUT, M)),
        (6, "handle_entity_removed_event", (M, E)),
        (7, "handle_entity_removed_event", (M, E)),
    ):
        reset()
        put(Q + 16, FULL)
        vm.mem_write(ARC + 16 + (1 if win else 4), b"\x01")
        if case == 7:
            put(E, HIGH + 13)
        invoke(name, *args, failure=case, cycles=[] if case == 7 else [1])
        check(not events and count() == 0 and rq(Q + 16) == FULL, tag)
    check(reached == set(sites), (tag, reached))
    reset()
    for key, raw, items in ((KEY, RAW, 1), (KEY, NEXT, 1), (RKEY, RAW, 2)):
        vm.mem_write(V, raw)
        invoke("set_position", M, key, V, cycles=[1, 0])
        check(
            events == [(key, raw)] and count() == items and rq(Q + 16) == 0, (tag, events, count())
        )
    # Two real entries, including a replacement and a missing middle ID.
    fake = True
    invoke("send_all_info_events", M, cycles=[1, 0] * 3)
    check(
        reads == [KEY, FKEY, RKEY]
        and events == [(KEY, NEXT), (RKEY, RAW)]
        and count() == 2
        and rq(Q + 16) == 0,
        (tag, reads, events),
    )
    fake = False
    for key, n in ((FKEY, 2), (KEY, 1), (KEY, 1), (RKEY, 0)):
        put(E + 8, key)
        invoke("handle_entity_removed_event", M, E, cycles=[1, 0])
        check(not events and count() == n, (tag, key, n, events))
        invoke("get_position", OUT, M, key, cycles=[1, 0])
        check((rq(OUT) & 0xFFFFFFFF) == 0, tag)
    print(tag, len(reached), "sites, event order, missing IDs, busy queue and poison")
    return profiles


def check_macos(expected):
    """Check the exact v0 closure path and first call, not just a type name."""
    for tag in ("m53a", "m53b", "m54", "m56", "m57", "m60"):
        row = releases()[tag]
        data = release_path(row, RUST).read_bytes()
        check(sha256(data).hexdigest() == row["rust_sha256"], tag)
        slices = mac_inputs(data, tag)
        check(set(slices) == {"arm64", "x86_64"}, tag)
        for arch, body in slices.items():
            im = ms.Mach(arch, body)
            names = {
                n: ps
                for n, ps in im.names.items()
                if "PlanePosManager" in n and "new_cyclic_in" in n
            }
            entry = im.one(
                "<graphwarrust::graphwar_plane_pos_manager::GraphwarPlanePosManager>::new"
            )
            target = im.one(expected)
            arm = arch == "arm64"
            md = (
                cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
                if arm
                else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
            )
            md.detail = True
            calls = [i for i in md.disasm(im.span(entry), entry) if i.mnemonic in ("bl", "call")]
            first = calls[0]
            check(
                first.operands[0].type == cs.CS_OP_IMM and first.operands[0].imm == target,
                (tag, arch, first.op_str, hex(target)),
            )
            print(tag, arch, hex(entry), hex(first.address), hex(target))
            check(set(names) == {expected}, tag)
            check(len(names[expected]) == 1, tag)


CYCLIC = (
    "<alloc::rc::Rc<core::cell::RefCell<graphwarrust::graphwar_plane_pos_manager::GraphwarPlanePosManager>>>"
    "::new_cyclic_in::<<graphwarrust::graphwar_plane_pos_manager::GraphwarPlanePosManager>::new::{closure#0}>"
)


def validate_sites(locs, old):
    previous = (
        (99, 17),
        (140, 26),
        (141, 26),
        (148, 26),
        (153, 26),
        (160, 34),
        (175, 41),
        (173, 13),
    )
    release = (
        (81, 27),
        (111, 26),
        (112, 26),
        (116, 26),
        (120, 26),
        (133, 34),
        (142, 34),
        (144, 18),
    )
    sites = previous if old else release
    check(set(locs) == set(sites) | {(129 if old else 124, 26)}, ("unexpected plane site", locs))
    return sites


def release_sites():
    """Do not infer the number or identity of locations from just the two x86 tests."""
    seen = set()
    for image in chain(images(), [machine(AND)]):
        key = image.tag, image.arch
        check(key not in seen, ("duplicate image", key))
        seen.add(key)
        validate_sites(source_locations(image, {PFILE: 0})[0], False)
        del image
        gc.collect()
    check(len(seen) == 41, ("release coverage", seen))
    print(len(seen), "release images with all nine position sites")


def check_closure(profile, symbols, old):
    names = [n for n in symbols if "PlanePosManager" in n and "new_cyclic_in" in n]
    desired = CYCLIC.replace("graphwarrust", "gw2_rebuild")
    if old:
        desired = desired.replace(">::new::", ">::with_queue::")
    check(names == [desired], ("cyclic owner", profile, names, desired))


def verify_player(profile, path, old):
    check_producer(profile, path.read_bytes())
    player = local_image(path, owners=OWNERS)
    check_platform(player, profile, path)
    locs = source_locations(player, {PFILE: 0})[0]
    validate_sites(locs, old)
    labelled = profile in ("linux96v0", "linux99", "arm99")
    names = subprocess.check_output(["nm", "-nC", "--defined-only", path], text=True)
    symbols = [s.split(maxsplit=2)[-1] for s in names.splitlines() if s.strip()]
    owner = "::".join(("gw2_rebuild", *OWNERS[0]))
    variants = (owner + "::new", f"<{owner}>::new")
    check([n for n in symbols if n in variants] == [variants[labelled]], ("constructor", profile))
    if labelled:
        check_closure(profile, symbols, old)
    print(
        profile,
        "old" if old else "restored",
        len(locs),
        "sites",
        "named closure" if labelled else "legacy (owner NOT RUN)",
    )


def exercise(tag, path=None, old=False):
    vm, g, m, sizes, fill, wanted, level, win = load(tag, path, old)
    vm.mem_map(DATA, 0x10000)
    total = 0
    for pc, mode in [(g, "generator"), (m, "independent")]:
        if pc:
            spec = plan(vm, pc, sizes[pc], pc == m, win, fill, wanted, level)
            count = run(vm, mode, tag, win, spec)
            print(tag, mode, hex(pc), *[hex(i) for i in spec[:2] + spec[3:-1]], count)
            total += count
    return total


def check_player_set(players, role, old, windows, seen, *, managers=False):
    total = 0
    for profile in ("linux96", "linux96v0", "linux99", "win96", "arm96", "arm99"):
        path = players / profile / (role + (".dll" if profile == "win96" else ".so"))
        digest = sha256(path.read_bytes()).hexdigest()
        check(digest not in seen, ("duplicate player", path))
        seen.add(digest)
        verify_player(profile, path, old)
        if not profile.startswith("arm"):
            total += exercise(profile, path, old)
            out = methods(profile, path, old)
            if profile == "win96":
                if managers:
                    from plane_constructor import compare_manager

                    compare_manager(windows, out)
                else:
                    check(windows == out, ("normalized Windows compare", windows, out))
        gc.collect()
    check(total == 58, ("x86 player clear coverage", total))
    print("verified", total, "player clear cases", role, "old" if old else "new")


def negative():
    """Run failing controls against known-good images. Change only synthetic table bytes."""

    def reject(action, reason):
        try:
            action()
        except ValueError as error:
            check(reason in str(error), ("unexpected failure", error))
        else:
            raise AssertionError(("accepted wrong explanation", reason))

    reject(lambda: check_macos(CYCLIC.replace(">::new::", ">::with_queue::")), "with_queue")
    reject(lambda: methods("l60", None, True), "unexpected plane site")

    def wrong_diagnostic():
        vm, g, _, sizes, fill, _, level, win = load("w60", None, False)
        locs = source_locations(SimpleNamespace(tag="w60", vm=vm), {PFILE: 0})[0]
        plan(vm, g, sizes[g], False, win, fill, locs[111, 26], level)

    reject(wrong_diagnostic, "clear poison site")
    for empty in (False, True):
        vm, g, _, sizes, fill, site, level, win = load("w60", None, False)
        spec = plan(vm, g, sizes[g], False, win, fill, site, level)
        vm.mem_map(DATA, 0x10000)
        (pc,) = [
            i.address
            for i in decode(vm.mem_read(g, sizes[g]), g).values()
            if i.mnemonic == "xchg" and spec[0] < i.address < spec[1]
        ]
        seen = []

        def corrupt(u, addr, _n, _data):
            # Either erase a tombstone in an empty map, or leave a stale marker.
            if empty and u.mem_read(CTRL, 1) != b"\x80":
                return
            u.mem_write(CTRL, b"\xff" if empty else b"\x80")
            seen.append(addr)

        vm.hook_add(UC_HOOK_CODE, corrupt, begin=pc, end=pc)
        reject(lambda: run(vm, "generator", "w60", win, spec), "markers")
        check(seen == [pc], ("control not executed once", seen))
    print("rejected 5 wrong closure, location and marker controls")


def compare_controls(players, windows):
    """Keep source coordinates fixed while discriminating between plausible rewrites."""
    from position_erase import Machine, REF_DIR, Trial, expected as erase_trace

    def control(profile, file):
        path = players / profile / file
        verify_player(profile, path, False)
        return path

    path = control("linux99", "early_key.so")
    linux = Machine(REF_DIR / "game/libgraphwarrust.so", reference=True)
    observer = Trial(linux, Machine(path), False, False)
    check(observer.fused is not None, "expected inlined position deletion")
    reference = erase_trace(False, "hit", False, fused=True)
    early = reference.copy()
    early.insert(2, early.pop(4))
    try:
        observer.run_case("hit")
    except AssertionError as err:
        check(
            err.args == (("removal order", OWNERS[0][0], "hit", early, reference),),
            ("unexpected key contrast", err.args),
        )
    else:
        raise AssertionError("accepted deletion key saved before lock")

    path = control("win96", "named_ids.dll")
    alternate = methods("win96", path, False)
    name = "send_all_info_events"
    check(
        alternate.keys() == windows.keys()
        and all(alternate[k] == windows[k] for k in windows if k != name),
        "unrelated change in Windows control",
    )
    check(windows[name][:3] == (319, 87, 8) and alternate[name][:3] == (322, 87, 8), "frame")
    print("Detected early key spill and named snapshot frame, same nine sites")


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    matrix = p.add_mutually_exclusive_group()
    matrix.add_argument("--players", type=Path, help="paired baseline and candidate libraries")
    matrix.add_argument(
        "--managers", type=Path, help="nine restored sites on both sides of manager_order_build.sh"
    )
    p.add_argument(
        "--negative",
        action="store_true",
        help="exercise five image controls and two more with --players",
    )
    args = p.parse_args()
    release_sites()
    check_macos(CYCLIC)
    tags = [k for k in releases() if k[0] in "wl"]
    check(len(tags) == 21, "reference coverage")
    total = 0
    for tag in tags:
        total += exercise(tag)
        gc.collect()
    check(total == 302, ("x86 reference clear coverage", total))
    print("verified", total, "reference clear cases")
    methods("l60", None, False)
    windows = methods("w60", None, False)
    print("Normalized Windows reference:", windows)
    if args.players:
        seen = set()
        check_player_set(args.players, "baseline", True, windows, seen)
        check_player_set(args.players, "candidate", False, windows, seen)
        if args.negative:
            compare_controls(args.players, windows)
    elif args.managers:
        seen = set()
        for role in ("baseline", "candidate"):
            check_player_set(args.managers, role, False, windows, seen, managers=True)
    else:
        print("Player probes NOT RUN")
    if args.negative:
        negative()
    else:
        print("Negative controls NOT RUN")


if __name__ == "__main__":
    main()

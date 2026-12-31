"""Replay room publisher registration and release each captured environment separately.

Run the original machine code with synthetic nonempty reference counts. The allocator,
event registration boundary and the early Linux array copy are modeled by the harness.
"""

from pending_state_history import check_platform, check_producer
from player_count_history import linux_sites, register
from addr_probe import Ctx
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
from struct import pack, unpack
import re
from subprocess import check_output
import capstone as cs
from unicorn import (
    UC_HOOK_CODE,
    UC_HOOK_MEM_WRITE,
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_INVALID,
)
from desktop_history_vm import BASE, Image, images, local_image, target
from desktop_history import RUST, release_path, releases
from desktop_methods import mac_inputs, apple
from linux_history_names import demangle
from opening_history import AND, extents
from queue_publication import disassembler, rebase
from itch_reference import require


def names(img, path):
    if isinstance(img, Image):
        path = release_path(releases()[img.tag], RUST)
        if img.tag.startswith("l") and not img.early:
            return {linux_sites(path, False)["periodic"]: "::game_server_thread"}
        if img.tag.startswith("m"):
            raw = mac_inputs(path.read_bytes(), img.tag)[img.arch]
            n = {
                m.addr: m.name.replace("<", "").replace(">", "")
                for m in demangle(apple(raw, img.early))
            }
            if img.tag == "m50":
                # Both functions in this build are inlined in the thread entry.
                a = 0xBF538 if img.arm else 0xD8580
                lines = check_output(
                    ["llvm-nm", "--defined-only", "-"], input=raw
                ).decode()
                require(
                    any(
                        int(row.split()[0], 16) == a
                        for row in lines.splitlines()
                        if "__rust_begin_short_backtrace" in row
                    ),
                    "m50",
                )
                n[a] = "::game_server_thread"
            return n
    text = check_output(["nm", "--defined-only", "-C", path], text=True)
    return {
        int(p, 16): s.replace("<", "").replace(">", "")
        for p, s in re.findall(r"^([0-9a-f]+) [tT] (.*)$", text, re.M)
    }


def linux_calls(img, n, ops):
    path = release_path(releases()[img.tag], RUST)
    ctx = Ctx(path)
    callback = linux_sites(path, img.early)["room"]
    [vt] = [
        p - 32
        for p, t in ctx.rel.items()
        if t == callback and ctx.read(p - 24, 16) == pack("<QQ", 24, 8)
    ]
    sites = [
        i
        for i, op in enumerate(ops)
        if op.mnemonic == "lea"
        and op.operands[-1].mem.base == cs.x86.X86_REG_RIP
        and op.address + op.size + op.disp == vt
    ]
    calls = [
        next(j for j in range(i + 1, i + 10) if ops[j].mnemonic == "call")
        for i in sites
    ]
    if img.early:
        # The loop may keep the subscriber target in a register. Check it at execution.
        [sub] = [
            p
            for p, s in n.items()
            if s.endswith("::GraphwarEventHandler::subscribe_to_event")
        ]
        return sub, calls
    targets = set()
    for j in calls:
        op = ops[j]
        if op.operands[0].type == cs.CS_OP_REG:
            mov = next(
                a
                for a in reversed(ops[:j])
                if a.mnemonic == "mov"
                and a.operands[0].type == cs.CS_OP_REG
                and a.operands[0].reg == op.operands[0].reg
            )
            require(
                mov.operands[-1].type == cs.CS_OP_MEM
                and mov.operands[-1].mem.base == cs.x86.X86_REG_RIP,
                "subscription slot",
            )
            targets.add(ctx.rel[mov.address + mov.size + mov.disp])
        else:
            targets.add(target(img.vm, op))
    [sub] = targets
    return sub, calls


def calls(img, path=AND):
    n = names(img, path)
    spans = extents(img, path)
    md = disassembler(img)
    rebase(img)
    [worker] = [p for p, s in n.items() if s.endswith("::game_server_thread")]
    ops = list(md.disasm(img.vm.mem_read(worker, spans[worker]), worker))
    refs = defaultdict(list)
    for i, k in enumerate(ops):
        if k.mnemonic in ("bl", "call") and (
            k.operands[0].type == cs.CS_OP_IMM
            or k.operands[0].type == cs.CS_OP_MEM
            and k.operands[0].mem.base == cs.x86.X86_REG_RIP
        ):
            refs[target(img.vm, k)].append(i)
    if isinstance(img, Image) and img.tag.startswith("l"):
        sub, sites = linux_calls(img, n, ops)
        return n, worker, ops, sub, sites, spans
    else:
        [sub] = [
            p
            for p, s in n.items()
            if s.endswith("::GraphwarEventHandler::subscribe_to_event")
        ]
    owners = [
        q
        for p, v in refs.items()
        if n.get(p, "").endswith("::GraphwarModuleContainer::add_module")
        for q in v
    ]
    if owners:
        refs[sub] = [i for i in refs[sub] if i > max(owners)]
    return n, worker, ops, sub, refs[sub], spans


SP = BASE + 0x9000
FP = BASE + 0xC000
M, R, S = [BASE + x for x in (0x100, 0x200, 0x300)]
IDS = {M: "M", R: "R", S: "S"}
SEED = {M: 5, R: 11, S: 17}
HEAP = BASE + 0x2000


def words(*v):
    return pack("<" + "Q" * len(v), *v)


EVENTS = (
    "game_name_info_event",
    "player_info_event",
    "game_state_info_event",
    "axis_mode_info_event",
    "function_mode_info_event",
    "turn_mode_info_event",
    "time_mode_info_event",
    "entity_removed_event",
    "lock_info_event",
)


def get(u, a, n=1):
    return unpack("<" + "Q" * n, u.mem_read(a, 8 * n))


def originals():
    yield local_image(AND, True, owners=())
    yield from images(apple_atomics=True)


def frame_aliases(ops, stop):
    """Resolve named ARM64 frame addresses at an interior resume point.

    Only keep SP and callee-saved aliases agreed on by every reaching
    predecessor. In particular, an error arm need not preserve a success
    arm's pointer to a stack temporary.
    """

    def reg(op, value):
        name = op.reg_name(value)
        if name == "fp":
            return "x29"
        return "x" + name[1:] if name.startswith("w") else name

    keep = {"sp", *(f"x{n}" for n in range(19, 30))}
    todo = [0]
    incoming = {0: {"sp": 0}}
    index = {op.address: j for j, op in enumerate(ops[: stop + 1])}
    while todo:
        j = todo.pop()
        if j == stop:
            continue
        op = ops[j]
        args = op.operands
        state = incoming[j]
        out = state.copy()
        for written in op.regs_access()[1]:
            out.pop(reg(op, written), None)
        if op.mnemonic in ("add", "sub", "mov") and args[1].type == cs.CS_OP_REG:
            dst = op.reg_name(args[0].reg)
            dst = "x29" if dst == "fp" else dst
            src = reg(op, args[1].reg)
            if dst in keep and src in state:
                if op.mnemonic == "mov":
                    out[dst] = state[src]
                elif args[2].type == cs.CS_OP_IMM:
                    delta = args[2].imm << args[2].shift.value
                    out[dst] = state[src] + (delta if op.mnemonic == "add" else -delta)
        if op.writeback:
            for k, arg in enumerate(args):
                if arg.type != cs.CS_OP_MEM:
                    continue
                base = reg(op, arg.mem.base)
                if base not in state or arg.mem.index:
                    continue
                if k + 1 == len(args):
                    out[base] = state[base] + arg.mem.disp
                elif args[k + 1].type == cs.CS_OP_IMM:
                    out[base] = state[base] + args[k + 1].imm
        edges = []
        if op.mnemonic not in ("b", "br", "ret", "brk"):
            edges.append(j + 1)
        if (
            op.group(cs.CS_GRP_JUMP)
            and op.mnemonic != "bl"
            and args[-1].type == cs.CS_OP_IMM
        ):
            if args[-1].imm in index:
                edges.append(index[args[-1].imm])
        for successor in edges:
            if successor in incoming:
                old = incoming[successor]
                merged = {k: v for k, v in old.items() if out.get(k) == v}
                if merged == old:
                    continue
                incoming[successor] = merged
            else:
                incoming[successor] = out.copy()
            todo.append(successor)
    final = incoming.get(stop, {})
    if "sp" not in final:
        return {}
    return {k: addr - final["sp"] for k, addr in final.items() if k != "sp"}


def prepare(img, ops, sites, mode):
    """Resume at the release of the last manager borrow and seed its live inputs."""
    u = img.vm
    u.mem_map(BASE, 0x10000)
    pc, sp, fp, ret = [
        register(img, v)
        for v in (
            ("pc", "sp", "x29", "x0") if img.arm else ("rip", "rsp", "rbp", "rax")
        )
    ]
    u.reg_write(sp, SP)
    u.reg_write(fp, FP)
    for addr, v in SEED.items():
        u.mem_write(addr, words(v, 1, 2**64 - 1))
    require(len(sites) in (1, 9), "missing publisher calls")
    h = sites[0]
    if img.arm:
        i = max(
            j
            for j, k in enumerate(ops[:h])
            if k.mnemonic == "ldr"
            and k.operands[-1].mem.disp == 16
            and ops[j - 1].mnemonic == "bl"
        )
    else:
        i = max(
            j
            for j, k in enumerate(ops[:h])
            if k.mnemonic == "inc"
            and k.operands[0].type == cs.CS_OP_MEM
            and k.operands[0].mem.disp == 16
        )
    require(ops[i - 1].mnemonic in ("call", "bl"), "last manager")
    first = ops[i]
    base = first.reg_name(first.operands[-1].mem.base)
    if img.arm:
        offsets = frame_aliases(ops, i)
        for name, disp in offsets.items():
            require(0 <= disp < FP - SP, ("stack address", name, disp))
            u.reg_write(register(img, name), SP + disp)
    u.reg_write(register(img, base), M)
    start = i
    hold = img.early if isinstance(img, Image) else False
    # The earliest releases keep the modules handle live across the last insertion.
    slots = []
    frame = u.reg_read(fp)
    stack = {"sp": SP, "fp": frame, "x29": frame, "rsp": SP}
    if img.tag.startswith("m"):
        stack["rbp"] = FP
    for op in ops[i + 1 : h]:
        if (
            op.mnemonic not in ("mov", "ldr", "ldur", "ldp")
            or op.operands[-1].type != cs.CS_OP_MEM
        ):
            continue
        mem = op.operands[-1].mem
        reg = op.reg_name(mem.base)
        if reg not in stack or mem.index:
            continue
        addr = stack[reg] + mem.disp
        if addr not in slots:
            slots.append(addr)
        if op.mnemonic == "ldp" and addr + 8 not in slots:
            slots.append(addr + 8)
        if len(slots) == (2 if hold else 3):
            break
    for a, p in zip(slots, (R, S) if hold else (M, R, S), strict=True):
        u.mem_write(a, words(p))
    if img.arm and hold:
        u.reg_write(register(img, "x24"), BASE + 0xC00)
    endops = ops[sites[-1] + 1 : sites[-1] + 50]
    if mode == "single":
        j = next(j for j, k in enumerate(endops) if k.mnemonic in ("bl", "call"))
        end = next(
            k.address + k.size for k in endops[j + 1 :] if k.mnemonic in ("bl", "call")
        )
    else:
        d = [
            k
            for k in endops
            if k.mnemonic in ("jne", "b.ne") and k.operands[0].imm > k.address
        ]
        end = d[2].operands[0].imm
    return ops[start].address, end, (pc, sp, ret), slots


def measure(img, path=AND, mode="boxed"):
    u = img.vm
    n, worker, ops, sub, hits, spans = calls(img, path)
    start, end, (pc, sp, ret), slots = prepare(img, ops, hits, mode)
    calls0 = {
        op.address: op
        for op in ops
        if op.mnemonic in ("call", "bl") and start <= op.address < end
    }
    regs = [
        register(img, r)
        for r in (
            ("x0", "x1", "x2", "x3", "x4")
            if img.arm
            else ("rcx", "rdx", "r8", "r9")
            if img.win
            else ("rdi", "rsi", "rdx", "rcx", "r8")
        )
    ]
    r = u.reg_read
    trail = []
    allocated = []
    events = []
    handlers = set()
    vtables = set()
    templates = []
    drops = []
    reads = []
    executed = []
    alloc = set()
    free = set()

    def row(a):
        return get(u, a)[0]

    def write(_, op, addr, size, value, __):
        if addr not in IDS:
            return
        delta = value - row(addr)
        require(size == 8 and abs(delta) == 1, ("counts", hex(addr), delta))
        trail.append(IDS[addr] if delta > 0 else IDS[addr].lower())

    def read(_, op, addr, size, value, __):
        if HEAP <= addr < HEAP + 24 and len(events) < 9:
            reads.append((addr - HEAP, size))

    def step(_, a, size, __):
        if a not in calls0:
            return
        op = calls0[a]
        dst = (
            r(register(img, op.op_str))
            if op.operands[0].type == cs.CS_OP_REG
            else target(u, op)
        )
        values = [r(v) for v in regs]
        if img.win:
            values.append(row(r(sp) + 32))
        b, c, d, e, f = values
        if dst == sub:
            require(1 <= d <= 40 and len(events) < len(EVENTS), "event name")
            event = bytes(u.mem_read(c, d)).decode()
            require(event == EVENTS[len(events)], ("event", event))
            require(
                e == allocated[-1] and get(u, e, 3) == (M, S, R),
                ("environment", hex(e), [hex(x) for x in get(u, e, 3)]),
            )
            if mode != "stack":
                require(get(u, HEAP, 3) == (M, S, R), "template")
            drop, sz, alignment, once, callback = get(u, f, 5)
            require(
                (sz, alignment) == (24, 8)
                and all(x in spans for x in (drop, once, callback)),
                ("table", hex(f), hex(drop), hex(once), hex(callback)),
            )
            handlers.add(b)
            vtables.add(f)
            events.append(event)
            executed.append(a)
            templates.append(tuple(row(z) - SEED[z] for z in IDS))
            trail.append("C")
        elif vtables and dst == row(next(iter(vtables))):
            require(
                (SP <= b < FP + 0x800 if mode == "stack" else b == HEAP)
                and len(events) == 9
                and get(u, b, 3) == (M, S, R),
                "template drop",
            )
            drops.append(a)
            return
        elif dst and u.mem_read(dst, 6).startswith(
            b"\xc0\x03\x5f\xd6" if img.arm else (b"\xc3", b"\x55\x48\x89\xe5\x5d\xc3")
        ):
            pass
        elif (b, c) == (24, 8):
            alloc.add(dst)
            p = HEAP + len(allocated) * 0x80
            allocated.append(p)
            trail.append("A")
            u.reg_write(ret, p)
        elif (b, c, d) == (HEAP, 24, 8):
            free.add(dst)
            trail.append("F")
        elif (
            d == 144
            and SP <= b < FP + 0x1000
            and (not dst or "memcpy" in n.get(dst, ""))
        ):
            u.mem_write(b, bytes(u.mem_read(c, d)))
            u.reg_write(ret, b)
        else:
            raise ValueError(
                ("call", hex(a), hex(dst), n.get(dst), *[hex(v) for v in values])
            )
        u.reg_write(pc, a + size)

    last = []

    def bad(_, op, a, s, v, __):
        last.append((hex(r(pc)), hex(a), s))
        return False

    hooks = [
        u.hook_add(UC_HOOK_MEM_WRITE, write, begin=M, end=S + 16),
        u.hook_add(UC_HOOK_MEM_READ, read, begin=HEAP, end=HEAP + 23),
        u.hook_add(UC_HOOK_CODE, step),
        u.hook_add(UC_HOOK_MEM_INVALID, bad),
    ]
    try:
        u.emu_start(start, end, count=2500)
        require(r(pc) == end and r(sp) == SP, ("end", hex(end), hex(r(pc))))
    except Exception as ex:
        raise RuntimeError(
            (
                hex(start),
                [hex(v) for v in slots],
                "".join(trail),
                hex(r(pc)),
                last,
                str(ex),
            )
        ) from ex
    finally:
        for h in hooks:
            u.hook_del(h)
    [vt] = vtables
    drop, _, _, once, callback = get(u, vt, 5)
    require(
        len(alloc) == len(handlers) == len(drops) == 1 and events == list(EVENTS),
        "publisher",
    )
    require(
        len(free) == int(mode != "stack")
        and len(allocated) == 9 + int(mode != "stack"),
        "allocations",
    )
    require(set(executed) == {ops[j].address for j in hits}, "subscription sites")
    require(row(M + 16) == 0, "module borrow")

    def count():
        return tuple(row(x) - SEED[x] for x in IDS)

    require(count() == (9, 9, 9) and all(row(x + 8) == 1 for x in IDS), "live handles")
    same = expected(mode)
    require("".join(trail) == same, ("timeline", trail))
    require(
        templates
        == [
            (x,) * 3
            for x in range(2 if mode == "single" else 3, 11 if mode == "single" else 12)
        ],
        "references at registration",
    )
    require(
        Counter(reads)
        == (Counter() if mode == "stack" else Counter({(x, 8): 9 for x in (0, 8, 16)})),
        ("template reads", reads),
    )
    if len(n) > 1:
        require(
            "::GameServerData::subscribe_to_room_info_updates" in n.get(callback, "")
            and "closure" in n[callback],
            ("callback", hex(callback), n.get(callback)),
        )
    require(spans[callback] > 256, ("callback body", hex(callback)))
    # Exercise the actual destructor for each registered value in an imposed order.
    sentinel = BASE + 0xF800
    for k, p in enumerate(allocated[-9:]):
        require(get(u, p, 3) == (M, S, R), "published handles")
        h = u.hook_add(UC_HOOK_MEM_WRITE, write, begin=M, end=S + 16)
        try:
            if img.arm:
                u.reg_write(register(img, "x30"), sentinel)
            else:
                u.reg_write(sp, SP - 8)
                u.mem_write(SP - 8, words(sentinel))
            u.reg_write(regs[0], p)
            u.emu_start(drop, sentinel, count=120)
            require(
                r(pc) == sentinel
                and r(sp) == SP
                and count() == (8 - k,) * 3
                and trail[-3:] == list("msr"),
                ("subscriber drop", k),
            )
        finally:
            u.hook_del(h)
    require(
        "".join(trail) == same + "msr" * 9 and all(row(x + 8) == 1 for x in IDS),
        "complete release",
    )
    return (
        hex(worker),
        hex(start),
        hex(end),
        hex(sub),
        len(hits),
        hex(vt),
        hex(drop),
        hex(once),
        hex(callback),
        spans[callback],
        hex(drops[0]),
        len(allocated),
        len(executed),
        templates[-1][0],
        len(reads),
        same,
    )


def expected(mode):
    """Upper/lower case for clone/drop. A allocates, C subscribes, F frees."""
    if mode == "boxed":
        return "MRSSRMA" + "AMSRC" * 9 + "msrFsrm"
    if mode == "single":
        return "MRSA" + "AMSRC" * 9 + "msrF"
    if mode == "stack":
        return "MRSSRM" + "MSRAC" * 9 + "msrsrm"
    raise ValueError(mode)


TABLE = Path(__file__).resolve().parents[1] / "fixtures/room_registrations.tsv"
HEADER = "build arch owner begin end subscribe sites table drop once callback callback_bytes template_drop allocs events peak reads timeline".split()


def table():
    rows = []
    for img in originals():
        row = measure(img)
        want = 1 if isinstance(img, Image) and img.early else 9
        require(row[4] == want, (img.tag, "subscription sites"))
        rows.append((img.tag, img.arch, *row))
    require(len({r[:2] for r in rows}) == len(rows) == 41, "missing slice")
    return "".join("\t".join(map(str, row)) + "\n" for row in [HEADER, *rows])


def player(profile, path, mode="boxed"):
    require(profile in ("arm96", "arm99", "linux96", "linux99", "win96"), "profile")
    img = local_image(path, owners=())
    check_producer(profile, path.read_bytes())
    check_platform(img, profile, path)
    result = measure(img, path, mode)
    print(
        profile,
        mode,
        "callback",
        result[8],
        result[9],
        "bytes, sites",
        result[4],
        "allocations, events, peak, template reads",
        *result[11:-1],
    )


def players(profile, folder):
    require(profile in ("arm96", "arm99", "linux96", "win96"), "profile")
    player(
        profile, folder / ("candidate.dll" if profile == "win96" else "candidate.so")
    )
    if profile == "arm96":
        for mode in ("single", "stack"):
            player(profile, folder / (mode + ".so"), mode)


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    g = cli.add_mutually_exclusive_group(required=True)
    g.add_argument("--dump", action="store_true")
    g.add_argument("--check", action="store_true")
    g.add_argument("--player", nargs=2, metavar=("PROFILE", "FILE"))
    g.add_argument("--players", nargs=2, metavar=("PROFILE", "DIRECTORY"))
    opt = cli.parse_args()
    if opt.player:
        player(opt.player[0], Path(opt.player[1]))
    elif opt.players:
        players(opt.players[0], Path(opt.players[1]))
    elif opt.dump:
        print(table(), end="")
    else:
        require(
            TABLE.read_bytes() == table().encode("ascii"),
            "room_registrations.tsv differs",
        )
        print("41 images, 369 registrations and 369 separate callback drops")

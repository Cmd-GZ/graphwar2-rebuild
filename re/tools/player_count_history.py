"""Trace player counts in room advertisements and checked server paths."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from pending_state_history import check_platform, check_producer
from pathlib import Path
import re
from struct import pack, unpack, unpack_from
from subprocess import check_output
import capstone as cs
from unicorn import UC_HOOK_MEM_READ
from unicorn import arm64_const as arm, x86_const as x
from addr_probe import Ctx
from desktop_history import RUST, release_path, releases
from desktop_history_vm import BASE, MASK, Image, images, local_image, target
from desktop_methods import mac_inputs, apple
from itch_reference import require
from linux_history_names import demangle
from opening_history import AND, extents
from queue_publication import disassembler, rebase

SOURCE = b"src/graphwar_player_manager.rs"
PANIC = b"called `Result::unwrap()` on an `Err` value"
TABLE = Path(__file__).resolve().parents[1] / "fixtures/player_counts.tsv"
NAMES = {
    "request": "graphwar_game_state_manager::GraphwarGameStateManager::request_new_player",
    "connect": "graphwar_game_state_manager::GraphwarGameStateManager::handle_new_connection_event",
    "periodic": "graphwar_game_server::game_server_thread",
    "lan": "graphwar_backend::GraphwarBackend::process",
    "room": "graphwar_game_server::GameServerData::subscribe_to_room_info_updates::",
    "getter": "graphwar_player_manager::GraphwarPlayerManager::get_num_players",
}
NARROW = ("lan", "room")
CASES = (0, 1, 9, 10, 11, 2**32 - 1, 2**32, 2**32 + 7, MASK)
OBJ = BASE + 0x600
STACK = BASE + 0x8000


def linux_sites(path, early):
    ctx = Ctx(path)
    files = {
        k: f"src/graphwar_{k}.rs".encode()
        for k in ("player_manager", "game_server", "backend")
    }
    loc = {}
    for p, v in ctx.rel.items():
        size, line, col = unpack("<QII", ctx.read(p + 8, 16) or bytes(16))
        for k, f in files.items():
            if size == len(f) and ctx.read(v, len(f)) == f:
                loc[p] = (k, line, col)
                break
    refs = defaultdict(set)
    for sec in ctx.elf.exec_sections():
        base = sec["addr"]
        raw = ctx.read(base, sec["size"])
        for m in re.finditer(rb"[\x48\x4c]\x8d[\x05\x0d\x15\x1d\x25\x2d\x35\x3d]", raw):
            pc = base + m.start()
            dst = pc + 7 + unpack_from("<i", raw, m.end())[0]
            if dst in loc:
                refs[ctx.owner(pc)].add(loc[dst])
    # Stripped Linux owners are selected by source locations, then checked at runtime.
    result = {}
    for p, rows in refs.items():
        if ("player_manager", 74, 39) in rows:
            if any(m == "game_server" for m, _, _ in rows):
                role = "periodic"
            elif ("player_manager", 66, 26) in rows:
                role = "request"
            else:
                role = "connect"
        elif ("backend", 86 if early else 88, 67) in rows:
            role = "lan"
        elif ("game_server", 249 if early else 270, 55) in rows:
            role = "room"
        else:
            continue
        require(p and role not in result, ("Linux locations", role))
        result[role] = p
    return result


def roots(img, path=AND):
    historical = isinstance(img, Image)
    early = historical and img.early
    roles = (
        set(NAMES)
        - ({"periodic"} if early else set())
        - ({"getter"} if not img.win else set())
    )
    if historical:
        path = release_path(releases()[img.tag], RUST)
    if historical and img.tag.startswith("l"):
        result = linux_sites(path, early)
    else:
        mac = historical and img.tag.startswith("m")
        if mac:
            data = mac_inputs(path.read_bytes(), img.tag)[img.arch]
            names = ((m.addr, m.name) for m in demangle(apple(data, early)))
        else:
            text = check_output(["nm", "--defined-only", "-C", path], text=True)
            names = (
                (int(p, 16), s)
                for p, s in re.findall(r"^([0-9a-f]+) [tT] (.*)$", text, re.M)
            )
        result = {}
        closure = "{closure#0}" if mac and not early else "{{closure}}"
        lookup = {
            "graphwarrust::" + NAMES[k] + (closure if k == "room" else ""): k
            for k in roles
        }
        local = not historical and path != AND
        if local:
            lookup = {"gw2_rebuild::" + NAMES[k]: k for k in roles if k != "room"}
            lookup["gw2_rebuild::graphwar_game_server::RoomInfoUpdate::call_for"] = (
                "room"
            )
            for closure in ("{{closure}}", "{closure#0}"):
                lookup["gw2_rebuild::" + NAMES["room"] + closure] = "room"
        for p, s in names:
            if local:
                s = s.replace("::<std::net::tcp::TcpListener>::", "::")
                s = re.sub(
                    r"(?:::<std::net::tcp::TcpListener>)?(?:::h[0-9a-f]{16})?$", "", s
                )
            role = lookup.get(s.replace("<", "").replace(">", ""))
            if role:
                require(role not in result, (img.tag, "duplicate", role))
                result[role] = p
    require(set(result) == roles, (img.tag, roles ^ set(result)))
    return result


def register(img, name):
    if img.arm:
        return getattr(arm, "UC_ARM64_REG_" + name.upper())
    return getattr(x, "UC_X86_REG_" + name.upper())


def load_site(img, code, role):
    disp = 0x30 if role == "getter" else 0x48
    hits = []
    for i, op in enumerate(code):
        if op.mnemonic not in ("ldr", "mov") or op.operands[-1].type != cs.CS_OP_MEM:
            continue
        m = op.operands[-1].mem
        if (
            m.disp == disp
            and not m.index
            and op.reg_name(m.base)
            not in (
                ("rsp",)
                if not img.arm
                and not (isinstance(img, Image) and img.tag.startswith("m"))
                else ("rsp", "rbp", "sp", "fp", "x29")
            )
        ):
            hits.append(i)
    require(
        len(hits) == 1, (img.tag, role, "reads", [hex(code[i].address) for i in hits])
    )
    return hits[0]


def originals():
    yield local_image(AND, True, owners=())
    yield from images()


def execute(img, seq, role):
    """Enter at the count read. Stop after truncation, past the guard or before unwrap."""
    u = img.vm
    first = seq[0]
    obj = OBJ + 24 if role == "getter" else OBJ
    checked = role not in NARROW
    width = 8 if checked else 4
    base = register(img, first.reg_name(first.operands[1].mem.base))
    destination = register(img, first.reg_name(first.operands[0].reg))
    pc, sp, frame = (
        register(img, k)
        for k in (("pc", "sp", "x29") if img.arm else ("rip", "rsp", "rbp"))
    )
    if checked:
        j = next(
            i
            for i, k in enumerate(seq[:14])
            if k.mnemonic in ("je", "jne", "tbnz", "cbnz")
        )
        gate = seq[j]
        fail = gate.operands[-1].imm
        passed = gate.address + gate.size
        indexes = {k.address: i for i, k in enumerate(seq)}
        i = indexes[fail]
        final = next(k for k in seq[i : i + 20] if k.mnemonic in ("bl", "call"))
        handler = target(u, final)
    else:
        passed = first.address + first.size
    seen = []
    hook = u.hook_add(
        UC_HOOK_MEM_READ,
        lambda _, t, p, n, *a: seen.append((p, n)),
        begin=OBJ + 72,
        end=OBJ + 79,
    )
    saved = u.context_save()
    slot = None
    details = None
    stops = 0
    try:
        for value in CASES:
            u.context_restore(saved)
            u.reg_write(sp, STACK)
            u.reg_write(frame, STACK + 0x500)
            u.reg_write(base, obj)
            u.mem_write(OBJ + 72, pack("<Q", value))
            seen.clear()
            if not checked:
                u.emu_start(first.address, passed, count=1)
                require(
                    u.reg_read(pc) == passed
                    and u.reg_read(destination) == (value & 0xFFFFFFFF),
                    "narrow",
                )
            elif value < 2**32:
                u.emu_start(first.address, passed, count=16)
                require(u.reg_read(pc) == passed, "success")
            else:
                u.emu_start(first.address, fail, count=16)
                require(u.reg_read(pc) == fail, "checked overflow")
                u.emu_start(fail, final.address, count=20)
                require(u.reg_read(pc) == final.address, "failure path")
                if img.win:
                    addr = u.reg_read(x.UC_X86_REG_RCX)
                    length = u.reg_read(x.UC_X86_REG_RDX)
                    ptr = unpack("<Q", u.mem_read(u.reg_read(sp) + 32, 8))[0]
                else:
                    addr, length, ptr = (
                        u.reg_read(register(img, k))
                        for k in (
                            ("x0", "x1", "x4") if img.arm else ("rdi", "rsi", "r8")
                        )
                    )
                require(
                    length == len(PANIC) and bytes(u.mem_read(addr, length)) == PANIC,
                    ("unwrap", hex(addr), length),
                )
                name, size, line, col = unpack("<QQII", u.mem_read(ptr, 24))
                require(
                    (size, line, col) == (len(SOURCE), 74, 39)
                    and bytes(u.mem_read(name, size)) == SOURCE,
                    ("source", hex(ptr), hex(name), size, line, col),
                )
                error = u.reg_read(
                    register(img, "x3" if img.arm else "r9" if img.win else "rcx")
                )
                drop, n, align, fmt = unpack("<QQQQ", u.mem_read(error, 32))
                require(
                    n in (0, 1) and align == 1,
                    ("error table", hex(error), drop, n, align),
                )
                now = (error, fmt, drop, n)
                require(details in (None, now), "debug slot identity")
                details = now
                require(slot in (None, ptr), "source identity")
                slot = ptr
                stops += 1
            require(seen == [(OBJ + 72, width)], ("count read", seen))
    finally:
        u.hook_del(hook)
        u.context_restore(saved)
    return (
        hex(first.address),
        width,
        *(
            (hex(gate.address), hex(fail), hex(final.address), hex(handler), hex(slot))
            if checked
            else ("-",) * 5
        ),
        *(map(hex, details) if checked else ("-", "-", "-", "-")),
        len(CASES) - stops,
        stops,
    )


def measure(img, path=AND):
    md = disassembler(img)
    spans = extents(img, path)
    rebase(img)
    img.vm.mem_map(BASE, 0x10000)
    for role, pc in sorted(roots(img, path).items()):
        code = list(md.disasm(img.vm.mem_read(pc, spans[pc]), pc))
        j = load_site(img, code, role)
        try:
            record = execute(img, code[j:], role)
        except Exception as e:
            raise RuntimeError(
                (img.tag, img.arch, role, hex(pc), hex(code[j].address))
            ) from e
        yield img.tag, img.arch, role, hex(pc), *record


def format_name(img, fmt):
    """Check the arguments to the first Debug formatting call without running its callee."""
    u = img.vm
    md = disassembler(img)
    code = list(md.disasm(u.mem_read(fmt, 120), fmt))
    end = next(op for op in code if op.mnemonic in ("bl", "call", "jmp", "b", "blr"))
    argnames = (
        ("x0", "x1", "x2", "x3")
        if img.arm
        else ("rcx", "rdx", "r8", "r9")
        if img.win
        else ("rdi", "rsi", "rdx", "rcx")
    )
    obj, arg, name_arg, count_arg = [register(img, n) for n in argnames]
    pc, sp = (register(img, k) for k in (("pc", "sp") if img.arm else ("rip", "rsp")))
    saved = u.context_save()
    try:
        u.reg_write(sp, STACK if img.arm else STACK - 8)
        u.reg_write(obj, OBJ)
        u.reg_write(arg, OBJ + 128)
        u.emu_start(fmt, end.address, count=30)
        require(u.reg_read(pc) == end.address, (img.tag, "debug prefix"))
        addr, n = u.reg_read(arg), u.reg_read(name_arg)
        require(
            n == 15 and bytes(u.mem_read(addr, n)) == b"TryFromIntError",
            (img.tag, hex(addr), n, bytes(u.mem_read(addr, min(n, 32)))),
        )
        require(
            u.reg_read(obj) == OBJ + 128
            and u.mem_read(u.reg_read(count_arg), 8) == pack("<Q", OBJ),
            "format arguments",
        )
    finally:
        u.context_restore(saved)
    return addr


HEADER = "build arch path owner load width guard overflow unwrap_site handler location debug_table fmt drop size continued stopped name".split()


def rows(img, path=AND):
    result = list(measure(img, path))
    checked = {r[9:15] for r in result if r[5] == 8}
    require(len(checked) == 1, (img.tag, "different source or Debug tables"))
    handler, loc, table, formatter, drop, size = checked.pop()
    name = hex(format_name(img, int(formatter, 16)))
    return [r + (name if r[5] == 8 else "-",) for r in result]


def validate(values):
    groups = defaultdict(dict)
    for r in values:
        tag, arch, role, owner, load, width, *_ = r
        require(
            len(r) == len(HEADER) and role in NAMES and int(owner, 16) < int(load, 16),
            "invalid site",
        )
        entries = groups[(tag, arch)]
        require(role not in entries, "duplicate path")
        if role in NARROW:
            require(
                width == 4 and r[6:15] == ("-",) * 9 and r[-3:] == (9, 0, "-"),
                "truncation",
            )
        else:
            require(
                width == 8
                and r[-3:-1] == (6, 3)
                and int(r[-1], 16) > 0
                and all(int(p, 16) > 0 for p in r[6:13]),
                "checked",
            )
            require(
                int(r[14], 16) == int(tag.startswith("m") and int(tag[1:3]) >= 53),
                "Debug size",
            )
            require(
                bool(int(r[13], 16))
                == (
                    tag
                    in {"l45", "m45", "m47", "m48", "m50", "w45", "w47", "w48", "w50"}
                ),
                "drop slot",
            )
        entries[role] = r
    require(len(groups) == 41 and len(values) == 199, "incomplete archives")
    require(
        Counter(x[2] for x in values)
        == {
            "lan": 41,
            "room": 41,
            "request": 41,
            "connect": 41,
            "getter": 10,
            "periodic": 25,
        },
        "role counts",
    )
    for (tag, arch), entries in groups.items():
        require(
            ("getter" in entries) == tag.startswith("w")
            and ("periodic" in entries) == (int(tag[1:3]) >= 53),
            "release paths",
        )
        require(
            len({r[9:15] + r[-1:] for r in entries.values() if r[5] == 8}) == 1,
            "Debug identity",
        )


def table():
    values = [r for img in originals() for r in rows(img)]
    validate(values)
    return "".join("\t".join(map(str, r)) + "\n" for r in [HEADER, *values])


def player(profile, path):
    require(profile in ("arm96", "arm99", "linux96", "linux99", "win96"), "profile")
    img = local_image(path, owners=())
    check_producer(profile, path.read_bytes())
    check_platform(img, profile, path)
    values = rows(img, path)
    for r in values:
        if r[5] == 8:
            require(
                (int(r[13], 16), int(r[14], 16)) == (0, int("99" in profile)),
                "player Debug layout",
            )
    print(
        profile,
        "sites",
        len(values),
        "continued",
        sum(r[-3] for r in values),
        "before unwrap",
        sum(r[-2] for r in values),
    )


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    g = cli.add_mutually_exclusive_group(required=True)
    g.add_argument("--dump", action="store_true")
    g.add_argument("--check", action="store_true")
    g.add_argument("--player", nargs=2, metavar=("PROFILE", "LIBRARY"))
    opt = cli.parse_args()
    if opt.player:
        player(opt.player[0], Path(opt.player[1]))
    elif opt.dump:
        print(table(), end="")
    else:
        require(
            table().encode("ascii") == TABLE.read_bytes(), "player_counts.tsv differs"
        )
        print("41 images, 199 sites, 1440 continued, 351 stopped before unwrap")

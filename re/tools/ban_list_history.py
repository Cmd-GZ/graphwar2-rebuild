"""Compare in-memory room lists in the desktop releases, Android and local players.

Use the Linux server as the source of two populated tables. Emulate only the
callbacks, substituting a module handle and the bounded fill of control bytes.
No sockets, player data, live processes or external services are used.
"""

import re
import subprocess
from argparse import ArgumentParser
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack, unpack_from

import capstone as cs
from parser_boundaries import ANDROID, map_elf, pe_machine
from addr_probe import Ctx
from ban_lookup_oracle import timeline
from desktop_history import RUST, release_path, releases
from desktop_history_vm import (
    BASE,
    EVENT,
    HIGH,
    LOOKUP,
    MANAGER,
    WEAK,
    images,
    registers,
    target,
)
from itch_reference import REF, require
from naming_android import Side
from server_connection_oracle import Server, address
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as arm
from win_names import PE

OWNER = ("graphwar_ban_list", "GraphwarBanList")
HANDLERS = ("graphwar_server_connection_handler", "GraphwarServerConnectionHandler")
BAN, CLEAR = "handle_ban_connection_request_event", "handle_clear_bans_request_event"
REG, DEL, GET, ADD, RESET = (
    "register_connection",
    "deregister_connection",
    "get_connection_ip",
    "ban_ip",
    "clear_bans",
)
TEST = "is_connection_banned"
NAMED = (REG, DEL, GET, ADD, RESET)
TABLE = Path(__file__).resolve().parents[1] / "fixtures/ban_list_history.tsv"
CONTROL, MAP = BASE + 0x8000, BASE + 0x9000
HANDLER = BASE + 0x800
TOP, END = BASE + 0x1E008, BASE + 0x1F000
SET = MANAGER + 24


def linux_entries(tag):
    """Require all six source locations, grouped into exactly two FDEs."""
    ctx = Ctx(release_path(releases()[tag], RUST))
    text = ctx.elf.sec(".text")
    base = text["addr"]
    raw = ctx.read(base, text["size"])
    file = b"src/graphwar_server_connection_handler.rs"
    needed = {
        BAN: [(233, 105), (234, 42), (238, 34), (242, 18)],
        CLEAR: [(247, 97), (248, 18)],
    }
    loc = {
        k: unpack("<II", ctx.read(k + 16, 8))
        for k, v in ctx.rel.items()
        if ctx.read(v, len(file)) == file
        and ctx.read(k + 8, 8) == pack("<Q", len(file))
    }
    hits = {}
    for match in re.finditer(rb"[\x48\x4c]\x8d[\x05\x0d\x15\x1d\x25\x2d\x35\x3d]", raw):
        pc = base + match.start()
        dst = pc + 7 + unpack_from("<i", raw, match.end())[0]
        if dst in loc:
            hits.setdefault(ctx.owner(pc), []).append(loc[dst])
    out = {}
    for name, keys in needed.items():
        (owner,) = [p for p, ks in hits.items() if sorted(ks) == keys]
        require(owner and owner in dict(ctx.fde_ranges), (tag, keys))
        out[HANDLERS + (name,)] = {owner}
    return out


@dataclass
class LocalImage:
    tag: str
    arch: str
    vm: object
    names: dict
    win: bool
    split: bool = False

    @property
    def arm(self):
        return self.arch == "arm64"


def local_image(path, android=False, *, split=False):
    data = path.read_bytes()
    if android:
        require(sha256(data).hexdigest() == ANDROID, "Android library digest")
    win = data.startswith(b"MZ")
    a64 = False
    if win:
        pe = PE(path)
        require(pe.machine == 0x8664, "Windows x86_64 required")
        vm = pe_machine(pe)
    else:
        side = Side(
            path, "android" if unpack_from("<H", data, 18)[0] == 183 else "linux"
        )
        e = side.elf
        require(e.em in (62, 183), "Linux x86_64 or Android ARM64 required")
        a64 = e.em == 183
        vm = map_elf(side)
    symbols = subprocess.check_output(["nm", "--defined-only", "-C", path], text=True)
    prefix = "graphwarrust" if android else "gw2_rebuild"
    names = {}
    methods = {}
    for key in (HANDLERS, OWNER):
        owner = "::".join((prefix, *key))
        legacy = owner + (r"(?:<L>)?" if key == HANDLERS else "")
        methods[key] = re.compile(
            rf"(?:<{owner}>|{legacy})::(\w+)(?:::h[0-9a-f]{{16}})?"
        )
    for a, n in re.findall(r"^([0-9a-f]+) [tT] (.*)$", symbols, re.M):
        for key, pattern in methods.items():
            m = pattern.fullmatch(n)
            if m:
                names.setdefault((*key, m[1]), set()).add(int(a, 16))
        if "::GraphwarModuleContainer" in n and "::get_module_wk" in n:
            names.setdefault(LOOKUP, set()).add(int(a, 16))
    require(
        LOOKUP in names
        and all((*HANDLERS, method) in names for method in (BAN, CLEAR)),
        ("player symbols", path.name),
    )
    return LocalImage(
        "a60" if android else path.name,
        "arm64" if a64 else "x86_64",
        vm,
        names,
        win,
        split,
    )


# Same address with different IDs, existing shared readers, missing keys,
# duplicate entries, the missing leader, an IPv4-mapped IPv6 and two clears.
CASES = (
    (64, 41, 0),
    (64, 41, 2),
    (99, 41, 0),
    (42, 41, 0),
    (60, 41, 0),
    (60, 41, 0),
    (59, 99, 0),
    (63, 41, 0),
    (0, 0, 0),
    (0, 0, 0),
)


def reference():
    s = Server()
    state = next(data for step, data in timeline(s) if step == "populated")
    require(len(state["ips"]) == 24 and len(state["bans"]) == 17, "Linux input")
    stores = []
    for off, dst, width in ((0, CONTROL, 17), (48, MAP, 24)):
        ptr, mask = unpack("<QQ", s.rd(s.ban + off, 16))
        require(mask == 31, mask)
        stores.append((SET + off, pack("<Q", dst) + s.rd(s.ban + off + 8, 40)))
        stores.append((dst - width * 32, s.rd(ptr - width * 32, width * 32 + 48)))
    addresses = dict(state["ips"])
    expected = []
    for a, b, _ in CASES:
        event = (
            {
                "BanConnectionRequest": {
                    "player_connection_id": a,
                    "leader_connection_id": b,
                }
            }
            if a
            else {"ClearBansRequest": {}}
        )
        ip = addresses.get(a)
        attempt = ip if a and ip != addresses.get(b) else None
        expected.append((s.step(local=event)["bans"], attempt))
    require(
        [len(bans) for bans, _ in expected] == [17, 17, 17, 17, 18, 18, 19, 20, 0, 0],
        "Linux sequence",
    )
    return stores, expected


def check_request(index, keys, borrows, writes, attempt):
    """An attempted insert may leave the set unchanged."""
    player, leader, initial = CASES[index]
    require(keys == ([player, leader] if player else []), ("key order", keys))
    # Simultaneous temporary loans would instead write 1, 2, 0.
    trace = [initial + 1, initial + 1, initial] if player else []
    if not player or attempt is not None:
        trace.extend([-1, 0])
    require(borrows == trace, ("borrow sequence", index, borrows))
    require(writes == ([] if attempt is None else [attempt]), "inserted address")


class Sequence:
    def __init__(self, image, stores):
        self.image = image
        vm = self.vm = image.vm
        self.pc, self.sp, self.ret, self.args = registers(image)
        self.slot = HANDLER + (120 if image.win else 112)
        # Single code generation unit comparisons pass the weak handle by
        # value and pass the two hash seeds separately.
        self.split = isinstance(image, LocalImage) and image.split
        self.md = (
            cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
            if image.arm
            else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
        )
        self.md.detail = True
        self.cache = {}
        self.names = (
            image.names if image.names is not None else linux_entries(image.tag)
        )
        (self.ban,) = self.names[HANDLERS + (BAN,)]
        (self.clear,) = self.names[HANDLERS + (CLEAR,)]
        vm.mem_map(BASE, 0x20000)
        for a, b in stores:
            vm.mem_write(a, b)
        vm.mem_write(self.slot, pack("<Q", WEAK))
        self.hooks = [
            vm.hook_add(UC_HOOK_CODE, self.step),
            vm.hook_add(
                UC_HOOK_MEM_WRITE, self.change, begin=MANAGER + 16, end=MANAGER + 23
            ),
        ]
        self.connections = self.snapshot()
        self.seeds = unpack("<QQ", vm.mem_read(SET + 48 + 32, 16))

    def snapshot(self):
        return self.vm.mem_read(SET + 48, 48) + self.vm.mem_read(
            MAP - 24 * 32, 24 * 32 + 48
        )

    def change(self, u, op, p, n, v, _):
        require(p == MANAGER + 16 and n == 8, "borrow width")
        self.borrows.append(v)

    def step(self, u, pc, n, _):
        if pc not in self.cache:
            self.cache[pc] = next(self.md.disasm(bytes(u.mem_read(pc, n)), pc))
        op = self.cache[pc]
        if op.mnemonic not in ("call", "bl", "blr"):
            return
        a, b, c = [u.reg_read(r) for r in self.args]
        if op.mnemonic == "blr":
            dst = u.reg_read(getattr(arm, "UC_ARM64_REG_" + op.op_str.upper()))
        else:
            dst = target(u, op)
        self.calls.append((pc, dst))
        if len(self.calls) == 1:
            require(
                a == (WEAK if self.split else self.slot)
                and dst
                and (LOOKUP not in self.names or dst in self.names[LOOKUP]),
                "module lookup",
            )
            u.mem_write(MANAGER, pack("<Q", 2))
            u.reg_write(self.ret, MANAGER)
            u.reg_write(self.pc, pc + n)
        elif self.clearing:
            size = 40 if self.image.arm else 48
            require((a, b & 255, c) == (CONTROL, 255, size), "clear fill")
            u.mem_write(a, b"\xff" * c)
            u.reg_write(self.ret, a)
            u.reg_write(self.pc, pc + n)
        elif (a, b) == self.seeds if self.split else a == SET + 48 + 32:
            self.keys.append(unpack("<I", u.mem_read(c if self.split else b, 4))[0])
            self.hashes.append((pc, dst))
        elif a == SET:
            self.inserts.append((pc, dst, address(bytes(u.mem_read(b, 17)))))

    def run(self, i, expected, attempt):
        a, b, initial = CASES[i]
        vm = self.vm
        self.calls = []
        self.borrows = []
        self.keys = []
        self.hashes = []
        self.inserts = []
        self.clearing = not a
        header = pack("<3Q", 1, 5, initial)
        vm.mem_write(MANAGER, header)
        vm.mem_write(EVENT, pack("<QII", HIGH + (72 if a else 73), a, b) + bytes(56))
        if self.image.arm:
            vm.reg_write(self.sp, TOP - 8)
            vm.reg_write(arm.UC_ARM64_REG_LR, END)
        else:
            vm.mem_write(TOP, pack("<Q", END))
            vm.reg_write(self.sp, TOP)
        for r, value in zip(self.args, (HANDLER, EVENT, 0), strict=True):
            vm.reg_write(r, value)
        vm.emu_start(self.ban if a else self.clear, END, count=30000)
        require(
            vm.reg_read(self.pc) == END and vm.mem_read(MANAGER, 24) == header,
            "module release",
        )
        require(self.snapshot() == self.connections, "connection table modified")
        ctrl = vm.mem_read(CONTROL, 32)
        current = sorted(
            address(bytes(vm.mem_read(CONTROL - 17 * (j + 1), 17)))
            for j, v in enumerate(ctrl)
            if v < 128
        )
        require(
            current == expected
            and vm.mem_read(SET + 24, 8) == pack("<Q", len(expected)),
            ("set", i),
        )
        check_request(
            i, self.keys, self.borrows, [ip for _, _, ip in self.inserts], attempt
        )
        if a:
            require(self.hashes[0][0] != self.hashes[1][0], "duplicate key site")
            require(self.hashes[0][1] == self.hashes[1][1], "key hash target")
        else:
            require(
                len(self.calls) == (2 if i == 8 else 1) and ctrl == b"\xff" * 32,
                "empty clear",
            )

    def close(self):
        for h in self.hooks:
            self.vm.hook_del(h)


def direct(seq, entries, fill_site):
    """Exercise the four Windows builds with all five named entry points."""
    vm = seq.vm
    out, arg = BASE + 0x4000, BASE + 0x4080
    v4 = b"\x00\xc0\x00\x02\x07" + b"\x33" * 12
    v6 = b"\x01" + bytes.fromhex("20010db8000000000000000000000001")
    first, second = 0x80001234, 0x1234
    none = b"\x02" + b"\xaa" * 16
    fills = []

    def memset(u, p, n, _):
        values = [u.reg_read(r) for r in seq.args]
        require(values == [CONTROL, 255, 32], "standalone fill")
        fills.append(p)
        u.mem_write(CONTROL, b"\xff" * 32)
        u.reg_write(seq.ret, CONTROL)
        u.reg_write(seq.pc, p + n)

    def invoke(name, a=SET, b=0, c=0):
        vm.mem_write(TOP, pack("<Q", END))
        vm.reg_write(seq.sp, TOP)
        for reg, value in zip(seq.args, (a, b, c), strict=True):
            vm.reg_write(reg, value)
        vm.emu_start(entries[name], END, count=12000)
        require(
            vm.reg_read(seq.pc) == END and vm.reg_read(seq.sp) == TOP + 8,
            ("return", name),
        )
        return vm.reg_read(seq.ret)

    def get(key):
        vm.mem_write(out - 1, b"\xaa" * 19)
        require(invoke(GET, out, SET, key) == out, "query output")
        buf = vm.mem_read(out - 1, 19)
        require(buf[0] == buf[-1] == 170, "destination bounds")
        return bytes(buf[1:-1])

    def put(key, data):
        vm.mem_write(arg, data)
        invoke(REG, SET, key, arg)
        vm.mem_write(arg, b"\xcc" * 17)

    def check(n, m):
        for off, count in ((0, n), (48, m)):
            require(
                vm.mem_read(SET + off + 16, 16) == pack("<2Q", 14 - count, count),
                "table sizes",
            )

    def members(a, b):
        require(
            tuple(invoke(TEST, SET, k) & 255 for k in (first, second)) == (a, b),
            "set lookup",
        )

    for off, ctrl in ((0, CONTROL), (48, MAP)):
        vm.mem_write(SET + off, pack("<6Q", ctrl, 15, 14, 0, 101 + off, 201 + off))
        vm.mem_write(ctrl, b"\xff" * 32)
    h = vm.hook_add(UC_HOOK_CODE, memset, begin=fill_site, end=fill_site)
    try:
        require(get(first) == none, "empty")
        put(first, v4)
        require(get(first) == v4 and get(second) == none, "high key bit")
        put(second, v6)
        members(0, 0)
        for data in (v4, v4[:5] + b"\xcc" * 12):
            vm.mem_write(arg, data)
            invoke(ADD, SET, arg)
            check(1, 2)
        members(1, 0)
        vm.mem_write(arg, v6)
        invoke(ADD, SET, arg)
        require(get(second) == v6, "IPv6")
        put(second, v6[:-1] + b"\x02")
        require(
            vm.mem_read(out, 17) == v6 and get(second) == v6[:-1] + b"\x02",
            "copied result",
        )
        members(1, 0)
        check(2, 2)
        for _ in range(2):
            invoke(DEL, SET, second)
            require(get(second) == none and get(first) == v4, "remove")
            check(2, 1)
        view = seq.snapshot()
        invoke(RESET)
        invoke(RESET)
        require(fills == [fill_site] and seq.snapshot() == view, "clear retained map")
        check(0, 1)
        members(0, 0)
    finally:
        vm.hook_del(h)


def method_sites(seq, pcs, insert, hash_pc, fill):
    """Check how named methods relate to the controller at selected call sites."""
    img = seq.image

    def destination(pc, op="call"):
        ins = next(seq.md.disasm(bytes(seq.vm.mem_read(pc, 6)), pc))
        require(ins.mnemonic == op, (img.tag, hex(pc), op))
        return target(seq.vm, ins)

    if (img.tag, img.arch) == ("m56", "arm64") or img.tag in ("w53b", "w54"):
        (tick,) = seq.names[HANDLERS + ("tick",)]
        edge = destination(tick + 0x100, "bl") if img.arm else destination(tick + 0x177)
        require(edge == pcs[REG] and insert == pcs[ADD], "named writes")
    if img.tag not in ("w53b", "w54", "w56", "w57"):
        return
    require(set(pcs) == set(NAMED) | {TEST, "new"}, "Windows method coverage")
    require(destination(pcs[GET] + 0x2C) == hash_pc, "query hash")
    require(destination(pcs[RESET] + 0x22) == fill, "shared fill import")
    if img.tag in ("w56", "w57"):
        (removed,) = seq.names[HANDLERS + ("handle_connection_removed_event",)]
        require(destination(pcs[ADD], "jmp") == insert, "set insert")
        require(
            destination(pcs[DEL] + 0x2D) == destination(removed + 0x255),
            "connection removal",
        )
    direct(seq, pcs, pcs[RESET] + 0x22)


def run(image, stores, expected):
    seq = Sequence(image, stores)
    try:
        pcs = {}
        for (module, owner, method), addresses in seq.names.items():
            if (module, owner) == OWNER:
                (pcs[method],) = addresses
        for i, (want, ip) in enumerate(expected):
            seq.run(i, want, ip)
            lookup = seq.calls[0][1]
            if i == 0:
                module = lookup
                hashes = seq.hashes
            require(
                module == lookup and (i >= 8 or hashes == seq.hashes), "key hash sites"
            )
            if i == 3:
                insert = seq.inserts[0][:2]
            if ip is not None:
                require(
                    insert == seq.inserts[0][:2] and ip in want,
                    "inserted address",
                )
            if i == 8:
                fill, foreign = seq.calls[-1]
    finally:
        seq.close()

    if not isinstance(image, LocalImage):
        method_sites(seq, pcs, insert[1], hashes[0][1], foreign)
    row = [
        seq.ban,
        seq.clear,
        module,
        hashes[0][0],
        hashes[1][0],
        hashes[0][1],
        *insert,
        fill,
    ]
    return "\t".join(
        [
            image.tag,
            image.arch,
            *map(hex, row),
            *(hex(pcs[n]) if n in pcs else "-" for n in NAMED),
        ]
    )


def rows(stores, expected):
    yield "\t".join(
        (
            "build",
            "arch",
            "request",
            "clear",
            "module",
            "player_hash_call",
            "leader_hash_call",
            "hash",
            "insert_call",
            "insert_target",
            "fill_call",
            *NAMED,
        )
    )
    skip = count = 0
    for image in images():
        if image.early:
            require(
                not any(
                    k[:2] == OWNER or (k[:2] == HANDLERS and k[2] in (BAN, CLEAR))
                    for k in image.names
                ),
                "early symbols",
            )
            skip += 1
            continue
        count += 1
        yield run(image, stores, expected)
    require((count, skip) == (24, 16), "desktop samples")
    a = local_image(REF / "steam/android-2.0.60/libgraphwarrust.so", True)
    yield run(a, stores, expected)


def main():
    p = ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", type=Path, action="append", default=[])
    p.add_argument(
        "--split-seeds",
        type=Path,
        action="append",
        default=[],
        help="comparison library passing both hash seeds in registers and the weak handle by value",
    )
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    stores, expected = reference()
    lines = "\n".join(rows(stores, expected)) + "\n"
    require(TABLE.read_text(encoding="ascii") == lines, "room table evidence differs")
    print(
        "24 desktop slices and Android x 10 operations, four Windows method sets. 16 earlier slices checked for names only."
    )
    for split, paths in ((False, args.player), (True, args.split_seeds)):
        for path in paths:
            print(
                sha256(path.read_bytes()).hexdigest(),
                run(local_image(path, split=split), stores, expected),
            )


if __name__ == "__main__":
    main()

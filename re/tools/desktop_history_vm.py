"""Map pinned desktop images and locate the server-event dispatcher for offline traces."""

import re
import subprocess
from dataclasses import dataclass
from functools import cached_property
from hashlib import sha256
from struct import pack, unpack, unpack_from

import capstone as cs
from addr_probe import Ctx
from desktop_history import RUST, release_path, releases
from desktop_methods import collect, mac_inputs
from itch_reference import require
from macos_machine import load_segments
from naming_android import Elf64, Side
from parser_boundaries import ANDROID, machine, pe_machine, map_elf
from unicorn import arm64_const as arm
from unicorn import x86_const as x
from win_names import PE

BASE = 0x41000000
EVENT, WEAK, MANAGER = BASE + 0x100, BASE + 0x200, BASE + 0x300
HIGH = 1 << 63
MASK = 2 * HIGH - 1
HANDLER = (
    "graphwar_remote_event_handler",
    "GraphwarRemoteEventHandler",
    "handle_server_remote_event",
)
LOOKUP = ("graphwar_module_container", "GraphwarModuleContainer", "get_module_wk")


def elf_entry(ctx, early):
    # The conflict for the name manager is anchored even without a symbol table.
    file = b"src/graphwar_remote_event_handler.rs"
    line = 843 if early else 845
    (location,) = [
        p
        for p, v in ctx.rel.items()
        if ctx.read(v, len(file)) == file
        and ctx.read(p + 8, 16) == pack("<QII", len(file), line, 22)
    ]
    text = ctx.elf.sec(".text")
    base = text["addr"]
    code = ctx.read(base, text["size"])
    owners = set()
    for match in re.finditer(rb"\x48\x8d\x3d", code):
        pc = base + match.start()
        if pc + 7 + unpack_from("<i", code, match.end())[0] == location:
            owners.add(ctx.owner(pc))
    (entry,) = owners
    require(entry and entry in dict(ctx.fde_ranges), "location owner")
    return entry, location


@dataclass
class Image:
    tag: str
    arch: str
    vm: object
    names: dict | None
    entry: int
    location: int | None
    base: int
    producer: str
    mac_rebased: bool = False

    @cached_property
    def mac_file_slots(self):
        listing = subprocess.check_output(
            ["llvm-objdump", "--macho", "--dyld-info", "--rebase", "-"],
            input=mac_slice(self),
        ).decode()
        return file_slots(listing)

    @property
    def early(self):
        return int(self.tag[1:3]) < 53

    @property
    def arm(self):
        return self.arch == "arm64"

    @property
    def win(self):
        return self.tag.startswith("w")


def images(*, apple_atomics=False):
    rows = releases()
    for tag, arch, names in collect():
        row = rows[tag]
        path = release_path(row, RUST)
        data = path.read_bytes()
        require(sha256(data).hexdigest() == row["rust_sha256"], tag)
        location = None
        base = 0
        if row["os"] == "linux":
            ctx, elf = Ctx(path), Elf64(path)
            require(elf.em == 62 and ctx.elf.data == elf.data == data, tag)
            if tag == "l60":
                require(ctx.rel[0x9BAC98] == 0x3C2530, "GOT control")
            entry, location = elf_entry(ctx, names is not None)
            vm = elf_machine(ctx, elf, data)
        elif row["os"] == "windows":
            pe = PE(path)
            require(pe.machine == 0x8664 and pe.data == data, tag)
            base = pe.image_base
            vm = pe_machine(pe)
            (entry,) = names[HANDLER]
        else:
            data = mac_inputs(data, tag)[arch]
            vm = machine(arch == "arm64")
            if apple_atomics and arch == "arm64":
                # Enable LDADD before the first mapping configures the guest CPU.
                vm.ctl_set_cpu_model(arm.UC_CPU_ARM64_MAX)
            load_segments(vm, data)
            (entry,) = names[HANDLER]
        if names is not None:
            require(set(names[HANDLER]) == {entry}, tag)
        (producer,) = set(re.findall(rb"rustc[/\\]([0-9a-f]{40})[/\\]", data))
        yield Image(tag, arch, vm, names, entry, location, base, producer.decode())


def mac_copies(img):
    return mac_stubs(img, {"_memcpy", "_memmove"})


def mac_slice(img):
    row = releases()[img.tag]
    blob = release_path(row, RUST).read_bytes()
    require(sha256(blob).hexdigest() == row["rust_sha256"], img.tag)
    return mac_inputs(blob, img.tag)[img.arch]


def mac_stubs(img, wanted):
    if not isinstance(img, Image) or not img.tag.startswith("m"):
        return {}
    buf = mac_slice(img)
    lines = subprocess.check_output(
        ["llvm-objdump", "--macho", "--indirect-symbols", "-"], input=buf
    ).decode()
    lines = lines.split("(__TEXT,__stubs)")[1].split("Indirect symbols")[0]
    return {
        int(p, 16): s
        for p, s in re.findall(r"^(0x\w+)\s+\d+\s+(\S+)$", lines, re.M)
        if s in wanted
    }


def file_slots(listing):
    """Index local __const rebases. Classic entries already hold the target VA."""
    slots = {}
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) < 2 or fields[1] != "__const":
            continue
        if len(fields) == 4 and fields[3] == "pointer":
            target = None
        elif len(fields) == 6 and fields[4] == "rebase":
            target = int(fields[3], 16), int(fields[5], 16)
        elif len(fields) >= 5 and fields[4] == "bind":
            continue
        else:
            raise ValueError(("unexpected Mach-O slot", line))
        slot = int(fields[2], 16)
        require(slot not in slots, ("duplicate Mach-O slot", slot))
        slots[slot] = target
    require(slots, "missing Mach-O __const rebases")
    return slots


def file_address(img, slot, raw):
    # Follow the rebase at this location. The chain distance varies, and an
    # unrelated integer with the same high bits is not a pointer.
    if not isinstance(img, Image) or not img.tag.startswith("m"):
        return raw
    slots = img.mac_file_slots
    if slot not in slots:
        return None
    pair = slots[slot]
    if pair is None:
        return raw
    expected = pair[1] if img.mac_rebased else pair[0]
    require(expected == raw, ("changed Mach-O slot", slot))
    return pair[1]


def read_location(img, slot):
    raw, size, line, col = unpack("<QQII", img.vm.mem_read(slot, 24))
    path = file_address(img, slot, raw)
    require(path is not None, ("unrelocated Location", slot))
    return path, size, line, col


def location_rows(img, names):
    """Yield physical records, including separate copies of the same line and column."""
    size_pattern = re.compile(
        b"|".join(
            re.escape(pack("<Q", n)) for n in sorted({len(name) for name in names})
        )
    )
    blocks = [(lo, hi + 1) for lo, hi, _ in img.vm.mem_regions()]
    step = 1 << 20
    for lo, hi in blocks:
        for a in range(lo, hi, step):
            start = max(a - 8, lo)
            raw = bytes(img.vm.mem_read(start, min(hi, a + step + 15) - start))
            for m in size_pattern.finditer(raw):
                i = m.start()
                if i < 8 or i + 16 > len(raw) or start + i >= a + step:
                    continue
                ptr, n, r, c = unpack_from("<QQII", raw, i - 8)
                ptr = file_address(img, start + i - 8, ptr)
                if ptr is None:
                    continue
                if not any(x <= ptr and ptr + n <= y for x, y in blocks):
                    continue
                key = bytes(img.vm.mem_read(ptr, n))
                if key in names:
                    yield key, r, c, start + i - 8


def source_locations(img, names):
    """Require a unique Location for each file, line and column."""
    require(names and len(set(names.values())) == len(names), "duplicate owner")
    found = {k: {} for k in names.values()}
    for key, r, c, slot in location_rows(img, names):
        result = found[names[key]]
        require((r, c) not in result, ("duplicate", img.tag, r, c))
        result[r, c] = slot
    return found


def source_references(tag, file):
    """Linux owners grouped by function, keeping repeated references."""
    ctx = Ctx(release_path(releases()[tag], RUST))
    text = ctx.elf.sec(".text")
    base = text["addr"]
    raw = ctx.read(base, text["size"])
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
    return hits, dict(ctx.fde_ranges)


def source_groups(tag, file, groups, *, sizes=None):
    """Find Linux function owners by complete sets of panic locations."""
    hits, lengths = source_references(tag, file)
    out = {}
    if sizes is not None:
        require(sizes.keys() <= groups.keys(), "unknown size constraint")
    for name, keys in groups.items():
        size = None if sizes is None else sizes.get(name)
        (owner,) = [
            p for p, ks in hits.items()
            if sorted(ks) == sorted(keys) and (size is None or lengths.get(p) == size)
        ]
        require(owner and owner in lengths, (tag, keys))
        out[name] = owner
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


def local_image(
    path, android=False, *, owners, generic=(), split=False, player_crate="gw2_rebuild"
):
    """Map a player or the original Android library and resolve selected owners."""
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
    require(player_crate in ("gw2_rebuild", "graphwarrust"), "unsupported crate")
    prefix = "graphwarrust" if android else player_crate
    names = {}
    methods = {}
    for key in owners:
        owner = "::".join((prefix, *key))
        legacy = owner + (r"(?:<L>)?" if key in generic else "")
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
    return LocalImage(
        "a60" if android else path.name,
        "arm64" if a64 else "x86_64",
        vm,
        names,
        win,
        split,
    )


def registers(image):
    if image.arm:
        return (
            arm.UC_ARM64_REG_PC,
            arm.UC_ARM64_REG_SP,
            arm.UC_ARM64_REG_X0,
            (arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1, arm.UC_ARM64_REG_X2),
        )
    args = (
        (x.UC_X86_REG_RCX, x.UC_X86_REG_RDX, x.UC_X86_REG_R8)
        if image.win
        else (x.UC_X86_REG_RDI, x.UC_X86_REG_RSI, x.UC_X86_REG_RDX)
    )
    return x.UC_X86_REG_RIP, x.UC_X86_REG_RSP, x.UC_X86_REG_RAX, args


def elf_machine(ctx, elf, data):
    u = machine(False)
    size = max(s["addr"] + s["size"] for s in elf.secs if s["flags"] & 2)
    require(0 < size < 0x8000000, "ELF virtual size")
    mapped = bytearray((size + 4095) & -4096)
    for s in elf.mapped:
        start, count, offset = s["addr"], s["size"], s["offset"]
        mapped[start : start + count] = data[offset : offset + count]
    for slot, addr in ctx.rel.items():
        require(0 <= slot <= size - 8, "relocation outside image")
        mapped[slot : slot + 8] = pack("<Q", addr)
    u.mem_map(0, len(mapped))
    u.mem_write(0, bytes(mapped))
    return u


def target(vm, ins):
    """Resolve a direct call or a RIP-relative indirect call in the mapped image."""
    op = ins.operands[0]
    if op.type == cs.CS_OP_IMM:
        return op.imm
    require(
        op.type == cs.CS_OP_MEM and op.mem.base == cs.x86.X86_REG_RIP, hex(ins.address)
    )
    return unpack("<Q", vm.mem_read(ins.address + ins.size + ins.disp, 8))[0]


def call_resolver(image, md):
    """Cache decoding, reading indirect call registers each time."""
    u = image.vm
    cache = {}

    def called(p, n):
        if p not in cache:
            op = next(md.disasm(u.mem_read(p, n), p))
            if op.mnemonic not in ("bl", "blr", "call"):
                cache[p] = (None, None)
            elif op.operands[0].type == cs.CS_OP_REG:
                key = op.reg_name(op.operands[0].reg).upper()
                mod, prefix = (
                    (arm, "UC_ARM64_REG_") if image.arm else (x, "UC_X86_REG_")
                )
                cache[p] = (None, getattr(mod, prefix + key))
            else:
                cache[p] = (target(u, op), None)
        d, r = cache[p]
        return u.reg_read(r) if r else d

    return called

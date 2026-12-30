"""Map pinned desktop images and locate the server-event dispatcher for offline traces."""

import re
from dataclasses import dataclass
from hashlib import sha256
from struct import pack, unpack, unpack_from

import capstone as cs
from addr_probe import Ctx
from desktop_history import RUST, release_path, releases
from desktop_methods import collect, mac_inputs
from itch_reference import require
from macos_machine import load_segments
from naming_android import Elf64
from parser_boundaries import machine, pe_machine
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

    @property
    def early(self):
        return int(self.tag[1:3]) < 53

    @property
    def arm(self):
        return self.arch == "arm64"

    @property
    def win(self):
        return self.tag.startswith("w")


def images():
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
            load_segments(vm, data)
            (entry,) = names[HANDLER]
        if names is not None:
            require(set(names[HANDLER]) == {entry}, tag)
        (producer,) = set(re.findall(rb"rustc[/\\]([0-9a-f]{40})[/\\]", data))
        yield Image(tag, arch, vm, names, entry, location, base, producer.decode())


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

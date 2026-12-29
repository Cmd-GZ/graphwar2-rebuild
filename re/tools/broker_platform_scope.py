#!/usr/bin/env python3
"""Bound the 2.0.60 directory-request server search on the four non-PE targets.

No execution of game code. Require caller identities, rebases and a positive client
on each image. A missing marker does not exclude an inline or alternate path.
"""

import argparse
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
import re
import struct
import subprocess

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from crossarch_emu import SO_ANDROID, SO_LINUX, elf_dynsyms, elf_sections
from macos_symbols import DYLIB, MAC, ROOT, images


class Mismatch(ValueError):
    pass


def check(ok, label):
    if not ok:
        raise Mismatch(label)


PATH = b"src/server_broker_request_connection.rs"
CLIENT = "ServerBrokerRequestConnectionClient"
HOST = "ServerBrokerRequestConnectionServer"
HANDLER = "ServerBrokerRoomRequestHandler"
ROOM = b"server_broker_room_request_handler"
PROCESS = "GraphwarServerBrokerHandler"
PREFIX = b"Cannot set non-blocking"
FORMAT = b"\x01[\xc00] " + PATH + b":100 - \xc0\x01\n\0"


@dataclass(frozen=True)
class Sites:
    read: int
    write: int
    client: int
    poll: int
    worker: int
    location: int
    expect: int
    log: int
    printer: int


# expect and log point to the instructions loading the two templates.
# fmt: off
SITES = {
    "linux":   Sites(0x3D86A0, 0x3D89E0, 0x3E5A80, 0x4589E1, 0x437CE0, 0x954B38, 0x438058, 0x3E5C60, 0x906630),
    "android": Sites(0x45C51C, 0x45C818, 0x3EA0CC, 0x48A150, 0x48E130, 0x84E588, 0x48E690, 0x3EA268, 0x81A7FC),
    "x86_64":  Sites(0x1089C0, 0x108BB0, 0x0D8250, 0x035DDD, 0x029780, 0x7699C0, 0x029F9F, 0x0D8478, 0x55B230),
    "arm64":   Sites(0x0AA97C, 0x0AAB78, 0x10DA5C, 0x14C478, 0x1437E8, 0x70DC80, 0x143D60, 0x10DC54, 0x494A78),
}
# fmt: on


@dataclass
class Image:
    name: str
    data: bytes
    text: tuple
    names: dict
    pointers: dict
    bias: int = 0
    rel_bias: int = 0

    @property
    def arm(self):
        return self.name in ("android", "arm64")

    def code(self, pc, n):
        return self.data[pc - self.bias : pc - self.bias + n]


def elf(name, path, digest, relative):
    data = Path(path).read_bytes()
    check(sha256(data).hexdigest() == digest, name + " fingerprint")
    sections = {s["name"]: s for s in elf_sections(data)}
    text = sections[".text"]
    start = text["va"]
    rel, ro = sections[".rela.dyn"], sections[".data.rel.ro"]
    records = data[rel["off"] : rel["off"] + rel["size"]]
    slots = {p: v for p, kind, v in struct.iter_unpack("<QQq", records) if kind == relative}
    names = defaultdict(list)
    if name == "linux":
        check(".symtab" not in sections, "Linux symbol scope changed")
        # Owner labels here are assertions to check, not symbols from this ELF.
        for line in (ROOT / "fixtures/global_triage.tsv").read_text().splitlines():
            if line.startswith("0x"):
                pc, label, *_ = line.split("\t")
                names[int(pc, 16)].append(label)
        check(len(names) == 13263, "Linux ledger")
    else:
        symtab = {".dynsym": sections[".symtab"], ".dynstr": sections[".strtab"]}
        for symbol, info, _, addr, _ in elf_dynsyms(data, symtab):
            if info & 15 == 2 and start <= addr < start + text["size"]:
                names[addr].append(symbol)
    return Image(
        name,
        data,
        (start, text["size"]),
        names,
        slots,
        start - text["off"],
        ro["va"] - ro["off"],
    )


def mac(name, img):
    data = img.data
    pos = 32
    text = None
    for _ in range(struct.unpack_from("<I", data, 16)[0]):
        cmd, width = struct.unpack_from("<II", data, pos)
        if cmd == 0x19:
            addr, _, offset, _ = struct.unpack_from("<4Q", data, pos + 24)
            check(addr == offset, "nonidentity segment")
            if data[pos + 8 : pos + 15] == b"__TEXT\0":
                check(data[pos + 72 : pos + 79] == b"__text\0", "Mach text")
                text = struct.unpack_from("<QQ", data, pos + 104)
        pos += width
    names = {pc: [] for pc in img.starts}
    for symbol, addresses in img.names.items():
        for pc in addresses:
            names[pc].append(symbol)
    out = subprocess.check_output(
        ["llvm-objdump", "--macho", "--arch=" + name, "--rebase", str(MAC / DYLIB)],
        text=True,
    )
    slots = {}
    for line in out.splitlines():
        if line.startswith("__"):
            _, _, addr, kind = line.split()
            check(kind == "pointer", "unexpected Mach rebase")
            pc = int(addr, 16)
            slots[pc] = struct.unpack_from("<Q", data, pc)[0]
    check(len(slots) == {"x86_64": 20205, "arm64": 20904}[name], "Mach rebase count")
    return Image(name, data, text, names, slots)


def rel32(im, pc, opcode):
    check(im.code(pc, len(opcode)) == opcode, f"opcode at {pc:x}")
    pos = pc + len(opcode)
    return pos + 4 + struct.unpack("<i", im.code(pos, 4))[0]


def page(im, pc, reg):
    p, a = struct.unpack("<II", im.code(pc, 8))
    check(
        p & 0x9F00001F == 0x90000000 + reg and a & 0xFFC003FF == 0x91000000 + reg * 33,
        "ADRP/ADD",
    )
    delta = (((p >> 5 & 0x7FFFF) << 2 | p >> 29 & 3) ^ 0x100000) - 0x100000
    return (pc & ~4095) + 4096 * delta + (a >> 10 & 4095)


def endpoints(im, sites):
    if im.arm:
        msg = page(im, sites.expect, 0)
        loc = page(im, sites.expect + 16, 4)
        fmt = page(im, sites.log, 0)
        w = struct.unpack("<I", im.code(sites.log + 12, 4))[0]
        check(w >> 26 == 0x25, "BL print")
        printer = sites.log + 12 + 4 * (((w & 0x3FFFFFF) ^ 0x2000000) - 0x2000000)
    else:
        msg = rel32(im, sites.expect, b"\x48\x8d\x3d")
        loc = rel32(im, sites.expect + 14, b"\x4c\x8d\x05")
        fmt = rel32(im, sites.log, b"\x48\x8d\x3d")
        if im.name == "linux":
            slot = rel32(im, 0x3C30C1, b"\xff\x15")
            check(slot == 0x9BAC98 and im.pointers[slot] == 0x3C2530, "GOT control")
            printer = im.pointers[rel32(im, sites.log + 12, b"\xff\x15")]
        else:
            printer = rel32(im, sites.log + 14, b"\xe8")
    check(
        im.data[msg : msg + len(PREFIX)] == PREFIX and loc == sites.location,
        "client constructor",
    )
    check(
        im.data[fmt : fmt + len(FORMAT)] == FORMAT and printer == sites.printer,
        "client printer",
    )
    # Only the unformatted path is used by panic::Location.
    paths = [m.start() for m in re.finditer(re.escape(PATH), im.data)]
    check(sorted(paths) == sorted([fmt + 6, im.pointers[loc]]), "request paths")
    found = {}
    for slot, value in im.pointers.items():
        if value in paths:
            found[slot] = struct.unpack_from("<QII", im.data, slot - im.rel_bias + 8)
    check(found == {loc: (len(PATH), 66, 42)}, "client Location only")
    check(im.data.count(b"Failed to read tcp_stream. ") == 1, "read prefix")
    check(b"src/graphwar_server_broker_handler.rs:62" in im.data, "client handler marker")
    check(ROOM not in im.data and PATH + b":47" not in im.data, "server path marker")
    check(
        HOST.encode() not in im.data and HANDLER.encode() not in im.data,
        "server type marker",
    )


def calls(im, targets):
    lo, size = im.text
    data = im.code(lo, size)
    result = {pc: [] for pc in targets}
    # Enumerate all aligned B/BL, or all E8/E9 candidates including tail jumps.
    if im.arm:
        for i, (word,) in enumerate(struct.iter_unpack("<I", data)):
            if word & 0x7C000000 == 0x14000000:
                dst = lo + 4 * i + 4 * (((word & 0x3FFFFFF) ^ 0x2000000) - 0x2000000)
                if dst in result:
                    result[dst].append((lo + 4 * i, bool(word >> 31)))
    else:
        for m in re.compile(rb"(?=[\xe8\xe9])").finditer(data, 0, len(data) - 4):
            i = m.start()
            dst = lo + i + 5 + struct.unpack_from("<i", data, i + 1)[0]
            if dst in result:
                result[dst].append((lo + i, data[i] == 0xE8))
    return result


def verify(im, sites, edges):
    starts = sorted(im.names)

    def owner(pc):
        return starts[bisect_right(starts, pc) - 1]

    def named(pc, *parts):
        check(
            any(all(part in nm for part in parts) for nm in im.names[pc]),
            (hex(pc), parts),
        )

    endpoints(im, sites)
    named(sites.read, "GraphwarStreamBuffer", "read_event")
    named(sites.write, "GraphwarStreamBuffer", "write_event")
    named(sites.client, CLIENT, "process")
    named(owner(sites.poll), PROCESS, "process")
    check(
        owner(sites.expect) == sites.worker and owner(sites.log) == sites.client,
        "site ownership",
    )
    if im.name in ("arm64", "x86_64"):
        # The same shim also invokes a nested spawn_unchecked setup thunk.
        direct = ("std::sys::backtrace::__rust_begin_short_backtrace::"
                  "<<graphwarrust::graphwar_server_broker_handler::GraphwarServerBrokerHandler>"
                  "::start::{closure#0}, ()>")
        check(im.names[sites.worker] == [direct], "direct broker closure")
    if im.name == "android":
        named(sites.worker, "__rust_begin_short_backtrace")
    if im.name != "linux":
        check(
            not any(HOST in n or HANDLER in n for row in im.names.values() for n in row),
            "server symbol",
        )
    if not im.arm:
        decoder = Cs(CS_ARCH_X86, CS_MODE_64)
        for target, rows in edges.items():
            for site, link in rows:
                if not link:
                    continue  # rejected explicitly below
                start = owner(site)
                block = im.code(start, site + 5 - start)
                check(
                    (site, 5, "call", hex(target)) in decoder.disasm_lite(block, start), "x86 boundary"
                )
    check(not set(edges).intersection(im.pointers.values()), "relocated entry")
    check(edges[sites.client] == [(sites.poll, True)], "client caller")
    a, b = "GraphwarClientConnectionHandler", "GraphwarServerConnectionHandler"
    for target, expected, caller in (
        (sites.read, [(a, "tick"), (b, "tick")], sites.client),
        (
            sites.write,
            [
                (a, "disconnect"),
                (a, "forward_event"),
                (b, "forward_event"),
                (b, "forward_connection_specific_event"),
                ("GraphwarRemoteEventHandler", "handle_client_remote_event"),
            ],
            sites.worker,
        ),
    ):
        rows = edges[target]
        check(
            len(rows) == len(expected) + 1 and all(link for pc, link in rows),
            "direct/tail count",
        )
        sites_left = {owner(pc) for pc, _ in rows}
        check(len(sites_left) == len(rows) and caller in sites_left, "unique owners")
        sites_left.remove(caller)
        for cls, method in expected:
            matches = [
                addr for addr in sites_left if any(cls in n and method in n for n in im.names[addr])
            ]
            check(len(matches) == 1, ("missing caller", cls, method))
            sites_left.remove(matches[0])


def controls(im, sites, edges):
    # Add an extra tail branch from a synthetic code fragment. Never alter a file.
    pc = 0x1000
    delta = sites.read - pc
    if im.arm:
        code = struct.pack("<I", 0x14000000 | delta // 4)
    else:
        code = b"\xe9" + struct.pack("<i", delta - 5)
    tiny = replace(im, data=code, text=(pc, len(code)), bias=pc)
    hidden = calls(tiny, edges)[sites.read]
    check(hidden == [(pc, False)], "tail control")
    extra = {**edges, sites.read: [*edges[sites.read], *hidden]}
    slot = sites.location
    off = slot - im.rel_bias + 16
    shifted = im.data[:off] + struct.pack("<I", 18) + im.data[off + 4 :]
    wrong_log = im.data.replace(FORMAT, FORMAT.replace(b":100", b":047"))
    cases = [
        (im, extra),
        (replace(im, pointers={**im.pointers, 0: sites.write}), edges),
        (replace(im, data=im.data + ROOM), edges),
        (replace(im, data=shifted), edges),
        (replace(im, data=wrong_log), edges),
    ]
    if im.name == "linux":
        cases.append((replace(im, pointers={**im.pointers, 0x9BAC98: 0}), edges))
    else:
        bad_names = {**im.names, sites.worker: [*im.names[sites.worker], HOST + "::new"]}
        cases.append((replace(im, names=bad_names), edges))
    if im.name in ("x86_64", "arm64"):
        nested = 0x28B10 if im.name == "x86_64" else 0x142E80
        wrong = im.names[nested]
        check(any("spawn_unchecked" in n and PROCESS in n and "start" in n for n in wrong), "setup control")
        cases.append((replace(im, names={**im.names, sites.worker: wrong}), edges))
    for k, (bad, events) in enumerate(cases):
        try:
            verify(bad, sites, events)
        except Mismatch:
            continue
        raise AssertionError((im.name, "accepted control", k))
    return len(cases)


def check_image(im, negative):
    s = SITES[im.name]
    edges = calls(im, (s.read, s.write, s.client))
    verify(im, s, edges)
    groups = [" ".join(f"{pc:x}" for pc, _ in edges[t]) for t in (s.read, s.write, s.client)]
    print(
        im.name,
        "request :66:42",
        hex(s.location),
        "read/write/poll",
        " | ".join(groups),
    )
    if negative:
        print("rejected", controls(im, s, edges))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    a = p.parse_args()
    check_image(
        elf(
            "linux",
            SO_LINUX,
            "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187",
            8,
        ),
        a.negative,
    )
    check_image(
        elf(
            "android",
            SO_ANDROID,
            "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df",
            1027,
        ),
        a.negative,
    )
    for name, img in images().items():
        check_image(mac(name, img), a.negative)


if __name__ == "__main__":
    main()

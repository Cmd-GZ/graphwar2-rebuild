"""Check concrete Linux and Android LAN call sites without assuming a shared alias is UDP.

Linux: scan .text E8/E9 rel32 and FF15/25 RIP-relative slots, including tail transfers.
Android: scan aligned B/BL immediate targets and check symbol ownership. No conclusions
about arbitrary dynamically resolved or inlined calls are made here.
"""

import argparse
import hashlib
import re
import subprocess
from collections import defaultdict
from struct import iter_unpack, unpack_from

from linux_oracle import REF_DIR, SHA256, _require as check
from module_container_oracle import ANDROID


def sections(path, digest):
    data = path.read_bytes()
    check(hashlib.sha256(data).hexdigest() == digest, path)
    (offset,) = unpack_from("<Q", data, 40)
    size, count, names = unpack_from("<HHH", data, 58)
    (start,) = unpack_from("<Q", data, offset + size * names + 24)
    out = {}
    for i in range(count):
        name, _, _, va, pos, n = unpack_from("<IIQQQQ", data, offset + i * size)
        end = data.index(0, start + name)
        key = data[start + name : end]
        if key in (b".text", b".rela.dyn"):
            out[key] = va, data[pos : pos + n]
    return out[b".text"], list(iter_unpack("<QQq", out[b".rela.dyn"][1]))


def linux():
    (va, code), rels = sections(REF_DIR / "game/libgraphwarrust.so", SHA256)
    targets = {
        0x3C2530: [0x3C30C1, 0x3E2D35],
        0x514EA0: [0x3B18B7, 0x3B310C, 0x3B371F, 0x3B37CC, 0x3B38E9, 0x3B3DD6],
        0x514D20: [0x3B33E4],
        0x457480: [0x514EC8],
        0x457600: [0x514ED1],
        0x90AFE0: [0x457696],
        0x8F3FB0: [0x450737, 0x69B8D0, 0x6DE964],
        0x8F9980: [0x8F3FBB],
    }
    slots = {p: a for p, kind, a in rels if kind == 8 and a in targets}
    check(slots[0x9BAC98] == 0x3C2530, "positive GOT control")
    check(slots[0x9BAB08] == 0x90AFE0, "bind GOT")
    found = defaultdict(list)
    for m in re.finditer(rb"[\xe8\xe9]|\xff[\x15\x25]", code):
        if m.end() + 4 > len(code):
            continue
        (delta,) = unpack_from("<i", code, m.end())
        target = va + m.end() + 4 + delta
        if len(m.group()) == 2:
            target = slots.get(target)
        if target in targets:
            found[target].append(va + m.start())
    check(found == targets, ("Linux calls", found))
    for t, sites in found.items():
        print("Linux", hex(t), *map(hex, sites))


def android():
    path = REF_DIR / "steam/android-2.0.60/libgraphwarrust.so"
    (va, code), rels = sections(path, ANDROID)
    targets = {
        0x407220: [0x3A79E8, 0x3A9198, 0x3A92C4, 0x3A9878, 0x3A9914, 0x3A9D9C],
        0x407068: [0x3A9538],
        0x3DE064: [0x40724C],
        0x3DE19C: [0x407254],
        0x81D360: [0x3DE22C],
        0x80B154: [0x48395C, 0x617B44, 0x65146C],
        0x80F728: [0x80B15C],
    }
    check(not any(a in targets for _, _, a in rels), "new Android slot")
    found = defaultdict(list)
    for i, (w,) in enumerate(iter_unpack("<I", code)):
        if w & 0x7C000000 != 0x14000000:
            continue
        pc = va + 4 * i
        dest = pc + 4 * (((w & 0x03FFFFFF) ^ 0x02000000) - 0x02000000)
        if dest in targets:
            found[dest].append(pc)
    check(found == targets, ("Android calls", found))
    for t, sites in found.items():
        print("Android", hex(t), *map(hex, sites))

    owners = {
        0x407220: "GraphwarBackend::start_lan_broadcaster",
        0x407068: "GraphwarBackend::stop_lan_broadcaster",
        0x3DE19C: "GraphwarLanBroadcasterV6::start",
        0x81D360: "UdpSocket>::bind::inner",
        0x48395C: "::game_server_thread::",
        0x617B44: "mio::net::tcp::stream::TcpStream::local_addr",
        0x65146C: "tiny_http::Server::new::",
    }
    for pc in targets[0x407220] + targets[0x407068]:
        owners[pc] = "GraphwarRootNode::process_button_pressed"
    aliases = []
    output = subprocess.check_output(["nm", "-n", "-S", path])
    for line in (
        subprocess.check_output(["c++filt"], input=output).decode().splitlines()
    ):
        row = line.split(maxsplit=3)
        if len(row) != 4 or row[2] not in ("t", "T"):
            continue
        start, n = int(row[0], 16), int(row[1], 16)
        if start == 0x80B154:
            aliases.append(row[3])
        for pc in list(owners):
            if start <= pc < start + n and owners[pc] in row[3]:
                del owners[pc]
    check(not owners, owners)
    check(len(aliases) == 3, aliases)
    for name in ("TcpListener", "TcpStream", "UdpSocket"):
        check(sum(f"{name}>::local_addr" in a for a in aliases) == 1, aliases)
    print("Android shared entry", *aliases)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    linux()
    android()


if __name__ == "__main__":
    main()

"""Trace six button selectors through the backend loan.
Stop before the client request or borrow failure. No engine or panic handler runs.
"""

import argparse
import csv
import gc
from hashlib import sha256
from pathlib import Path
import struct
import capstone as cs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from unicorn import arm64_const as arm
from desktop_history_vm import (
    BASE,
    MASK,
    images,
    source_references,
    local_image,
    source_locations,
    registers,
    call_resolver,
    mac_stubs,
)
from opening_history import AND
from pending_state_history import check_producer, check_platform
from itch_reference import require
from add_bot_oracle import SITES

ROOT = ("graphwar_root_node", "GraphwarRootNode")
BTN = (*ROOT, "process_button_pressed")
CLIENT = ("graphwar_game_client", "GraphwarGameClient")
REQ = (*CLIENT, "request_add_bot")
FILE = b"src/graphwar_root_node.rs"
PROFILES = ("linux96v0", "linux99", "linux96", "arm99", "arm96", "win96")
R, BE, KEY, STACK, END = [BASE + x for x in (0x1000, 0x4000, 0x7000, 0x10000, 0x11800)]
LEVELS = (3, 10, 25, 100, 250, 1000)


def q(*x):
    return struct.pack("<" + "Q" * len(x), *x)


def signatures(row, col=30):
    return tuple((row + i * 4, col) for i in range(6))


def original_layout(tag):
    v = int(tag[1:3])
    if v < 53:
        return 0x15E8, 456, 255
    if v < 56:
        return 0x1638, 504, 286
    return 0x1668, 504, 310 if v < 60 else 321


def expect(row, possibilities):
    require(row in possibilities, (row, possibilities))


def probe(img, player=False, offset=0x168):
    u, tag = img.vm, img.tag
    entry = None
    if not player and tag.startswith("l"):
        found, sizes = source_references(tag, FILE)
        entry = max(found, key=lambda a: len(found[a]))
        require(len(found[entry]) > 60 and entry in sizes, (tag, hex(entry)))
    if img.names is not None:
        (pc,) = img.names[BTN]
        require(entry is None or entry == pc, (tag, entry, pc))
        entry = pc
    require(entry, tag)
    off, delta, _ = (offset, 504, 0) if player else original_layout(tag)
    delta += 8 * int(img.win)
    ip, sp, _, regs = registers(img)
    refs = {va: k for k, va in source_locations(img, {FILE: "r"})["r"].items()}
    md = cs.Cs(cs.CS_ARCH_ARM64, 0) if img.arm else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    md.detail = True
    call = call_resolver(img, md)
    stubs = (
        mac_stubs(img, {"_memcmp"}) if img.arm and tag in ("m47", "m48", "m50") else {}
    )

    def touch(u, op, p, n, val, _):
        reads.append((p, n, "read" if op == UC_MEM_READ else val & MASK))

    def trace(u, pc, n, _):
        dest = call(pc, n)
        if not dest:
            return
        a, b, c = (u.reg_read(r) for r in regs)
        if dest in stubs:
            require(0 < c <= 64, (tag, c))
            f, g = u.mem_read(a, c), u.mem_read(b, c)
            u.reg_write(
                regs[0], next((x - y for x, y in zip(f, g) if x != y), 0) & MASK
            )
            u.reg_write(arm.UC_ARM64_REG_LR, pc + 4)
            u.reg_write(ip, pc + 4)
        elif a in refs or BE <= a < BE + 0x800:
            ends.append((pc, dest, a, b))
            u.emu_stop()

    u.mem_map(BASE, 0x20000)
    u.hook_add(UC_HOOK_CODE, trace)
    u.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, touch, begin=R, end=BE + 0x800)
    u.mem_write(R + off, q(BE))
    u.mem_write(BE + delta, q(0x12345))
    ctx = u.context_save()

    def run(i, busy):
        reads.clear()
        ends.clear()
        u.context_restore(ctx)
        u.mem_write(BE, q(3, 1, busy))
        cmd = f"add_bot_{i}".encode()
        u.mem_write(KEY, cmd)
        u.mem_write(STACK + 8, q(END))
        u.reg_write(sp, STACK if img.arm else STACK + 8)
        if img.arm:
            u.reg_write(arm.UC_ARM64_REG_LR, END)
        for arg, val in zip(regs, (R, KEY, len(cmd))):
            u.reg_write(arg, val)
        u.emu_start(entry, END, count=10000)
        (end,) = ends
        need = [(R + off, 8, "read"), (BE + 16, 8, "read")]
        if busy:
            require(reads == need and end[2] in refs, (tag, i, busy, reads, end))
        else:
            need += [(BE + 16, 8, MASK), (BE + delta, 8, "read")]
            expect(reads, (need, need[:2] + need[2:][::-1]))
            require(end[2] == BE + delta, (tag, i, end))
        require(u.mem_read(BE + 16, 8) == q(busy or MASK), (tag, i, busy))
        return end

    reads, ends, rows = [], [], []
    for i in range(6):
        pc, dest, a, b = run(i, 0)
        p, d, x, _ = run(i, 1)
        require(run(i, MASK)[:3] == (p, d, x), (tag, i, "borrow"))
        if img.names and REQ in img.names:
            require(dest in img.names[REQ], (tag, hex(dest), img.names[REQ]))
        r, c = refs[x]
        rows.append(
            dict(
                tag=tag,
                arch=img.arch,
                entry=hex(entry),
                cmd=f"add_bot_{i}",
                level=b & 0xFFFFFFFF,
                root=hex(off),
                client=hex(delta),
                ok_pc=hex(pc),
                request=hex(dest),
                busy_pc=hex(p),
                failure=hex(d),
                line=r,
                column=c,
            )
        )
    return rows


def validate(rows, locations, distinct=None):
    require(tuple(r["level"] for r in rows) == LEVELS, "levels")
    require(
        tuple((r["line"], r["column"]) for r in rows) == locations,
        (
            "positions",
            rows[0]["tag"],
            rows[0]["arch"],
            [(r["line"], r["column"]) for r in rows],
        ),
    )
    for key in ("request", "failure"):
        require(len({r[key] for r in rows}) == 1, key)
    require(rows[0]["request"] != rows[0]["failure"], "endpoint")
    if distinct is not None:
        for key in ("ok_pc", "busy_pc"):
            require(len({r[key] for r in rows}) == distinct, (rows[0]["tag"], key))
    if rows[0]["tag"] == "l60":
        require(tuple(int(r["ok_pc"], 16) for r in rows) == SITES, "Linux sites")
        require(
            (rows[0]["entry"], rows[0]["request"], rows[0]["failure"])
            == ("0x3b0830", "0x516970", "0x9252f0"),
            "Linux anchors",
        )


def controls(rows):
    def reject(changed):
        try:
            validate(changed, signatures(321), 6)
        except ValueError:
            return
        raise RuntimeError("undetected negative")

    reject([dict(r, line=321) for r in rows])
    reject([dict(r, line=rows[i ^ 1]["line"]) for i, r in enumerate(rows)])
    reject([dict(r, level=rows[i ^ 1]["level"]) for i, r in enumerate(rows)])
    reject([dict(r, ok_pc=rows[0]["ok_pc"]) for r in rows])
    reject([dict(r, busy_pc=rows[0]["busy_pc"]) for r in rows])
    print(
        "rejected a shared line, swapped lines or strengths, a shared request or failure"
    )


def references():
    yield from images()
    yield local_image(AND, True, owners=[ROOT, CLIENT])


def players(root, role):
    name = "candidate" if role == "previous" else role
    digests = set()
    for tag in PROFILES:
        path = root / tag / (name + (".dll" if tag == "win96" else ".so"))
        data = path.read_bytes()
        digest = sha256(data).hexdigest()
        digests.add(digest)
        check_producer(tag, data)
        img = local_image(path, owners=[ROOT, CLIENT])
        img.tag = tag
        check_platform(img, tag, path)
        rows = probe(img, True)
        pos = (
            ((1726, 22),) * 6
            if role in ("previous", "baseline")
            else signatures(632, 18)
        )
        validate(rows, pos, 6 if role == "candidate" else 1)
        print(
            tag,
            role,
            digest,
            pos[0],
            len(set(pos)),
            "positions",
            len({r["ok_pc"] for r in rows}),
            "requests",
            len({r["busy_pc"] for r in rows}),
            "failure paths",
        )
        yield from (dict(row, role=role) for row in rows)
        del img
        gc.collect()
    require(len(digests) == len(PROFILES), "distinct player images")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument(
        "--previous", type=Path, help="existing pre-change candidate matrix"
    )
    parser.add_argument(
        "--players", type=Path, help="baseline, shared, and candidate matrix"
    )
    parser.add_argument("--out", type=Path, help="optional new TSV for all traces")
    args = parser.parse_args()
    require(__debug__, "run without -O")
    records = []
    seen = set()
    for img in references():
        key = img.tag, img.arch
        require(key not in seen, ("duplicate release", key))
        seen.add(key)
        rows = probe(img)
        pos = signatures(original_layout(img.tag)[2])
        validate(rows, pos, 6)
        if img.tag == "l60":
            controls(rows)
        if img.tag == "a60":
            require(rows[0]["request"] == "0x408e7c", "a60 anchor")
        records.extend(dict(row, role="reference") for row in rows)
        print(
            img.tag,
            img.arch,
            rows[0]["entry"],
            pos[0],
            rows[0]["request"],
            rows[0]["failure"],
        )
        del img
        gc.collect()
    require(len(seen) == 41 and len(records) == 41 * 6, "release count")
    if args.previous:
        records.extend(players(args.previous, "previous"))
    if args.players:
        for role in ("baseline", "shared", "candidate"):
            records.extend(players(args.players, role))
    else:
        print("NOT RUN: new paired players")
    if args.out:
        with args.out.open("x", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(
                f, fieldnames=list(records[0]), delimiter="\t", lineterminator="\n"
            )
            w.writeheader()
            w.writerows(records)
    print(len(records), "button cases", len(records) * 3, "traces")


if __name__ == "__main__":
    main()

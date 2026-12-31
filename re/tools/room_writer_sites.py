"""Read the 19 Rust locations referenced by each registered room publisher."""

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from csv import DictReader
import gc
from struct import unpack
import capstone as cs
from unicorn import UcError
from room_registration_history import TABLE as REG, originals, measure
from desktop_history_vm import Image, local_image
from queue_publication import disassembler
from itch_reference import require
from pending_state_history import check_platform, check_producer

FILENAME = b"src/graphwar_game_server.rs"


def operands(ops, arm):
    for i, v in enumerate(ops):
        o = v.operands
        if not arm:
            if (
                v.mnemonic == "lea"
                and o[1].type == cs.CS_OP_MEM
                and o[1].mem.base == cs.x86.X86_REG_RIP
            ):
                yield v.address, v.address + v.size + o[1].mem.disp
        elif v.mnemonic == "adr":
            yield v.address, o[1].imm
        elif v.mnemonic == "adrp":
            # The linker can share a page across two locations. Follow the
            # register through independent adds, but not a W-register write.
            reg = v.reg_name(o[0].reg)
            aliases = {reg, "w" + reg[1:]}
            for x in ops[i + 1 : i + 6]:
                args = x.operands
                if (
                    x.mnemonic == "add"
                    and len(args) == 3
                    and args[1].type == cs.CS_OP_REG
                    and args[1].reg == o[0].reg
                    and args[2].type == cs.CS_OP_IMM
                ):
                    yield x.address, o[1].imm + (args[2].imm << args[2].shift.value)
                if (
                    aliases.intersection(x.reg_name(r) for r in x.regs_access()[1])
                    or x.mnemonic in ("bl", "blr", "ret")
                    or x.group(cs.CS_GRP_JUMP)
                ):
                    break


def locate(img, start, size):
    ops = list(disassembler(img).disasm(bytes(img.vm.mem_read(start, size)), start))
    locations = []
    for pc, q in operands(ops, img.arm):
        try:
            name, n, r, c = unpack("<QQII", img.vm.mem_read(q, 24))
            if n == len(FILENAME) and bytes(img.vm.mem_read(name, n)) == FILENAME:
                locations.append((r, c, pc, q))
        except UcError:
            continue
    return sorted(locations)


TARGET = tuple(
    (int(pair[0]), int(pair[1]))
    for pair in (
        s.split(":")
        for s in (
            "264:46 264:96 265:49 267:45 269:42 269:89 270:55 272:53 272:110 "
            "273:57 275:40 275:85 276:42 280:40 280:85 281:42 283:66 286:50 290:63"
        ).split()
    )
)


def compare(observed, early=False, generic=False):
    # The testable server has a generic listener. Do not normalize this
    # difference out of the actual location or the strict comparison.
    wanted = tuple((r - 21 if early else r, c) for r, c in TARGET)
    delta = [(b, a) for b, a in zip(wanted, observed, strict=True) if b != a]
    allowed = [((272, 110), (272, 113))] if generic else []
    require(not delta or delta == allowed, ("writer locations", delta))
    return len(wanted) - len(delta)


def check(img, row, generic=False):
    pc, n = int(row[8], 16), row[9]
    found = locate(img, pc, n)
    require(
        len(found) == len({q for _, _, _, q in found}) == 19,
        (img.tag, "missing or duplicate locations"),
    )
    points = [(r, c) for r, c, _, _ in found]
    early = isinstance(img, Image) and img.early
    matches = compare(points, early, generic)
    print(
        img.tag,
        img.arch,
        hex(pc),
        n,
        "locations",
        f"{matches}/19",
        " ".join(f"{r}:{c}" for r, c in points),
        flush=True,
    )
    return points[0][0]


def history():
    with REG.open(encoding="ascii") as f:
        table = list(DictReader(f, delimiter="\t"))
    remaining = {(r["build"], r["arch"]): r for r in table}
    require(len(remaining) == len(table) == 41, "registration ledger")
    starts = Counter()
    for img in originals():
        key = img.tag, img.arch
        expected = remaining.pop(key)
        # Locate the closure from its actual registration, before following
        # references in its body. Inspect unmodified pointers in that body.
        row = measure(img)
        require(
            tuple(map(str, row)) == tuple(expected.values())[2:], (key, "registration")
        )
        starts[check(img, row)] += 1
        del img
        gc.collect()
    require(not remaining and starts == {243: 16, 264: 25}, ("history", starts))
    print("publisher starts", dict(starts))


def player(profile, path, strict):
    img = local_image(path, owners=())
    check_producer(profile, path.read_bytes())
    check_platform(img, profile, path)
    check(img, measure(img, path), generic=not strict)


def main():
    require(__debug__, "run without -O")
    parser = ArgumentParser(description=__doc__)
    p = parser.add_mutually_exclusive_group(required=True)
    p.add_argument("--check", action="store_true")
    p.add_argument("--player", nargs=2, metavar=("PROFILE", "LIBRARY"))
    parser.add_argument(
        "--strict",
        action="store_true",
        help="also require the concrete listener column",
    )
    args = parser.parse_args()
    if args.check:
        history()
    else:
        profile, path = args.player
        require(profile in ("linux96", "linux99", "arm96", "arm99", "win96"), "profile")
        player(profile, Path(path), args.strict)


if __name__ == "__main__":
    main()

"""Compare three callbacks in exported players, including two voting controls."""

from argparse import ArgumentParser
from pathlib import Path
from hashlib import sha256
from struct import pack

import capstone as cs
from ending_player import PROFILES
from itch_reference import require
from naming_android import plt_imports
from opening_action_layout import check_bindings, field, symbols
from opening_history import AND, Elf64
from pending_state_history import check_platform, check_producer
from queue_publication import disassembler
from removed_history import GS, loaded, check_locations
from state_tail_history import EFFECT, Tail, TAGS, check, pins
from state_tail_room import observe, reference, check_room

OLD = [
    (1292, 22),
    (1283, 13),
    (1313, 93),
    (1316, 18),
    (1317, 33),
    (1319, 21),
    (1307, 13),
    (1326, 13),
    (74, 14),
]
SLOTS = dict(
    points=[(64, 1), (68, 0)],
    skin=[(126, 5), (130, 8), (136, 6), (140, 2), (143, 3), (147, 4)],
    chat=[(91, 7)],
)
STACK = [43, 46, 49, 52, 53, 54, 56, 76, 77, 78, 80]

DIFF_DIGEST = {
    "skin": "20e7295dff6584d126ea012ad4d5f6c42a681ccde00bdd696c1215db044f7bca",
    "chat": "563180c4a62f5177295a25e43bd0a88bde05a20ca6540745d7a959b600790df5",
}


def locations(label):
    original = pins(False)
    if label == "original":
        return original
    if label == "baseline":
        return OLD
    require(label in {"candidate", "direct", "borrowed"}, "label")
    # Offsets for points, graphics, chat and the nested effect publication.
    delta = [147] * 2 + [144] * 5 + [135 if label == "direct" else 137, 16]
    return [(line + d, col) for (line, col), d in zip(original, delta, strict=True)]


def products(profile, root):
    require(profile in PROFILES, "profile")
    suffix = ".dll" if profile == "win96" else ".so"
    keys = ["baseline", "candidate"]
    if profile == "arm96":
        keys += ["borrowed", "direct"]
    paths = {k: root / (k + suffix) for k in keys}
    require(all(p.is_file() for p in paths.values()), "missing tail product")
    return paths


def inspect(path, p, label):
    img = p.img
    _, names = symbols(path)
    elf = Elf64(path)
    for a, name in plt_imports(elf, [x["name"] for x in elf.symtab(".dynsym")]).items():
        names[a].add(name)
    expected = locations(label)
    code = {}
    calls = []
    for k in TAGS:
        pc = p.entries[k]
        (size,) = {
            r["size"]
            for r in elf.symtab()
            if r["type"] == 2 and r["value"] == pc and r["size"]
        }
        ops = list(disassembler(img).disasm(img.vm.mem_read(pc, size), pc))
        old = k == "chat" and label == "baseline"
        require(
            size == 4 * len(ops)
            and len(ops) == dict(points=75, skin=196, chat=93 if old else 95)[k],
            "body size",
        )
        words = [int.from_bytes(w.bytes, "little") for w in ops]
        literal = dict(points=62, skin=134, chat=87 if old else 89)[k]
        sites = []
        order = []
        for i, w in enumerate(ops):
            require(w.mnemonic not in ("blr", "br"), "indirect call")
            tail = w.mnemonic == "b" and not pc <= w.operands[0].imm < pc + size
            if w.mnemonic == "bl" or tail:
                addr = w.operands[0].imm
                require(
                    names[addr]
                    and (not tail or k == "chat" and addr == p.entries["setup"]),
                    "branch target",
                )
                # Baseline chat lacks two instructions. Compare its three
                # destinations by ordinal, pinning both sets of call indices.
                calls.append(((k, len(order) if k == "chat" else i), addr, names[addr]))
                order.append(i)
                words[i] &= 0xFC000000
            if w.mnemonic != "adrp":
                continue
            after = ops[i + 1]
            require(
                after.mnemonic == "add"
                and after.operands[1].reg == w.operands[0].reg
                and after.operands[2].type == cs.CS_OP_IMM
                and not after.operands[2].shift.value,
                "page pair",
            )
            dest = w.operands[1].imm + after.operands[2].imm
            if i == literal:
                require(img.vm.mem_read(dest, 14) == b"explicit panic", "panic bytes")
                sites.append((i, None))
            else:
                sites.append((i, field(img.vm, dest)))
            words[i] &= 0x9F00001F
            words[i + 1] &= ~(0xFFF << 10)
        if k == "chat":
            require(order == ([42, 82, 92] if old else [43, 84, 94]), "vote calls")
        location_sites = [(89, 7)] if old else SLOTS[k]
        want = sorted(
            [
                (ix, ((EFFECT if f == 8 else GS).decode(), *expected[f]))
                for ix, f in location_sites
            ]
            + [(literal, None)]
        )
        require(sites == want, ("location references", k, sites))
        code[k] = words
    require(len(calls) == 26, "calls")
    return code, calls


def compare(left, right, label):
    original, expected = left
    current, seen = right
    require(check_bindings(expected, seen) == 16, "target sharing")
    require(set(original) == set(current) == set(TAGS), "body set")
    for k in TAGS:
        if k == "chat" and label == "baseline":
            require(len(current[k]) == 93, "old loop")
            continue
        diff = [
            i
            for i, (a, b) in enumerate(zip(original[k], current[k], strict=True))
            if a != b
        ]
        wanted = []
        if k == "skin" and label != "direct":
            wanted = STACK
        if k == "chat" and label == "borrowed":
            wanted = list(range(55, 63))
        require(diff == wanted, (label, k, diff))
        if diff:
            # Pin the changed words on both sides, not just their positions.
            pairs = b"".join(
                pack("<III", i, original[k][i], current[k][i]) for i in diff
            )
            require(
                sha256(pairs).hexdigest() == DIFF_DIGEST[k], ("changed words", label, k)
            )


def validate(profile, root):
    files = products(profile, root)
    if profile == "arm96":
        p = Tail(loaded(AND))
        check(p)
        check_locations(p, pins(False))
        ref = inspect(AND, p, "original")
    room = reference() if profile.startswith("arm") else None
    for label, path in files.items():
        check_producer(profile, path.read_bytes())
        p = Tail(loaded(path))
        check_platform(p.img, profile, path)
        p.by_ref = label == "borrowed"
        totals = check(p)
        require(
            (totals["player"], totals["vote"]) == (623 if p.by_ref else 95, 1104),
            "vote reads",
        )
        check_locations(p, locations(label))
        if profile == "arm96":
            compare(ref, inspect(path, p, label), label)
        if room is not None:
            check_room(room, observe(path), label == "direct")
        print(
            profile,
            label,
            *(
                f"{k}={totals[k]}"
                for k in ("main", "staged", "insert", "player", "vote", "setup")
            ),
            flush=True,
        )


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument(
        "--players", nargs=2, required=True, metavar=("PROFILE", "DIRECTORY")
    )
    profile, folder = cli.parse_args().players
    validate(profile, Path(folder))

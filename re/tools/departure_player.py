"""Check exported player departures, failure locations and Android instruction words."""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
from pathlib import Path
from struct import pack

import capstone as cs
from departure_history import Departure, check, locations
from departure_room import observe, reference
from ending_player import PROFILES
from itch_reference import require
from naming_android import plt_imports
from opening_action_layout import check_bindings, field, symbols
from opening_history import AND, Elf64
from pending_state_history import check_platform, check_producer
from queue_publication import disassembler
from removed_history import GS, loaded

# Length and digest after removing address fields. The callback still differs.
BODIES = {
    "original": (
        325,
        "1a9e708958a99edf0f15363c6f3dedbd6cc605b19a484b4b04c3d6ff41205575",
    ),
    "baseline": (
        322,
        "04b83e1312f5354bd6e2685612644d6a6f6604738be76dd75c54116846120ddd",
    ),
    "candidate": (
        321,
        "129bed848a5b8964cfad8c60f6b737cb2331e890c01d5d41118e43f1afc1f92b",
    ),
    "units7": (319, "127e03eb331c47c78ac38977d75563fe7e5fa57f95bd78bced5e369b4e268352"),
    "message": (
        319,
        "f6ec9a2ef638ba389a970f74389436f8533a91c5ea5d7ec9cf75f8ae0d7ee832",
    ),
    "scope": (316, "efa97c77ddbf88284d497f40bf7fa89f3b705ecccb940c914d15fc2b42d876b7"),
    "lifetime": (
        317,
        "ba16e5398dba378019f12f1faba2f27047fea8f5b5668ac88004e489dbb700cb",
    ),
    "minref": (326, "5759a39a57ca1124323ba7f66508938a69e6aa5c461251cd863eca63f434d601"),
}
STACK = [19, 22, 25, 27, 29, 32, 34, 59, 62, 64]
STACK_SHA = "48e3bb6024043143b7186a0b6cbc3124da4545a696d0bf49bce8197eebf6cf08"
OLD = [
    (1022, 18),
    (1023, 30),
    (1026, 18),
    (1027, 26),
    (881, 14),
    (1041, 18),
    (1018, 13),
    (1002, 18),
    (1003, 35),
    (881, 14),
    (1102, 93),
    (1103, 30),
    (1107, 18),
]
LOOP = [
    (1229, 117),
    (1230, 49),
    (1232, 117),
    (1233, 64),
    (1064, 26),
    (1249, 38),
    (1252, 18),
    (991, 109),
    (992, 56),
    (1064, 26),
    (1054, 111),
    (1055, 40),
    (1069, 26),
]


def expected(label):
    require(label in BODIES, "unknown build")
    if label == "baseline":
        return OLD
    if label == "lifetime":
        return LOOP
    if label == "scope":
        return (
            LOOP[:2]
            + [(1233, 121), (1234, 68), LOOP[4], (1251, 38), (1254, 18)]
            + LOOP[7:]
        )
    original = locations(False)
    if label == "original":
        return original
    # Three consecutive pairs precede a common player removal site.
    return [
        (n + d, c)
        for (n, c), d in zip(
            original,
            [142, 142, 506, 506, 519, 142, 142, 506, 506, 519, 519, 519, 519],
            strict=True,
        )
    ]


def products(profile, root):
    require(profile in PROFILES, "unexpected profile")
    names = ["baseline", "candidate"]
    if profile == "arm96":
        names += ["units7", "minref", "message", "scope", "lifetime"]
    ext = ".dll" if profile == "win96" else ".so"
    files = {k: root / (k + ext) for k in names}
    require(all(p.is_file() for p in files.values()), "incomplete departure build")
    return files


def digest(words):
    return sha256(pack("<" + "I" * len(words), *words)).hexdigest()


def inspect(path, p, label):
    img = p.img
    _, names = symbols(path)
    elf = Elf64(path)
    for a, name in plt_imports(elf, [x["name"] for x in elf.symtab(".dynsym")]).items():
        names[a].add(name)
    pins = expected(label)
    result = {}
    for k, indices in (
        ("leave", range(7)),
        ("all", range(7, 10)),
        ("last", range(10, 13)),
    ):
        pc = p.entries[k]
        (size,) = {
            r["size"]
            for r in elf.symtab()
            if r["type"] == 2 and r["size"] and r["value"] == pc
        }
        ops = list(disassembler(img).disasm(img.vm.mem_read(pc, size), pc))
        require(size == len(ops) * 4, "decode length")
        words = [int.from_bytes(op.bytes, "little") for op in ops]
        calls = []
        seen = []
        for i, op in enumerate(ops):
            if (
                op.mnemonic == "bl"
                or op.mnemonic == "b"
                and not pc <= op.operands[0].imm < pc + size
            ):
                target = op.operands[0].imm
                require(names[target], ("unnamed target", i))
                calls.append((i, target, names[target]))
                words[i] &= 0xFC000000
            if op.mnemonic != "adrp":
                continue
            after = ops[i + 1]
            require(
                after.mnemonic == "add"
                and after.operands[1].reg == op.operands[0].reg
                and after.operands[2].type == cs.CS_OP_IMM
                and not after.operands[2].shift.value,
                "page pair",
            )
            addr = op.operands[1].imm + after.operands[2].imm
            if img.vm.mem_read(addr, 14) == b"explicit panic":
                seen.append(None)
            else:
                seen.append(field(img.vm, addr))
            words[i] &= 0x9F00001F
            words[i + 1] &= ~(0xFFF << 10)
        require(
            Counter(seen)
            == Counter(
                [(GS.decode(), *pins[i]) for i in indices] + [None] * (k == "leave")
            ),
            ("references", label, k, seen),
        )
        if k == "leave":
            require(
                (len(words), digest(words)) == BODIES[label],
                ("departure instructions", label, len(words), digest(words)),
            )
        else:
            require(
                len(words) == (133 if k == "all" else 132) and len(calls) == 13,
                "removal body",
            )
        result[k] = (words, calls)
    return result


def compare(reference, current, label):
    before, after = [], []
    for k in ("all", "last", "leave"):
        words, old = reference[k]
        rebuilt, new = current[k]
        if k != "leave":
            diff = [
                i for i, (a, b) in enumerate(zip(words, rebuilt, strict=True)) if a != b
            ]
            stack = k == "last" and label in ("baseline", "candidate", "minref")
            require(diff == (STACK if stack else []), ("removal words", label, k, diff))
            if stack:
                require(digest(rebuilt) == STACK_SHA, "stack word changes")
            before.extend(((k, i), a, n) for i, a, n in old)
            after.extend(((k, i), a, n) for i, a, n in new)
            continue
        # Pin the extra fold and missing or moved drops explicitly. Use
        # ordinal positions for this body only. Its words are not identical.
        require(
            len(old) == 23
            and old[-2][1:] == old[-1][1:]
            and "core::panicking::panic_in_cleanup" in old[-1][2],
            "two cleanup calls",
        )
        if label in ("baseline", "candidate", "message", "scope", "lifetime"):
            require(
                any(n.endswith("::fold_impl") for n in new[1][2]), "second call is fold"
            )
            new = new[:1] + new[2:]
        if label in ("baseline", "scope", "lifetime"):
            old = old[:-1]
        if label == "lifetime":
            require(any(n.endswith("::drop_slow") for n in old[6][2]), "owner drop")
            old = old[:6] + old[7:10] + [old[6]] + old[10:]
        before.extend(((k, i), a, n) for i, (_, a, n) in enumerate(old))
        after.extend(((k, i), a, n) for i, (_, a, n) in enumerate(new))
    require(check_bindings(before, after) == 15, "call destinations")


def validate(profile, root):
    paths = products(profile, root)
    if profile == "arm96":
        p = Departure(loaded(AND))
        check(p, expected("original"))
        ref = inspect(AND, p, "original")
    room = reference() if profile.startswith("arm") else None
    for label, path in paths.items():
        check_producer(profile, path.read_bytes())
        p = Departure(loaded(path))
        check_platform(p.img, profile, path)
        p.mode = label
        totals = check(p, expected(label))
        if profile == "arm96":
            compare(ref, inspect(path, p, label), label)
        if room is not None:
            require(observe(path) == room, ("registry", label))
        print(
            profile, label, "leader reads", totals["bucket"], "removals", totals["push"]
        )


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument(
        "--players", nargs=2, required=True, metavar=("PROFILE", "DIRECTORY")
    )
    profile, folder = cli.parse_args().players
    validate(profile, Path(folder))

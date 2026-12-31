"""Replay admission probes on clean players and compare the two Android bodies."""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack
import capstone as cs
from admission_history import Admission, check, locations, PM
from admission_room import observe, reference
from desktop_history_vm import HIGH, MASK
from ending_player import PROFILES
from itch_reference import require
from naming_android import plt_imports
from opening_action_layout import check_bindings, field, symbols
from opening_history import AND, Elf64
from pending_state_history import check_platform, check_producer, q
from queue_publication import disassembler
from removed_history import GS, loaded

CANDIDATES = ("candidate", "unit7", "only", "grouped")
CONTROLS = ("ref", "release", "preclone")
ORIGINAL = locations(False)
BASE = [
    (375, 13),
    (401, 18),
    (402, 20),
    (124, 39),
    (402, 20),
    (390, 18),
    (379, 18),
    (492, 26),
    (447, 14),
    (447, 14),
]
ERR = b"called `Result::unwrap()` on an `Err` value"


def expected(label):
    if label == "baseline":
        return BASE
    if label == "original":
        return ORIGINAL
    require(label in CANDIDATES + CONTROLS, "unknown variant")
    sites = []
    for i, (line, col) in enumerate(ORIGINAL):
        shift = 136 if line >= 1000 else 50 if i == 3 else 194 if i == 7 else 203
        if label == "preclone" and i != 3:
            shift += 1
        if label == "release":
            if i in (0, 5, 6):
                shift += 2
            if i in (2, 4):
                col = 56
        sites.append((line + shift, col))
    return sites


def products(profile, root):
    require(profile in PROFILES, "unexpected profile")
    labels = (
        ("baseline", *CANDIDATES, *CONTROLS)
        if profile == "arm96"
        else ("baseline", "candidate")
    )
    files = {n: root / (n + (".dll" if profile == "win96" else ".so")) for n in labels}
    require(all(p.is_file() for p in files.values()), "incomplete admission build")
    return files


def digest(words):
    return sha256(pack("<" + "I" * len(words), *words)).hexdigest()


def page(img, ops, words, i, names):
    """Mask the address fields only after checking the referenced value."""
    w, nxt = ops[i : i + 2]
    base = w.operands[1].imm
    reg = w.operands[0].reg
    words[i] &= 0x9F00001F
    if nxt.mnemonic != "add":
        ((j, load),) = [
            (j, op)
            for j, op in enumerate(ops[i + 1 : i + 5], i + 1)
            if op.mnemonic == "ldr"
            and op.op_str.startswith("q")
            and op.operands[1].mem.base == reg
        ]
        addr = base + load.operands[1].mem.disp
        require(
            img.vm.mem_read(addr, 16) == q(HIGH + 6, HIGH), "disconnect without reason"
        )
        words[j] &= ~(0xFFF << 10)
        return "reject"
    require(
        nxt.operands[1].reg == reg
        and nxt.operands[2].type == cs.CS_OP_IMM
        and not nxt.operands[2].shift.value,
        "page pair",
    )
    addr = base + nxt.operands[2].imm
    words[i + 1] &= ~(0xFFF << 10)
    if img.vm.mem_read(addr, 14) == b"explicit panic":
        return "explicit"
    if img.vm.mem_read(addr, len(ERR)) == ERR:
        return "overflow"
    if w.op_str.startswith("x3,"):
        drop, size, align, fmt = unpack("<QQQQ", img.vm.mem_read(addr, 32))
        require(
            (drop, size, align) == (0, 0, 1) and names[fmt], ("format table", hex(fmt))
        )
        require(
            names[fmt]
            == {"<core::num::error::TryFromIntError as core::fmt::Debug>::fmt"},
            "error formatter",
        )
        return "fmt"
    return field(img.vm, addr)


def inspect(path, p, label):
    img = p.img
    _, names = symbols(path)
    elf = Elf64(path)
    for a, name in plt_imports(elf, [x["name"] for x in elf.symtab(".dynsym")]).items():
        names[a].add(name)
    pins = expected(label)
    result = {}
    for k, indices in (("join", (0, 1, 2, 3, 5, 6, 7, 8)), ("set", (9,))):
        pc = p.entries[k]
        (size,) = {
            r["size"]
            for r in elf.symtab()
            if r["type"] == 2 and r["size"] and r["value"] == pc
        }
        ops = list(disassembler(img).disasm(img.vm.mem_read(pc, size), pc))
        require(size == len(ops) * 4, "decode length")
        words = [int.from_bytes(w.bytes, "little") for w in ops]
        calls = []
        seen = []
        for i, w in enumerate(ops):
            if (
                w.mnemonic == "bl"
                or w.mnemonic == "b"
                and not pc <= w.operands[0].imm < pc + size
            ):
                addr = w.operands[0].imm
                require(names[addr], ("unnamed call", hex(addr)))
                calls.append((i, addr, names[addr]))
                words[i] &= 0xFC000000
            if w.mnemonic == "adrp":
                seen.append(page(img, ops, words, i, names))
        refs = [((PM if i == 3 else GS).decode(), *pins[i]) for i in indices]
        if k == "join":
            refs += ["reject", "reject", "overflow", "explicit"]
            refs.append("fmt")
        require(Counter(refs) == Counter(seen), ("references", label, k, seen))
        result[k] = words, calls
    return result


# Normalized bodies from the Android library and isolated build controls.
BODIES = {
    "original": (
        185,
        19,
        "4c2e65803ea4c97c99e7bc6e835aea3a703d62c94bdd3ff6b3bc8f411f274557",
    ),
    "baseline": (
        193,
        20,
        "a9540202f3b4a982a1cdca5f9cce5eee46ea9d908d500d13770171c438d019d7",
    ),
    "candidate": (
        188,
        20,
        "9025504b8dfaf231bfd4da0c3716383349b1d55ef33b9ab19d8deb95c977e7ca",
    ),
    "ref": (
        191,
        20,
        "d4e726fbc9068decb11c772736d6c0efd4c24a2cbbc7448fcbd835dcb21c0496",
    ),
    "release": (
        191,
        23,
        "bff17e9dfa49d6502316583247ce997a84317be91c73cf993df83f75f433b3c0",
    ),
    "preclone": (
        197,
        22,
        "e85567945afc86eaee78b56e7181dc4881b76253b0b8a3a65e760694aa950dc9",
    ),
}
SET_BEFORE = (58, 7, "73211611e67897525da124ca6e5a41d0a0a7f433a7d70dc97507aed19a88c70d")
SET_AFTER = (49, 5, "e562469e3ea66ccf50e4625a863c26f6b58ff89fba384c44297c69ee5b04f3ff")


def verify_code(image, label):
    key = "candidate" if label in CANDIDATES else label
    require(set(image) == {"join", "set"}, "missing body")
    for k, (words, calls) in image.items():
        pin = (
            BODIES[key]
            if k == "join"
            else SET_BEFORE
            if key == "preclone"
            else SET_AFTER
        )
        require((len(words), len(calls), digest(words)) == pin, ("body", label, k))


def compare(ref, now, label):
    verify_code(now, label)
    if label != "preclone":
        require(ref["set"][0] == now["set"][0], "setter")
        require(check_bindings(ref["set"][1], now["set"][1]) == 5, "setter calls")
    if label not in CANDIDATES:
        return
    left = []
    right = []
    for name in ("join", "set"):
        n = 163 if name == "join" else 49
        require(ref[name][0][:n] == now[name][0][:n], ("words", label, name))
        for image, target in [(ref, left), (now, right)]:
            target.extend(
                ((name, i), d, names) for i, d, names in image[name][1] if i < n
            )
    require(len(left) == 20 and check_bindings(left, right) == 12, "branch partition")


def validate(profile, root):
    files = products(profile, root)
    if profile == "arm96":
        p = Admission(loaded(AND))
        check(p, ORIGINAL)
        ref = inspect(AND, p, "original")
        verify_code(ref, "original")
    registry = reference() if profile.startswith("arm") else None
    for label, path in files.items():
        check_producer(profile, path.read_bytes())
        p = Admission(loaded(path))
        check_platform(p.img, profile, path)
        if profile == "arm99":
            p.absent = MASK
        p.by_ref = label == "ref"
        p.early_copy = label == "preclone"
        counts = check(p, expected(label), label)
        if profile == "arm96":
            compare(ref, inspect(path, p, label), label)
        if registry is not None:
            require(observe(path) == registry, ("client registry", label))
        print(profile, label, dict(counts))


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument(
        "--players", nargs=2, required=True, metavar=("PROFILE", "DIRECTORY")
    )
    profile, folder = cli.parse_args().players
    validate(profile, Path(folder))

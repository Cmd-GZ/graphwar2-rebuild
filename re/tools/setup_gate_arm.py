"""Check the opening routine on ARM64 with independent call and location bindings."""

from argparse import ArgumentParser
from pathlib import Path
from struct import unpack
from setup_gate_history import variants, sites_for, AND, NAME, PINS
from roster_arm import captures, check_method, project
from opening_action_layout import check_bindings
from pending_fire_history import lookup
from itch_reference import require


def method(img):
    return {"gate": lookup(img, NAME + ("setup_and_start_game",))}


def image(path):
    return captures(path, method)["gate"]


COUNTS = {
    "baseline": 311,
    "candidate": 296,
    "refs": 296,
    "early": 343,
    "first": 296,
    "pending": 299,
    "scope": 297,
    "combined": 297,
    "only": 354,
    "unit7": 296,
    "grouped": 296,
}
DIGEST = "7144a62bd8434b96e5a55d5e734305619d8ee808f977232543530b591cad313d"


def callbacks(rec):
    img, _, ops, names = rec
    pairs = []
    # These two address pairs are vtables, not panic locations.
    for i, reg in ((213, "x2"), (215, "x4")):
        page, offset = ops[i : i + 2]
        require(
            page.mnemonic == "adrp"
            and offset.mnemonic == "add"
            and not offset.operands[2].shift.value,
            "vtable",
        )
        require(
            all(
                insn.reg_name(operand.reg) == reg
                for insn, operand in (
                    (page, page.operands[0]),
                    (offset, offset.operands[0]),
                    (offset, offset.operands[1]),
                )
            ),
            "table register",
        )
        addr = page.operands[1].imm + offset.operands[2].imm
        drop, size, align, once, callback = unpack("<5Q", img.vm.mem_read(addr, 40))
        require((drop, size, align) == (0, 8, 8), "boxed capture")
        require(
            "core::ops::function::FnOnce::call_once{{vtable.shim}}" in names[once],
            "FnOnce",
        )
        require(
            "gw2_rebuild::graphwar_level_generator::GraphwarLevelGenerator::generate_level::{{closure}}"
            in names[callback],
            "closure",
        )
        pairs.append((once, callback))
    require(all(a != b for a, b in zip(*pairs, strict=True)), "callback pair")
    call = ops[219]
    require(
        call.mnemonic == "bl"
        and any(
            s.endswith("::GraphwarLevelGenerator::generate_level_custom")
            for s in names[call.operands[0].imm]
        ),
        "custom",
    )
    require(sum(w.mnemonic == "adrp" for w in ops) == 9, "address count")


def controls(ref, player, mode):
    old = project(ref, PINS)
    curr = project(player, sites_for(mode))
    require(curr[0] != old[0], (mode, "unexpected match"))
    if mode == "refs":
        require(
            old[2] == curr[2] and check_bindings(old[1], curr[1]) == 16,
            "deref bindings",
        )
        diffs = [
            i for i, (x, y) in enumerate(zip(old[0], curr[0], strict=True)) if x != y
        ]
        require(diffs == [*range(62, 67), *range(116, 122)], "deref ordering")
        for begin, end in ((62, 66), (116, 121)):
            a, b = old[0][begin : end + 1], curr[0][begin : end + 1]
            require(
                a[1:] + a[:1] == b
                and ref[2][begin].mnemonic == "str"
                and ref[2][end].mnemonic == "ldur",
                "borrow store",
            )
    elif mode == "first":
        require(
            sum(x != y for x, y in zip(old[0], curr[0], strict=True)) == 169,
            "pending first",
        )


def run(folder):
    ref = image(AND)
    for mode in variants("arm96"):
        player = image(folder / (mode + ".so"))
        require(len(player[2]) == COUNTS[mode], (mode, "words"))
        if mode in ("candidate", "unit7", "grouped"):
            result = check_method(ref, player, PINS, sites_for(mode))
            require(
                result[:4] == (296, 25, 7, 16) and result[-1] == DIGEST,
                "bound instructions",
            )
            print(mode, result)
        else:
            if mode == "only":
                callbacks(player)
            else:
                controls(ref, player, mode)
            print(mode, len(player[2]), "distinct")


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--arm96", type=Path, required=True)
    run(cli.parse_args().arm96)

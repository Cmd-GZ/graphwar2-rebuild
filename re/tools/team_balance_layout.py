"""Compare the selection routine and its inlined ARM64 caller under fixed build controls."""

from argparse import ArgumentParser
from struct import unpack
from hashlib import sha256
from pathlib import Path
import capstone as cs

from owner_table_layout import locations
from desktop_history_vm import images
from opening_history import AND, Elf64, extents
from pending_fire_history import lookup
from pending_state_history import check_platform, check_producer
from team_balance_history import load, FILE, PICK
from queue_publication import disassembler
from roster_history import LOCS, entries
from roster_arm import captures
from opening_action_layout import check_bindings, field, symbols
from itch_reference import require

TEAM_POS = [
    (63, 22),
    (89, 41),
    (91, 26),
    (96, 41),
    (98, 30),
    (103, 26),
    (107, 37),
    (127, 37),
    (129, 30),
    (139, 18),
]
OLD_POS = [
    (112, 14),
    (136, 41),
    (139, 14),
    (148, 41),
    (151, 18),
    (158, 26),
    (163, 37),
    (166, 18),
    (177, 13),
    (184, 47),
]
OLD_EXTRA = [99, 106, 107, 108, 137]
REMAINING = [119, 120, 195, 197, 198, 199]


def normalize(img, pc, n):
    raw = bytearray(img.vm.mem_read(pc, n))
    code = list(disassembler(img).disasm(bytes(raw), pc))
    require(
        code[-1].address + code[-1].size == pc + n, ("end", img.tag, code[-1].mnemonic)
    )
    fields = []
    for i in code:
        if i.mnemonic == "call" and i.operands[0].type == cs.CS_OP_IMM:
            target = i.operands[0].imm
            k, w = i.imm_offset, i.imm_size
        elif any(
            o.type == cs.CS_OP_MEM and o.mem.base == cs.x86.X86_REG_RIP
            for o in i.operands
        ):
            target = i.address + i.size + i.disp
            k, w = i.disp_offset, i.disp_size
        else:
            continue
        require(not pc <= target < pc + n and w == 4, (hex(i.address), target))
        off = i.address - pc + k
        fields.append(off)
        raw[off : off + w] = bytes(w)
    return bytes(raw), fields


def desktop(img, root):
    win = img.win
    profile = "win96" if win else "linux96"
    ref = lookup(img, PICK) if win else 0x3C1B40
    n = extents(img)[ref]
    raw, holes = normalize(img, ref, n)
    require(
        n == (412 if win else 426) and len(holes) == 12, "reference extent or offsets"
    )
    print(img.tag, hex(ref), n, holes, sha256(raw).hexdigest())
    for variant in (
        ["baseline", "candidate"]
        if win
        else ["baseline", "candidate", "pairs", "conditional", "unsigned", "size"]
    ):
        path = root / profile / (variant + (".dll" if win else ".so"))
        obj = load(path)
        check_platform(obj, profile, path)
        check_producer(profile, path.read_bytes())
        address = lookup(obj, PICK)
        product, fields = normalize(obj, address, extents(obj, path)[address])
        diff = [i for i, (x, y) in enumerate(zip(raw, product)) if x != y]
        if (variant == "baseline" and win) or variant == "size":
            require(
                len(product) == (414 if win else 420) and holes != fields,
                "different extent",
            )
        else:
            expected = {"baseline": [155, 162, 224], "unsigned": [224]}.get(variant, [])
            require(
                len(product) == n and holes == fields and diff == expected,
                (variant, diff),
            )
        print(
            profile,
            variant,
            len(product),
            diff if len(product) == n else "different size",
        )


def check_address(i, addr, u, elf, slot, names, original, old):
    if i == 32:
        require(addr == slot, "new player ID")
    elif i == 78:
        require(
            any(
                s["value"] == addr and s["name"].endswith("GLOBAL_PANIC_COUNT")
                for s in elf.symtab()
            ),
            "panic count",
        )
    elif i in (231, 261):
        require(
            bytes(u.mem_read(addr, 43))
            == b"called `Result::unwrap()` on an `Err` value",
            "unwrap",
        )
    elif i in (233, 263):
        drop, n, align, fmt = unpack("<QQQQ", u.mem_read(addr, 32))
        kind = "PoisonError" if i == 233 else "TryFromIntError"
        require(
            (bool(drop), n, align) == ((True, 16, 8) if i == 233 else (False, 0, 1))
            and any(kind in s and s.endswith("::fmt") for s in names[fmt]),
            "unwrap value",
        )
    else:
        if i == 235:
            expected = (FILE.decode(), *((184, 47) if old else (107, 37)))
        elif i in (213, 265):
            expected = (
                "src/graphwar_player_manager.rs",
                *((66, 26) if i == 213 else (74, 39)),
            )
        else:
            j = (202, 205, 209, 217, 221, 244, 248, 252).index(i)
            line, col = LOCS["join"][j]
            expected = (
                "src/graphwar_game_state_manager.rs",
                line + (0 if original else 400),
                col,
            )
        require(field(u, addr) == expected, ("source", i, field(u, addr), expected))


def joined(path, old=False):
    img, pc, ops, names = captures(path, entries)["join"]
    elf = Elf64(path)
    u = img.vm
    require(locations(elf, u, FILE) == (OLD_POS if old else TEAM_POS), "team positions")
    require(len(ops) == 339, "inlined extent")
    slot, _ = symbols(path)
    raw = [bytes(op.bytes) for op in ops]
    words = [int.from_bytes(v, "little") for v in raw]
    refs = []
    calls = []
    for i, op in enumerate(ops):
        if op.mnemonic == "bl":
            target = op.operands[0].imm
            require(
                not pc <= target < pc + len(ops) * 4 and names[target], "branch target"
            )
            calls.append((i, target, names[target]))
            words[i] &= 0xFC000000
        elif op.mnemonic == "adrp":
            other = ops[i + 1]
            require(
                other.mnemonic == "add"
                and other.operands[1].reg == op.operands[0].reg
                and other.operands[2].type == cs.CS_OP_IMM
                and not other.operands[2].shift.value,
                "address pair",
            )
            addr = op.operands[1].imm + other.operands[2].imm
            check_address(i, addr, u, elf, slot, names, path == AND, old)
            refs.append(i)
            words[i] &= 0x9F00001F
            words[i + 1] &= ~(0xFFF << 10)
    require(len(calls) == 32 and len(refs) == 17, "ARM address fields")
    return raw, words, refs, calls


def compare_calls(original, player):
    # The team poison cleanup shares an address with two additional instantiations.
    def aliases(kind):
        return {
            "core::ptr::drop_in_place<std::sync::poison::PoisonError<std::sync::poison::mutex::MutexGuard<gw2_rebuild::"
            + s
            + ">>>"
            for s in kind
        }

    common = aliases(
        (
            "graphwar_life_manager::GraphwarLifeData",
            "graphwar_team_manager::GraphwarTeamData",
            "graphwar_turn_manager::GraphwarTurnData",
        )
    )
    more = aliases(
        ("graphwar_plane_pos_manager::GraphwarPlanePosData", "bot_workers::Workers")
    )
    require(
        [names for i, _, names in original if i == 308] == [common], "original aliases"
    )
    require(
        [names for i, _, names in player if i == 308] == [common | more],
        "player aliases",
    )
    return check_bindings(
        original, [(i, p, common if i == 308 else n) for i, p, n in player]
    )


def android(root):
    raw, words, refs, calls = joined(AND)
    for label in ("oldgrouped", "plain7", "grouped"):
        current, observed, positions, targets = joined(
            root / (label + ".so"), label == "oldgrouped"
        )
        differences = [
            i for i, (a, b) in enumerate(zip(words, observed, strict=True)) if a != b
        ]
        expected = sorted(REMAINING + (OLD_EXTRA if label == "oldgrouped" else []))
        require(differences == expected and refs == positions, (label, differences))
        bindings = compare_calls(calls, targets)
        print(
            label,
            "raw equal",
            sum(a == b for a, b in zip(raw, current, strict=True)),
            "bindings",
            bindings,
            "remaining",
            differences,
        )


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--players", required=True, type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    android(args.players / "arm96")
    platforms = []
    for img in images():
        if img.tag in ("w60", "l60"):
            desktop(img, args.players)
            platforms.append(img.tag)
    require(sorted(platforms) == ["l60", "w60"], "platforms")

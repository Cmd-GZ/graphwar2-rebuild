"""Compare avatar texture arguments in five original slices and unstripped Linux players.

Read only the named avatar calls of the fixed 2.0.60 releases. A matching
argument is not a proof of a unique Rust type or a complete dynamic trace.
"""

from hashlib import sha256
import argparse
import re
from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM, CS_ARCH_X86, CS_MODE_64
from desktop_history import RUST, releases, release_path
from macos_symbols import images as apple
from naming_android import AND_SO_REL, Elf64, rela_entries
from turn_init_android_player import symbols
from win_names import PE
from itch_reference import require

METHODS = ("load_items", "skin_button_pressed", "update_buttons_background")
ROOT = "graphwar_root_node::GraphwarRootNode as godot_core::gen::classes::node::re_export::INode>::ready"
GRID = "graphwar_player_screen_control::GraphwarPlayerScreenControl"
BASE = (0x3A2E10, 0x4F57D0, 0x4F7940, 0x4F8050)


def packages():
    rows = releases()

    def desk(tag):
        row = rows[tag]
        path = release_path(row, RUST)
        require(
            sha256(path.read_bytes()).hexdigest() == row["rust_sha256"], (tag, path)
        )
        return path

    linux = Elf64(desk("l60"))
    sizes = dict(zip(BASE, (0x26D0, 0x1FA0, 0x270, 0x2E0)))
    yield "linux", False, BASE, lambda a: linux.read(a, sizes[a])
    pe = PE(desk("w60"))
    spans = {pe.image_base + i: j - i for i, j in pe.pdata_funcs()}
    win = (0x1801C3690, 0x180039BD0, 0x18003BE00, 0x18003C540)
    yield "windows", False, win, lambda a: pe.read(a, spans[a])
    for arch, m in apple(desk("m60")).items():
        addrs = [
            m.one(f"<graphwarrust::{ROOT}"),
            *(m.one(f"<graphwarrust::{GRID}>::{f}") for f in METHODS),
        ]
        if arch == "arm64":
            require(
                m.one(
                    "<graphwarrust::graphwar_texture_loader::GraphwarTextureLoader>::get_skin_texture"
                )
                == 0x73C38,
                "Mac getter",
            )
        yield "mac_" + arch, arch == "arm64", addrs, m.span
    elf = Elf64(AND_SO_REL)
    require(
        sha256(elf.data).hexdigest()
        == "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df",
        "Android reference",
    )
    names = {
        s: (pc, n) for pc, entries in symbols(AND_SO_REL).items() for s, n in entries
    }
    methods = [
        f"<graphwarrust::{ROOT}",
        *(f"graphwarrust::{GRID}::{f}" for f in METHODS),
    ]
    require(
        names[
            "graphwarrust::graphwar_texture_loader::GraphwarTextureLoader::get_skin_texture"
        ][0]
        == 0x40C1CC,
        "Android getter",
    )
    sizes = dict(names[k] for k in methods)
    yield "android", True, list(sizes), lambda a: elf.read(a, sizes[a])


def bodies(arm, entries, span):
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    return [list(md.disasm_lite(span(a), a)) for a in entries]


def sites(code, addr):
    return [
        i
        for i, (_, _, op, raw) in enumerate(code)
        if op in ("call", "bl") and raw.lstrip("#") == hex(addr)
    ]


def one(rows, op, args):
    hits = [i for i, (_, _, m, s) in enumerate(rows) if (m, s) == (op, args)]
    require(len(hits) == 1, (op, args, hits))
    return hits[0]


def cell(rows, op, pattern):
    [groups] = [
        m.groups() for _, _, i, s in rows if i == op and (m := re.fullmatch(pattern, s))
    ]
    return groups[0]


def caller(rows, arm, arg, wrapped=False):
    # Enclosing Rc allocation, borrowed value, then guard release.
    if arm:
        reg = cell(rows[:10], "add", rf"{arg}, (x\d+), #0x18")
        k = one(rows[:10], "str", f"x8, [{reg}, #0x10]")
        one(rows[:k], "add", "x8, x8, #1")
        one(rows[11:15], "ldr", f"x8, [{reg}, #0x10]")
        one(rows[11:15], "sub", "x8, x8, #1")
        one(rows[11:15], "str", f"x8, [{reg}, #0x10]")
        i = one(rows[:10], "add", f"{arg}, {reg}, #0x18")
    else:
        reg = cell(
            rows[:10], "lea", rf"{'rax' if wrapped else arg}, \[(r\w+) \+ 0x18\]"
        )
        i = one(rows[:10], "lea", f"{'rax' if wrapped else arg}, [{reg} + 0x18]")
        k = one(rows[:i], "mov", f"qword ptr [{reg} + 0x10], rax")
        one(rows[:k], "inc", "rax")
        one(rows[11:12], "dec", f"qword ptr [{reg} + 0x10]")
        if wrapped:
            spill = cell(
                rows[i + 1 : i + 2], "mov", r"qword ptr (\[rsp \+ 0x\w+\]), rax"
            )
            one(rows[i + 2 : i + 3], "lea", "rsi, " + spill)
    return rows[i][0], reg


def check_update(rows, arm, arg, wrapped=False, getter=None):
    i = next(i for i, (_, _, op, _) in enumerate(rows) if op in ("bl", "call"))
    pre = rows[:i]
    if arm:
        one(pre, "mov", "x0, " + arg)
        require(
            not any(s.startswith(("x1,", "x2,", "x3,")) for *_, s in pre),
            "arm arguments",
        )
        require(rows[i][3] == "#" + hex(getter), "getter")
    else:
        if wrapped:
            reg = cell(pre, "mov", r"(r\w+), qword ptr \[rsi\]")
            k = one(pre, "test", reg + ", " + reg)
            require(pre[k + 1][2] == "je", "empty host branch")
            one(pre, "mov", "rsi, rdx")
            one(pre, "mov", "rdx, rcx")
        else:
            reg = arg
            names = ("rdx,", "r8,", "r9,") if arg == "r9" else ("rsi,", "rdx,", "rcx,")
            require(
                not any(s.startswith(names) for *_, s in pre), "name/loader overwritten"
            )
        one(pre, "cmp", f"qword ptr [{reg} + 0x168], 0")
        one(pre, "lea", f"{'rcx' if arg == 'r9' else 'rdi'}, [{reg} + 0x170]")
    return rows[i][0]


def originals():
    for tag, arm, addr, span in packages():
        ready, load, click, update = bodies(arm, addr, span)
        second, last = (
            ("x1", "x3")
            if arm
            else ("rdx", "r9")
            if tag == "windows"
            else ("rsi", "rcx")
        )
        pcs = []
        for seq, entry, isload, arg in (
            (ready, addr[1], True, second),
            (click, addr[3], False, last),
        ):
            [j] = sites(seq, entry)
            p, reg = caller(seq[j - 10 : j + 16], arm, arg)
            src = (
                rf"{reg}, \[x\d+, #0x16a0\]"
                if arm
                else rf"{reg}, qword ptr \[r\w+ \+ 0x16a0\]"
            )
            require(
                any(re.fullmatch(src, s) for *_, s in seq[j - 24 : j]),
                ("root slot", tag, isload),
            )
            reject(caller, seq[j - 10 : j + 16], arm, "x4" if arm else arg, not arm)
            pcs.append((hex(p), hex(seq[j][0])))
        [j] = sites(load, addr[3])
        pre = load[j - 4 : j]
        if arm:
            slot = cell(pre, "ldr", r"x3, (\[sp, #0x\w+\])")
            one(load, "str", f"x1, {slot}")
            getter = 0x40C1CC if tag == "android" else 0x73C38
            [t] = sites(load, getter)
            one(load[t - 6 : t], "ldr", f"x0, {slot}")
        else:
            slot = cell(pre, "mov", rf"{last}, (qword ptr \[r\w+ [+-] 0x\w+\])")
            save = "rdi" if tag == "windows" else second
            if save != second:
                one(load[:22], "mov", "rdi, rdx")
            one(load, "mov", slot + ", " + save)
            getter = None
        call = check_update(update, arm, last, getter=getter)
        reject(check_update, update, arm, "x1" if arm else last, not arm, getter)
        print(
            tag,
            second,
            last,
            *pcs,
            "load->update",
            hex(load[j][0]),
            "update->lookup",
            hex(call),
        )


def elf_calls(code, addr, rel):
    for i, (pc, n, op, args) in enumerate(code):
        if op != "call":
            continue
        displacement = re.fullmatch(r"qword ptr \[rip ([+-]) (0x[0-9a-f]+)\]", args)
        if args == hex(addr) or (
            displacement
            and rel.get(pc + n + int("".join(displacement.groups()), 0)) == addr
        ):
            yield i


def reject(f, *args):
    try:
        f(*args)
    except ValueError:
        return
    raise ValueError("negative control accepted")


def player(lib, wrapped):
    elf = Elf64(lib)
    require(
        elf.em == 62
        and sha256(elf.data).hexdigest() != releases()["l60"]["rust_sha256"],
        "Linux player",
    )
    rows = symbols(lib)

    def unique(s):
        [hit] = [(a, n) for a, x in rows.items() for name, n in x if name == s]
        return hit

    root = unique(f"<gw2_rebuild::{ROOT}")
    defs = [unique(f"<gw2_rebuild::{GRID}>::{f}") for f in METHODS]
    sizes = dict((root, *defs))
    entries = list(sizes)
    rel = {p: v for p, k, _, v in rela_entries(elf, ".rela.dyn") if k == 8}

    def span(pc):
        return elf.read(pc, sizes[pc])

    ready, load, click, update = bodies(False, entries, span)
    helpers = [
        (a, n)
        for a, x in rows.items()
        for name, n in x
        if name.endswith("::SkinSelection>::refresh")
        and "GodotPlayerScreenHost" in name
    ]
    if helpers:
        [(helper, n)] = helpers
        [i] = elf_calls(click, helper, rel)
        sizes[helper] = n
        [click] = bodies(False, [helper], span)
    pcs = []
    for seq, addr, arg in ((ready, entries[1], "rsi"), (click, entries[3], "rcx")):
        [j] = elf_calls(seq, addr, rel)
        body = seq[j - 10 : j + 16]
        p, _ = caller(body, False, arg, wrapped)
        reject(caller, body, False, arg, not wrapped)
        pcs.append((hex(p), hex(seq[j][0])))
    [j] = elf_calls(load, entries[3], rel)
    call = check_update(update, False, "rcx", wrapped)
    reject(check_update, update, False, "rcx", not wrapped)
    print(
        lib,
        sha256(elf.data).hexdigest(),
        "host" if wrapped else "direct",
        "outlined" if helpers else "in caller",
        *pcs,
        "load->update",
        hex(load[j][0]),
        "update->lookup",
        hex(call),
        "3 negative controls",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    for role in ("host", "direct"):
        parser.add_argument("--" + role, action="append", default=[])
    args = parser.parse_args()
    if not __debug__ or not (args.host or args.direct):
        parser.error("enable assertions and supply at least one player")
    originals()
    for wrapped, libs in ((True, args.host), (False, args.direct)):
        for f in libs:
            player(f, wrapped)

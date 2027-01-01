"""Check the room-list method group, retain closures and local source order.

Use the two builds produced by directory_group_build.sh. The generic update
has different retained iterator types. Do not count them as a single ordinary
method or compare the global order of linker output.
"""

import argparse
from collections import Counter
import godot_method_groups as gm
from hashlib import sha256
from pathlib import Path
import re
import subprocess

from loc_xrefs import Elf, parse_eh_frame
from player_machine import player_image, player_elf_machines
from macos_symbols import Mach
from macos_closures import direct_calls
from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86_const import X86_REG_RIP, X86_OP_MEM, X86_OP_IMM
from itch_reference import require
import impl_batch4_sites as bs
import impl_groups as ig
from impl_godot_ordinals import ordinal, class_marks
import macos_symbols as mac
from godot_pair import FILES as ORIGINAL, GAME
from pending_state_history import check_producer

MODULE = "graphwar_lan_vbox"
OWNER = MODULE, "GraphwarLanVBox"
FILES = {b"src/graphwar_lan_vbox.rs": MODULE}

ROLES = ("linux96v0", "linux99")
linux = GAME / "libgraphwarrust.so"


def symbols(tag, image, direct, profile=None, *, hidden=False):
    is_mac = isinstance(image, bytes)
    crate = "graphwarrust" if is_mac else "gw2_rebuild"
    listing = subprocess.check_output(
        ["llvm-nm", "--defined-only", "-" if is_mac else image], input=image if is_mac else None
    ).decode()
    cls, storage = class_marks(listing, crate)[OWNER]
    entries = re.findall(r"^([\da-fA-F]+) [tdTD] _?(_R\S*17graphwar_lan_vbox\S*)$", listing, re.M)
    lines = [raw for _, raw in entries]
    decoded = subprocess.check_output(
        ["c++filt", "--format=rust"], input="\n".join(lines) + "\n", text=True
    ).splitlines()
    symbols = [
        (int(pc, 16), name, mac.normalize_path(n))
        for ((pc, name), n) in zip(entries, decoded, strict=True)
    ]
    marked = re.compile(
        r"([XM](?:s[0-9a-zA-Z]*_)?)NtCs[0-9a-zA-Z]+_"
        + str(len(crate))
        + crate
        + r"17graphwar_lan_vboxNtB[0-9a-zA-Z]*_15GraphwarLanVBox"
    )
    prefix = f"<{crate}::{MODULE}::GraphwarLanVBox"
    expected_update = (
        prefix
        + ">::update_game_list::<std::collections::hash::map::Iter<core::net::socket_addr::SocketAddr, "
        + crate
        + "::graphwar_game_info::GameInfo>>::{closure#0}::{closure#0}"
    )
    lan = profile == "linux96v0" or tag in ("m53a-x86_64", "m53b-x86_64", "m54-x86_64")
    if lan:
        # These images retained the LAN Map closure instead of the broker Iter instance.
        expected_update = (
            prefix + ">::update_game_list::<core::iter::adapters::map::Map<"
            "std::collections::hash::map::Iter<core::net::socket_addr::SocketAddr, "
            + crate
            + "::graphwar_lan_broadcaster_v6::LanGameInfoInt>, <"
            + crate
            + "::graphwar_lan_broadcaster_v6::GraphwarLanBroadcasterV6>::get_all_games::{closure#0}>>::{closure#0}::{closure#0}"
        )
    expected_proc = (
        prefix + " as godot_core::gen::classes::v_box_container::re_export::IVBoxContainer>::process"
    )
    expected_virtual = (
        prefix
        + " as godot_core::obj::traits::cap::ImplementsGodotVirtual>::__virtual_call::virtual_fn"
    )
    expected_class = prefix + " as godot_core::obj::traits::GodotClass>::class_id::CLASS_ID"
    expected_storage = prefix + ">::__registration_storage::STORAGE"
    retain_prefix = "<hashbrown::map::HashMap<core::net::socket_addr::SocketAddr, godot_core::obj::gd::Gd<godot_core::gen::classes::control::re_export::Control>, std::hash::random::RandomState>>::retain::<"
    retain_sigs = [
        prefix + ">" + "::set_room_source::{closure#0}",
        expected_proc + "::{closure#0}",
        expected_proc + "::{closure#1}",
    ]
    retain = {}

    def get(label, expected, kind, count=1):
        hits = []
        for pc, raw, name in symbols:
            if name != expected:
                continue
            m = marked.search(raw)
            require(m and m[1][0] == kind, (tag, label, raw))
            hits.append((pc, m[1]))
        require(
            len(hits) == len(set(hits)) == count and len({m for _, m in hits}) == 1,
            (tag, label, hits),
        )
        return hits[0]

    require(
        get("class", expected_class, "X")[1] == cls
        and get("storage", expected_storage, "M")[1] == storage,
        tag,
    )
    update_pc, update = get("update", expected_update, "M")
    print(tag, "LAN Map" if lan else "broker Iter", hex(update_pc))
    proc_pc, proc = get("process", expected_proc, "X")
    virtual = get("virtual", expected_virtual, "X", 2)[1]
    for pc, raw, name in symbols:
        if not name.startswith(retain_prefix):
            continue
        signature = name[len(retain_prefix) : -1]
        require(signature not in retain, (tag, signature))
        m = marked.search(raw)
        require(m, raw)
        retain[signature] = (pc, m[1])
    retained = [retain[x] for x in retain_sigs if x in retain]
    if tag == "mac-x86_64":
        require(
            update_pc == 0x137560 and [i for i, _ in retained] == [0x105EC0, 0x106070, 0x106240],
            (tag, retained),
        )
    if not tag.endswith("-arm64"):
        require(len(retain) == 3, (tag, retain))
        if direct:
            require([m for _, m in retained] == ["M", proc, proc], (tag, retained))
        else:
            require(not retained, tag)
            require(all(">::retain_rooms<" in name for name in retain), tag)
    else:
        require(not retain, "unexpected separate arm64 retain entries")
    marks = (update, storage, virtual, proc)
    diffs = tuple(ordinal(m) - ordinal(cls) for m in marks)
    if is_mac:
        require((cls, *marks) == ("Xs1_", "Msf_", "Msg_", "Xsp_", "Xsr_"), ("Mac marks", tag))
    expected = (14, 15, 24, 26) if direct else (-1, 21, 16, 18)
    if hidden:
        expected = (14, 16, 25, 27)
    require(diffs == expected, (tag, diffs, expected))
    print(
        tag,
        cls,
        *marks,
        diffs,
        f"direct retain {len(retained)}/{len(retain)}"
        if retain
        else "no matching independent retain",
    )
    return [pc for pc, _ in retained]


LOC_KEYS = "derive api join update.01 update.02 update.03 update.04 update.05 update.06 update.07 update.08 update.09 update.10 update.11 update.12 trait process.01 process.02 process.03".split()


def locations(tag, values, src=None):
    require(len(values) == len(LOC_KEYS), (tag, values))
    if src:
        lines = src.read_text().splitlines()
        names = []
        count = {}
        for i, col in values:
            s = lines[i - 1]
            require(1 <= col <= len(s), (tag, i, col, s))
            if "GodotClass" in s:
                name = "derive"
            elif "#[godot_api]" in s or "godot_api)]" in s:
                name = "trait" if "impl IVBoxContainer" in lines[i] else "api"
            else:
                fn = next(m[1] for row in lines[i - 2 :: -1] if (m := re.search(r"\bfn (\w+)", row)))
                name = {
                    "process": "process",
                    "update_game_list": "update",
                    "get_join_address": "join",
                }[fn]
                if name in ("process", "update"):
                    count[name] = count.get(name, 0) + 1
                    name += f".{count[name]:02d}"
            names.append(name)
        require(sorted(names) == sorted(LOC_KEYS), (tag, names))
    else:
        names = LOC_KEYS
    bykey = dict(zip(names, values, strict=True))
    seq = [bykey[k][0] for k in LOC_KEYS]
    inv = bs.inversions(seq)
    print(tag, "location inversions", inv, "lines", seq)
    return inv


def calls(path):
    e = Elf(path)
    rel = e.relative_relocs()
    s = e.sec(".eh_frame")
    fde = dict(parse_eh_frame(e.read(s["addr"], s["size"]), s["addr"]))
    dis = Cs(CS_ARCH_X86, CS_MODE_64)
    dis.detail = True

    def find(pc):
        for i in dis.disasm(e.read(pc, fde[pc]), pc):
            if i.mnemonic != "call":
                continue
            op = i.operands[0]
            if op.type == X86_OP_IMM:
                yield i.address, op.imm
            elif op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                addr = i.address + i.size + i.disp
                if addr in rel:
                    yield i.address, rel[addr]

    return find


def scan(tag, pcs, edges, retained):
    seen = {}
    roles = ("source", "LAN", "Broker") if retained else ("source", "Broker", "LAN")
    target = {
        "LAN": "GraphwarLanBroadcasterV6>::get_game_info",
        "Broker": "GraphwarServerBrokerHandler>::get_game_info",
    }
    ctrl = "re_export::Control>>::check_rtti"
    free = "re_export::Node>::queue_free"
    for pc, n in sorted(pcs.items()):
        if "graphwar_lan_vbox" in n and "::retain::<" in n:
            k = 1 if "process::{closure#0}" in n else 2 if "process::{closure#1}" in n else 0
            role = roles[k]
            expected = ([target[role]] if k else []) + [ctrl, ctrl, free]
            calls = list(edges(pc))
            require(
                len(calls) == len(expected)
                and all(pcs[j].endswith(x) for (_, j), x in zip(calls, expected)),
                (tag, pc, n),
            )
            require(role not in seen, (tag, role))
            seen[role] = pc
            if tag == "mac" and k:
                require(calls[0] == [(0x106148, 0x50A20), (0x106318, 0x35810)][k - 1], calls[0])
            if retained:
                require(retained[k] == pc, (tag, "owner order", pc, k))
            print(tag, role, hex(pc))
            print([(hex(i), hex(j), pcs.get(j, "")[-60:]) for i, j in edges(pc)])
    require(len(seen) == 3, (tag, seen))
    seen_callers = set()
    for pc, n in sorted(pcs.items()):
        if (
            "graphwar_lobby_control" in n
            and (n.endswith("::show_global_button") or n.endswith("::show_local_button"))
        ) or ("graphwar_lan_vbox" in n and n.endswith("IVBoxContainer>::process")):
            method = n.split("::")[-1]
            require(method not in seen_callers, ("duplicate caller", method))
            seen_callers.add(method)
            want = {seen["LAN"], seen["Broker"]} if n.endswith("::process") else {seen["source"]}
            reached = [j for _, j in edges(pc) if j in seen.values()]
            require(len(reached) == len(want) and set(reached) == want, (tag, n, reached, want))
            print(
                tag,
                hex(pc),
                n[-65:],
                [(hex(i), hex(j)) for i, j in edges(pc) if "retain::<" in pcs.get(j, "")],
            )
    require(
        seen_callers == {"show_global_button", "show_local_button", "process"}, (tag, seen_callers)
    )


def references():
    require(sha256(linux.read_bytes()).hexdigest() == ORIGINAL[linux.name], "Linux digest")
    require((0x3C30C1, 0x3C2530) in calls(linux)(0x3C2BC0), "positive GOT call")
    orig = bs.elf_locations(linux, FILES)[MODULE]
    require(
        orig
        == [
            (30, 10),
            (54, 1),
            (59, 40),
            (90, 140),
            (110, 136),
            (113, 124),
            (116, 135),
            (122, 135),
            (123, 56),
            (127, 143),
            (128, 60),
            (132, 135),
            (133, 56),
            (137, 135),
            (138, 56),
            (145, 1),
            (167, 141),
            (172, 137),
            (174, 62),
        ],
        "Linux positions",
    )
    from v2_task_d12_calls import LinuxElf

    e = LinuxElf(linux)
    for pc, expected in [
        (0x4E9380, [orig[0]]),
        (0x4E9590, [orig[1]]),
        (0x4E8F80, [orig[15]]),
        (0x4F01C0, [orig[2]]),
        (0x500070, [orig[2]]),
        (0x4F90B0, orig[3:15] + orig[16:]),
    ]:
        actual = sorted(
            (line, col)
            for file, line, col in e.fn_locations(pc)
            if file == "src/graphwar_lan_vbox.rs"
        )
        require(actual == expected, (hex(pc), actual))
    locations("Linux-2.0.60", orig)
    for arch, blob in mac.slices().items():
        img = bs.Image("m60", arch, bs.machine(arch == "arm64"), {}, 0, None, 0, "")
        bs.load_segments(img.vm, blob)
        pos = sorted((i, j) for _, i, j, _ in bs.location_rows(img, FILES))
        require(pos == orig, ("mac locations", arch))
        locations("mac-" + arch, pos)
        retained = symbols("mac-" + arch, blob, True)
        if arch == "x86_64":
            mach = Mach(arch, blob, extra_crates=(b"godot",))
            pcs = {pc: name for name, addrs in mach.names.items() for pc in addrs}
            scan("mac", pcs, lambda pc: direct_calls(mach, pc), retained)


def history():
    table = ig.releases()
    for label in ig.TAGS:
        if label == "m60":
            continue
        row = table[label]
        data = ig.release_path(row, ig.RUST).read_bytes()
        require(sha256(data).hexdigest() == row["rust_sha256"], ("history digest", label))
        slices = ig.mac_inputs(data, label)
        require(set(slices) == set(ig.ARCHS), ("historical architectures", label))
        for arch, blob in slices.items():
            symbols(label + "-" + arch, blob, True)


def unchanged_methods(ref, paths):
    """Check the separate, strict direct-method sample without adding closures to it."""
    for profile, pair in paths.items():
        images = [gm.player(path, profile) for path in pair]
        before, after = [dict((k, v[0]) for k, v in image[0].items()) for image in images]
        require(before == after, (profile, "direct method change"))
        common = ref[0].keys() & before.keys()
        typed = {key for key in common if key[:2] in ref[1]}
        diff = {key for key in common if ref[0][key][0] != before[key]}
        require(len(common) == (345 if profile == "linux96v0" else 346), (profile, len(common)))
        require(len(typed) == 42 and diff <= typed, (profile, len(typed), diff - typed))
        require(Counter(key[0] for key in diff) == gm.RESIDUAL, (profile, diff))
        for img in images:
            require(img[1].keys() == ref[1].keys(), (profile, "class inventory"))
            require(all(gm.offset(k, img) == gm.offset(k, ref) for k in typed), profile)
        print(
            profile,
            "direct common",
            len(common),
            "raw differences",
            len(diff),
            "class-relative aligned",
            len(typed),
        )


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--check", required=True, action="store_true")
    cli.add_argument("--history", action="store_true", help="check five other Mac releases")
    cli.add_argument(
        "--hidden", action="store_true", help="also require both hidden accessor controls"
    )
    cli.add_argument("--before", type=Path, required=True, help="baseline src directory")
    cli.add_argument("--after", type=Path, required=True, help="candidate src directory")
    for profile in ROLES:
        cli.add_argument("--" + profile, type=Path, required=True)
    args = cli.parse_args()
    references()
    if args.history:
        history()
    paths = {
        r: [getattr(args, r) / (stage + ".so") for stage in ("baseline", "candidate")] for r in ROLES
    }
    controls = [getattr(args, r) / "hidden.so" for r in ROLES] if args.hidden else []
    require(
        set(player_elf_machines(*paths.values(), controls).values()) == {62},
        "expected Linux x86_64 builds",
    )
    unchanged_methods(gm.reference(), paths)
    for r, path in zip(ROLES, controls):
        check_producer(r, path.read_bytes())
        symbols(r + "-hidden", path, True, r, hidden=True)
    for profile, pair in paths.items():
        for idx, path in enumerate(pair):
            label = profile + "-" + path.stem
            check_producer(profile, path.read_bytes())
            retained = symbols(label, path, bool(idx), profile)
            _, syms = player_image(path)
            scan(label, dict(syms), calls(path), retained)
            src = (args.before, args.after)[idx] / "graphwar_lan_vbox.rs"
            inv = locations(label, bs.elf_locations(path, FILES)[MODULE], src)
            require(inv == (69, 0)[idx], (label, "line order", inv))


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Compare backend handoffs in macOS 2.0.53a to 2.0.60 against three other targets.

Match the producer, source locations, nearby symbols and four local Rc reload
patterns. The linked images do not expose the input CGU map or IR attributes.
"""

from argparse import ArgumentParser
from collections import defaultdict
import hashlib
import re
from pathlib import Path

import capstone as cs
from addr_probe import Ctx
from desktop_history import RUST, release_path, releases
from desktop_history_vm import Image, location_rows
from desktop_methods import apple, mac_inputs
from itch_reference import expected, fingerprint, require
from linux_history_names import demangle
from macos_machine import load_segments
from naming_android import Elf64
from parser_boundaries import ANDROID, machine
from win_names import PE

MAC_TAGS = ("m53a", "m53b", "m54", "m56", "m57", "m60")
BACKEND_LOCS = [
    (79, 51),
    (86, 55),
    (87, 52),
    (88, 67),
    (90, 58),
    (92, 58),
    (93, 58),
    (173, 37),
    (173, 99),
    (344, 28),
    (350, 70),
    (359, 49),
]
BROKER_LOCS = [
    (60, 55),
    (90, 52),
    (98, 105),
    (106, 56),
    (129, 22),
]
BACKEND_PROC = "<graphwarrust::graphwar_backend::GraphwarBackend>::process"
BROKER_PROC = "<graphwarrust::graphwar_server_broker_handler::GraphwarServerBrokerHandler>::process"
BROKER_CLIENT_PROC = "<graphwarrust::server_broker_request_connection::ServerBrokerRequestConnectionClient>::process"
LAN_PROC = "<graphwarrust::graphwar_lan_broadcaster_v6::GraphwarLanBroadcasterV6>::process"
SETUP_LVL = "<graphwarrust::graphwar_backend::GraphwarBackend>::setup_level"
GS_SETUP_LVL = "<graphwarrust::graphwar_game_server::GraphwarGameServer>::setup_level"
GS_PORT = "<graphwarrust::graphwar_game_server::GraphwarGameServer>::get_server_port"
NEW_57_SYM = "<graphwarrust::graphwar_backend::GraphwarBackend>::get_next_clip_checkpoint"


def load_mac_slice(row, tag, arch):
    data = release_path(row, RUST).read_bytes()
    require(hashlib.sha256(data).hexdigest() == row["rust_sha256"], (tag, "sha256"))
    blob = mac_inputs(data, tag)[arch]
    (producer,) = set(re.findall(rb"rustc[/\\]([0-9a-f]{40})[/\\]", blob))
    syms = apple(blob, False)
    dems = list(demangle(syms))
    by_addr = defaultdict(list)
    by_name = defaultdict(list)
    for (_, _, _, raw_n), s in zip(syms, dems):
        by_addr[s.addr].append(s.name)
        by_name[s.name].append(s.addr)
    saddrs = sorted(by_addr)
    return blob, producer.decode(), by_addr, by_name, saddrs


def span_of(saddrs, addr):
    i = saddrs.index(addr)
    require(i + 1 < len(saddrs), ("last symbol", hex(addr)))
    return saddrs[i + 1] - addr


def normalized_fp(blob, bp, span, arch, by_addr):
    md = (
        cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
        if arch == "arm64"
        else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    )
    md.detail = True
    insns = list(md.disasm(blob[bp : bp + span], bp))
    norm = []
    for ins in insns:
        if arch == "x86_64":
            if (
                ins.mnemonic in ("call", "jmp")
                and ins.operands
                and ins.operands[0].type == cs.x86.X86_OP_IMM
            ):
                t = ins.operands[0].imm
                if bp <= t < bp + span:
                    norm.append(f"{ins.mnemonic} +{t - bp:#x}")
                else:
                    norm.append(f"{ins.mnemonic} {by_addr.get(t, ['EXT'])[0]}")
            elif "rip" in ins.op_str:
                norm.append(f"{ins.mnemonic} RIP_REF")
            elif (
                ins.mnemonic.startswith("j")
                and ins.operands
                and ins.operands[0].type == cs.x86.X86_OP_IMM
            ):
                norm.append(f"{ins.mnemonic} +{ins.operands[0].imm - bp:#x}")
            else:
                norm.append(f"{ins.mnemonic} {ins.op_str}")
        else:
            if (
                ins.mnemonic in ("bl", "b")
                and ins.operands
                and ins.operands[0].type == cs.arm64.ARM64_OP_IMM
            ):
                t = ins.operands[0].imm
                if bp <= t < bp + span:
                    norm.append(f"{ins.mnemonic} +{t - bp:#x}")
                else:
                    norm.append(f"{ins.mnemonic} {by_addr.get(t, ['EXT'])[0]}")
            elif ins.mnemonic == "adrp":
                norm.append(f"adrp {ins.op_str.split(',')[0]}")
            elif ins.mnemonic == "add" and norm and norm[-1].startswith("adrp "):
                norm.append(f"add_page {ins.op_str.split(',')[0]}")
            elif (
                ins.mnemonic.startswith(("b.", "cb", "tb"))
                and ins.operands
                and ins.operands[-1].type == cs.arm64.ARM64_OP_IMM
            ):
                t = ins.operands[-1].imm
                ops = ins.op_str.rsplit(",", 1)[0] if "," in ins.op_str else ""
                norm.append(f"{ins.mnemonic} {ops} +{t - bp:#x}")
            else:
                norm.append(f"{ins.mnemonic} {ins.op_str}")
    fp = hashlib.sha256("\n".join(norm).encode()).hexdigest()[:16]
    return insns, fp


def classify_drop_slow_rc_access(insns, arch, drop_slow_addrs, lan_pc):
    """Check whether each of the 4 normal-path Rc::drop_slow sites reloads its Rc
    pointer from the exact stack slot passed to drop_slow, or uses a promoted
    register / separate spill slot."""
    sites = []
    for idx, ins in enumerate(insns):
        if ins.address >= lan_pc:
            break
        if arch == "x86_64":
            if (
                ins.mnemonic == "call"
                and ins.operands
                and ins.operands[0].type == cs.x86.X86_OP_IMM
                and ins.operands[0].imm in drop_slow_addrs
            ):
                # Preceding instruction is `lea rdi, [rbp - 0x..]` (or `[rsp + 0x..]`)
                lea = insns[idx - 1]
                require(lea.mnemonic == "lea" and lea.op_str.startswith("rdi, ["), (lea.mnemonic, lea.op_str))
                slot = lea.op_str.split("[", 1)[1].rstrip("]")
                # Look back up to 5 instructions for the `dec qword ptr [reg]` and see if `reg`
                # was loaded from `slot` immediately before `dec`.
                dec_idx = next(
                    k for k in range(idx - 2, max(-1, idx - 8), -1) if insns[k].mnemonic == "dec"
                )
                dec_reg = insns[dec_idx].op_str.split("[", 1)[1].rstrip("]")
                reloaded_same_slot = False
                for k in range(max(0, dec_idx - 3), dec_idx):
                    prev = insns[k]
                    if prev.mnemonic == "mov" and prev.op_str == f"{dec_reg}, qword ptr [{slot}]":
                        reloaded_same_slot = True
                sites.append((slot, dec_reg, reloaded_same_slot))
        else:
            if (
                ins.mnemonic == "bl"
                and ins.operands
                and ins.operands[0].type == cs.arm64.ARM64_OP_IMM
                and ins.operands[0].imm in drop_slow_addrs
            ):
                # Preceding instruction is `add x0, sp, #0x..`
                add_i = insns[idx - 1]
                require(add_i.mnemonic == "add" and add_i.op_str.startswith("x0, sp, #"), (add_i.mnemonic, add_i.op_str))
                off = add_i.op_str.split("#", 1)[1]
                # Look back for `ldr <cnt>, [<ptr>]` then `subs <cnt>, <cnt>, #1`
                subs_idx = next(
                    k for k in range(idx - 2, max(-1, idx - 8), -1) if insns[k].mnemonic == "subs"
                )
                cnt_reg = insns[subs_idx].op_str.split(",")[0].strip()
                ldr_cnt = insns[subs_idx - 1]
                require(
                    ldr_cnt.mnemonic == "ldr" and ldr_cnt.op_str.startswith(f"{cnt_reg}, ["),
                    (ldr_cnt.mnemonic, ldr_cnt.op_str, cnt_reg),
                )
                ptr_reg = ldr_cnt.op_str.split("[", 1)[1].rstrip("]")
                reloaded_same_slot = False
                if subs_idx >= 2:
                    prev = insns[subs_idx - 2]
                    if prev.mnemonic == "ldr" and prev.op_str == f"{ptr_reg}, [sp, #{off}]":
                        reloaded_same_slot = True
                sites.append((f"sp+#{off}", ptr_reg, reloaded_same_slot))
    require(len(sites) == 4, ("expected 4 normal-path Rc::drop_slow sites", sites))
    return sites


def check_mac_locations(tag, arch, blob):
    vm = machine(arch == "arm64")
    load_segments(vm, blob)
    img = Image(tag, arch, vm, None, 0, None, 0, "")
    rows = list(
        location_rows(
            img,
            {
                b"src/graphwar_backend.rs": "be",
                b"src/graphwar_server_broker_handler.rs": "br",
            },
        )
    )
    be = sorted({(r, c) for k, r, c, _ in rows if b"backend" in k})
    br = sorted({(r, c) for k, r, c, _ in rows if b"broker" in k})
    require(be == BACKEND_LOCS, (tag, arch, "backend locs", be))
    require(br == BROKER_LOCS, (tag, arch, "broker locs", br))


def analyze_mac(rows, *, check_locs=True):
    results = {}
    for tag in MAC_TAGS:
        row = rows[tag]
        for arch in ("x86_64", "arm64"):
            blob, prod, by_addr, by_name, saddrs = load_mac_slice(row, tag, arch)
            if check_locs:
                check_mac_locations(tag, arch, blob)
            bp = by_name[BACKEND_PROC][0]
            bspan = span_of(saddrs, bp)
            gp = by_name[BROKER_PROC][0]
            gspan = span_of(saddrs, gp)
            lp = by_name[LAN_PROC][0]
            sl = by_name[SETUP_LVL][0]
            slspan = span_of(saddrs, sl)
            port = by_name[GS_PORT][0]
            has_gs_setup = GS_SETUP_LVL in by_name
            next_sym = by_addr[saddrs[saddrs.index(bp) + 1]][0]
            ds_addrs = {
                a for nm, addrs in by_name.items() if "::drop_slow" in nm for a in addrs
            }
            insns, fp = normalized_fp(blob, bp, bspan, arch, by_addr)
            # Find lan::process and broker::process transfer instructions
            lan_calls = [
                i
                for i in insns
                if i.operands
                and (
                    (arch == "x86_64" and i.operands[0].type == cs.x86.X86_OP_IMM)
                    or (arch == "arm64" and i.operands[0].type == cs.arm64.ARM64_OP_IMM)
                )
                and i.operands[0].imm == lp
            ]
            br_calls = [
                i
                for i in insns
                if i.operands
                and (
                    (arch == "x86_64" and i.operands[0].type == cs.x86.X86_OP_IMM)
                    or (arch == "arm64" and i.operands[0].type == cs.arm64.ARM64_OP_IMM)
                )
                and i.operands[0].imm == gp
            ]
            require(len(lan_calls) == 1 and len(br_calls) == 1, (tag, arch, "lan/broker"))
            rc_sites = classify_drop_slow_rc_access(
                insns, arch, ds_addrs, lan_calls[0].address
            )
            # Check whether broker::process calls ServerBrokerRequestConnectionClient::process
            md = (
                cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
                if arch == "arm64"
                else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
            )
            md.detail = True
            br_insns = list(md.disasm(blob[gp : gp + gspan], gp))
            bc_addrs = set(by_name.get(BROKER_CLIENT_PROC, []))
            broker_calls_client = any(
                i.mnemonic in ("call", "bl")
                and i.operands
                and (
                    (arch == "x86_64" and i.operands[0].type == cs.x86.X86_OP_IMM)
                    or (arch == "arm64" and i.operands[0].type == cs.arm64.ARM64_OP_IMM)
                )
                and i.operands[0].imm in bc_addrs
                for i in br_insns
            )
            be_syms = {k for k in by_name if "graphwar_backend::" in k}
            br_syms = {k for k in by_name if "graphwar_server_broker_handler::" in k}
            results[tag, arch] = dict(
                producer=prod,
                be_addr=bp,
                be_size=bspan,
                br_addr=gp,
                br_size=gspan,
                setup_size=slspan,
                has_gs_setup=has_gs_setup,
                port_dist=abs(port - bp),
                broker_dist=abs(gp - bp),
                next_sym=next_sym,
                broker_mnem=br_calls[0].mnemonic,
                rc_sites=rc_sites,
                fp=fp,
                insns_count=len(insns),
                broker_calls_client=broker_calls_client,
                be_syms=be_syms,
                br_syms=br_syms,
            )
    return results


def verify_mac(results):
    require(set(results) == {(tag, arch) for tag in MAC_TAGS for arch in ("x86_64", "arm64")}, "Mac slice inventory")
    # Same rustc commit for m56, m57, m60 across both architectures
    for arch in ("x86_64", "arm64"):
        p56 = results["m56", arch]["producer"]
        p57 = results["m57", arch]["producer"]
        p60 = results["m60", arch]["producer"]
        require(p56 == p57 == p60 and p56.startswith("88d9e12ae178"), (arch, p56, p57, p60))
        # Exact symbol delta in graphwar_backend and graphwar_server_broker_handler between m56 and m57
        require(results["m56", arch]["be_syms"] - results["m57", arch]["be_syms"] == set(), "removed be sym")
        require(results["m57", arch]["be_syms"] - results["m56", arch]["be_syms"] == {NEW_57_SYM}, "added be sym")
        require(results["m56", arch]["br_syms"] == results["m57", arch]["br_syms"], "broker syms changed")

    normal_fps = {}
    tail_fps = {}
    for (tag, arch), r in results.items():
        tail = tag in ("m57", "m60")
        want_mnem = ("b" if arch == "arm64" else "jmp") if tail else ("bl" if arch == "arm64" else "call")
        require(r["broker_mnem"] == want_mnem, (tag, arch, r["broker_mnem"], want_mnem))
        reloads = [flag for _, _, flag in r["rc_sites"]]
        if tail:
            # No matching reload immediately before any of the four decrements.
            require(reloads == [False, False, False, False], (tag, arch, "tail Rc reload", r["rc_sites"]))
            require(r["setup_size"] == 224 and not r["has_gs_setup"], (tag, arch, "larger setup_level without separate server symbol"))
            require(r["next_sym"] == GS_PORT and r["port_dist"] < 0x1000, (tag, arch, "nearby port symbol"))
            require(r["broker_dist"] < 0x8000, (tag, arch, "nearby broker symbol"))
            require(r["broker_calls_client"], (tag, arch, "broker outlines client"))
            tail_fps.setdefault(arch, set()).add(r["fp"])
        else:
            # Every normal-call slice reloads all 4 Rc pointers from their drop_slow allocas
            require(reloads == [True, True, True, True], (tag, arch, "normal Rc reload", r["rc_sites"]))
            require(r["setup_size"] == (88 if arch == "arm64" else 80) and r["has_gs_setup"], (tag, arch, "setup_level outline"))
            require(r["next_sym"] != GS_PORT and r["port_dist"] > 0x10000, (tag, arch, "distant port symbol"))
            require(r["broker_dist"] > 0x10000, (tag, arch, "distant broker symbol"))
            require(not r["broker_calls_client"], (tag, arch, "no direct client process call"))
            normal_fps.setdefault(arch, set()).add(r["fp"])

    for arch in ("x86_64", "arm64"):
        # m53a == m53b == m54 == m56 and m57 == m60 (100% identical normalized body in each regime!)
        require(len(normal_fps[arch]) == 1, (arch, "normal fps", normal_fps[arch]))
        require(len(tail_fps[arch]) == 1, (arch, "tail fps", tail_fps[arch]))
        require(normal_fps[arch] != tail_fps[arch], (arch, "same fp"))


def verify_other_2060_tail_platforms():
    """Check the local decrement and tail-jump patterns in three pinned builds."""
    # Linux 2.0.60: 0x515dc0, tail jmp at 0x516177
    linux = Path(".reference/game/libgraphwarrust.so")
    require(fingerprint(linux.read_bytes()) == expected("linux")[linux.name], "Linux library digest")
    ctx = Ctx(str(linux))
    require(ctx.rel[0x9BAC98] == 0x3C2530, "GOT positive control")
    md64 = cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    md64.detail = True
    l_insns = list(md64.disasm(ctx.read(0x515dc0, 0x3d0), 0x515dc0))
    l_tail = [i for i in l_insns if i.address == 0x516177]
    require(len(l_tail) == 1 and l_tail[0].mnemonic == "jmp", "Linux 2.0.60 tail jmp")
    l_drops = [i for i in l_insns if 0x5160f7 <= i.address < 0x51614b and i.mnemonic == "lea" and i.op_str.startswith("rdi, [rsp + 0x")]
    require(
        [i.op_str for i in l_drops]
        == ["rdi, [rsp + 0x58]", "rdi, [rsp + 0x50]", "rdi, [rsp + 0x48]", "rdi, [rsp + 0x40]"],
        "Linux 2.0.60 drop_slow slots",
    )
    # None of those 4 slots is read in [0x5160f7..0x51614b)
    l_window = [i for i in l_insns if 0x5160f7 <= i.address < 0x51614b]
    for slot in ("rsp + 0x58", "rsp + 0x50", "rsp + 0x48", "rsp + 0x40"):
        require(
            not any(i.mnemonic == "mov" and f"[{slot}]" in i.op_str for i in l_window),
            ("Linux reloaded drop_slow slot", slot),
        )

    # Windows 2.0.60: 0x180130000, tail jmp at 0x1801303a9
    pe = PE(".reference/windows/graphwarrust-2.0.60.dll")
    require(fingerprint(pe.data) == expected("windows")["graphwarrust.dll"], "Windows library digest")
    w_insns = list(md64.disasm(pe.read(0x18013032f, 0x85), 0x18013032f))
    w_tail = [i for i in w_insns if i.address == 0x1801303a9]
    require(len(w_tail) == 1 and w_tail[0].mnemonic == "jmp", "Windows 2.0.60 tail jmp")
    w_drops = [i for i in w_insns if i.address < 0x18013037a and i.mnemonic == "lea" and i.op_str.startswith("rcx, [rsp + 0x")]
    require(
        [i.op_str for i in w_drops]
        == ["rcx, [rsp + 0x88]", "rcx, [rsp + 0x80]", "rcx, [rsp + 0x78]", "rcx, [rsp + 0x70]"],
        "Windows 2.0.60 drop_slow slots",
    )
    w_decs = [i.op_str for i in w_insns if i.address < 0x18013037a and i.mnemonic == "dec"]
    require(
        w_decs == ["qword ptr [r12]", "qword ptr [rbx]", "qword ptr [rbp]", "qword ptr [rsi]"],
        ("Windows 2.0.60 promoted dec regs", w_decs),
    )

    # Android 2.0.60: tail b at 0x408250
    ap = Path(".reference/steam/android-2.0.60/libgraphwarrust.so")
    require(hashlib.sha256(ap.read_bytes()).hexdigest() == ANDROID, "Android sha256")
    ae = Elf64(ap)
    t = ae.sec(".text")
    md_arm = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
    off = t["offset"] + (0x4081c0 - t["addr"])
    a_insns = list(md_arm.disasm(ae.data[off : off + 0x98], 0x4081c0))
    a_tail = [i for i in a_insns if i.address == 0x408250]
    require(len(a_tail) == 1 and a_tail[0].mnemonic == "b", "Android 2.0.60 tail b")
    a_ldrs = [i.op_str for i in a_insns if i.address < 0x408220 and i.mnemonic == "ldr"]
    require(
        a_ldrs == ["x8, [x23]", "x8, [x21]", "x8, [x20]", "x8, [x19]"],
        ("Android 2.0.60 promoted Rc regs", a_ldrs),
    )


def run_negative_controls(results):
    rejected = 0
    # 1. Flip a normal-call slice's Rc reload flags to promoted
    bad = {k: dict(v) for k, v in results.items()}
    bad["m56", "x86_64"]["rc_sites"] = [(s, r, False) for s, r, _ in bad["m56", "x86_64"]["rc_sites"]]
    try:
        verify_mac(bad)
    except ValueError:
        rejected += 1
    else:
        raise AssertionError("failed to reject promoted m56")

    # 2. Flip a tail-call slice's Rc reload flags to reloaded
    bad = {k: dict(v) for k, v in results.items()}
    bad["m57", "arm64"]["rc_sites"] = [(s, r, True) for s, r, _ in bad["m57", "arm64"]["rc_sites"]]
    try:
        verify_mac(bad)
    except ValueError:
        rejected += 1
    else:
        raise AssertionError("failed to reject reloaded m57")

    # 3. Tamper broker mnemonic on m56
    bad = {k: dict(v) for k, v in results.items()}
    bad["m56", "arm64"]["broker_mnem"] = "b"
    try:
        verify_mac(bad)
    except ValueError:
        rejected += 1
    else:
        raise AssertionError("failed to reject tampered m56 mnemonic")

    # 4. Tamper CGU setup_level inlining flag on m57
    bad = {k: dict(v) for k, v in results.items()}
    bad["m57", "x86_64"]["has_gs_setup"] = True
    try:
        verify_mac(bad)
    except ValueError:
        rejected += 1
    else:
        raise AssertionError("failed to reject tampered setup_level CGU signal")

    # 5. Tamper rustc producer between m56 and m57
    bad = {k: dict(v) for k, v in results.items()}
    bad["m56", "x86_64"]["producer"] = "0" * 40
    try:
        verify_mac(bad)
    except ValueError:
        rejected += 1
    else:
        raise AssertionError("failed to reject mismatched rustc")

    # 6. Tamper normalized fingerprint invariance between m53a and m56
    bad = {k: dict(v) for k, v in results.items()}
    bad["m56", "x86_64"]["fp"] = "0000000000000000"
    try:
        verify_mac(bad)
    except ValueError:
        rejected += 1
    else:
        raise AssertionError("failed to reject diverging m56 fp")

    # 7. Tamper added symbol between m56 and m57
    bad = {k: dict(v) for k, v in results.items()}
    bad["m57", "x86_64"]["be_syms"] = set(bad["m57", "x86_64"]["be_syms"]) | {"extra"}
    try:
        verify_mac(bad)
    except ValueError:
        rejected += 1
    else:
        raise AssertionError("failed to reject extra backend symbol")

    require(rejected == 7, ("expected 7 negative controls rejected", rejected))
    return rejected


def main():
    p = ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    args = p.parse_args()
    rows = releases()
    results = analyze_mac(rows, check_locs=True)
    verify_mac(results)
    verify_other_2060_tail_platforms()
    neg = run_negative_controls(results) if args.negative else 0
    print(
        f"C-37 Mac 53a..60 (12 slices) + Linux/Windows/Android 2.0.60 verified: "
        f"m53a..m56 (8 slices, call/bl, 4/4 Rc reloads from drop_slow slots) vs "
        f"m57..m60 + L/W/A 2.0.60 (7 slices, jmp/b, local Rc patterns differ, "
        f"m56==m57 rustc 88d9e12ae178, 12+5 invariant Locations); {neg} negative controls rejected"
    )


if __name__ == "__main__":
    main()

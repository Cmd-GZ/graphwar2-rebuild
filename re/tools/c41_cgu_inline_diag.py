#!/usr/bin/env python3
"""Compare selected Android and macOS arm64 paths and paired C-41 player builds.

--check inspects C-41 on both platforms and static macOS tag 44/56 windows.
Use effect_ingress.py separately for Android tag 44/56. --before and --after
compare the two sets of codegen units, IR and inline remarks for the §984
listener change. This is not a controlled change to a single IR attribute.
"""

from __future__ import annotations

import argparse
from hashlib import sha256
from pathlib import Path
import re
import subprocess
from unittest import TestCase

import capstone as cs

from itch_reference import require
from naming_android import Elf64

MD = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)

ADD_EVENT_PAT = "GraphwarEventQueue9add_event"
PUSH_BACK_PAT = "VecDeque$LT$T$C$A$GT$13push_back_mut17h58f559de7974d5f9E"
REPORT_PAT = "GraphwarGameStateManager21report_fired_function"
HANDLE_PAT = "GraphwarRemoteEventHandler26handle_server_remote_event"
SET_ENT_EFF_PAT = "GraphwarEntityEffectManager17set_entity_effect"
DROP_EVENT_PAT = "drop_in_place$LT$gw2_rebuild..graphwar_event..GraphwarEvent$GT$"


def disasm_arm64(buf: bytes, start_va: int) -> list[tuple[int, str, str]]:
    return [(i.address, i.mnemonic, i.op_str) for i in MD.disasm(buf, start_va)]


def check_android_original(ops_epilogue: list[tuple[int, str, str]], state_order: str, trace: str) -> None:
    require(state_order == "CPRLD", ("and60 set_state order", state_order))
    require(trace == "IgcXRLNbBQAeEuUdD", ("and60 tag33 trace", trace))
    # Original Android 2.0.60 reloads the Rc pointer from its drop_slow stack
    # slot [x29, #-0x70] before U. The observed ldr x8, [x9] follows U.
    mn_ops = [(m, o) for _, m, o in ops_epilogue]
    idx_u = mn_ops.index(("str", "x8, [x21, #0x10]"))
    idx_reload = mn_ops.index(("ldur", "x9, [x29, #-0x70]"))
    idx_d_load = mn_ops.index(("ldr", "x8, [x9]"))
    idx_d_store = mn_ops.index(("str", "x8, [x9]"))
    require(idx_reload < idx_u < idx_d_load < idx_d_store, ("and60 epilogue order", mn_ops))


def check_macos_arm64_original(
    syms: dict[str, list[int]],
    set_state_ops: list[tuple[int, str, str]],
    tag33_ops: list[tuple[int, str, str]],
    tag44_ops: list[tuple[int, str, str]],
    tag56_ops: list[tuple[int, str, str]],
    add_event_va: int,
) -> None:
    # Both products are marked 2.0.60. Their exact sources and flags are unknown.
    has_report = any(n.endswith("GraphwarGameStateManager>::report_fired_function") for n in syms)
    has_add_effect = any(n.endswith("GraphwarEffectManager>::add_effect") for n in syms)
    has_set_ent = any(n.endswith("GraphwarEntityEffectManager>::set_entity_effect") for n in syms)
    require(not has_report, "mac60 arm64 unexpectedly has standalone report_fired_function")
    require(not has_add_effect, "mac60 arm64 unexpectedly has standalone add_effect")
    require(not has_set_ent, "mac60 arm64 unexpectedly has standalone set_entity_effect")

    # 1. set_state publication span is CPLRD (using x20 directly, no [sp] reload)
    ss = [(m, o) for _, m, o in set_state_ops]
    cp = ss.index(("str", "q0, [x21]"))
    ln = ss.index(("str", "x8, [x21, #0x10]"))
    rel = ss.index(("str", "x8, [x20, #0x10]"))
    drop_ld = ss.index(("ldr", "x8, [x20]"))
    drop_st = ss.index(("str", "x8, [x20]"))
    require(cp < ln < rel < drop_ld < drop_st, ("mac60 set_state CPLRD", ss))

    # 2. Tag 33 inlines report_fired_function, calls standalone add_event, and
    # drops Rc<GameStateManager> via direct x21 (no drop_slow slot reload).
    t33 = [(m, o) for _, m, o in tag33_ops]
    idx_lock = t33.index(("str", "x8, [x21, #0x10]"))
    idx_len = t33.index(("ldr", "x12, [x21, #0x70]"))
    idx_add = t33.index(("bl", f"#{add_event_va:#x}"))
    idx_unlock = len(t33) - 1 - t33[::-1].index(("str", "x8, [x21, #0x10]"))
    idx_rc_ld = t33.index(("ldr", "x8, [x21]"), idx_unlock)
    idx_rc_st = t33.index(("str", "x8, [x21]"), idx_rc_ld)
    require(idx_lock < idx_len < idx_add < idx_unlock < idx_rc_ld < idx_rc_st, ("mac60 tag33", t33))

    # 3. Tag 44 inlines add_effect and loads 12345 (8/16, 24/28, 32), not Android 34125.
    t44 = [(m, o) for _, m, o in tag44_ops[:3]]
    require(
        t44 == [("ldp", "d8, d9, [x19, #8]"), ("ldp", "w20, w22, [x19, #0x18]"), ("ldrb", "w23, [x19, #0x20]")],
        ("mac60 tag44 12345", t44),
    )

    # 4. Tag 56 inlines set_entity_effect and calls standalone add_event.
    t56 = [(m, o) for _, m, o in tag56_ops]
    require(("bl", f"#{add_event_va:#x}") in t56, ("mac60 tag56 standalone add_event", t56))


def inspect_originals(negative: bool) -> None:
    from macos_symbols import Mach, slices
    from opening_player import AND
    from pending_fire_history import Report, loaded, verify
    from pending_state_history import measure

    elf = Elf64(AND)
    img = loaded(AND, True)
    sig, _ = measure(loaded(AND, True))
    rep = Report(img)
    trace = rep.run()
    fields, _ = verify(rep, "report", False, preload_drop=False)
    u_pc, d_pc = fields[15], fields[16]
    lo, hi = min(u_pc, d_pc) - 20, max(u_pc, d_pc) + 8
    and_epilogue = disasm_arm64(elf.read(lo, hi - lo), lo)
    check_android_original(and_epilogue, sig[4], trace)

    m = Mach("arm64", slices()["arm64"])
    [add_event_va] = [a for n, addrs in m.names.items() if n.endswith("GraphwarEventQueue>::add_event") for a in addrs]
    mac_ss = disasm_arm64(m.data[0x8EA28:0x8EA50], 0x8EA28)
    mac_t33 = disasm_arm64(m.data[0x93120:0x931B4], 0x93120)
    mac_t44 = disasm_arm64(m.data[0x92D48:0x92D54], 0x92D48)
    mac_t56 = disasm_arm64(m.data[0x920C8:0x9212C], 0x920C8)
    check_macos_arm64_original(m.names, mac_ss, mac_t33, mac_t44, mac_t56, add_event_va)

    neg_count = 0
    if negative:
        tc = TestCase()
        # 1. Flip Android set_state order
        with tc.assertRaises(ValueError):
            check_android_original(and_epilogue, "CPLRD", trace)
        # 2. Flip Android tag 33 trace to pre-lock hoist
        with tc.assertRaises(ValueError):
            check_android_original(and_epilogue, sig[4], "IgcLXNbBQAeEudUD")
        # 3. Replace Android drop_slow slot reload with direct x21 load
        mut_ep = [(a, "ldr", "x9, [x21]") if o == "x9, [x29, #-0x70]" else (a, mn, o) for a, mn, o in and_epilogue]
        with tc.assertRaises((ValueError, AssertionError)):
            check_android_original(mut_ep, sig[4], trace)
        # 4. Pretend macOS arm64 has standalone report_fired_function
        with tc.assertRaises(ValueError):
            check_macos_arm64_original(
                {**m.names, "<graphwarrust::graphwar_game_state_manager::GraphwarGameStateManager>::report_fired_function": [0x1]},
                mac_ss, mac_t33, mac_t44, mac_t56, add_event_va,
            )
        # 5. Swap macOS arm64 set_state L and R to CPRLD
        mut_ss = list(mac_ss)
        i_l = [i for i, (_, mn, o) in enumerate(mut_ss) if (mn, o) == ("str", "x8, [x21, #0x10]")][0]
        i_r = [i for i, (_, mn, o) in enumerate(mut_ss) if (mn, o) == ("str", "x8, [x20, #0x10]")][0]
        mut_ss[i_l], mut_ss[i_r] = mut_ss[i_r], mut_ss[i_l]
        with tc.assertRaises(ValueError):
            check_macos_arm64_original(m.names, mut_ss, mac_t33, mac_t44, mac_t56, add_event_va)
        # 6. Swap macOS arm64 tag 44 to Android 34125
        with tc.assertRaises(ValueError):
            check_macos_arm64_original(m.names, mac_ss, mac_t33, [mac_t44[1], mac_t44[0], mac_t44[2]], mac_t56, add_event_va)
        # 7. Remove macOS arm64 tag 56 standalone add_event call
        mut_t56 = [(a, "nop", "") if o == f"#{add_event_va:#x}" else (a, mn, o) for a, mn, o in mac_t56]
        with tc.assertRaises(ValueError):
            check_macos_arm64_original(m.names, mac_ss, mac_t33, mac_t44, mut_t56, add_event_va)
        neg_count = 7

    print(
        f"ORIGINALS OK: and60={sig[4]}/{trace} (reload [x29,#-0x70] before U, standalone report)"
        f" vs mac60_arm64=CPLRD/no report symbol (direct x21, tag44 reads 12345, standalone tag56 add_event {add_event_va:#x})"
        + (f"; {neg_count} negative controls rejected" if negative else "")
    )


def extract_cgu_id(path: Path) -> str:
    m = re.search(r"-cgu\.(\d+)\.rcgu\.", path.name)
    require(m is not None, ("bad cgu name", path.name))
    return m.group(1)


def read_ir(path: Path) -> list[str]:
    return subprocess.check_output(["llvm-dis", "-o", "-", str(path)], text=True, errors="replace").splitlines()


def function_ir(lines: list[str], substring: str) -> list[str]:
    starts = [i for i, line in enumerate(lines) if line.startswith("define ") and substring in line]
    require(len(starts) == 1, ("IR function", substring, starts))
    start = starts[0]
    return lines[start : lines.index("}", start) + 1]


def drop_attributes(lines: list[str], symbols: list[str]) -> list[tuple[str, bool]]:
    """Only inspect the exact drop symbols referenced by add_event."""
    groups = dict(re.findall(r"^attributes #(\d+) = \{ (.*) \}$", "\n".join(lines), re.M))
    refs = []
    for sym in symbols:
        headers = [row for row in lines if row.startswith(("declare ", "define ")) and f"@{sym}(" in row]
        require(len(headers) == 1, ("drop declaration or definition", sym))
        attrs = re.search(r"\).*? #(\d+)\b", headers[0])
        require(attrs is not None and attrs[1] in groups, ("drop attributes", sym))
        refs.append((headers[0].split()[0], "nounwind" in groups[attrs[1]].split()))
    return sorted(refs)


def collect_pair_side(folder: Path) -> dict:
    from pending_fire_history import Report, loaded, verify
    from pending_state_history import measure

    so = folder / "lib.so"
    log_path = folder / "build.log"
    require(so.is_file() and log_path.is_file(), ("missing lib.so or build.log", folder))

    # 1. Runtime traces via pending_state_history + pending_fire_history
    sig, _ = measure(loaded(so, False))
    rep = Report(loaded(so, False))
    trace = rep.run()
    route = "report" if "XRL" in trace else "preload"
    fields, _ = verify(rep, route, False, preload_drop=True)
    elf = Elf64(so)
    u_pc, d_pc = fields[15], fields[16]
    lo, hi = min(u_pc, d_pc) - 20, max(u_pc, d_pc) + 8
    epilogue = [(mn, o) for _, mn, o in disasm_arm64(elf.read(lo, hi - lo), lo)]

    # 2. CGU placement in no-opt.bc
    no_opts = sorted(folder.rglob("*.no-opt.bc"))
    require(len(no_opts) >= 2, ("missing no-opt.bc", folder))
    cgu_of: dict[str, set[str]] = {
        "add_event": set(),
        "push_back_mut": set(),
        "handle_server_remote_event": set(),
        "report_fired_function": set(),
    }
    pats = {
        "add_event": ADD_EVENT_PAT,
        "push_back_mut": PUSH_BACK_PAT,
        "handle_server_remote_event": HANDLE_PAT,
        "report_fired_function": REPORT_PAT,
    }
    for bc in no_opts:
        cgu = extract_cgu_id(bc)
        out = subprocess.check_output(["llvm-nm", "--defined-only", str(bc)], text=True, errors="replace")
        for line in out.splitlines():
            parts = line.split()
            if len(parts) < 2:
                continue
            sym = parts[-1]
            for key, pat in pats.items():
                if pat in sym and "closure" not in sym:
                    cgu_of[key].add(cgu)
    for k, vals in cgu_of.items():
        require(len(vals) == 1, ("expected single defining CGU", folder.name, k, vals))
    cgu_map = {k: next(iter(v)) for k, v in cgu_of.items()}

    # 3. add_event IR in thin-lto-input.bc and final rcgu.bc
    add_cgu = cgu_map["add_event"]
    [thin_in] = list(folder.rglob(f"*-cgu.{add_cgu}.rcgu.thin-lto-input.bc"))
    [final_bc] = list(folder.rglob(f"*-cgu.{add_cgu}.rcgu.bc"))
    thin_lines = function_ir(read_ir(thin_in), ADD_EVENT_PAT)
    module = read_ir(final_bc)
    final_lines = function_ir(module, ADD_EVENT_PAT)
    final_sig = final_lines[0]

    thin_pbm_calls = sum(1 for line in thin_lines if ("call " in line or "invoke " in line) and PUSH_BACK_PAT in line)
    drop_syms = sorted(
        set(
            re.findall(
                r'"_ZN4core3ptr63drop_in_place\$LT\$gw2_rebuild\.\.graphwar_event\.\.GraphwarEvent\$GT\$[^"]+"',
                "\n".join(final_lines),
            )
        )
    )
    final_drop_invokes = sum(1 for line in final_lines if "invoke " in line and DROP_EVENT_PAT in line)
    final_panic_cleanup = sum(1 for line in final_lines if "panic_in_cleanup" in line)

    # 4. Inline cost remarks from build.log
    remarks: dict[tuple[str, str], list[tuple[bool, int]]] = {}
    keys = {
        "add_event": ADD_EVENT_PAT,
        "push_back_mut": PUSH_BACK_PAT,
        "report_fired_function": REPORT_PAT,
        "handle_server_remote_event": HANDLE_PAT,
        "set_entity_effect": SET_ENT_EFF_PAT,
    }
    for line in log_path.read_text(errors="replace").splitlines():
        m = re.search(r"'([^']+)' (not )?inlined into '([^']+)' (with|because too costly to inline) \(cost=(-?\d+), threshold=250\)", line)
        if not m:
            continue
        callee, neg, caller, _, cost_s = m.groups()
        k1 = next((k for k, p in keys.items() if p in callee and "closure" not in callee), None)
        k2 = next((k for k, p in keys.items() if p in caller and "closure" not in caller), None)
        if k1 and k2:
            remarks.setdefault((k1, k2), []).append((neg is None, int(cost_s)))

    return {
        "sha": sha256(so.read_bytes()).hexdigest()[:12],
        "set_state": sig[4],
        "trace": trace,
        "epilogue": epilogue,
        "cgu": cgu_map,
        "thin_pbm_calls": thin_pbm_calls,
        "final_lines": len(final_lines),
        "final_sig": final_sig,
        "final_drop_syms": drop_syms,
        "drop_attributes": drop_attributes(module, drop_syms),
        "final_drop_invokes": final_drop_invokes,
        "final_panic_cleanup": final_panic_cleanup,
        "remarks": remarks,
    }


def verify_pair_records(before: dict, after: dict) -> None:
    require(before["set_state"] == "CPLRD" and after["set_state"] == "CPLRD", "set_state CPLRD")
    require(before["trace"] == "IgcXRLNbBQAeEudUD", ("before trace", before["trace"]))
    require(after["trace"] == "IgcLXNbBQAeEudUD", ("after trace", after["trace"]))

    # Both player builds hoist direct ldr x9, [x21] before U (unlike Android original's [x29, #-0x70] reload)
    for label, rec in (("before", before), ("after", after)):
        ep = rec["epilogue"]
        idx_ld = ep.index(("ldr", "x9, [x21]"))
        idx_u = ep.index(("str", "x8, [x21, #0x10]"))
        idx_d = ep.index(("str", "x9, [x21]"))
        require(idx_ld < idx_u < idx_d, (label, "direct x21 preload before U", ep))

    # CGU placement: push_back_mut co-located with add_event+dispatch in before, split in after
    require(
        before["cgu"]["push_back_mut"] == before["cgu"]["add_event"] == before["cgu"]["handle_server_remote_event"],
        ("before co-location", before["cgu"]),
    )
    require(
        before["cgu"]["report_fired_function"] != before["cgu"]["add_event"],
        ("before report separate", before["cgu"]),
    )
    require(
        after["cgu"]["push_back_mut"] != after["cgu"]["add_event"]
        and after["cgu"]["add_event"] == after["cgu"]["handle_server_remote_event"]
        and after["cgu"]["report_fired_function"] != after["cgu"]["add_event"],
        ("after split", after["cgu"]),
    )

    # Check attributes on the referenced functions, not just call vs invoke.
    require(before["drop_attributes"] == [("define", True)], ("before drop attributes", before["drop_attributes"]))
    require(after["drop_attributes"] == [("declare", False), ("define", True)], ("after drop attributes", after["drop_attributes"]))

    def event_parameter(record):
        match = re.search(r", (ptr [^,]*?) %1\)", record["final_sig"])
        require(match is not None, ("missing event argument", record["final_sig"]))
        return match[1]

    before_arg = event_parameter(before)
    after_arg = event_parameter(after)
    require(before["thin_pbm_calls"] == 0, ("before pre-ThinLTO inlined push_back_mut", before["thin_pbm_calls"]))
    require(len(before["final_drop_syms"]) == 1, ("before single drop_in_place", before["final_drop_syms"]))
    require(before["final_drop_invokes"] == 0 and before["final_panic_cleanup"] == 0, ("before nounwind cleanup", before))
    require("readonly" in before_arg and "captures(none)" in before_arg, ("before %1 attrs", before["final_sig"]))

    require(after["thin_pbm_calls"] == 1, ("after external push_back_mut pre-ThinLTO", after["thin_pbm_calls"]))
    require(len(after["final_drop_syms"]) == 2, ("after two promoted drop_in_place", after["final_drop_syms"]))
    require(after["final_drop_invokes"] == 1 and after["final_panic_cleanup"] == 1, ("after unwind cleanup kept", after))
    require("readonly" not in after_arg and "captures(address)" in after_arg, ("after %1 attrs", after["final_sig"]))

    # The log can contain remarks on multiple copies of the same function.
    br, ar = before["remarks"], after["remarks"]
    require((True, 215) in br.get(("add_event", "report_fired_function"), []), ("before add->report 215", br))
    require((False, 430) in br.get(("report_fired_function", "handle_server_remote_event"), []), ("before report->dispatch 430", br))
    require((True, 215) in br.get(("add_event", "handle_server_remote_event"), []), ("before add->dispatch 215", br))

    require((True, 155) in ar.get(("push_back_mut", "add_event"), []), ("after pbm->add 155", ar))
    require((False, 285) in ar.get(("add_event", "report_fired_function"), []), ("after add->report 285", ar))
    require((True, 225) in ar.get(("report_fired_function", "handle_server_remote_event"), []), ("after report->dispatch 225", ar))
    require((True, 160) in ar.get(("set_entity_effect", "handle_server_remote_event"), []), ("after set_ent->dispatch 160", ar))
    require(ar.get(("add_event", "handle_server_remote_event")) == [(False, 285)] * 14,
            ("after add->dispatch 285 x14", ar))


def inspect_pair(before_dir: Path, after_dir: Path, negative: bool) -> None:
    before = collect_pair_side(before_dir)
    after = collect_pair_side(after_dir)
    verify_pair_records(before, after)

    neg_count = 0
    if negative:
        tc = TestCase()
        # 1. Swapping before/after fails
        with tc.assertRaises(ValueError):
            verify_pair_records(after, before)
        # 2. Breaking CGU co-location in before fails
        b2 = {**before, "cgu": {**before["cgu"], "push_back_mut": "99"}}
        with tc.assertRaises(ValueError):
            verify_pair_records(b2, after)
        # 3. Injecting panic_in_cleanup into before fails
        with tc.assertRaises(ValueError):
            verify_pair_records({**before, "final_panic_cleanup": 1}, after)
        # 4. Dropping readonly from before %1 fails
        with tc.assertRaises(ValueError):
            verify_pair_records({**before, "final_sig": before["final_sig"].replace("readonly ", "")}, after)
        # 5. Merging after's two promoted drop_in_place symbols fails
        with tc.assertRaises(ValueError):
            verify_pair_records(before, {**after, "final_drop_syms": after["final_drop_syms"][:1]})
        # 6. Flipping before's report_fired_function cost from 430 to 225 fails
        br2 = {**before["remarks"], ("report_fired_function", "handle_server_remote_event"): [(True, 225)]}
        with tc.assertRaises(ValueError):
            verify_pair_records({**before, "remarks": br2}, after)
        neg_count = 6

    print(
        f"PAIR OK: before({before['sha']}) cgu(pbm={before['cgu']['push_back_mut']},add={before['cgu']['add_event']},rep={before['cgu']['report_fired_function']}) "
        f"drops=1/panic=0 cost(add->rep=215,rep->disp=430) -> {before['trace']}\n"
        f"         after ({after['sha']}) cgu(pbm={after['cgu']['push_back_mut']},add={after['cgu']['add_event']},rep={after['cgu']['report_fired_function']}) "
        f"drops=2/panic=1 cost(add->rep=285,rep->disp=225,add->disp=285) -> {after['trace']}"
        + (f"\n         {neg_count} pair negative controls rejected" if negative else "")
    )


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    p.add_argument("--before", type=Path, help="save-temps + remarks build dir for 2f33cbea")
    p.add_argument("--after", type=Path, help="save-temps + remarks build dir for 38209e57")
    args = p.parse_args()
    if bool(args.before) != bool(args.after):
        p.error("--before and --after must be given together")
    inspect_originals(args.negative)
    if args.before:
        inspect_pair(args.before, args.after, args.negative)


if __name__ == "__main__":
    main()

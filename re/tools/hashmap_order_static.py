"""Static binary analysis, symbol resolution, and ledger checks for HashMap order verification."""
from __future__ import annotations

import bisect
from pathlib import Path
import re
import struct
import subprocess

import capstone

from gdext_symbols import BACKEND_SUBSCRIBE, nm_functions
from godot_pair import REPO_ROOT
from id_lifetime_analysis import require


ORIG_SO = REPO_ROOT / ".reference/upstream/libgraphwarrust.so"
LEDGER = REPO_ROOT / "re/fixtures/hashmap_order_ledger.tsv"

# Original Linux 2.0.60 RandomState::new::KEYS TLS GOT slot, 7 __getit helpers,
# resubscribe entry, and GraphwarFunctionInput::force_update_cb polling entry.
ORIG_TLS_GOT = 0x9BA778
ORIG_GETIT_FNS = {0x3C7330, 0x3E6260, 0x45E360, 0x47B5B0, 0x4AF7E0, 0x500580, 0x8D6E70}
ORIG_SHARED_CALLER_FNS = {0x3D38F0, 0x522890, 0x5236E0}
ORIG_RESUB_FN = 0x514D80
ORIG_FORCE_UPDATE_CB_FN = 0x4F2200

ORIG_GDEXT_SITES = {
    "0x8d3d16", "0x8cc8e7", "0x8cc943", "0x8bdfed", "0x8be2da",
    "0x8c61b8", "0x8a1d78", "0x8bbfc2", "0x8bc07b", "0x8d3b48",
}

ORIG_FN_NAMES = {
    0x3A22F0: "GraphwarRootNode::init",
    0x3C2BC0: "GraphwarShotCalculator::calculate_shot_results",
    0x3D38F0: "GraphwarEventHandler::subscribe_to_event",
    0x3F2360: "GraphwarObstacleManager::new",
    0x420B40: "EffectDrawer::init",
    0x4500C0: "game_server_thread",
    0x454790: "GraphwarLifeManager::new",
    0x454F30: "GraphwarRankManager::new",
    0x455410: "GraphwarPlayerManager::new",
    0x455760: "GraphwarSoldierManager::new",
    0x457480: "GraphwarLanBroadcasterV6::new",
    0x4585E0: "GraphwarServerBrokerHandler::new",
    0x463790: "GraphwarTurnManager::new",
    0x465070: "GraphwarColorManager::init_team_colors",
    0x465620: "GraphwarColorManager::new",
    0x465910: "GraphwarTargetManager::new",
    0x467530: "GraphwarPathCalculator::calculate_paths",
    0x469390: "GraphwarGraphicsManager::new",
    0x477BC0: "GraphwarGameStateManager::new",
    0x478490: "GraphwarEntityEffectManager::new",
    0x478FC0: "BotData::new",
    0x47A720: "GraphwarComputerPlayerManager::new",
    0x4AD380: "GraphwarLevelManager::new",
    0x4B3FF0: "EntityDrawer::init",
    0x4B7380: "GraphwarPlane::init",
    0x4BDED0: "GraphwarPlane::clear",
    0x4BF550: "GraphwarAudioControl::init",
    0x4C6B40: "GraphwarReplayControl::init",
    0x4C9190: "GraphwarTextureLoader::new",
    0x4CF440: "GraphwarSetupControl::init",
    0x4EB2C0: "EffectDrawer::clear",
    0x4F8E80: "GraphwarLanVBox::init",
    0x515B30: "GraphwarBackend::new",
    0x517690: "GraphwarGameClient::new",
    0x519100: "GraphwarNameManager::new",
    0x519BA0: "GraphwarEffectManager::new",
    0x522710: "Rc::new_cyclic(GraphwarGraphicsManager)",
    0x522890: "Rc::new_cyclic(shared_1map)",
    0x5229D0: "Rc::new_cyclic(GraphwarServerConnectionHandler)",
    0x522B50: "Rc::new_cyclic(GraphwarGameStateManager)",
    0x522E50: "Rc::new_cyclic(GraphwarTeamManager)",
    0x523020: "Rc::new_cyclic(GraphwarObstacleManager)",
    0x523250: "Rc::new_cyclic(GraphwarPlanePosManager)",
    0x523410: "Rc::new_cyclic(GraphwarReplayControl)",
    0x5236E0: "Rc::new_cyclic(GraphwarFunctionManager)",
    0x5238C0: "Rc::new_cyclic(GraphwarAudioControl)",
    0x523DE0: "Rc::new_cyclic(GraphwarLifeManager)",
    0x524140: "Rc::new_cyclic(GraphwarColorManager)",
    0x5242F0: "Rc::new_cyclic(GraphwarTurnManager)",
}

# Rebuilt symbols that belong purely to upstream gdext internals.
GDEXT_REB_MARKERS = (
    "ClassIdCache",
    "ClassIdEntry",
    "gd::DynTraitImpl",
    "godot_ffi::opaque::Opaque",
    "gd::ClassRegistrationInfo",
    "gd::LoadedClass",
    "gd::ClassMetadata",
    "HashSet<(gd::ClassId, gd::ClassId)>",
    "StartupMessages",
    "StringCache",
    "auto_register_classes",
    "default_registration_info",
    "godot_ffi::initialize",
    "godot_ffi::init_level::InitLevel",
    "HashSet<godot_core::meta::class_id::ClassId>",
)

# Rebuilt symbols belonging exclusively to #[cfg(not(feature = "player-build"))] dev diagnostics.
DEV_DIAG_MARKERS = (
    "RootNodeDiagnostics",
    "ROOT_DIAGNOSTICS",
    "InputDiagnostics",
    "INPUT_DIAGNOSTICS",
    "SetupControlDiagnostics",
    "SETUP_DIAGNOSTICS",
    "ShowcaseDiagnostics",
    "SHOWCASE_DIAGNOSTICS",
    "ButtonDiagnostics",
    "BUTTON_DIAG",
    "EntityDiagnostics",
    "ENTITY_DIAG",
    "EffectDiagnostics",
    "EFFECT_DIAG",
    "PlaneDiagnostics",
    "PLANE_DIAG",
    "ReplayDiagEntry",
    "REPLAY_DIAG",
    "PlaneProbes",
    "PLANE_PROBES",
    "BackendDiagnostics",
    "backend_diagnostics_table",
    "AxisDiagnostics",
    "AXIS_DIAG",
    "receive_probe::",
    "<GraphwarTextureLoader>::paths",
    "<TextureCatalog>::paths",
    "_scaffold::",
)
DEV_DIAG_FIRST_FRAME_MARKERS = (
    "diag_attach_live_session",
    "diag_init_replay_session",
    "diag_clear_session",
)

TEXTURE_LOADER_ORDER = (
    "axis", "function", "turns", "time", "view",
    "bool", "bool", "String", "String", "String", "ranks", "chat",
)


def parse_elf_sections(data: bytes) -> dict[str, tuple]:
    e_shoff = struct.unpack_from("<Q", data, 40)[0]
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", data, 58)
    secs = [struct.unpack_from("<IIQQQQIIQQ", data, e_shoff + i * e_shentsize) for i in range(e_shnum)]
    shstr = secs[e_shstrndx][4]
    return {data[shstr + s[0] : data.index(b"\0", shstr + s[0])].decode(): s for s in secs}


def parse_fdes(data: bytes, eh: tuple) -> list[tuple[int, int]]:
    eh_va, eh_off, eh_sz = eh[3], eh[4], eh[5]
    fdes = []
    pos = eh_off
    end = eh_off + eh_sz
    while pos + 4 <= end:
        length = struct.unpack_from("<I", data, pos)[0]
        if length == 0:
            break
        rec_end = pos + 4 + length
        cie_ptr = struct.unpack_from("<I", data, pos + 4)[0]
        if cie_ptr != 0:
            loc_off = pos + 8
            pc_begin = eh_va + (loc_off - eh_off) + struct.unpack_from("<i", data, loc_off)[0]
            pc_range = struct.unpack_from("<I", data, loc_off + 4)[0]
            fdes.append((pc_begin, pc_begin + pc_range))
        pos = rec_end
    fdes.sort()
    return fdes


def find_orig_fde(fdes: list[tuple[int, int]], va: int) -> int:
    starts = [a for a, _ in fdes]
    i = bisect.bisect_right(starts, va) - 1
    if i >= 0 and fdes[i][0] <= va < fdes[i][1]:
        return fdes[i][0]
    return 0


def extract_orig_k0_sites(so_path: Path = ORIG_SO) -> tuple[list[dict], list[tuple[int, int]]]:
    """Statically extract all 75 RandomState::new::KEYS k0 write sites across all 54 FDEs in Linux 2.0.60."""
    data = so_path.read_bytes()
    secs = parse_elf_sections(data)
    t_va, t_off, t_sz = secs[".text"][3], secs[".text"][4], secs[".text"][5]
    text = data[t_off : t_off + t_sz]
    fdes = parse_fdes(data, secs[".eh_frame"])
    fde_starts = [a for a, _ in fdes]

    def fde_of(va: int) -> tuple[int, int]:
        i = bisect.bisect_right(fde_starts, va) - 1
        require(i >= 0 and fdes[i][0] <= va < fdes[i][1], f"No FDE for 0x{va:x}")
        return fdes[i]

    got_fdes: set[tuple[int, int]] = set()
    i = 0
    while True:
        idx = text.find(b"\x8d\x3d", i)
        if idx < 0:
            break
        if idx >= 1 and text[idx - 1] in (0x48, 0x4C) and idx + 6 <= t_sz:
            va = t_va + idx - 1
            disp = struct.unpack_from("<i", text, idx + 2)[0]
            if va + 7 + disp == ORIG_TLS_GOT:
                got_fdes.add(fde_of(va))
        i = idx + 1

    getit_callers: set[tuple[int, int]] = set()
    i = 0
    while True:
        idx = text.find(b"\xe8", i)
        if idx < 0:
            break
        if idx + 5 <= t_sz:
            va = t_va + idx
            disp = struct.unpack_from("<i", text, idx + 1)[0]
            if va + 5 + disp in ORIG_GETIT_FNS:
                getit_callers.add(fde_of(va))
        i = idx + 1

    all_fdes = sorted((got_fdes - {fde_of(g) for g in ORIG_GETIT_FNS}) | getit_callers)
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    sites: list[dict] = []
    for a, b in all_fdes:
        insns = list(md.disasm(text[a - t_va : b - t_va], a))
        found: dict[int, dict] = {}
        for k, ins in enumerate(insns):
            if ins.mnemonic == "call":
                try:
                    tgt = int(ins.op_str, 0)
                except ValueError:
                    tgt = 0
                if tgt in ORIG_GETIT_FNS:
                    for j in range(k + 1, min(len(insns), k + 15)):
                        w = insns[j]
                        if w.mnemonic == "inc" and w.op_str.startswith("qword ptr [") and "+" not in w.op_str:
                            reg = w.op_str[len("qword ptr [") : -1]
                            found[w.address] = dict(addr=w.address, reg=reg, delta=1, fn=a)
                            break
            if ins.mnemonic == "mov" and ", qword ptr [" in ins.op_str and ins.op_str.endswith("]"):
                lhs, rhs = [x.strip() for x in ins.op_str.split(",")]
                if rhs.startswith("qword ptr [") and "+" not in rhs and "-" not in rhs:
                    base = rhs[len("qword ptr [") : -1]
                    aliases = {base}
                    if k > 0 and insns[k - 1].mnemonic == "mov" and insns[k - 1].op_str.endswith(f", {base}"):
                        aliases.add(insns[k - 1].op_str.split(",")[0].strip())
                    has_hi = any(
                        insns[j].mnemonic == "mov" and insns[j].op_str.endswith(f"qword ptr [{base} + 8]")
                        for j in range(k + 1, min(len(insns), k + 6))
                    )
                    if has_hi:
                        k0_regs = {lhs}
                        leas: dict[str, int] = {}
                        for j in range(k + 1, min(len(insns), k + 20)):
                            w = insns[j]
                            if w.mnemonic == "mov" and w.op_str.endswith(f", {lhs}") and w.op_str.startswith("qword ptr [rsp"):
                                spill = w.op_str.split(",")[0].strip()
                                for j2 in range(j + 1, min(len(insns), k + 20)):
                                    w2 = insns[j2]
                                    if w2.mnemonic == "mov" and w2.op_str.endswith(f", {spill}"):
                                        k0_regs.add(w2.op_str.split(",")[0].strip())
                            if w.mnemonic == "inc" and w.op_str.strip() in k0_regs:
                                leas[w.op_str.strip()] = leas.get(w.op_str.strip(), 0) + 1
                            elif w.mnemonic == "add" and ", " in w.op_str:
                                a_dst, a_imm = [x.strip() for x in w.op_str.split(",", 1)]
                                if a_dst in k0_regs:
                                    try:
                                        leas[a_dst] = leas.get(a_dst, 0) + int(a_imm, 0)
                                    except ValueError:
                                        pass
                            elif w.mnemonic == "lea":
                                dst, expr = [x.strip() for x in w.op_str.split(",", 1)]
                                for kr in list(k0_regs):
                                    m = re.match(rf"^\[{re.escape(kr)} \+ (0x[0-9a-f]+|\d+)\]$", expr)
                                    if m:
                                        leas[dst] = int(m.group(1), 0)
                            elif w.mnemonic == "mov" and w.op_str.startswith("qword ptr [") and ", " in w.op_str:
                                dst_mem, src = [x.strip() for x in w.op_str.split(",")]
                                dst_reg = dst_mem[len("qword ptr [") : -1]
                                if dst_reg in aliases and src in leas:
                                    found[w.address] = dict(addr=w.address, reg=dst_reg, delta=leas[src], fn=a)
                                    break
        require(found, f"No k0 increment site extracted in 0x{a:06x}..0x{b:06x}")
        sites.extend(sorted(found.values(), key=lambda x: x["addr"]))
    require(len(all_fdes) == 54 and len(sites) == 75, f"Expected 54 FDEs / 75 sites, got {len(all_fdes)} / {len(sites)}")
    return sites, fdes


def resolve_rebuilt_rs_sites(
    so_path: Path,
) -> tuple[list[int], list[tuple[int, int, str]], list[dict], int]:
    """Resolve RandomState::new::{closure#0} entries (empty on release), symbols, ctor hooks, and resubscribe."""
    out = subprocess.check_output(["nm", "-C", "--defined-only", "-S", str(so_path)], text=True)
    rs_addrs: list[int] = []
    syms: list[tuple[int, int, str]] = []
    ctor_hooks: list[dict] = []
    resub_addr = 0
    for line in out.splitlines():
        parts = line.split(None, 3)
        if len(parts) < 3:
            continue
        if len(parts) == 4 and len(parts[1]) == 16:
            addr, size, stype, name = int(parts[0], 16), int(parts[1], 16), parts[2], parts[3]
        elif len(parts) >= 3 and len(parts[1]) == 1:
            addr, size, stype, name = int(parts[0], 16), 0, parts[1], " ".join(parts[2:])
        else:
            continue
        if stype.lower() == "t" and addr:
            if size:
                syms.append((addr, addr + size, name))
            if name == "<std::hash::random::RandomState>::new::{closure#0}":
                rs_addrs.append(addr)
            elif name == "<gw2_rebuild::graphwar_backend::GraphwarBackend>::resubscribe_to_events":
                resub_addr = addr
            # The first two server draws can have a one-frame fuzzy trace.
            # Observe the real constructors, without relying on their order.
            elif name == "<gw2_rebuild::graphwar_event_handler::GraphwarEventHandler>::new":
                ctor_hooks.append(dict(addr=addr, tag="EventHandler::new"))
            elif name == "<gw2_rebuild::graphwar_module_container::GraphwarModuleContainer>::new":
                ctor_hooks.append(dict(addr=addr, tag="ModuleContainer::new"))
            elif name == "<gw2_rebuild::graphwar_function_manager::GraphwarFunctionManager>::new::{closure#0}":
                ctor_hooks.append(dict(addr=addr, tag="GraphwarFunctionManager::new"))
            elif name == "<gw2_rebuild::graphwar_turn_manager::GraphwarTurnManager>::new::{closure#0}":
                ctor_hooks.append(dict(addr=addr, tag="GraphwarTurnManager::new"))
            elif name == "<gw2_rebuild::effect_drawer::EffectDrawer as godot_core::gen::classes::control::re_export::IControl>::init":
                ctor_hooks.append(dict(addr=addr, tag="EffectDrawer::init"))
            elif name == "<gw2_rebuild::graphwar_plane::GraphwarPlane>::clear_state":
                ctor_hooks.append(dict(addr=addr, tag="EffectDrawer::clear(groups)"))
            elif name == "<regex_automata::hybrid::dfa::Cache>::new":
                ctor_hooks.append(dict(addr=addr, tag="regex::DfaCache"))
            elif name.startswith("<regex_automata::util::captures::GroupInfo>::new::<") and not name.endswith("::{closure#0}"):
                ctor_hooks.append(dict(addr=addr, tag="regex::GroupInfo"))
    syms.sort()
    rs_addrs.sort()
    require(bool(resub_addr), f"No GraphwarBackend::resubscribe_to_events symbol in {so_path}")
    return rs_addrs, syms, ctor_hooks, resub_addr


def resolve_rebuilt_force_update_cb(so_path: Path) -> int:
    """Resolve GraphwarFunctionInput::force_update_cb entry (present in both debug and release builds)."""
    out = subprocess.check_output(["nm", "-C", "--defined-only", str(so_path)], text=True)
    target = "<gw2_rebuild::graphwar_function_input::GraphwarFunctionInput>::force_update_cb"
    matches = []
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[1].lower() == "t" and parts[2] == target:
            matches.append(int(parts[0], 16))
    require(len(matches) == 1, f"Expected unique {target} symbol in {so_path}, found {len(matches)}")
    return matches[0]


def _copied_base_store(insns, k, base, offset):
    """Follow an adjacent pair of loads when the first replaces the base itself."""
    if k == 0 or k + 3 >= len(insns):
        return None
    save, low, high = insns[k - 1:k + 2]
    reg = r"r(?:[abcd]x|[sd]i|[bs]p|[89]|1[0-5])"
    saved = re.fullmatch(rf"({reg}), {base}", save.op_str)
    if save.mnemonic != "mov" or not saved or saved[1] == base:
        return None
    alias = saved[1]
    off = " + 8" if offset else ""
    if low.mnemonic != "mov" or low.op_str != f"{base}, qword ptr [{base}{off}]":
        return None
    hi = re.fullmatch(rf"({reg}), qword ptr \[{alias} \+ (8|16|0x10)\]", high.op_str)
    if high.mnemonic != "mov" or not hi or int(hi[2], 0) != offset + 8 or hi[1] in (base, alias):
        return None
    # Only cross independent full-width moves, never a branch or a register clobber.
    for j in range(k + 2, min(k + 8, len(insns) - 1)):
        step = insns[j]
        dst = step.op_str.partition(", ")[0]
        if not re.fullmatch(reg, dst) or dst in (base, alias):
            return None
        if step.mnemonic in ("mov", "movabs"):
            continue
        store = insns[j + 1]
        if (step.mnemonic == "lea" and step.op_str == f"{dst}, [{base} + 1]"
                and store.mnemonic == "mov" and store.op_str == f"qword ptr [{alias}{off}], {dst}"):
            return store.address, alias
        return None
    return None


def extract_rebuilt_release_k0_sites(so_path: Path) -> tuple[list[dict], dict[int, str]]:
    """Extract all RandomState::new::KEYS k0 write sites from an optimized release libgw2_rebuild.so."""
    data = so_path.read_bytes()
    secs = parse_elf_sections(data)
    t_va, t_off, t_sz = secs[".text"][3], secs[".text"][4], secs[".text"][5]
    text = data[t_off : t_off + t_sz]
    got_va, got_off = secs[".got"][3], secs[".got"][4]
    rela_off, rela_sz = secs[".rela.dyn"][4:6]
    fdes = parse_fdes(data, secs[".eh_frame"])
    fde_starts = [a for a, _ in fdes]

    def fde_of(va: int) -> tuple[int, int] | None:
        i = bisect.bisect_right(fde_starts, va) - 1
        return fdes[i] if i >= 0 and fdes[i][0] <= va < fdes[i][1] else None

    out = subprocess.check_output(["nm", "-C", "--defined-only", "-S", str(so_path)], text=True)
    keys_dtpoff: int | None = None
    getit_fns: set[int] = set()
    fn_names: dict[int, str] = {}
    for line in out.splitlines():
        parts = line.split(None, 3)
        if len(parts) == 4 and len(parts[1]) == 16:
            addr, _size, stype, name = int(parts[0], 16), int(parts[1], 16), parts[2], parts[3]
            if stype.lower() == "t":
                fn_names[addr] = name
            if "<std::hash::random::RandomState>::new::KEYS::" in name and "__RUST_STD_INTERNAL_VAL" in name:
                keys_dtpoff = addr
            elif "<std::hash::random::RandomState>::new::KEYS::" in name and "call_once" in name:
                getit_fns.add(addr)
    require(keys_dtpoff is not None, f"Could not locate RandomState::new::KEYS TLS symbol in {so_path}")

    tls_got: int | None = None
    for off in range(rela_off, rela_off + rela_sz, 24):
        r_offset, r_info, _ = struct.unpack_from("<QQq", data, off)
        if (r_info & 0xFFFFFFFF) == 16:
            _, v1 = struct.unpack_from("<QQ", data, got_off + (r_offset - got_va))
            if v1 == keys_dtpoff:
                tls_got = r_offset
                break
    require(tls_got is not None, f"Could not locate DTPMOD64 GOT slot for dtpoff=0x{keys_dtpoff:x}")

    got_fdes: set[tuple[int, int]] = set()
    for idx in range(t_sz - 4):
        disp = struct.unpack_from("<i", text, idx)[0]
        if t_va + idx + 4 + disp == tls_got and idx >= 2 and (text[idx - 1] & 0xC7) == 0x05:
            f = fde_of(t_va + idx)
            if f:
                got_fdes.add(f)

    getit_callers: set[tuple[int, int]] = set()
    i = 0
    while True:
        idx = text.find(b"\xe8", i)
        if idx < 0:
            break
        if idx + 5 <= t_sz:
            va = t_va + idx
            if va + 5 + struct.unpack_from("<i", text, idx + 1)[0] in getit_fns:
                f = fde_of(va)
                if f:
                    getit_callers.add(f)
        i = idx + 1

    all_fdes = sorted((got_fdes - {f for g in getit_fns if (f := fde_of(g))}) | getit_callers)
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    sites: list[dict] = []
    for a, b in all_fdes:
        insns = list(md.disasm(text[a - t_va : b - t_va], a))
        found: dict[int, dict] = {}
        for k, ins in enumerate(insns):
            if ins.mnemonic == "call":
                try:
                    tgt = int(ins.op_str, 0)
                except ValueError:
                    tgt = 0
                if tgt in getit_fns:
                    for j in range(k + 1, min(len(insns), k + 15)):
                        w = insns[j]
                        if w.mnemonic == "inc" and w.op_str.startswith("qword ptr [") and "+" not in w.op_str:
                            reg = w.op_str[len("qword ptr [") : -1]
                            found[w.address] = dict(addr=w.address, reg=reg, off=0, delta=1, fn=a)
                            break
                        if w.mnemonic == "add" and w.op_str.startswith("qword ptr [") and "+" not in w.op_str.split(",")[0]:
                            lhs_m, imm = [x.strip() for x in w.op_str.split(",", 1)]
                            reg = lhs_m[len("qword ptr [") : -1]
                            found[w.address] = dict(addr=w.address, reg=reg, off=0, delta=int(imm, 0), fn=a)
                            break
            if ins.mnemonic == "mov" and ", qword ptr [" in ins.op_str and ins.op_str.endswith("]"):
                lhs, rhs = [x.strip() for x in ins.op_str.split(",")]
                m_base = re.match(r"^qword ptr \[([a-z0-9]+)(?: \+ (0x[0-9a-f]+|\d+))?\]$", rhs)
                if m_base:
                    base = m_base.group(1)
                    off0 = int(m_base.group(2), 0) if m_base.group(2) else 0
                    if off0 not in (0, 8):
                        continue
                    if lhs == base:
                        copied = _copied_base_store(insns, k, base, off0)
                        if copied is not None:
                            addr, reg = copied
                            found[addr] = dict(addr=addr, reg=reg, off=off0, delta=1, fn=a)
                            continue
                    hi_hex = f"qword ptr [{base} + {hex(off0 + 8) if off0 + 8 >= 10 else off0 + 8}]"
                    hi_dec = f"qword ptr [{base} + {off0 + 8}]"
                    aliases = {base}
                    spill_slots: set[str] = set()
                    if k > 0 and insns[k - 1].mnemonic == "mov":
                        p_lhs, p_rhs = [x.strip() for x in insns[k - 1].op_str.split(",", 1)]
                        if p_rhs == base:
                            aliases.add(p_lhs)
                        elif p_lhs == base and p_rhs.startswith("qword ptr [rsp"):
                            spill_slots.add(p_rhs)
                    has_hi = any(
                        insns[j].mnemonic == "mov"
                        and (insns[j].op_str.endswith(hi_hex) or insns[j].op_str.endswith(hi_dec))
                        for j in range(max(0, k - 3), min(len(insns), k + 8))
                    )
                    if has_hi:
                        k0_regs = {lhs}
                        leas: dict[str, int] = {}
                        for j in range(k + 1, min(len(insns), k + 24)):
                            w = insns[j]
                            if w.mnemonic == "mov" and ", " in w.op_str:
                                w_lhs, w_rhs = [x.strip() for x in w.op_str.split(",", 1)]
                                if w_rhs in spill_slots:
                                    aliases.add(w_lhs)
                                if w_rhs in k0_regs and w_lhs.startswith("qword ptr [rsp"):
                                    for j2 in range(j + 1, min(len(insns), k + 24)):
                                        w2 = insns[j2]
                                        if w2.mnemonic == "mov" and w2.op_str.endswith(f", {w_lhs}"):
                                            k0_regs.add(w2.op_str.split(",")[0].strip())
                            if w.mnemonic == "inc" and w.op_str.strip() in k0_regs:
                                leas[w.op_str.strip()] = leas.get(w.op_str.strip(), 0) + 1
                            elif w.mnemonic == "add" and ", " in w.op_str:
                                a_dst, a_imm = [x.strip() for x in w.op_str.split(",", 1)]
                                if a_dst in k0_regs:
                                    try:
                                        leas[a_dst] = leas.get(a_dst, 0) + int(a_imm, 0)
                                    except ValueError:
                                        pass
                            elif w.mnemonic == "lea":
                                dst, expr = [x.strip() for x in w.op_str.split(",", 1)]
                                for kr in list(k0_regs):
                                    m = re.match(rf"^\[{re.escape(kr)} \+ (0x[0-9a-f]+|\d+)\]$", expr)
                                    if m:
                                        leas[dst] = int(m.group(1), 0)
                            elif w.mnemonic == "mov" and w.op_str.startswith("qword ptr [") and ", " in w.op_str:
                                dst_mem, src = [x.strip() for x in w.op_str.split(",")]
                                m_dst = re.match(r"^qword ptr \[([a-z0-9]+)(?: \+ (0x[0-9a-f]+|\d+))?\]$", dst_mem)
                                if m_dst:
                                    d_reg = m_dst.group(1)
                                    d_off = int(m_dst.group(2), 0) if m_dst.group(2) else 0
                                    if d_reg in aliases and d_off == off0 and src in leas:
                                        found[w.address] = dict(addr=w.address, reg=d_reg, off=d_off, delta=leas[src], fn=a)
                                        break
        require(found, f"No k0 increment site extracted in release FDE 0x{a:06x} ({fn_names.get(a, '?')})")
        sites.extend(sorted(found.values(), key=lambda x: x["addr"]))
    return sites, fn_names


def resolve_rebuilt_release_hooks(so_path: Path) -> dict[str, int]:
    """Resolve core lifecycle and subscription hooks directly from nm for release binaries."""
    out = subprocess.check_output(["nm", "-C", "--defined-only", str(so_path)], text=True)
    hooks: dict[str, int] = {}
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) != 3 or parts[1].lower() != "t":
            continue
        addr, name = int(parts[0], 16), parts[2]
        if name == "gw2_rebuild::graphwar_game_server::game_server_thread":
            hooks["server_thread"] = addr
        elif name == "<gw2_rebuild::graphwar_event_handler::GraphwarEventHandler>::subscribe_to_event":
            hooks["event_sub_enter"] = addr
    require("server_thread" in hooks and "event_sub_enter" in hooks, f"Missing release hooks in {so_path}: {hooks}")
    return hooks


def resolve_rebuilt_backend_subs(so_path: Path) -> list[dict]:
    """A single boxed entry or the older per-closure monomorphizations, when present."""
    out = subprocess.check_output(["nm", "-C", "--defined-only", str(so_path)], text=True)
    return [dict(addr=pc, name=name) for pc, name in nm_functions(out.splitlines())
            if name == BACKEND_SUBSCRIBE or name.startswith(BACKEND_SUBSCRIBE + "::<")]


def static_check() -> None:
    sites, all_fdes = extract_orig_k0_sites(ORIG_SO)
    fde_starts = {a for a, _ in all_fdes}
    bad_fn_names = {f"0x{a:x}": nm for a, nm in ORIG_FN_NAMES.items() if a not in fde_starts}
    require(not bad_fn_names, f"ORIG_FN_NAMES entries not in .eh_frame FDE starts: {bad_fn_names}")
    require(ORIG_RESUB_FN in fde_starts, f"ORIG_RESUB_FN 0x{ORIG_RESUB_FN:x} not in .eh_frame FDE starts")
    require(
        ORIG_FORCE_UPDATE_CB_FN in fde_starts,
        f"ORIG_FORCE_UPDATE_CB_FN 0x{ORIG_FORCE_UPDATE_CB_FN:x} not in .eh_frame FDE starts",
    )
    fdes = sorted({s["fn"] for s in sites})
    gw_fdes = [f for f in fdes if f <= 0x524518]
    third_party = [f for f in fdes if f > 0x524518]
    missing_fn_names = [f"0x{f:x}" for f in gw_fdes if f not in ORIG_FN_NAMES]
    require(not missing_fn_names, f"graphwarrust FDEs missing from ORIG_FN_NAMES: {missing_fn_names}")
    require(len(fdes) == 54 and len(sites) == 75, f"Unexpected FDE/site counts: {len(fdes)}/{len(sites)}")
    require(len(gw_fdes) == 34 and len(third_party) == 20, f"Unexpected split: {len(gw_fdes)}/{len(third_party)}")

    site_set = {f"0x{s['addr']:x}" for s in sites}
    gw_site_set = {f"0x{s['addr']:x}" for s in sites if s["fn"] <= 0x524518}
    rows = [line.split("\t") for line in LEDGER.read_text().splitlines() if line and not line.startswith("#")]
    require(rows[0] == [
        "scope", "ordinal", "orig_site", "orig_delta", "canonical_tag",
        "event_name", "phase_or_trigger", "container_kind", "multi_map_field_order", "evidence",
    ], "Unexpected ledger header")
    by_scope: dict[str, list[list[str]]] = {}
    ledger_sites: set[str] = set()
    for r in rows[1:]:
        require(len(r) == 10, f"Bad ledger row width: {r}")
        require(r[2] in site_set, f"Ledger site {r[2]} not in extracted Linux 2.0.60 sites")
        ledger_sites.add(r[2])
        by_scope.setdefault(r[0], []).append(r)
    missing_gw = sorted(gw_site_set - ledger_sites)
    require(not missing_gw, f"Ledger missing graphwarrust sites: {missing_gw}")
    require(len(by_scope.get("server_p1", [])) == 137, "Expected 137 server_p1 rows")
    require(len(by_scope.get("main_startup", [])) == 29, "Expected 29 main_startup rows")
    require(len(by_scope.get("client_room_open", [])) == 3, "Expected 3 client_room_open rows")
    require(len(by_scope.get("runtime_dynamic", [])) == 8, "Expected 8 runtime_dynamic rows")
    require(by_scope["server_p1"][0][4] == "EventHandler::new", "Server ordinal 0 must be EventHandler::new")
    require(by_scope["server_p1"][1][4] == "ModuleContainer::new", "Server ordinal 1 must be ModuleContainer::new")
    require(by_scope["client_room_open"][0][4] == "EventHandler::new", "Client ordinal 0 must be EventHandler::new")
    require(by_scope["client_room_open"][1][4] == "ModuleContainer::new", "Client ordinal 1 must be ModuleContainer::new")
    print(f"static check ok: 54 FDEs (34/34 graphwarrust covered + 20 third-party), 75 k0 sites, ledger={len(rows)-1} rows")

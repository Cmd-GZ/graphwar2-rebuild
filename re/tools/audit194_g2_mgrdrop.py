#!/usr/bin/env python3
"""Independent binary audit of Group 2's 28 Linux 2.0.60 drop-glue candidates.

Every row is verified directly from the original 2.0.60 binaries — never from
the historical `triage_248_audit.tsv` lead table:

1. Linux x86-64 (`libgraphwarrust.so`, sha256 `9a538115…`): `.eh_frame` FDE
   bounds, full `.text` direct `call`/`jmp` + RIP-`lea` + `.rela.dyn` scan
   (validated against positive GOT control `0x9bac98 -> 0x3c2530`), prologue
   niche checks, `.rodata` jump tables, field-drop targets, `RcBox` dealloc
   sizes (`16 + vtable.size`), and Unicorn `add_module` execution for the 25
   `GraphwarModuleContainer` `dyn Any` vtables (`0x958398..0x958698`).
2. Android arm64 (`libgraphwarrust.so`, sha256 `8a612e95…`): unstripped
   `.symtab` `drop_in_place<...>` symbols, ARM64 instruction & callee checks,
   and Unicorn `add_module` vtable verification.
3. macOS universal dylib (`x86_64` + `arm64` slices): Rust v0 demangled
   `drop_glue::<...>` / `<... as Drop>::drop` symbols, normalized x86-64
   instruction-trace twins, and caller-to-callee cross-checks.
4. Windows x86-64 (`graphwarrust-2.0.60.dll`): COFF `.symtab` `drop_in_place`
   symbols and ICF alias sets.

Usage:
    .reference/venv/bin/python re/tools/audit194_g2_mgrdrop.py --check
    .reference/venv/bin/python re/tools/audit194_g2_mgrdrop.py --write
"""
import argparse
import collections
import difflib
import hashlib
import os
import re
import struct
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
REPO = ROOT.parent
sys.path.insert(0, str(HERE))

TSV = ROOT / "fixtures" / "audit194_g2_mgrdrop.tsv"
FUNC_COV = ROOT / "fixtures" / "function_coverage.tsv"
GTE_TSV = ROOT / "fixtures" / "global_triage_entries.tsv"
LINUX_SHA = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
ANDROID_SHA = "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
HEADER = (
    "idx\taddr\tverdict\tproposed_cls\tproposed_sub\tconcrete_symbol\t"
    "owner_or_caller\tevidence_grade\tevidence_detail\tunresolved_reason"
)
GRADE = "观测"
G = "graphwarrust::"


def need(cond, msg):
    if not cond:
        raise SystemExit("audit194_g2_mgrdrop: " + msg)


def find_reference():
    cands = [os.environ.get("GW2_REFERENCE_DIR")]
    p = REPO
    for _ in range(8):
        cands.append(p / ".reference")
        p = p.parent
    try:
        out = subprocess.run(
            ["git", "-C", str(REPO), "rev-parse", "--git-common-dir"],
            capture_output=True, text=True, check=False,
        ).stdout.strip()
        if out:
            cands.append((REPO / out).resolve().parent / ".reference")
    except OSError:
        pass
    for c in cands:
        if c and (Path(c) / "steam" / "2026-08-28" / "libgraphwarrust.so").exists():
            return Path(c)
    raise SystemExit("cannot find .reference (set GW2_REFERENCE_DIR)")


REF = find_reference()
LINUX_SO = REF / "steam" / "2026-08-28" / "libgraphwarrust.so"
ANDROID_SO = REF / "steam" / "android-2.0.60" / "libgraphwarrust.so"
WIN_DLL = REF / "windows" / "graphwarrust-2.0.60.dll"
os.environ.setdefault("GW2_SO", str(LINUX_SO))

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM  # noqa: E402
from capstone import arm64_const as A64  # noqa: E402
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RBP, X86_REG_RIP, X86_REG_RSP  # noqa: E402

XMD = Cs(CS_ARCH_X86, CS_MODE_64)
XMD.detail = True
AMD = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
AMD.detail = True


def dg(t):
    return f"core::ptr::drop_glue::<{t}>"


def dip(t):
    return f"core::ptr::drop_in_place<{t}>"


def opt(t):
    return f"core::option::Option<{t}>"


def refcell(t):
    return f"core::cell::RefCell<{t}>"


CLIENT = G + "graphwar_game_client::GraphwarGameClient"
SERVER = G + "graphwar_game_server::GraphwarGameServer"
REPLAY = G + "graphwar_replay_player::GraphwarReplayPlayer"
LAN = G + "graphwar_lan_broadcaster_v6::GraphwarLanBroadcasterV6"
BROKER = G + "graphwar_server_broker_handler::GraphwarServerBrokerHandler"
EVENT = G + "graphwar_event::GraphwarEvent"
EINFO = G + "graphwar_game_recorder::EventInfo"
BACKEND = G + "graphwar_backend::GraphwarBackend"
EQUEUE = G + "graphwar_event_queue::GraphwarEventQueue"
EHANDLER = G + "graphwar_event_handler::GraphwarEventHandler"
SHOT = G + "graphwar_shot_calculator::GraphwarShotCalculator"
EVOL = G + "graphwar_function_evolutionator::GraphwarFunctionEvolutionator"
LVLGEN = G + "graphwar_level_generator::GraphwarLevelGenerator"
BOT = f"(u32, {G}graphwar_computer_player_manager::BotData)"
TDATA = G + "graphwar_computer_player_manager::ThreadData"
VECD = f"<alloc::collections::vec_deque::VecDeque<{EVENT}> as core::ops::drop::Drop>::drop"
INTOITER = f"<alloc::vec::into_iter::IntoIter<{EINFO}> as core::ops::drop::Drop>::drop"
CH_STR = "std::sync::mpmc::counter::Counter<std::sync::mpmc::list::Channel<alloc::string::String>>"
CH_RXTX = f"std::sync::mpmc::counter::Counter<std::sync::mpmc::list::Channel<{G}graphwar_game_server::RxTxData>>"
LAN_CLOS_BROKER = (
    "<graphwarrust::graphwar_lan_vbox::GraphwarLanVBox>::update_game_list<"
    "std::collections::hash::map::Iter<core::net::socket_addr::SocketAddr, "
    "graphwarrust::graphwar_game_info::GameInfo>>::{closure#0}::{closure#0}"
)
LAN_CLOS_MAP = (
    "<graphwarrust::graphwar_lan_vbox::GraphwarLanVBox>::update_game_list<"
    "core::iter::adapters::map::Map<std::collections::hash::map::Iter<"
    "core::net::socket_addr::SocketAddr, "
    "graphwarrust::graphwar_lan_broadcaster_v6::LanGameInfoInt>, "
    "<graphwarrust::graphwar_lan_broadcaster_v6::GraphwarLanBroadcasterV6>::"
    "get_all_games::{closure#0}>>::{closure#0}::{closure#0}"
)

VERIFIED_HELPER_LABELS = {
    0x3b7dd0: "drop_in_place<RcInner<RefCell<GraphwarBackend>>>",
    0x3e62a0: "drop_in_place<Result<GraphwarEvent, serde_json::Error>>",
    0x45ec70: "drop_in_place<RcInner<RefCell<GraphwarEventQueue>>>",
    0x47cfc0: "drop_in_place<RefCell<GraphwarComputerPlayerManager>> (vt 0x958578)",
    0x47d9f0: "drop_in_place<GraphwarFunctionEvolutionator>",
    0x484d40: "<RawTable<(u32, BotData)> as Drop>::drop",
    0x504a80: "<GraphwarEvent as Deserialize>::deserialize",
    0x5091f0: "drop_in_place<Result<GraphwarEvent, serde_json::Error>>",
    0x509760: "<alloc::collections::vec_deque::VecDeque<GraphwarEvent>>::push_back",
    0x50be00: "<VecDeque<GraphwarEvent> as Drop>::drop",
    0x520620: "drop_in_place<RefCell<GraphwarEventQueue>>",
    0x5215a0: "drop_in_place<GraphwarGameClient>",
    0x5248a0: "<Rc<RefCell<GraphwarEventQueue>>>::drop_slow",
    0x525a30: "<Rc<RefCell<GraphwarComputerPlayerManager>>>::drop_slow",
    0x525f60: "<alloc::rc::Rc<core::cell::RefCell<graphwarrust::graphwar_backend::GraphwarBackend>>>::drop_slow",
    0x5273f0: "<Rc<RefCell<GraphwarGameRecorder>>>::drop_slow",
}

SPECS = [
    dict(idx="006", addr=0x3b7550, kind="sq", claim=dg(opt(CLIENT)), sym=dip(opt(CLIENT)), fam=[dg(CLIENT)],
         niche="zero0",
         sq=(0x3b7dd0, dg("alloc::rc::RcInner<" + refcell(BACKEND) + ">"), 1,
             [dg(opt(SERVER)), dg(opt(CLIENT)), dg(opt(REPLAY)), dg(opt(LAN))],
             [0x3b76c0, 0x3b7550, 0x3b7920, 0x3b7ac0])),
    dict(idx="007", addr=0x3b7ac0, kind="sq", claim=dg(opt(LAN)), sym=dip(opt(LAN)), fam=[dg(LAN)],
         niche="lan_opt",
         sq=(0x3b7dd0, dg("alloc::rc::RcInner<" + refcell(BACKEND) + ">"), 3,
             [dg(opt(SERVER)), dg(opt(CLIENT)), dg(opt(REPLAY)), dg(opt(LAN))],
             [0x3b76c0, 0x3b7550, 0x3b7920, 0x3b7ac0])),
    dict(idx="046", addr=0x3cd220, kind="tw", claim=INTOITER, sym=INTOITER, fam=[],
         cls="na:std-mono", sub="spec-drop", stride=0x50, elem_drop=0x3c9950),
    dict(idx="049", addr=0x3e6830, kind="ev", claim=dg(EVENT), sym=dip(EVENT), jt=0x1bf148),
    dict(idx="053", addr=0x400b20, kind="ch", sym=f"{dip(CH_STR)} / {dip(CH_RXTX)}"),
    dict(idx="084", addr=0x45f670, kind="ev", claim=dg(EVENT), sym=dip(EVENT), jt=0x1c0910),
    dict(idx="086", addr=0x45ff50, kind="tw", claim=dg(f"alloc::vec::Vec<{EVENT}>"),
         sym=dip(f"alloc::vec::Vec<{EVENT}>"), fam=[], stride=0x48, elem_drop=0x3c9950),
    dict(idx="127", addr=0x47bb80, kind="vt", mod="GraphwarTeamManager",
         ty=G + "graphwar_team_manager::GraphwarTeamManager", vt=0x958418, tid=0x47ab50,
         add=0x469770, ctor="graphwar_team_manager.rs::GraphwarTeamManager::new",
         weak_off=0x08, rcbox=0x38, must_call=[0x5248a0, 0x43d320, 0x527e80]),
    dict(idx="132", addr=0x47c120, kind="td", sym=dip(opt(TDATA))),
    dict(idx="133", addr=0x47cab0, kind="vt", mod="GraphwarGameStateManager",
         ty=G + "graphwar_game_state_manager::GraphwarGameStateManager", vt=0x958638, tid=0x47ac00,
         add=0x46a210, ctor="graphwar_game_state_manager.rs::GraphwarGameStateManager::new",
         weak_off=0xd8, rcbox=0x140, must_call=[0x5248a0, 0x484270, 0x47b670, 0x527e80]),
    dict(idx="136", addr=0x47cdf0, kind="vt", mod="GraphwarLocalPlayerManager",
         ty=G + "graphwar_local_player_manager::GraphwarLocalPlayerManager", vt=0x958398, tid=0x47ab20,
         add=0x4694f0, ctor=None,
         weak_off=0x28, rcbox=0x58, must_call=[0x5248a0, 0x525bd0, 0x527e80]),
    dict(idx="142", addr=0x47d180, kind="vt", mod="GraphwarClientConnectionHandler",
         ty=G + "graphwar_client_connection_handler::GraphwarClientConnectionHandler", vt=0x958478, tid=0x47ac50,
         add=0x469950, ctor="graphwar_client_connection_handler.rs::GraphwarClientConnectionHandler::new",
         weak_off=0x30, rcbox=0x88, must_call=[0x43d450, 0x5248a0, 0x43d1c0, 0x47b5e0, 0x527e80]),
    dict(idx="144", addr=0x47d6a0, kind="tw", claim=dg(SHOT), sym=dip(SHOT), fam=[],
         extra=[(0x47d9f0, dg(EVOL))]),
    dict(idx="145", addr=0x47d9f0, kind="tw", claim=dg(EVOL), sym=dip(EVOL), fam=[],
         must_call=[0x43d1f0, 0x43d320, 0x43d490, 0x47d6a0]),
    dict(idx="163", addr=0x480820, kind="tw", claim=dg(BOT), sym=dip(BOT), fam=[],
         must_call=[0x404df0]),
    dict(idx="208", addr=0x4af8e0, kind="tw", claim=dg(LVLGEN), sym=dip(LVLGEN), fam=[],
         must_call=[0x5248a0]),
    dict(idx="213", addr=0x4dbfa0, kind="tw", claim=dg(f"alloc::vec::Vec<{EINFO}>"),
         sym=dip(f"alloc::vec::Vec<{EINFO}>"), fam=[], stride=0x50, elem_drop=0x3c9950),
    dict(idx="218", addr=0x501360, kind="cl",
         sym=f"{dip(LAN_CLOS_BROKER)} / {dip(LAN_CLOS_MAP)}"),
    dict(idx="222", addr=0x5093f0, kind="ev", claim=dg(EVENT), sym=dip(EVENT), jt=0x1c4d64),
    dict(idx="224", addr=0x50be00, kind="tw", claim=VECD, sym=VECD, fam=[],
         cls="na:std-mono", sub="spec-drop", stride=0x48, elem_drop=0x5093f0,
         extra=[(0x520620, dg("alloc::rc::RcInner<" + refcell(EQUEUE) + ">")),
                (0x45ec70, dg("alloc::rc::RcInner<" + refcell(EQUEUE) + ">"))]),
    dict(idx="230", addr=0x520620, kind="tw",
         claim=dg("alloc::rc::RcInner<" + refcell(EQUEUE) + ">"),
         sym=dip(refcell(EQUEUE)),
         fam=[f"<alloc::rc::Rc<{refcell(EQUEUE)}>>::drop_slow"],
         android=dip(refcell(EQUEUE)), must_call=[0x50be00, 0x3c9950]),
    dict(idx="232", addr=0x520b40, kind="tw", claim=dg(opt(BROKER)), sym=dip(opt(BROKER)),
         fam=[dg(BROKER)], niche="zero0", must_call=[0x43d4f0, 0x4856a0]),
    dict(idx="237", addr=0x5215a0, kind="tw", claim=dg(CLIENT), sym=dip(CLIENT),
         fam=[dg(opt(CLIENT))], niche="plain_rc0", must_call=[0x5248a0, 0x484a80, 0x525410, 0x521820]),
    dict(idx="238", addr=0x521700, kind="tw", claim=dg(SERVER), sym=dip(SERVER),
         fam=[dg(opt(SERVER))], niche="server_plain",
         must_call=[0x520500, 0x402820, 0x403550, 0x43d6b0, 0x43d1c0, 0x403bc0]),
    dict(idx="239", addr=0x521820, kind="tw", claim=dg(EHANDLER), sym=dip(EHANDLER),
         fam=[], must_call=[0x5248a0, 0x484a80, 0x485990]),
    dict(idx="240", addr=0x521930, kind="tw", claim=dg(REPLAY), sym=dip(REPLAY),
         fam=[dg(opt(REPLAY))], niche="replay_plain", stride=0x50, elem_drop=0x3c9950),
    dict(idx="241", addr=0x521b50, kind="tw", claim=dg(LAN), sym=dip(LAN),
         fam=[dg(opt(LAN))], niche="lan_plain"),
    dict(idx="242", addr=0x521ca0, kind="tw", claim=dg(f"alloc::vec::Vec<{EINFO}>"),
         sym=dip(f"alloc::vec::Vec<{EINFO}>"), fam=[], stride=0x50, elem_drop=0x3c9950),
]
ADDRS = [s["addr"] for s in SPECS]
need(len(SPECS) == 28 and len(set(ADDRS)) == 28, "need exact 28 distinct rows")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def squash(s):
    return s.replace(" ", "")


def decode(code, base, pad):
    res = []
    for ins in XMD.disasm(code, base):
        if pad and ins.mnemonic == "int3":
            break
        res.append(ins)
    return res


def trace(code, base, pad=False):
    ins_l = decode(code, base, pad)
    lo, hi = base, base + sum(i.size for i in ins_l)
    out = []
    for ins in ins_l:
        m = ins.mnemonic
        if m in ("call", "jmp"):
            op = ins.operands[0] if ins.operands else None
            if m == "jmp" and op is not None and op.type == X86_OP_IMM and lo <= (op.imm & (2 ** 64 - 1)) < hi:
                continue
            if m == "jmp" and op is not None and op.type != X86_OP_IMM and not (
                    op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP):
                continue
            out.append("C")
            continue
        if m in ("push", "pop", "ret", "nop", "int3", "ud2", "endbr64") or m.startswith("j"):
            continue
        memd = imm = None
        for op in ins.operands:
            if op.type == X86_OP_MEM:
                memd = "S" if op.mem.base in (X86_REG_RSP, X86_REG_RBP, X86_REG_RIP) else op.mem.disp
            elif op.type == X86_OP_IMM:
                imm = op.imm
        if memd == "S":
            continue
        if m == "test" or (m == "cmp" and imm is None and memd is None):
            out.append("T")
            continue
        if memd is None and imm is None:
            continue
        if m in ("add", "sub") and imm is not None and memd is None and ins.reg_name(ins.operands[0].reg) == "rsp":
            continue
        lock = "L" if (ins.prefix and ins.prefix[0] == 0xF0) else ""
        if memd is not None:
            k = "RMW" + m + lock if (m in ("dec", "inc", "sub", "add") or "dec" in m) else "M"
            out.append((k, memd, imm if m in ("dec", "inc", "sub", "add", "cmp") else None))
        else:
            out.append(("I", imm))
    return out


def lin_callees(code, base, pad=False):
    ins_l = decode(code, base, pad)
    lo, hi = base, base + sum(i.size for i in ins_l)
    res = []
    for ins in ins_l:
        if ins.mnemonic in ("call", "jmp") and ins.operands and ins.operands[0].type == X86_OP_IMM:
            t = ins.operands[0].imm & (2 ** 64 - 1)
            if not lo <= t < hi:
                res.append((ins.address, t))
    return res


class Android:
    def __init__(self, path):
        self.data = Path(path).read_bytes()
        need(hashlib.sha256(self.data).hexdigest() == ANDROID_SHA, "unexpected Android build")
        d = self.data
        phoff, = struct.unpack_from("<Q", d, 0x20)
        phnum, = struct.unpack_from("<H", d, 0x38)
        self.loads = []
        self.exec_ranges = []
        for i in range(phnum):
            t, fl, off, va, _, fsz, _, _ = struct.unpack_from("<IIQQQQQQ", d, phoff + 56 * i)
            if t == 1:
                self.loads.append((va, off, fsz))
                if fl & 1:
                    self.exec_ranges.append((va, va + fsz))
        shoff, = struct.unpack_from("<Q", d, 0x28)
        shentsize, shnum, shstr = struct.unpack_from("<HHH", d, 0x3A)
        secs = [struct.unpack_from("<IIQQQQIIQQ", d, shoff + i * shentsize) for i in range(shnum)]
        names = d[secs[shstr][4]:secs[shstr][4] + secs[shstr][5]]
        self.rel = {}
        for s in secs:
            if names[s[0]:names.index(b"\0", s[0])] == b".rela.dyn":
                for j in range(s[5] // 24):
                    off, info, add = struct.unpack_from("<QQq", d, s[4] + 24 * j)
                    if info & 0xFFFFFFFF == 1027:
                        self.rel[off] = add
        out = subprocess.run(
            ["nm", "-S", "-C", "--defined-only", str(path)],
            capture_output=True, text=True, check=True,
        ).stdout
        self.sym = collections.defaultdict(list)
        self.size = {}
        self.byname = collections.defaultdict(list)
        for line in out.splitlines():
            p = line.split(" ", 3)
            if len(p) == 4 and re.fullmatch(r"[0-9a-f]{16}", p[0]) and re.fullmatch(r"[0-9a-f]{16}", p[1]):
                a = int(p[0], 16)
                if not p[3].startswith("$"):
                    self.sym[a].append(p[3])
                    self.size[a] = int(p[1], 16)
                    self.byname[squash(p[3])].append(a)

    def in_exec(self, va):
        return any(lo <= va < hi for lo, hi in self.exec_ranges)

    def read(self, va, n):
        for v, o, sz in self.loads:
            if v <= va < v + sz:
                return self.data[o + va - v:o + va - v + n]
        return None

    def u64(self, va):
        return struct.unpack("<Q", self.read(va, 8))[0]

    def callees(self, a):
        n = self.size.get(a, 0)
        if not n or not self.in_exec(a):
            return []
        out = []
        for ins in AMD.disasm(self.read(a, n), a):
            if ins.mnemonic in ("bl", "b") and ins.operands and ins.operands[0].type == A64.ARM64_OP_IMM:
                t = ins.operands[0].imm
                if not a <= t < a + n:
                    out.append(t)
        return out

    def addresses_loaded(self, a):
        pages, res = {}, []
        for ins in AMD.disasm(self.read(a, self.size[a]), a):
            if ins.mnemonic == "adrp":
                pages[ins.reg_name(ins.operands[0].reg)] = ins.operands[1].imm
            elif ins.mnemonic == "add" and len(ins.operands) == 3 and ins.operands[2].type == A64.ARM64_OP_IMM:
                r = ins.reg_name(ins.operands[1].reg)
                if r in pages:
                    res.append(pages[r] + ins.operands[2].imm)
        return res


class Windows:
    def __init__(self, path):
        import win_names
        pe = win_names.PE(str(path))
        self.pe = pe
        sec = pe.sec(".text")
        self.tsec = sec
        items = [
            (sec["vaddr"] + off, name.split(".llvm.")[0])
            for name, off, idx, *_ in pe.symbols()
            if idx == sec["idx"] and ("drop" in name or "update_game_list" in name)
        ]
        dec = subprocess.run(
            ["c++filt", "--format", "rust"],
            input="\n".join(n for _, n in items) + "\n",
            text=True, capture_output=True, check=True,
        ).stdout.splitlines()
        self.byname = collections.defaultdict(set)
        self.byrva = collections.defaultdict(set)
        for (rva, _), d in zip(items, dec):
            clean = re.sub(r"::h[0-9a-f]{16}$", "", d)
            self.byname[squash(clean)].add(rva)
            self.byrva[rva].add(clean)

    def read_rva(self, rva, n):
        off = self.tsec["rawptr"] + (rva - self.tsec["vaddr"])
        return self.pe.data[off:off + n]


class Mac:
    def __init__(self):
        import macos_symbols as ms
        imgs = ms.images(REF / "macos" / ms.DYLIB)
        self.m = imgs["x86_64"]
        self.arm = imgs["arm64"]
        self.addr2names = collections.defaultdict(list)
        self.traces = {}
        for n, ads in self.m.names.items():
            for a in ads:
                self.addr2names[a].append(n)

    def code(self, a):
        try:
            return bytes(self.m.span(a))
        except IndexError:
            return b""

    def trace(self, a):
        if a not in self.traces:
            self.traces[a] = trace(self.code(a), a, True)
        return self.traces[a]

    def callees(self, a):
        return [t for _, t in lin_callees(self.code(a), a, True)]

    def names_at(self, ts):
        out = []
        for t in ts:
            out.extend(self.addr2names.get(t, []))
        return out


class Linux:
    def __init__(self):
        from addr_probe import Ctx
        need(sha256(LINUX_SO) == LINUX_SHA, "unexpected Linux build")
        self.ctx = Ctx(str(LINUX_SO))
        self.rel = self.ctx.rel
        need(self.rel.get(0x9bac98) == 0x3c2530, "positive GOT control 0x9bac98 -> 0x3c2530 failed")
        text = self.ctx.elf.sec(".text")
        self.tbase = text["addr"]
        self.text = self.ctx.elf.data[text["offset"]:text["offset"] + text["size"]]
        self.names = {}
        # Load strictly non-circular upstream game-function names from function_coverage.tsv
        # (F1-pinned) and global_triage_entries.tsv (L6-entry) — never reads global_triage.tsv.
        with open(FUNC_COV, encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("#") or not line.strip():
                    continue
                f = line.rstrip("\n").split("\t")
                if len(f) >= 2 and f[0].startswith("0x") and f[1]:
                    self.names[int(f[0], 16)] = f[1]
        with open(GTE_TSV, encoding="utf-8") as fh:
            hdr = None
            for line in fh:
                if line.startswith("#") or not line.strip():
                    continue
                f = line.rstrip("\n").split("\t")
                if hdr is None:
                    hdr = f
                    continue
                row = dict(zip(hdr, f))
                self.names[int(row["linux"], 16)] = (
                    f"{row['module']}.rs::{row['owner']}::{row['method']}"
                )
        for ha, hlbl in VERIFIED_HELPER_LABELS.items():
            self.names.setdefault(ha, hlbl)
        self._callers = None
        self._jcc = None
        ctrl_refs = self.rip_mem_refs({0x9bac98}).get(0x9bac98, [])
        need(0x3c30c1 in ctrl_refs, "positive GOT control RIP-ref scan failed")
        need(self.lea_refs({0x9585f8}).get(0x9585f8), "positive lea_refs control 0x9585f8 failed")
        need(self.callers().get(0x4eb9d0), "positive callers control 0x4eb9d0 failed")

    def code(self, a):
        e = self.ctx.fde_extent(a)
        need(e and e[0] == a, f"{a:#x} is not an FDE start")
        return self.ctx.read(a, e[1] - a)

    def callers(self):
        if self._callers is None:
            want = set(ADDRS) | {0x3b7dd0, 0x469770, 0x46a210, 0x4694f0, 0x469950, 0x4eb9d0}
            calls = collections.defaultdict(list)
            jmps = collections.defaultdict(list)
            for m in re.finditer(rb"[\xe8\xe9]", self.text):
                i = m.start()
                if i + 5 <= len(self.text):
                    t = self.tbase + i + 5 + struct.unpack_from("<i", self.text, i + 1)[0]
                    if t in want:
                        (calls if self.text[i] == 0xE8 else jmps)[t].append(self.tbase + i)
            self._callers = calls
            self._jcc = jmps
        return self._callers

    def tail_jmps(self, a):
        self.callers()
        return [s for s in self._jcc.get(a, []) if self.ctx.owner(s) != a]

    def owners(self, a):
        out = collections.OrderedDict()
        sites = sorted(set(self.callers().get(a, [])) | set(self.tail_jmps(a)))
        for s in sites:
            o = self.ctx.owner(s)
            if o is not None and o != a:
                out.setdefault(o, []).append(s)
        return out

    def lea_refs(self, targets):
        res = collections.defaultdict(set)
        for m in re.finditer(rb"[\x48\x4c]\x8d[\x05\x0d\x15\x1d\x25\x2d\x35\x3d]", self.text):
            i = m.start()
            t = self.tbase + i + 7 + struct.unpack_from("<i", self.text, i + 3)[0]
            if t in targets:
                res[t].add((self.tbase + i, self.ctx.owner(self.tbase + i)))
        return {k: sorted(v) for k, v in res.items()}

    def rip_mem_refs(self, targets):
        _, rip, _ = self.ctx.index(cache=None)
        return {t: sorted(rip[t]) for t in targets if t in rip}

    def all_callees(self, a):
        code = self.code(a)
        lo, hi = self.ctx.fde_extent(a)
        out = []
        for ins in XMD.disasm(code, a):
            if ins.mnemonic in ("call", "jmp") and ins.operands:
                op = ins.operands[0]
                t = None
                if op.type == X86_OP_IMM:
                    t = op.imm & (2 ** 64 - 1)
                elif op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    t = self.rel.get(ins.address + ins.size + op.mem.disp)
                if t is not None and not (lo <= t < hi):
                    out.append(t)
        return out

    def call_target(self, site):
        for ins in XMD.disasm(self.ctx.read(site, 16), site):
            op = ins.operands[0]
            if op.type == X86_OP_IMM:
                return op.imm & (2 ** 64 - 1)
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                return self.rel.get(ins.address + ins.size + op.mem.disp)
            return None


def mac_owner_symbol(mac, linux_name):
    if linux_name.startswith("<") and linux_name in mac.m.names:
        return [linux_name]
    mt = re.match(r"(\w+)\.rs::(\w+)::(\w+)$", linux_name or "")
    if not mt:
        return []
    pat = "<graphwarrust::%s::%s>::%s" % mt.groups()
    return [pat] if pat in mac.m.names else []


def android_owner_symbol(and_, linux_name):
    mt = re.match(r"(\w+)\.rs::(\w+)::(\w+)$", linux_name or "")
    if not mt:
        return []
    return and_.byname.get(squash("graphwarrust::%s::%s::%s" % mt.groups()), [])


def android_name(mac_name):
    m = re.fullmatch(r"core::ptr::drop_glue::<(.*)>", mac_name)
    return squash(f"core::ptr::drop_in_place<{m.group(1)}>") if m else squash(mac_name)


def module_targets(arch):
    source = (ROOT / "scaffold" / "re_meta" / "graphwar_module_container.rs").read_text(encoding="utf-8")
    entries = source.split("pub const MODULES:", 1)[1].split("];", 1)[0].split("ModuleEntry {")[1:]
    need(len(entries) == 25, f"expected 25 module entries, got {len(entries)}")
    for entry in entries:
        name = re.search(r'name:\s*"(\w+)"', entry)[1]
        size = int(re.search(r"size:\s*(\d+)", entry)[1])
        slots = re.search(arch + r":\s*Slots\s*\{([^}]+)", entry)[1]
        add = int(re.search(r"add:\s*(\w+)", slots)[1], 0)
        yield name, size, add


def unicorn_vtables():
    """Execute all 25 `GraphwarModuleContainer::add_module::<M>` entries in Unicorn on Linux and Android."""
    sys.path.insert(0, str(REF / "analysis-repo" / "analysis"))
    import emu
    import crossarch_emu as ce

    emu.SO = str(LINUX_SO)
    out = {}

    x = emu.Emu()
    need(hashlib.sha256(x.data).hexdigest() == LINUX_SHA and x.rq(0x9bac98) == 0x3c2530, "Linux Unicorn init failed")
    rc = x.alloc(48 + 24)
    x.wr(rc, struct.pack("<QQQ", 8, 1, 0))
    x.wr(rc + 24, x.rd(0x953228, 32))
    x.wr(rc + 56, struct.pack("<QQ", 12345, 67890))
    xres = {}
    for mod, size, add in module_targets("x86"):
        obj = x.alloc(size + 24)
        x.wr(obj, struct.pack("<QQQ", 9, 1, 0))
        x.call(add, [rc + 24, obj])
        ctrl, mask = x.rq(rc + 24), x.rq(rc + 32)
        buckets = [ctrl - 32 * (i + 1) for i, b in enumerate(x.rd(ctrl, mask + 1)) if b < 128 and x.rq(ctrl - 32 * (i + 1) + 16) == obj]
        need(len(buckets) == 1, f"x86 Unicorn bucket lookup failed for {mod}")
        vt = x.rq(buckets[0] + 24)
        xres[mod] = (add, vt, x.rq(vt), x.rq(vt + 8), x.rq(vt + 16), x.rq(vt + 24))
    out["x86"] = xres

    a = ce.A64(str(ANDROID_SO))
    need(hashlib.sha256(a.data).hexdigest() == ANDROID_SHA, "Android Unicorn init failed")
    empty = a.alloc(32)
    a.wr(empty, b"\xff" * 32)
    arc = a.alloc(48 + 24)
    a.wr(arc, struct.pack("<QQQ", 8, 1, 0))
    a.wr(arc + 24, struct.pack("<6Q", empty, 0, 0, 0, 12345, 67890))
    ares = {}
    for mod, size, add in module_targets("arm64"):
        obj = a.alloc(size + 24)
        a.wr(obj, struct.pack("<QQQ", 9, 1, 0))
        a.call(add, (arc + 24, obj), max_steps=1000000)
        need(a.uc.reg_read(ce.a64c.UC_ARM64_REG_PC) == ce.MAGIC, f"arm64 Unicorn add_module failed for {mod}")
        ctrl, mask = a.rq(arc + 24), a.rq(arc + 32)
        buckets = [ctrl - 32 * (i + 1) for i, b in enumerate(a.rd(ctrl, mask + 1)) if b < 128 and a.rq(ctrl - 32 * (i + 1) + 16) == obj]
        need(len(buckets) == 1, f"arm64 Unicorn bucket lookup failed for {mod}")
        vt = a.rq(buckets[0] + 24)
        ares[mod] = (add, vt, a.rq(vt), a.rq(vt + 8), a.rq(vt + 16), a.rq(vt + 24))
    out["arm64"] = ares
    return out


class Audit:
    def __init__(self):
        self.lin = Linux()
        self.mac = Mac()
        self.andr = Android(ANDROID_SO)
        self.win = Windows(WIN_DLL)
        self.uvt = unicorn_vtables()
        self.cand = [
            (n, a, self.mac.trace(a))
            for n, ads in self.mac.m.names.items()
            for a in ads
        ]
        self.ref_event_jt = self._decode_event_jt(0x3c9950, 0x1be000)
        need(
            collections.Counter(self.ref_event_jt)
            == {"nop": 50, "s8": 14, "s8+s32": 2, "o8": 1, "s8+o32": 1, "s0": 1},
            "reference GraphwarEvent 69-entry jump table mismatch",
        )
        self._verify_helper_labels_and_index()

    def _verify_helper_labels_and_index(self):
        """Cross-check VERIFIED_HELPER_LABELS and raw-byte callers against Capstone ctx.index()."""
        # Verify 0x509760 is <VecDeque<GraphwarEvent>>::push_back (NOT drop_in_place<Result<EventInfo, Error>>).
        c509760 = self.lin.code(0x509760)
        ins_s = "\n".join(f"{i.mnemonic} {i.op_str}" for i in XMD.disasm(c509760, 0x509760))
        need("rax + rax*8" in ins_s and set(self.lin.all_callees(0x509760)) >= {0x5097f0, 0x5093f0},
             "0x509760 must be VecDeque<GraphwarEvent>::push_back (stride 72, grow 0x5097f0, unwind drop 0x5093f0)")
        need("VecDeque<GraphwarEvent>>::push_back" in VERIFIED_HELPER_LABELS[0x509760],
             "VERIFIED_HELPER_LABELS[0x509760] mislabeled")
        # Binary-verify 0x525f60 (Rc<RefCell<GraphwarBackend>>::drop_slow) and 0x504a80 (GraphwarEvent::deserialize).
        c525f60_callees = set(self.lin.all_callees(0x525f60))
        need(
            {0x521700, 0x5215a0, 0x521930, 0x521b50}.issubset(c525f60_callees),
            "0x525f60 must call all 4 GraphwarBackend field drops (Server/Client/Replay/Lan)",
        )
        c504a80_callees = set(self.lin.all_callees(0x504a80))
        need(0x5093f0 in c504a80_callees, "0x504a80 must call 0x5093f0 drop_in_place<GraphwarEvent>")
        # Cross-validate direct callers against Capstone ctx.index() across all 28 rows:
        # direct calls + tail jmps (stored in imms by ctx.index) must match raw scan 1-for-1,
        # and every tail jmp must decode as `jmp addr` with 0 direct RIP refs.
        direct, rips, imms = self.lin.ctx.index(cache=None)
        for s in SPECS:
            a = s["addr"]
            got = sorted(x for sites in self.lin.owners(a).values() for x in sites)
            idx_calls = sorted(x for x in direct.get(a, ()) if self.lin.ctx.owner(x) != a)
            idx_jmps = sorted(x for x in imms.get(a, ()) if self.lin.ctx.owner(x) != a)
            for j in idx_jmps:
                ins = next(XMD.disasm(self.lin.ctx.read(j, 8), j))
                need(ins.mnemonic == "jmp" and ins.op_str == f"{a:#x}",
                     f"{a:#x} unexpected imm ref at {j:#x}: {ins.mnemonic} {ins.op_str}")
            need(got == sorted(set(idx_calls) | set(idx_jmps)),
                 f"{a:#x} raw callers {got} != Capstone index {sorted(set(idx_calls) | set(idx_jmps))}")
            need(not rips.get(a), f"{a:#x} unexpected direct RIP ref")

    def _decode_event_jt(self, fn, jt_va):
        e = self.lin.ctx.fde_extent(fn)
        code = self.lin.code(fn)
        ins_l = list(XMD.disasm(code, fn))
        need(any(i.mnemonic == "movabs" and "0x8000000000000000" in i.op_str for i in ins_l[:4]),
             f"{fn:#x} missing 0x8000000000000000 niche mask")
        need(any(i.mnemonic == "cmp" and i.op_str.endswith("0x44") for i in ins_l[:14]),
             f"{fn:#x} missing 69-entry bound cmp 0x44")
        lea = next(i for i in ins_l if i.mnemonic == "lea" and "[rip" in i.op_str)
        need(lea.address + lea.size + lea.operands[1].mem.disp == jt_va, f"{fn:#x} jump-table address mismatch")
        offs = struct.unpack("<69i", self.lin.ctx.read(jt_va, 69 * 4))
        arms = {}
        for t in sorted({jt_va + o for o in offs}):
            need(e[0] <= t < e[1], f"{fn:#x} jump target {t:#x} outside FDE")
            raw_sub = list(XMD.disasm(self.lin.ctx.read(t, min(e[1] - t, 64)), t))
            sub = []
            for ins in raw_sub:
                sub.append(ins)
                if ins.mnemonic in ("jmp", "ret"):
                    break
            mnems = [i.mnemonic for i in sub]
            ops = " | ".join(f"{i.mnemonic} {i.op_str}" for i in sub)
            if sub[0].mnemonic in ("add", "pop", "ret") and "rdi" not in sub[0].op_str:
                arms[t] = "nop"
            elif sub[0].mnemonic == "mov" and sub[0].op_str == "eax, 8":
                arms[t] = "s0"
            elif sub[0].mnemonic == "mov" and sub[0].op_str == "rsi, qword ptr [rdi]":
                arms[t] = "s0"
            elif "call" in mnems[:10] and ("jg " in ops or "cmp rsi, rbx" in ops):
                arms[t] = "s8+o32"
            elif "call" in mnems[:10]:
                arms[t] = "s8+s32"
            elif "jg " in ops or "cmp rsi, rbx" in ops:
                arms[t] = "o8"
            else:
                arms[t] = "s8"
        return [arms[jt_va + o] for o in offs]

    def twin(self, addr):
        L = trace(self.lin.code(addr), addr)
        best = {}
        for n, a, t in self.cand:
            if abs(len(t) - len(L)) > 0.25 * len(L) + 3:
                continue
            sm = difflib.SequenceMatcher(None, L, t, autojunk=False)
            if sm.real_quick_ratio() < 0.6 or sm.quick_ratio() < 0.6:
                continue
            r = sm.ratio()
            if r > best.get(n, (0, 0))[0]:
                best[n] = (r, a, t == L)
        ranked = sorted(((r, n, a, ex) for n, (r, a, ex) in best.items()), key=lambda x: (-x[0], x[1]))
        return L, ranked

    def exact_names(self, L):
        return sorted({n for n, _, t in self.cand if t == L})

    def owner_label(self, o):
        nm = self.lin.names.get(o) or VERIFIED_HELPER_LABELS.get(o) or "unnamed"
        return nm

    def owners_text(self, own):
        parts = []
        for o, sites in own.items():
            s_str = ",".join(f"{s:#x}" for s in sites)
            parts.append(f"{o:#x} {self.owner_label(o)} [{s_str}]")
        return "; ".join(parts)

    def owner_votes(self, addr, claim, fam=()):
        votes = []
        for o in self.lin.owners(addr):
            nm = self.lin.names.get(o, "")
            ms_ = mac_owner_symbol(self.mac, nm)
            as_ = android_owner_symbol(self.andr, nm)
            if not ms_ and not as_:
                continue
            mac_ok = None
            if ms_:
                names = set()
                for s in ms_:
                    for a in self.mac.m.names[s]:
                        names |= set(self.mac.names_at(self.mac.callees(a)))
                mac_ok = claim in names or any(f in names for f in fam)
            and_ok = None
            if as_:
                tgt = android_name(claim)
                ftgts = {android_name(f) for f in fam} | {tgt}
                names = set()
                for a in as_:
                    names |= {squash(x) for t in self.andr.callees(a) for x in self.andr.sym.get(t, [])}
                and_ok = bool(names & ftgts)
            votes.append((o, nm, mac_ok, and_ok))
        return votes

    def owner_pair(self, linux_owner, mac_owner, claim):
        _, ranked = self.twin(linux_owner)
        r0 = ranked[0]
        need(r0[1] == mac_owner, f"{linux_owner:#x} owner twin is {r0[1]}")
        callee = set()
        for a in self.mac.m.names[mac_owner]:
            callee |= set(self.mac.names_at(self.mac.callees(a)))
        return round(r0[0], 3), claim in callee

    def check_struct_invariants(self, s):
        a = s["addr"]
        code = self.lin.code(a)
        ins_l = [
            i for i in XMD.disasm(code, a)
            if i.mnemonic not in ("push", "pop", "nop") and not (i.mnemonic == "sub" and i.op_str.startswith("rsp,"))
        ]
        callees = set(self.lin.all_callees(a))
        for mc in s.get("must_call", ()):
            need(mc in callees, f"{a:#x} missing expected field-drop callee {mc:#x}")
        if "elem_drop" in s:
            need(s["elem_drop"] in callees, f"{a:#x} missing element drop {s['elem_drop']:#x}")
        if "stride" in s:
            st = s["stride"]
            need(any(f"0x{st:x}" in i.op_str for i in ins_l), f"{a:#x} missing stride {st:#x}")
        niche = s.get("niche")
        if niche == "zero0":
            need(ins_l[0].op_str.endswith("[rdi]") and ins_l[1].mnemonic == "test",
                 f"{a:#x} missing Option null-niche test on [rdi]")
        elif niche == "plain_rc0":
            need(ins_l[1].op_str.endswith("[rdi]") and ins_l[2].mnemonic == "dec",
                 f"{a:#x} unexpected Option test before Rc strong dec")
        elif niche == "lan_opt":
            need(ins_l[0].mnemonic == "movabs" and "0x7ffffffffffffff1" in ins_l[0].op_str
                 and ins_l[1].op_str.endswith("[rdi]"),
                 f"{a:#x} missing Option<GraphwarLanBroadcasterV6> niche test at +0")
        elif niche == "lan_plain":
            need("[rdi + 0xb8]" in ins_l[1].op_str,
                 f"{a:#x} plain GraphwarLanBroadcasterV6 must close fd [rdi+0xb8] at entry")
        elif niche == "server_plain":
            need(ins_l[1].mnemonic == "add" and ins_l[1].op_str == "rdi, 0x58"
                 and ins_l[2].mnemonic == "call" and ins_l[2].op_str == "0x520500",
                 f"{a:#x} plain GraphwarGameServer must directly drop JoinHandle at [rdi+0x58] via 0x520500")
        elif niche == "replay_plain":
            need(ins_l[1].op_str.endswith("[rdi + 0x18]") and ins_l[2].op_str.endswith("[rdi + 0x20]"),
                 f"{a:#x} plain GraphwarReplayPlayer must load buffer fields [rdi+0x18]/[rdi+0x20] without Option niche")

    def base(self, s):
        a = s["addr"]
        e = self.lin.ctx.fde_extent(a)
        own = self.lin.owners(a)
        slots = sorted(k for k, v in self.lin.rel.items() if v == a)
        return e, own, slots

    def row(self, s):
        self.check_struct_invariants(s)
        return getattr(self, "row_" + s["kind"])(s)

    def row_ev(self, s):
        a = s["addr"]
        e, own, slots = self.base(s)
        need(not slots, f"{a:#x} unexpected reloc slots")
        jt = self._decode_event_jt(a, s["jt"])
        need(jt == self.ref_event_jt, f"{a:#x} 69-entry jump table differs from GraphwarEvent")
        L, ranked = self.twin(a)
        rc = [x for x in ranked if x[1] == s["claim"]][0]
        runner = [x for x in ranked if x[1] != s["claim"]][0]
        need(rc[0] >= 0.90 and rc[0] - runner[0] >= 0.40, f"{a:#x} twin margin")
        votes = self.owner_votes(a, s["claim"])
        need(votes and all(v[2] is not False for v in votes), f"{a:#x} mac owner contradiction")
        ok_mac = sum(1 for v in votes if v[2])
        ok_and = sum(1 for v in votes if v[3])
        and_n = len(self.andr.byname[squash(s["sym"])])
        win_n = len(self.win.byname[squash(s["sym"])])
        need(
            squash(s["sym"]) == android_name(s["claim"]),
            f"{a:#x} concrete_symbol {s['sym']!r} != verified claim {s['claim']!r}",
        )
        need(and_n >= 1 and win_n >= 1, f"{a:#x} missing Android/Windows GraphwarEvent drop")
        n_sites = sum(len(v) for v in own.values())
        det = (
            f"Linux FDE {e[0]:#x}..{e[1]:#x} ({n_sites} sites across {len(own)} callers, 0 reloc slots); "
            f"69-entry .rodata jump table {s['jt']:#x} on `(tag ^ 0x8000000000000000) - 3 <= 0x44` matches "
            f"reference 0x3c9950 69/69 arms (50 nop, 14 str@+8, 2 str@+8/+32, 1 opt@+8, 1 str@+8+opt@+32, 1 str@+0); "
            f"macOS x86_64 `{s['claim']}` twin ratio {rc[0]:.3f} (runner-up {runner[0]:.3f}), caller consensus "
            f"mac {ok_mac}/{len(votes)} & Android {ok_and}/{sum(1 for v in votes if v[3] is not None)}; "
            f"Android .symtab copies={and_n}, Windows COFF copies={win_n}"
        )
        return dict(sym=s["sym"], owner=self.owners_text(own), detail=det)

    def row_tw(self, s):
        a = s["addr"]
        e, own, slots = self.base(s)
        need(not slots, f"{a:#x} unexpected reloc slots")
        L, ranked = self.twin(a)
        fam = [s["claim"]] + s.get("fam", [])
        need(ranked[0][1] in fam and ranked[0][0] >= 0.80, f"{a:#x} top twin {ranked[0]}")
        rc = [x for x in ranked if x[1] == s["claim"]][0]
        runner = [x for x in ranked if x[1] not in fam]
        r_out = runner[0][0] if runner else 0.0
        eq = self.exact_names(L)
        exact = s["claim"] in eq
        need(rc[0] - r_out >= 0.15 or eq == [s["claim"]], f"{a:#x} runner-up too close")
        votes = self.owner_votes(a, s["claim"], s.get("fam", []))
        extra = [(lo,) + self.owner_pair(lo, mo, s["claim"]) for lo, mo in s.get("extra", [])]
        ok_mac = [v for v in votes if v[2]] + [x for x in extra if x[2]]
        ok_and = [v for v in votes if v[3]]
        bad = [v for v in votes if v[2] is False]
        need(not bad and (ok_mac or ok_and), f"{a:#x} owner consensus failed: bad={bad}")
        and_key = squash(s.get("android") or android_name(s["claim"]))
        need(
            squash(s["sym"]) == and_key,
            f"{a:#x} concrete_symbol {s['sym']!r} != verified cross-platform symbol {and_key!r}",
        )
        and_addrs = self.andr.byname.get(and_key, [])
        win_rvas = self.win.byname.get(and_key, set())
        if s.get("android"):
            need(
                bool(and_addrs) or bool(win_rvas),
                f"{a:#x} explicit android override {and_key!r} absent from BOTH Android .symtab and Windows COFF",
            )
            # Also confirm s["android"] is the inner RefCell of s["claim"] (RcInner<RefCell<...>>)
            need(
                android_name(s["claim"]).replace("alloc::rc::RcInner<", "", 1).rstrip(">")
                == and_key.rstrip(">"),
                f"{a:#x} android override {and_key!r} mismatches claim {s['claim']!r}",
            )
        for aa in and_addrs:
            aliases = [n for n in self.andr.sym[aa] if "drop" in n]
            need(len(aliases) == 1, f"{a:#x} unexpected Android ICF alias at {aa:#x}: {aliases}")
        for wr in win_rvas:
            aliases = [n for n in self.win.byrva[wr] if "drop" in n]
            need(len(aliases) == 1, f"{a:#x} unexpected Windows ICF alias at {wr:#x}: {aliases}")
        if a == 0x520620:
            # Confirm RefCell<GraphwarEventQueue> (+0x08/+0x10/+0x30) vs RcInner (+0x18/+0x20/+0x40).
            need(0x5248a0 in own, "0x520620 must be called by 0x5248a0 Rc::drop_slow")
            c524 = "\n".join(f"{i.mnemonic} {i.op_str}" for i in XMD.disasm(self.lin.code(0x5248a0), 0x5248a0))
            need("lea rdi, [rbx + 0x10]" in c524 and "mov esi, 0x58" in c524,
                 "0x5248a0 must pass &mut RcBox.value (+0x10) to 0x520620 and dealloc 0x58")
        n_sites = sum(len(v) for v in own.values())
        st_note = f"; stride {s['stride']:#x} -> {s['elem_drop']:#x}" if "stride" in s else ""
        det = (
            f"Linux FDE {e[0]:#x}..{e[1]:#x} ({n_sites} sites across {len(own)} callers, 0 reloc slots{st_note}); "
            f"macOS x86_64 `{s['claim']}` ratio {rc[0]:.3f}{(' exact-trace' if exact else '')} "
            f"(outside-family runner-up {r_out:.3f}); caller consensus mac {len(ok_mac)}/{len(votes) + len(extra)}, "
            f"Android {len(ok_and)}/{sum(1 for v in votes if v[3] is not None)}; "
            f"Android .symtab={len(and_addrs)} (0 ICF aliases), Windows COFF={len(win_rvas)} (0 ICF aliases)"
        )
        return dict(sym=s["sym"], owner=self.owners_text(own), detail=det)

    def verify_backend_option_chain(self, lo, mo, mseq, lseq):
        """Cross-platform proof of the 4-slot GraphwarBackend Option drop sequence:
        Linux 0x3b7dd0 ([0x3b76c0(disc=4), 0x3b7550, 0x3b7920(disc=2), 0x3b7ac0]) ==
        macOS x86_64 0x117a00 == macOS arm64 0x15bc88 == Windows 0x1da1a0 ([0x1d9a70(disc=4), 0x1d9900, 0x1d9cd0(disc=2), 0x1d9e30])."""
        # 1. Linux 0x3b7dd0 exact 4+4 normal+unwind call sequence AND sibling discriminants:
        #    0x3b76c0 Option<GameServer> (disc 4) & 0x3b7920 Option<ReplayPlayer> (disc 2)
        lseq_calls = [t for _, t in lin_callees(self.lin.code(lo), lo) if t in set(lseq)]
        need(lseq_calls == lseq + lseq, f"Linux {lo:#x} Option drop sequence mismatch: {[hex(x) for x in lseq_calls]}")
        s_srv = [f"{i.mnemonic} {i.op_str}" for i in XMD.disasm(self.lin.code(lseq[0]), lseq[0])][:6]
        s_rep = [f"{i.mnemonic} {i.op_str}" for i in XMD.disasm(self.lin.code(lseq[2]), lseq[2])][:10]
        need("cmp dword ptr [rdi], 4" in s_srv, f"{lseq[0]:#x} Option<GraphwarGameServer> missing disc=4 check")
        need("cmp dword ptr [rdi], 2" in s_rep, f"{lseq[2]:#x} Option<GraphwarReplayPlayer> missing disc=2 check")
        # 2. macOS x86_64 0x117a00 named call sequence
        need(0x117a00 in self.mac.m.names[mo], f"macOS x86_64 {mo} missing 0x117a00")
        names = [n for t in self.mac.callees(0x117a00) for n in self.mac.addr2names.get(t, [])]
        idx = [names.index(n) for n in mseq]
        need(idx == sorted(idx), "macOS x86_64 0x117a00 Option field drop order mismatch")
        # 3. macOS arm64 0x15bc88 unwind call sequence
        need(0x15bc88 in self.mac.arm.names[mo], f"macOS arm64 {mo} missing 0x15bc88")
        arm_inv = {}
        for nm, addrs in self.mac.arm.names.items():
            for aa in addrs:
                arm_inv.setdefault(aa, []).append(nm)
        arm_seq = []
        for ins in AMD.disasm(self.mac.arm.span(0x15bc88), 0x15bc88):
            if ins.mnemonic in ("bl", "b") and ins.op_str.startswith("#0x"):
                t = int(ins.op_str[1:], 16)
                for nm in arm_inv.get(t, ()):
                    if nm in mseq:
                        arm_seq.append(nm)
        need(arm_seq[-4:] == mseq, f"macOS arm64 0x15bc88 unwind drop order mismatch: {arm_seq}")
        # 4. Windows 0x1da1a0 call sequence + Option<GameServer> 0x1d9a70 (disc 4) & Option<ReplayPlayer> 0x1d9cd0 (disc 2)
        w_rvas = [next(iter(self.win.byname[squash(android_name(n))])) for n in mseq]
        need(w_rvas == [0x1d9a70, 0x1d9900, 0x1d9cd0, 0x1d9e30], f"Windows Option drop RVAs mismatch: {w_rvas}")
        w_srv = [f"{i.mnemonic} {i.op_str}" for i in XMD.disasm(self.win.read_rva(0x1d9a70, 0x20), 0x1d9a70)][:6]
        w_rep = [f"{i.mnemonic} {i.op_str}" for i in XMD.disasm(self.win.read_rva(0x1d9cd0, 0x30), 0x1d9cd0)][:10]
        need("cmp dword ptr [rcx], 4" in w_srv, "Windows 0x1d9a70 Option<GameServer> missing disc=4")
        need("cmp dword ptr [rcx], 2" in w_rep, "Windows 0x1d9cd0 Option<ReplayPlayer> missing disc=2")
        w_be = next(iter(self.win.byname[squash(android_name(mo))]))
        need(w_be == 0x1da1a0, f"Windows GraphwarBackend drop RVA {w_be:#x} != 0x1da1a0")
        w_calls = [
            int(i.op_str, 16)
            for i in XMD.disasm(self.win.read_rva(w_be, 0x450), w_be)
            if i.mnemonic == "call" and i.op_str.startswith("0x") and int(i.op_str, 16) in w_rvas
        ]
        need(w_calls[:4] == w_rvas and w_calls[4:8] == w_rvas, f"Windows 0x1da1a0 Option drop order mismatch: {w_calls}")

    def row_sq(self, s):
        a = s["addr"]
        e, own, slots = self.base(s)
        need(not slots and list(own) == [s["sq"][0]] and len(own[s["sq"][0]]) == 2, f"{a:#x} expected 2 sites in 0x3b7dd0")
        lo, mo, pos, mseq, lseq = s["sq"]
        ratio, called = self.owner_pair(lo, mo, s["claim"])
        need(called, f"mac owner {mo} does not call {s['claim']}")
        self.verify_backend_option_chain(lo, mo, mseq, lseq)
        lcalls = [t for _, t in lin_callees(self.lin.code(lo), lo)]
        lidx = [lcalls.index(t) for t in lseq]
        need(lidx == sorted(lidx) and lseq[pos] == a and mseq[pos] == s["claim"], "linux backend drop order mismatch")
        L, ranked = self.twin(a)
        fam = [s["claim"]] + s["fam"]
        rc = [x for x in ranked if x[1] == s["claim"]][0]
        need(ranked[0][1] in fam and rc[0] >= 0.85, f"{a:#x} family twin mismatch (r={rc[0]:.3f})")
        need(
            squash(s["sym"]) == android_name(s["claim"]),
            f"{a:#x} concrete_symbol {s['sym']!r} != verified Option field claim {s['claim']!r}",
        )
        and_n = len(self.andr.byname[squash(s["sym"])])
        win_n = len(self.win.byname[squash(s["sym"])])
        need(and_n == 1 and win_n == 1, f"{a:#x} missing unique Android/Windows Option drop symbol")
        det = (
            f"Linux FDE {e[0]:#x}..{e[1]:#x} called twice (normal + unwind) from {lo:#x} "
            f"`drop_in_place<RcInner<RefCell<GraphwarBackend>>>` (macOS x86_64 0x117a00 ratio {ratio:.3f}, "
            f"macOS arm64 0x15bc88, Windows RVA 0x1da1a0), slot {pos + 1}/4 in verified Option field-drop sequence "
            f"{','.join(hex(x) for x in lseq)} (0x3b76c0/Win 0x1d9a70 disc=4 GameServer; 0x3b7920/Win 0x1d9cd0 "
            f"disc=2 ReplayPlayer); twin ratio {rc[0]:.3f}; Option None-niche prologue verified (`{s['niche']}`); "
            f"Android .symtab=1, Windows COFF=1"
        )
        return dict(sym=s["sym"], owner=self.owners_text(own), detail=det)

    def row_ch(self, s):
        a = s["addr"]
        e, own, slots = self.base(s)
        need(not slots, "0x400b20 unexpected reloc slots")
        need(
            [(o, len(v)) for o, v in own.items()] == [(0x3a2e10, 1), (0x44f990, 2)],
            f"0x400b20 unexpected callers {own}",
        )
        code = self.lin.code(a)
        ins_s = "\n".join(f"{i.mnemonic} {i.op_str}" for i in XMD.disasm(code, a))
        for tok in ("[rdi + 0x80]", "0x3e8", "[r14 + 0x3e0]", "0x108", "jmp 0x401cc0", "cmp eax, 0x1f", "shl eax, 5"):
            need(tok in ins_s, f"0x400b20 missing list::Channel structure token `{tok}`")
        s_str = squash(dip(CH_STR))
        s_rx = squash(dip(CH_RXTX))
        a_str, a_rx = self.andr.byname[s_str], self.andr.byname[s_rx]
        need(a_str == a_rx == [0x433870], f"Android ICF mismatch: {a_str} vs {a_rx}")
        need(len(self.andr.sym[0x433870]) == 2, f"Android 0x433870 unexpected extra aliases: {self.andr.sym[0x433870]}")
        acallers = []
        for fn, syms in sorted(self.andr.sym.items()):
            cnt = sum(1 for t in self.andr.callees(fn) if t == 0x433870)
            if cnt:
                acallers.append((fn, cnt, syms[0]))
        need(
            [(fn, cnt) for fn, cnt, _ in acallers] == [(0x39a6f0, 1), (0x483090, 2)],
            f"Android 0x433870 caller multiplicity mismatch: {acallers}",
        )
        m_str = self.mac.m.names[dg(CH_STR)]
        m_rx = self.mac.m.names[dg(CH_RXTX)]
        need(m_str == m_rx == {0xae360}, "macOS x86_64 0xae360 2-way ICF mismatch")
        need(self.mac.arm.names[dg(CH_STR)] == self.mac.arm.names[dg(CH_RXTX)] == {0xcd7c0},
             "macOS arm64 0xcd7c0 2-way ICF mismatch")
        need(len(self.mac.addr2names[0xae360]) == 2, "macOS 0xae360 extra aliases")
        w_str, w_rx = self.win.byname[s_str], self.win.byname[s_rx]
        need(w_str == w_rx and len(w_str) == 1, f"Windows ICF mismatch: {w_str} vs {w_rx}")
        wrva = next(iter(w_str))
        need(len(self.win.byrva[wrva]) == 2, f"Windows {wrva:#x} extra aliases")
        exp_ch_sym = f"{dip(CH_STR)} / {dip(CH_RXTX)}"
        need(
            squash(s["sym"]) == squash(exp_ch_sym),
            f"{a:#x} concrete_symbol {s['sym']!r} != verified 2-way ICF pair {exp_ch_sym!r}",
        )
        det = (
            f"Linux FDE {e[0]:#x}..{e[1]:#x} (3 total call sites: 0x3a2e10 GraphwarRootNode::ready [0x3a5388] x1 for "
            f"`String`, 0x44f990 GraphwarGameServer::start [0x45006b,0x4500a9] x2 for `RxTxData`; 0 reloc slots); "
            f"frees 31-slot (32B `{{cap,ptr,align=1}}`) 1000B (`0x3e8`, align 8, next@+0x3e0) `mpmc::list::Channel` "
            f"blocks and tail-jumps to 0x401cc0 `drop_in_place<Waker>` at +0x108; exact closed 2-way LLVM ICF pair "
            f"confirmed across Android 0x433870 (exact 2 .symtab symbols + identical callers 0x39a6f0 ready x1 & "
            f"0x483090 start x2), macOS x86_64 0xae360, macOS arm64 0xcd7c0, and Windows COFF RVA {wrva:#x}"
        )
        return dict(sym=s["sym"], owner=self.owners_text(own), detail=det)

    def row_td(self, s):
        a = s["addr"]
        e, own, slots = self.base(s)
        need(not slots and [(o, v) for o, v in own.items()] == [(0x478fc0, [0x479467])],
             f"0x47c120 callers mismatch: {own}")
        ins_s = "\n".join(f"{i.mnemonic} {i.op_str}" for i in XMD.disasm(self.lin.code(a), a))
        for tok in ("cmp dword ptr [rdi], 3", "add rdi, 0x10", "call 0x47b5e0", "jmp 0x404df0", "call 0x404df0"):
            need(tok in ins_s, f"0x47c120 missing `{tok}`")
        jh = self.twin(0x47b5e0)[1][0]
        rx = self.twin(0x404df0)[1][0]
        need(jh[1] == dg(opt("std::thread::join_handle::JoinHandle<()>")) and jh[0] == 1.0, "0x47b5e0 JoinHandle twin")
        need("mpmc::Receiver<alloc::vec::Vec<graphwarrust::graphwar_function_evolutionator::FunctionResult>>" in rx[1],
             "0x404df0 Receiver twin")
        need(squash(s["sym"]) == squash(dip(opt(TDATA))), f"{a:#x} concrete_symbol mismatch: {s['sym']!r}")
        aa = self.andr.byname[squash(s["sym"])]
        need(aa == [0x4b29cc] and self.andr.sym[0x4b29cc] == [s["sym"]], f"Android 0x4b29cc mismatch: {aa}")
        ains = "\n".join(f"{i.mnemonic} {i.op_str}" for i in AMD.disasm(self.andr.read(0x4b29cc, self.andr.size[0x4b29cc]), 0x4b29cc))
        for tok in ("cmp x8, #3", "add x0, x0, #0x10", "bl #0x4b1f6c", "b #0x4370a4", "bl #0x4370a4"):
            need(tok in ains, f"Android 0x4b29cc missing `{tok}`")
        need(0x4b29cc in self.andr.callees(0x4aedb8), "Android add_computer_player 0x4aedb8 must call 0x4b29cc")
        need(self.mac.arm.names.get(dg(opt(TDATA))) == {0x7fb24}, "macOS arm64 0x7fb24 Option<ThreadData> mismatch")
        wrvas = self.win.byname[squash(s["sym"])]
        need(wrvas == {0x63770}, f"Windows Option<ThreadData> RVA mismatch: {wrvas}")
        det = (
            f"Linux FDE {e[0]:#x}..{e[1]:#x} (1 site: 0x479467 unwind cleanup in 0x478fc0 "
            f"GraphwarComputerPlayerManager::add_computer_player, 0 reloc slots); tests `cmp dword [rdi], 3` "
            f"(Option<mpmc::Receiver<Vec<FunctionResult>>> None niche), drops `Option<JoinHandle<()>>` at +0x10 via "
            f"0x47b5e0 (mac twin 1.000), then drops `Receiver<Vec<FunctionResult>>` at +0x00 via 0x404df0 (mac twin "
            f"{rx[0]:.3f}); block-for-block identical to Android 0x4b29cc (`{s['sym']}`, called by Android "
            f"add_computer_player 0x4aedb8), macOS arm64 0x7fb24, and Windows COFF RVA 0x63770"
        )
        return dict(sym=s["sym"], owner=self.owners_text(own), detail=det)

    def row_cl(self, s):
        a = s["addr"]
        e, own, slots = self.base(s)
        need(slots == [0x9601e8, 0x960210], f"0x501360 vtable slots mismatch: {slots}")
        for vt in slots:
            sz, al = struct.unpack("<QQ", self.lin.ctx.read(vt + 8, 16))
            need((self.lin.rel.get(vt), sz, al, self.lin.rel.get(vt + 24), self.lin.rel.get(vt + 32))
                 == (a, 56, 8, 0x500070, 0x4f01c0), f"vtable {vt:#x} layout mismatch")
        refs = self.lin.lea_refs({0x9601e8, 0x960210})
        need({o for pairs in refs.values() for _, o in pairs} == {0x4f90b0}
             and len(refs[0x9601e8]) == 2 and len(refs[0x960210]) == 2, f"vtable lea refs mismatch: {refs}")
        need(set(own) == {0x4f90b0, 0x500070}, f"0x501360 direct callers mismatch: {own}")
        callees = self.lin.all_callees(a)
        need(0x525f60 in callees and 0x403400 in callees, f"0x501360 callees mismatch: {callees}")
        L, _ = self.twin(a)
        eq = self.exact_names(L)
        need(eq == [dg(LAN_CLOS_MAP)], f"macOS x86_64 closure exact twin mismatch: {eq}")
        need(self.mac.arm.names.get(dg(LAN_CLOS_MAP)) == {0x111504}, "macOS arm64 0x111504 closure mismatch")
        abroker = squash(dip(
            LAN_CLOS_BROKER.replace("<graphwarrust", "graphwarrust", 1)
            .replace(">::update_game_list", "::update_game_list", 1)
            .replace("{closure#0}", "{{closure}}")
        ))
        need(self.andr.byname.get(abroker) == [0x4581d0], "Android 0x4581d0 closure symbol mismatch")
        need(self.win.byname.get(abroker) == {0x46070}, "Windows 0x46070 closure symbol mismatch")
        exp_cl_sym = f"{dip(LAN_CLOS_BROKER)} / {dip(LAN_CLOS_MAP)}"
        need(
            squash(s["sym"]) == squash(exp_cl_sym),
            f"{a:#x} concrete_symbol {s['sym']!r} != verified 2-way closure ICF pair {exp_cl_sym!r}",
        )
        vref_s = "; ".join(f"vt {vt:#x} [{','.join(hex(p) for p, _ in refs[vt])}]" for vt in slots)
        det = (
            f"Linux FDE {e[0]:#x}..{e[1]:#x}: slot 0 of two adjacent 40B `dyn FnMut(&str)` vtables 0x9601e8 & 0x960210 "
            f"(both size=56, align=8, FnOnce=0x500070, FnMut=0x4f01c0; {vref_s} in 0x4f90b0 GraphwarLanVBox::process) "
            f"plus 3 direct sites; drops captured `Rc<RefCell<GraphwarBackend>>` at +0x30 (0x525f60) and `Sender` at "
            f"+0x00 (0x403400); 2-way LLVM ICF of both `update_game_list<I>::{{closure#0}}::{{closure#0}}` instantiations "
            f"(macOS x86_64 0x133ba0 exact-trace & arm64 0x111504 keep `Map<Iter<SocketAddr, LanGameInfoInt>, ...>`; "
            f"Android 0x4581d0 & Windows RVA 0x46070 keep `Iter<SocketAddr, GameInfo>`)"
        )
        owner = f"{vref_s} in 0x4f90b0 GraphwarLanVBox::process; {self.owners_text(own)}"
        return dict(sym=s["sym"], owner=owner, detail=det)

    def row_vt(self, s):
        a, vt, mod = s["addr"], s["vt"], s["mod"]
        need(s["ty"].rsplit("::", 1)[-1] == mod, f"{a:#x} mod {mod!r} != ty {s['ty']!r}")
        e, own, slots = self.base(s)
        need(slots == [vt] and not own, f"{a:#x} expected sole vtable slot {vt:#x}")
        vts = [0x958398 + 0x20 * i for i in range(25)]
        refs = self.lin.lea_refs(set(vts))
        need(sorted(refs) == vts and all(len(v) == 1 for v in refs.values()), "25 module vtables 1-to-1 add_module check")
        lea_site, lea_owner = refs[vt][0]
        need(lea_owner == s["add"], f"vtable {vt:#x} lea owner {lea_owner:#x} != {s['add']:#x}")
        slot0_counts = collections.Counter(self.lin.rel[v] for v in vts)
        need(slot0_counts[a] == 1, f"{a:#x} shared across vtables")
        shared = {k: c for k, c in slot0_counts.items() if c > 1}
        need(shared == {0x47bab0: 3}, f"unexpected vtable slot0 sharing: {shared}")
        size, align = struct.unpack("<QQ", self.lin.ctx.read(vt + 8, 16))
        need(align == 8 and self.lin.rel.get(vt + 24) == s["tid"], f"vtable {vt:#x} header mismatch")
        # Unicorn live add_module check on Linux and Android.
        u_lin = self.uvt["x86"][mod]
        u_and = self.uvt["arm64"][mod]
        need(u_lin == (s["add"], vt, a, size, 8, s["tid"]), f"Linux Unicorn vtable mismatch for {mod}: {u_lin}")
        a_add, a_vt, a_slot0, a_size, a_align, a_tid = u_and
        need((a_size, a_align) == (size, 8), f"Android Unicorn vtable size mismatch for {mod}: {u_and}")
        mname = dip(refcell(s["ty"]))
        need(self.andr.sym[a_slot0] == [mname], f"Android slot0 {a_slot0:#x} symbols {self.andr.sym[a_slot0]} != {[mname]}")
        # Verify self-weak RcBox dealloc size = 16 + vtable.size and weak_self offset.
        need(s["rcbox"] == size + 16, f"{mod} RcBox size {s['rcbox']} != 16 + {size}")
        ins_s = "\n".join(f"{i.mnemonic} {i.op_str}" for i in XMD.disasm(self.lin.code(a), a))
        wdisp = f"{s['weak_off']:#x}" if s["weak_off"] >= 10 else str(s["weak_off"])
        need(f"[rdi + {wdisp}]" in ins_s and f"mov esi, {s['rcbox']:#x}" in ins_s,
             f"{a:#x} missing weak_self@{s['weak_off']:#x} or RcBox dealloc {s['rcbox']:#x}")
        sizes = collections.Counter(struct.unpack("<Q", self.lin.ctx.read(v + 8, 8))[0] for v in vts)
        if s["ctor"]:
            sites = sorted(self.lin.callers()[s["add"]])
            prev = []
            for site in sites:
                o = self.lin.ctx.owner(site)
                calls = [i.address for i in XMD.disasm(self.lin.ctx.read(o, site - o + 5), o) if i.mnemonic == "call"]
                prev.append(self.lin.names.get(self.lin.call_target(calls[-2]), ""))
            need(prev and all(p == s["ctor"] for p in prev), f"ctor adjacency mismatch: {prev}")
            ctor_note = f"{len(prev)}/{len(sites)} add_module call sites follow `{s['ctor']}`"
        else:
            need(sizes[size] == 1, f"{mod} size {size} not unique")
            ctor_note = f"RefCell size {size}B is unique among all 25 modules"
        _, ranked = self.twin(a)
        mclaim = dg(refcell(s["ty"]))
        rc = [x for x in ranked if x[1] == mclaim][0]
        need(rc[0] >= 0.98 and mclaim in self.mac.arm.names, f"macOS {mod} drop_glue mismatch")
        wrvas = self.win.byname[squash(mname)]
        need(len(wrvas) == 1 and len(self.win.byrva[next(iter(wrvas))]) == 1, f"Windows {mod} symbol mismatch: {wrvas}")
        fcalls = ",".join(hex(x) for x in s["must_call"])
        det = (
            f"Linux FDE {e[0]:#x}..{e[1]:#x}: sole reference is `dyn Any` vtable {vt:#x} slot +0 (`size={size}`, "
            f"`align=8`, `type_id={s['tid']:#x}`), loaded at {lea_site:#x} in `add_module` {s['add']:#x} (Unicorn "
            f"verified; {ctor_note}); among all 25 module vtables 0x958398..0x958698 only 0x47bab0 is ICF-shared "
            f"(Player/Rank/Soldier x3), {a:#x} is unique (1/25); self-weak@{s['weak_off']:#x} frees RcBox "
            f"{s['rcbox']:#x}B (`16+{size}`), field drops [{fcalls}] verified; Android Unicorn vtable {a_vt:#x} "
            f"(`add_module` {a_add:#x}, size={a_size}) slot +0 = {a_slot0:#x} `{mname}` (0 aliases); macOS x86_64 "
            f"twin ratio {rc[0]:.3f} & arm64 symbol present; Windows COFF RVA {next(iter(wrvas)):#x}"
        )
        owner = f"vtable {vt:#x} slot +0 (`RefCell<{mod}> as dyn Any`), installed by add_module {s['add']:#x} [{lea_site:#x}]"
        return dict(sym=mname, owner=owner, detail=det)


def render(audit):
    rows = [HEADER]
    for s in SPECS:
        r = audit.row(s)
        rows.append("\t".join([
            s["idx"], f"0x{s['addr']:x}", "resolved", s.get("cls", "na:other"), s.get("sub", "drop-glue"),
            r["sym"], r["owner"], GRADE, r["detail"], "-",
        ]))
    return "\n".join(rows) + "\n", len(SPECS), 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true")
    g.add_argument("--write", action="store_true")
    args = ap.parse_args()
    text, res, un = render(Audit())
    if args.write:
        TSV.write_text(text, encoding="utf-8")
    else:
        need(TSV.exists(), f"missing {TSV}")
        need(TSV.read_text(encoding="utf-8") == text, f"{TSV.name} differs from recomputed binary evidence")
    print(f"audit194_g2_mgrdrop: {res + un} rows, resolved={res} unresolved={un} ({'written' if args.write else 'ok'})")


if __name__ == "__main__":
    main()

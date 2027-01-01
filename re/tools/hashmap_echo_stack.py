"""Resolve and verify the dispatch, function update and parser around a local input echo."""

import hashlib
import struct
import subprocess

import capstone

from hashmap_order_static import parse_elf_sections, parse_fdes
from id_lifetime_analysis import require
from player_transport_names import client_impl

ORIG = dict(tick=0x459F20, remote=0x3E2830, setter=0x455E30, parser=0x4ED670)
RET = [0x45A144, 0x3E4082, 0x455EDE]
NAMES = {
    "remote": "<gw2_rebuild::graphwar_remote_event_handler::GraphwarRemoteEventHandler>::handle_server_remote_event",
    "setter": "<gw2_rebuild::graphwar_function_manager::GraphwarFunctionManager>::set_function",
    "from_text": "<gw2_rebuild::math_function::MathFunction>::from_text",
    "parser": "<gw2_rebuild::math_function::MathFunction>::new",
}
RX = ["regex::GroupInfo", "regex::DfaCache", "regex::DfaCache"]


def methods(image, orig):
    data = image.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    sections = parse_elf_sections(data)
    if orig:
        require(sha == "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187", "unexpected Linux library")
        bounds = dict(parse_fdes(data, sections[".eh_frame"]))
        spans = {name: (addr, bounds[addr]) for name, addr in ORIG.items()}
    else:
        tab = subprocess.check_output(["nm", "-C", "-S", "--defined-only", str(image)], text=True)
        spans = {}
        rows = [parts for line in tab.splitlines() if len(parts := line.split(maxsplit=3)) == 4]
        owner = client_impl(((a, n) for a, _, _, n in rows), legacy=False)
        chain = {"tick": owner + "::tick", "dispatch": owner + "::dispatch", **NAMES}
        for key, name in chain.items():
            matches = [(a, size) for a, size, _, n in rows if n == name]
            if not matches and key in ("dispatch", "from_text"):
                continue
            [(addr, size)] = matches
            a = int(addr, 16)
            spans[key] = (a, a + int(size, 16))
    va, off, _ = sections[".text"][3:6]
    start, size = sections[".rela.dyn"][4:6]
    slots = {a: d for a, typ, d in struct.iter_unpack("<QQq", data[start:start+size]) if typ == 8}
    cs = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    cs.detail = True
    keys = list(spans)
    found = []
    for outer, inner in zip(keys, keys[1:]):
        lo, hi = spans[outer]
        dest = spans[inner][0]
        callers = []
        # Candidate call sites only. Each runtime callee must independently
        # report the post-call return PC; a register guess alone never suffices.
        candidate = None
        for ins in cs.disasm(data[lo-va+off:hi-va+off], lo):
            ops = ins.operands
            ret = ins.address + ins.size
            if not ops:
                continue
            ref = ops[-1]
            rip = ref.type == capstone.CS_OP_MEM and ref.mem.base == capstone.x86.X86_REG_RIP
            indirect = rip and slots.get(ret + ref.mem.disp) == dest
            if ins.mnemonic == "call" and (
                indirect or (ref.type == capstone.CS_OP_IMM and ref.imm == dest)
                or (ref.type == capstone.CS_OP_REG and candidate == ref.reg)
            ):
                callers.append(ret)
            if candidate in ins.regs_access()[1]:
                candidate = None
            if ins.mnemonic == "mov" and indirect and ops[0].type == capstone.CS_OP_REG:
                candidate = ops[0].reg
        require(bool(callers), f"no matching calls {outer} -> {inner}")
        found.append(callers)
    return sha, {k: v[0] for k, v in spans.items()}, found


# The test inputs come from bot_opening_truth case 1. Compare inside the
# existing observer and keep only return RVAs. Do not record argument values.
RESET = '{"FunctionUpdateRequest":{"player_id":229,"function":""}}'
ECHO = '{"FunctionInfo":{"owner_id":231,"function":"","corrected_function":null}}'

SCOPE = """
let echoGate = 0;
const echoStack = [];
function echoWindow(role, dir, text) {
    if (role !== 'main' || !['m1_play_active','m1_before_exit'].includes(currentPhase)) return;
    if (dir === 'tx' && text === CFG.echo_reset) echoGate = 1;
    if (dir === 'rx' && echoGate === 1 && text === CFG.echo_rx) echoGate = 2;
    if (dir === 'tx' && text.startsWith('{"ConnectionRemoved":')) echoGate = 0;
}
function echoSites() {
    for (const rva of CFG.echo_sites) {
        Interceptor.attach(modBase.add(rva), {
            onEnter() {
                if (echoGate !== 2 || !['m1_play_active','m1_before_exit'].includes(currentPhase)) return;
                if (roleOf(Process.getCurrentThreadId()) !== 'main') return;
                const ret = this.returnAddress;
                if (ret.compare(modBase) < 0 || ret.compare(modEnd) >= 0)
                    throw new Error('handoff return outside image');
                this._echoFrame = [rva, ret.sub(modBase).toUInt32()];
                echoStack.push(this._echoFrame);
            },
            onLeave() {
                if (this._echoFrame && echoStack.pop() !== this._echoFrame)
                    throw new Error('unbalanced handoff scope');
            },
        });
    }
}
"""


def check_path(target, entries, candidates, path):
    expected = list(entries.values())[1:]
    require([k for k, _ in path] == expected, "not the dispatch/setter/parser nesting")
    returns = [r for _, r in path]
    require(len(returns) == len(candidates) and all(r in c for r, c in zip(returns, candidates)),
            "wrong callee or return PCs")
    if target == "original":
        require(returns == RET, "expected normal read and absent correction branch")
    else:
        require(len(candidates[0]) == 2 and returns[0] == candidates[0][0], "expected normal event branch")
    return " ".join(f"{k:x}/{r:x}" for k, r in path)



def prepare(image, target, cfg):
    sha, entries, candidates = methods(image, target == "original")
    cfg.update(echo_sites=list(entries.values())[1:], echo_rx=ECHO, echo_reset=RESET)
    print(target, "handoff image", sha[:12], flush=True)
    return entries, candidates

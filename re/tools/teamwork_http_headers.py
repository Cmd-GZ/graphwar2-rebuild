"""Verify six M6 Set B boundaries using the supplied Linux and Intel Mac images."""
from bisect import bisect_right
from collections import defaultdict
from difflib import SequenceMatcher
from hashlib import sha256
import re

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from v2_task_d12_calls import LinuxElf, REPO_ROOT, check
from v3_gap_b5_game_server import MachO64

STD = "<std::hash::random::RandomState as core::hash::BuildHasher>::hash_one::<"
HTTP = "http::header::map::hash_elem_using::<"
HEADER = "http::header::name::HeaderName>"
MAP = "http-1.1.0/src/header/map.rs"
# Mach-O symbol, direct sites, callers, one verified call on each side, Linux location in caller.
SITES = {
    0x53bf80: (0x1b0ca0, STD + "&(http::uri::scheme::Scheme, http::uri::authority::Authority)>",
               15, 12, 0x54c27e, 0x1b8ec8, "hyper-util-0.1.6/src/client/legacy/pool.rs", 307),
    0x53c1e0: (0x1b0b30, STD + "&alloc::string::String>", 3, 2, 0x5a5be7, 0x1d252b, None, None),
    0x53c350: (0x1b0f00, STD + "&str>", 6, 6, 0x557dba, 0x1aa653, "reqwest-0.12.5/src/proxy.rs", 839),
    0x53cde0: (0x1afee0, HTTP + "http::header::name::HdrName>", 1, 1, 0x575420, 0x1ab46e, MAP, 1471),
    0x53d1a0: (0x1afc30, HTTP + HEADER, 10, 10, 0x53d4c2, 0x1ad701, MAP, 1166),
    0x678ab0: (0x2e8d00, HTTP + HEADER, 11, 11, 0x678dc7, 0x2e7ff5, MAP, 1166),
}
REF_CONTROLS = (0x1b0290, 0x2e8fb0)
CALLERS = {
    0x1b8ec8: "(http::uri::scheme::Scheme, http::uri::authority::Authority)",
    0x1d252b: "HashMap<alloc::string::String, reqwest::proxy::ProxyScheme,",
    0x1aa653: "<reqwest::proxy::Proxy>::is_match",
    0x1ab46e: "<http::header::name::HdrName>::from_bytes::",
    0x1ad701: "HeaderMap>::try_entry2::<" + HEADER,
    0x2e7ff5: "HeaderMap>::try_entry2::<" + HEADER,
}


def _direct(data, start, starts, wanted):
    # Positive evidence only. Exclude indirect references from these counts.
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.skipdata = True
    out = defaultdict(dict)
    for pc, _, mnemonic, op in md.disasm_lite(data, start):
        if mnemonic == "call" and op.startswith("0x") and (to := int(op, 16)) in wanted:
            out[to][pc] = starts[bisect_right(starts, pc) - 1]
    return out


def _shape(seq):
    body, literals, branches = [], [], []
    for i in seq:
        m, op = i.mnemonic, i.op_str
        if m in ("push", "pop", "int3", "nop") or (m, op) == ("mov", "rbp, rsp"):
            continue
        if m in ("add", "sub", "lea") and op.startswith("rsp,"):
            continue
        if m.startswith("j") or m in ("call", "ret"):
            branches.append(m)
            op = "@"
        op = re.sub(r"\[(?:rbp|rsp)[^]]*\]", "[stack]", op)
        op = re.sub(r"\[rip[^]]*\]", "[pc]", op)
        body.append((m, op))
        literals.extend(re.findall(r"0x[0-9a-f]+|\b[0-9]\b", op))
    return body, literals, branches


def _matches(left, right):
    if left[1:] != right[1:]:
        return False
    if left[0] == right[0]:
        return True
    # Only the URI tuple and HdrName differ after normalization. Require their
    # exact paired lengths and counts of matched tokens, not a broad threshold.
    def shared(x, y):
        return sum(k.size for k in SequenceMatcher(None, x, y, autojunk=False).get_matching_blocks())
    seq, other = left[0], right[0]
    counts = (len(seq), len(other), shared([m for m, _ in seq], [m for m, _ in other]), shared(seq, other))
    return counts in {(147, 150, 146, 138), (226, 226, 225, 220)}


def verify(elf, mac=None):
    """Return {Linux VA: (class, sub, name, Mac VA)}. Attribution is observational."""
    if mac is None:
        mac = MachO64(REPO_ROOT / ".reference/macos/libgraphwarrust-x86_64.dylib", "x64")
    check(sha256(mac.data).hexdigest() == "eabe28f631648a491d8a4ba9e2450f06969edf9d1bb908bacae4877b4b50bbc6",
          "unexpected Intel Mac sample")
    sec = elf.secs[".text"]
    lc = _direct(elf.rd(sec["addr"], sec["size"]), sec["addr"], elf.fde_lo, SITES)
    first, last = mac.sorted_addrs[0], mac.sorted_addrs[-1]
    mas = {t[0] for t in SITES.values()}
    mc = _direct(mac.data[mac.v2o(first):mac.v2o(last) + 64], first, mac.sorted_addrs, mas)
    shapes = {p: _shape(mac.disasm_sym(p)) for p in mas.union(REF_CONTROLS)}
    for ref in REF_CONTROLS:
        check(mac.by_addr[ref] == [HTTP + "&" + HEADER] and
              ("mov", "rbx, qword ptr [rsi]") in shapes[ref][0], f"bad control {ref:#x}")
    out = {}
    for a, (p, name, n, k, call, mc_site, path, line) in SITES.items():
        check(mac.by_addr[p] == [name] and elf.fde_of(a)[0] == a, hex(a))
        for sites, pc in ((lc[a], call), (mc[p], mc_site)):
            check((len(sites), len(set(sites.values()))) == (n, k) and pc in sites, f"callers {a:#x}")
        if path:
            check(any(f.endswith("/" + path) and ln == line
                      for f, ln, _ in elf.fn_locations(lc[a][call])), f"caller {a:#x}")
        check(CALLERS[mc_site] in mac.by_addr[mc[p][mc_site]][0], f"Mac caller {mc_site:#x}")
        shape = _shape(elf.disasm_fde(a))
        matches = {q for q, candidate in shapes.items() if _matches(shape, candidate)}
        check(matches == {q for q in shapes if mac.by_addr[q] == [name]}, f"{a:#x}: {matches}")
        check({q for q in matches if len(mc[q]) == n} == {p}, f"{a:#x}: copy mismatch")
        if name == HTTP + HEADER:
            check(shape[0][0] == ("mov", "rbx, rsi") and shape[0] == shapes[p][0], hex(a))
        cls, sub = ("na:std-mono", "spec-hash") if name.startswith(STD) else ("na:other", "third-party")
        out[a] = (cls, sub, name, p)
    return out


if __name__ == "__main__":
    for addr, row in verify(LinuxElf(REPO_ROOT / ".reference/game/libgraphwarrust.so")).items():
        print(hex(addr), row[0], row[1], row[2], hex(row[3]), sep="\t")

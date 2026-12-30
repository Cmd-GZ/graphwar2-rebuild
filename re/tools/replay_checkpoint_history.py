#!/usr/bin/env python3
"""Run the replay table constructors and endpoint queries in the local desktop archive.

Use the Windows x64 and Mach-O slices pinned by desktop_history.tsv. Supply
the same Linux-decoded event fields to each constructor, never entire replays
from another build. Keep the originals' sorting, deduplication and searches.
"""

from argparse import ArgumentParser
from bisect import bisect_right
from collections import Counter
from hashlib import sha256
from itertools import combinations, combinations_with_replacement
from pathlib import Path
import re
from struct import pack
from subprocess import check_output

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_ARM, CS_MODE_64, CS_OP_IMM

from desktop_history import RUST, release_path, releases
from macos_replay_oracle import DATA, STATE, Replay, samples
from macos_symbols import fat_slices
from replay_player_oracle import tables
from win_names import PE as Coff
from windows_machine import WindowsMachine
from windows_pe_check import PE


TABLE = Path(__file__).resolve().parents[1] / "fixtures/replay_checkpoint_history.tsv"
EARLY = {"2.0.45", "2.0.47", "2.0.48", "2.0.50"}
METHODS = {
    "root": ("18graphwar_root_node", "16GraphwarRootNode", "22process_button_pressed"),
    "new": ("22graphwar_replay_player", "20GraphwarReplayPlayer", "3new"),
    "player": ("22graphwar_replay_player", "20GraphwarReplayPlayer", "24get_next_clip_checkpoint"),
    "backend": ("16graphwar_backend", "15GraphwarBackend", "24get_next_clip_checkpoint"),
}


def require(ok, where):
    if not ok:
        raise ValueError(where)


def role(name):
    for key, (module, owner, fn) in METHODS.items():
        legacy = rf"_ZN12graphwarrust{module}{owner}{fn}17h[0-9a-f]{{16}}E"
        v0 = rf"_RNvM(?:s[0-9a-zA-Z]*_)?NtCs[0-9a-zA-Z]+_12graphwarrust{module}NtB[0-9a-zA-Z]+_{owner}{fn}"
        if re.fullmatch(legacy, name) or re.fullmatch(v0, name):
            return key
    return None


def sites(symbols, expected):
    found = {}
    for addr, name in symbols:
        if not any(text in name for text in ("GraphwarReplayPlayer", "GraphwarBackend", "GraphwarRootNode")):
            continue
        label = role(name)
        if label:
            require(label not in found, f"duplicate {label}")
            found[label] = addr
    require(found.keys() == expected, (found, expected))
    return found


def growth_target(code, address, arm):
    """The first return follows five direct calls to the same Vec<u32> helper."""
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    calls = Counter()
    for ins in md.disasm(code, address):
        if ins.mnemonic == "ret":
            break
        if ins.mnemonic in ("bl", "call") and ins.operands[0].type == CS_OP_IMM:
            calls[ins.operands[0].imm] += 1
    else:
        raise ValueError(f"missing return in new at {address:#x}")
    grow, = [pc for pc, count in calls.items() if count == 5]
    return grow


def mach_methods(path, arch, owner):
    command = ["llvm-objdump", "--macho", "--arch=" + arch]
    listing = check_output([*command, "--function-starts=both", path], text=True)
    entries = {int(pc, 16): name for pc, name in
               re.findall(r"^([0-9a-f]{16})(?: ([^\n]*))?$", listing, re.M)}
    names = ((pc, name.removeprefix("_")) for pc, name in entries.items())
    points = sites(names, {"new", "root", owner})
    indirect = check_output([*command, "--indirect-symbols", path], text=True)
    stubs = indirect.split("(__TEXT,__stubs)", 1)[1].split("Indirect symbols", 1)[0]
    symbol, = re.findall(r"^(0x[0-9a-f]+)\s+[0-9]+\s+_memcpy$", stubs, re.M)
    return points, sorted(entries), int(symbol, 16)


def mach_query(code, addr, arch, backend):
    """Compare 56–60 after removing the optional-slot guard in 57 and 60."""
    if arch == "arm64":
        if backend:
            md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
            prefix = [(op, arg) for _, _, op, arg in md.disasm_lite(code[:12], addr)]
            require(prefix == [("ldr", "x8, [x0]"), ("cmp", "x8, #2"),
                               ("b.eq", f"#{addr + 0x78:#x}")], prefix)
            code = code[12:]
        require(len(code) == 148, len(code))
        return code
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    ins = [(pc, op, arg) for pc, _, op, arg in md.disasm_lite(code, addr)]
    if backend:
        require([(op, arg) for _, op, arg in ins[:4]] ==
                [("cmp", "dword ptr [rdi], 2"), ("jne", hex(addr + 8)), ("xor", "eax, eax"), ("ret", "")],
                ins[:4])
        ins = ins[4:]
    body = [row for row in ins if row[1] != "nop"]
    require(len(body) == 34, len(body))
    indexes = {row[0]: i for i, row in enumerate(body)}
    return [(op, indexes[int(arg, 16)] if op.startswith("j") else arg) for _, op, arg in body]


def inspect_root(points, data, arm):
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    queries = {q: k for k, q in points.items() if k in ("player", "backend")}
    hits = []
    for pc, _, op, operand in md.disasm_lite(data, points["root"]):
        if op in ("call", "bl") and re.fullmatch("#?0x[0-9a-f]+", operand):
            target = int(operand.lstrip("#"), 16)
            if target in queries:
                hits.append((pc, queries[target]))
    (call, owner), = hits
    require(owner == ("backend" if "backend" in points else "player"), (call, owner))
    return call


def mac_machine(tag, version, path, arch, data, bodies):
    backend = version in EARLY or tag in ("m57", "m60")
    owner = "backend" if backend else "player"
    points, starts, copy = mach_methods(path, arch, owner)
    new, query = points["new"], points[owner]
    grow = growth_target(data[new:starts[bisect_right(starts, new)]], new, arch == "arm64")
    require(grow in starts, f"{tag} {arch} growth")
    if tag in ("m56", "m57", "m60"):
        code = data[query:starts[bisect_right(starts, query)]]
        bodies[arch, tag] = mach_query(code, query, arch, backend)
    root = points["root"]
    points["call"] = inspect_root(points, data[root:starts[bisect_right(starts, root)]], arch == "arm64")
    vm = Replay(tag, arch, data, new, query, backend, grow, copy)
    return vm, points, grow, copy


class Windows(WindowsMachine):
    """Map one DLL and intercept only vector growth and the imported byte copy."""

    def __init__(self, path, tag, bodies):
        self.path = path
        super().__init__()
        self.points = sites(((pc, n) for pc, ns in self.text.items() for n in ns), set(METHODS))
        ends = dict(Coff(path).pdata_funcs())

        def body(addr):
            start = addr - self.pe.image_base
            return self.pe.read(start, ends[start] - start)

        self.points["call"] = inspect_root(self.points, body(self.points["root"]), False)
        self.new = self.points["new"]
        self.grow = growth_target(body(self.new), self.new, False)
        require(self.grow in self.text, "unidentified Windows growth helper")
        if tag in ("w56", "w57", "w60"):
            require(self.points["call"] == self.points["root"] + 0x13AF, f"{tag} caller offset")
            for key in ("player", "backend"):
                data = body(self.points[key])
                require(len(data) == 115, (key, len(data)))
                bodies[key, tag] = data
        self.state = self.alloc(96)
        self.vec = self.alloc(24)
        self.data = self.alloc(2048 * 80)
        self.storage = [self.alloc(2049 * 4) for _ in range(2)]
        self.hook(self.grow, self.expand)
        self.copies = 0
        slot, = [slot for _, name, slot in self.pe.imports() if name == "memcpy"]
        self.copy_slot = self.pe.image_base + slot
        address = self.alloc(16)
        self.wq(self.copy_slot, address)
        self.hook(address, self.copy)
        self.wq(self.state, 2)
        self.wq(self.state + 72, 0xDEAD0000000)
        self.wq(self.state + 80, 1)
        require(self.lookup("backend", 0) is None, "missing replay")

    def specimen(self):
        return PE(self.path)

    def expand(self, ptr, *_):
        require(self.SP - 0x240 <= ptr < self.SP and self.slots < 2, "unexpected Vec growth")
        require(self.rd(ptr, 16) == pack("<QQ", 0, 4), "Vec<u32> initial state")
        self.wr(ptr, pack("<QQ", 2049, self.storage[self.slots]))
        self.slots += 1

    def copy(self, dest, src, size, _):
        for ptr in (dest, src):
            require((self.HEAP <= ptr <= self.free - size or self.SP - 0x6000 <= ptr <= self.SP - size),
                    "copy outside sort buffers")
        if size:
            self.wr(dest, self.rd(src, size))
        self.copies += 1
        return dest

    def lookup(self, key, now):
        tag, value = self.invoke(self.points[key], self.state, now)
        require(tag & 0xFFFFFFFF in (0, 1), "invalid option")
        return value & 0xFFFFFFFF if tag & 1 else None

    def check(self, data, case):
        self.slots = 0
        n = case["count"]
        self.wr(self.state, b"\x55" * 96)
        self.wr(self.vec, pack("<QQQ", n, self.data, n))
        if data:
            self.wr(self.data, data)
        self.invoke(self.new, self.state, self.vec)
        require(self.rd(self.state, 16) == bytes(8) + b"\x55" * 8, "cursor")
        require(self.rd(self.state + 16, 24) == self.rd(self.vec, 24), "events")
        require(self.rd(self.state + 88, 4) == bytes(4), "playback")
        require(tables(self, self.state) == {k: case[k] for k in ("checkpoints", "clips")}, "tables")
        for key in ("player", "backend"):
            for now, end in case["lookups"]:
                require(self.lookup(key, now) == end, (key, now, end))


def first_equal(values, tick):
    """Earlier builds return the item after the first equality *encountered*."""
    lo, hi = 0, len(values)
    while lo < hi:
        mid = (lo + hi) // 2
        if values[mid] == tick:
            lo = mid + 1
            break
        if values[mid] < tick:
            lo = mid + 1
        else:
            hi = mid
    return values[lo] if lo < len(values) else None


def boundaries():
    domain = (0, 1, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFE, 0xFFFFFFFF)
    probes = sorted({n + d for n in domain for d in (-1, 0, 1) if 0 <= n + d <= 0xFFFFFFFF})
    for size in range(7):
        for values in combinations(domain, size):
            yield values, probes, False
        # Inject repeated values directly, after construction. No valid table has these.
        for values in combinations_with_replacement(range(3), size):
            if len(set(values)) < size:
                yield values, range(4), True


def synthetic(vm, key, early):
    windows = isinstance(vm, Windows)
    state, addr = (vm.state, vm.data) if windows else (STATE, DATA)
    vm.uc.mem_write(state, bytes(8))
    unique = duplicates = distinguishing = 0
    for values, probes, repeated in boundaries():
        n = len(values)
        vm.uc.mem_write(state + 64, pack("<3Q", n, addr if n else 4, n))
        if n:
            vm.uc.mem_write(addr, pack(f"<{n}I", *values))
        for tick in probes:
            idx = bisect_right(values, tick)
            right = values[idx] if idx < n else None
            first = first_equal(values, tick)
            observed = vm.lookup(key, tick) if windows else vm.lookup(tick)
            require(observed == (first if early else right), (key, values, tick, observed))
            if repeated:
                duplicates += 1
                distinguishing += first != right
            else:
                unique += 1
                require(first == right, (values, tick))
    require((unique, duplicates, distinguishing) == (640, 304, 58), "boundary coverage")


def machines(tag, row, bodies):
    path = release_path(row, RUST)
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == row["rust_sha256"], f"{tag} DLL or dylib changed")
    if row["os"] == "windows":
        m = Windows(path, tag, bodies)
        yield "x86_64", m, m.points, m.grow, m.copy_slot
    else:
        slices = {"x86_64": raw} if tag == "m45" else fat_slices(raw)
        for arch, data in slices.items():
            yield arch, *mac_machine(tag, row["project_version"], path, arch, data, bodies)


def check():
    corpus = list(samples())
    counts = (sum(case["count"] for _, case in corpus),
              *(sum(len(c[k]) for _, c in corpus) for k in ("checkpoints", "clips", "lookups")))
    require(counts == (103183, 2754, 1591, 5568), counts)
    print("401 projected replays per constructor, events/checkpoints/clips/lookups:", counts)
    rows = ["build\tarch\tnew\tgrow\tmemcpy_stub_or_iat\troot\tcall\tbackend\tplayer\tinjected_duplicates"]
    bodies = {}
    endpoints = Counter()
    for tag, row in releases().items():
        if row["os"] not in ("windows", "macos"):
            continue
        early = row["project_version"] in EARLY
        for arch, vm, points, growth, copy in machines(tag, row, bodies):
            for data, case in corpus:
                vm.check(data, case)
            if isinstance(vm, Windows):
                require(vm.copies == (0 if early else 34), f"{tag} sort copies")
            for key in ("backend", "player"):
                if key in points:
                    synthetic(vm, key, early)
                    endpoints[early] += 1
            pcs = [points["new"], growth, copy, points["root"], points["call"],
                   points.get("backend"), points.get("player")]
            line = [tag, arch, *(hex(p) if p is not None else "-" for p in pcs),
                    "first_match" if early else "upper_bound"]
            rows.append("\t".join(line))
            print(tag, arch, " + ".join(k for k in ("backend", "player") if k in points))
    require(len(rows) == 30 and endpoints == {True: 15, False: 24}, "release coverage")
    for key, os in (("backend", "w"), ("player", "w"), ("arm64", "m"), ("x86_64", "m")):
        x, y, z = (bodies[key, os + version] for version in ("56", "57", "60"))
        require(x == y == z, f"query code changed: {os} {key}")
    print("29 constructors, 39 queries, 640 unique-table and 304 injected tests per entry")
    return "\n".join(rows) + "\n"


def main():
    parser = ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true")
    action.add_argument("--write", action="store_true")
    args = parser.parse_args()
    result = check()
    if args.write:
        TABLE.write_text(result, encoding="ascii", newline="\n")
    else:
        require(result == TABLE.read_text(encoding="ascii"), "replay entry inventory changed")


if __name__ == "__main__":
    main()

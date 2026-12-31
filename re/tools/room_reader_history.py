"""Trace the Windows room readers, including return stores relative to both locks.

The synthetic input has valid GameInfo storage and no OS handles. The guest uses
its own Arc constructors, locks, String clone and result copy. Stop at unwrap.
"""

from argparse import ArgumentParser
from hashlib import sha256
import gc
from itertools import product
from pathlib import Path
import struct
from types import SimpleNamespace

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, UC_HOOK_MEM_READ
from unicorn import x86_const as X
from desktop_history import releases, release_path, RUST
from itch_reference import require
from pending_state_history import check_producer
from team_balance_layout import normalize
from windows_machine import WindowsMachine
from windows_pe_check import load_dll

ERROR = b"called `Result::unwrap()` on an `Err` value"
FILE = b"src/graphwar_game_server.rs"
CASES = {
    "default": (b"", 0),
    "reserved_empty": (b"", 19),
    "utf8": ('房间 "一"'.encode(), 7),
    "nul": (b"A\0B", 5),
}
TABLE = Path(__file__).resolve().parents[1] / "fixtures/room_readers.tsv"
TARGET = ("184:40", "189:67", "193:31")
EARLY = ("162:40", "167:67", "171:31")
# Variant, output after both releases, reverse releases, locations, get size.
CONTROLS = {
    "baseline": (True, False, ("156:33", "161:50", "165:42"), 909),
    "eager": (True, False, ("184:40", "189:67", "193:42"), 909),
    "named": (False, True, ("184:40", "189:67", "193:42"), 682),
    "deferred": (False, False, ("184:40", "190:67", "194:38"), 728),
    "candidate": (False, False, TARGET, 715),
    "other": (False, False, TARGET, 715),
    "interpolated": (False, False, TARGET, 715),
}
LEGACY = {"w45", "w47", "w48", "w50"}


class Readers(WindowsMachine):
    def specimen(self):
        pe = load_dll(self.path, expect_sha=False)
        if self.original:
            require(pe.sha256 == self.digest, "Windows release")
        else:
            check_producer("win96", pe.data)
        return pe

    def sym(self, predicate):
        (pc,) = [
            pc for pc, names in self.text.items() if any(predicate(n) for n in names)
        ]
        return pc

    def allocator_site(self, kind):
        return self.sym(
            lambda n: n == "__rust_" + kind or n.endswith("___rust_" + kind)
        )

    def alloc(self, size, align=16):
        p = super().alloc(size, align)
        if getattr(self, "tracking", False):
            self.allocations.append((p, size, align))
        return p

    def proc(self, name):
        base = "_ZN12graphwarrust" if self.original else "_ZN11gw2_rebuild"
        prefix = (
            base
            + "20graphwar_game_server18GraphwarGameServer"
            + str(len(name))
            + name
            + "17h"
        )
        return self.sym(lambda n: n.startswith(prefix))

    def instructions(self, pc):
        end = self.ends[pc]
        result = list(Cs(CS_ARCH_X86, CS_MODE_64).disasm(self.rd(pc, end - pc), pc))
        require(result[-1].address + result[-1].size == end, "decoded extent")
        return result

    def __init__(self, tag, path, digest=None):
        self.tag, self.path, self.digest = tag, path, digest
        self.original = digest is not None
        self.late, self.reverse, self.expected, self.size = (
            (False, False, EARLY if tag in LEGACY else TARGET, None)
            if self.original
            else CONTROLS[tag]
        )
        super().__init__()
        self.B = self.pe.image_base
        pdata, size = self.pe.data_dirs[3]
        self.ends = {
            self.B + a: self.B + b
            for a, b, _ in struct.iter_unpack("<III", self.pe.read(pdata, size))
        }
        self.allocs = self.memory_imports()
        self.new, self.query, self.get = map(
            self.proc, ("new", "is_game_info_updated", "get_game_info")
        )
        self.fail = self.sym(lambda n: "4core6result13unwrap_failed" in n)
        self.obj = self.alloc(160)
        self.invoke(self.new, self.obj, 1, 8341, 0)

        # Locate the handles from the guest constructor, then check their order.
        def arc(n):
            (p,) = [p for p, layout in self.allocs.items() if layout == (n, 8)]
            (off,) = [off for off in range(0, 160, 8) if self.rq(self.obj + off) == p]
            require(self.rd(p, 18) == struct.pack("<QQH", 1, 1, 0), "Arc")
            return p, off

        self.F, foff = arc(24)
        self.I, ioff = arc(96)
        require(
            (foff, ioff) == ((40, 32) if self.tag in LEGACY else (80, 72)),
            "room layout",
        )
        self.output = self.alloc(72)
        self.seed = self.rd(self.I + 24, 72)
        require(
            self.seed[:24] == struct.pack("<QQQ", 0, 1, 0)
            and self.rd(self.F + 18, 1) == bytes(1),
            "default state",
        )
        self.query_code = self.instructions(self.query)
        self.code = self.instructions(self.get)
        (self.name_call,) = [
            i.address
            for i in self.code
            if i.mnemonic == "call"
            and i.op_str.startswith("0x")
            and any(
                "String" in n and "clone" in n
                for n in self.text.get(int(i.op_str, 16), ())
            )
        ]
        self.clone = next(
            int(i.op_str, 16) for i in self.code if i.address == self.name_call
        )
        self.uc.hook_add(UC_HOOK_CODE, self.on_clone, begin=self.clone, end=self.clone)
        for start, n in ((self.F, 24), (self.I, 96), (self.output, 72)):
            self.uc.hook_add(
                UC_HOOK_MEM_WRITE, self.on_store, begin=start, end=start + n - 1
            )
        for start, n in ((self.I, 96), (self.obj + ioff, 8)):
            self.uc.hook_add(
                UC_HOOK_MEM_READ, self.on_info, begin=start, end=start + n - 1
            )
        self.uc.hook_add(
            UC_HOOK_MEM_READ, self.on_flag, begin=self.F + 18, end=self.F + 18
        )
        self.summary = dict(
            build=tag,
            flag_offset=hex(foff),
            info_offset=hex(ioff),
            query=self.rva(self.query),
            get=self.rva(self.get),
        )
        self.rows = []

    def record(self, key, value):
        assert self.summary.setdefault(key, value) == value, (key, value)

    def rva(self, pc):
        return hex(pc - self.B)

    def state(self):
        return (
            self.rd(self.F + 16, 1)[0],
            self.rd(self.I + 16, 1)[0],
            self.rd(self.F + 18, 1)[0],
        )

    def on_clone(self, uc, pc, *_):
        assert uc.reg_read(X.UC_X86_REG_RDX) == self.I + 24
        sp = uc.reg_read(X.UC_X86_REG_RSP)
        assert self.rq(sp) == self.name_call + 5
        self.log.append(("clone", self.rva(self.name_call), self.state()))

    def on_info(self, uc, access, addr, size, value, *_):
        self.touched_info = True

    def on_flag(self, uc, access, addr, size, value, *_):
        pc = uc.reg_read(X.UC_X86_REG_RIP)
        assert size == 1
        self.log.append(("read", self.rva(pc), self.state()))

    def on_store(self, uc, access, addr, size, value, *_):
        pc = uc.reg_read(X.UC_X86_REG_RIP)
        if self.output <= addr < self.output + 72:
            assert self.state()[:2] == ((0, 0) if self.late else (1, 1))
            assert self.log[-1][0] == ("I-" if self.late else "clone")
            assert self.kind == "get"
            self.stores.append((self.rva(pc), addr - self.output, size))
            return
        assert not self.I + 24 <= addr < self.I + 96
        assert size == 1
        if addr == self.F + 18:
            assert not value
            event = "clear"
        else:
            assert not value or value == 1
            event = {self.F + 16: "F", self.I + 16: "I"}[addr] + ("+" if value else "-")
        self.log.append((event, self.rva(pc), self.state()))

    def prepare(self, kind, initial, poison):
        self.kind = kind
        self.initial = initial
        self.wr(self.F + 16, bytes((0, bool(poison & 1), initial)))
        self.wr(self.I + 16, bytes((0, bool(poison & 2))))
        self.wr(self.I + 24, self.seed)
        self.wr(self.output, bytes([0xED]) * 72)
        self.log, self.stores, self.touched_info = [], [], False

    def stop_error(self, site, lock, method):
        sp = self.uc.reg_read(X.UC_X86_REG_RSP)
        reg = self.uc.reg_read
        assert reg(X.UC_X86_REG_RIP) == self.fail
        msg, n, err, vt = [reg(k) for k in self.ARGS]
        loc, ret = self.rq(sp + 40), self.rq(sp)
        assert method <= ret - 5 < self.ends[method]
        assert (
            self.rd(ret - 5, 1) == b"\xe8"
            and ret + struct.unpack("<i", self.rd(ret - 4, 4))[0] == self.fail
        )
        assert self.rq(err) == lock + 16 and self.rd(lock + 16, 2) == b"\1\1"
        assert n == len(ERROR) == 43 and self.rd(msg, n) == ERROR
        ptr, length, line, col = struct.unpack("<QQII", self.rd(loc, 24))
        assert length == len(FILE) and self.rd(ptr, length) == FILE
        assert 0 < line < 10000 and 0 < col < 500
        self.record(site + "_ret", self.rva(ret))
        self.record(site + "_location", self.rva(loc))
        self.record(site + "_line", f"{line}:{col}")
        self.record("message", self.rva(msg))
        self.record("vtable_" + ("F" if lock == self.F else "I"), self.rva(vt))

    def check_log(self, wanted):
        assert [event for event, pc, st in self.log] == wanted, (
            self.kind,
            self.log,
            wanted,
        )
        f, i, d = 0, 0, self.initial
        insns = {"get": self.code, "query": self.query_code}[self.kind]
        ops = {self.rva(ins.address): ins.mnemonic for ins in insns}
        for event, pc, st in self.log:
            assert st == (f, i, d), self.log
            if event.endswith("+"):
                assert ops[pc] == "lock cmpxchg"
            if event.endswith("-"):
                assert ops[pc] == "xchg"
            if event == "clear":
                assert ops[pc] == "mov"
            if event == "read":
                assert ops[pc] == "movzx"
            if event == "clone":
                assert ops[pc] == "call"

            if event == "F+":
                f = 1
            if event == "F-":
                f = 0
            if event == "I+":
                i = 1
            if event == "I-":
                i = 0
            if event == "read":
                assert f and not i
            if event == "clear":
                assert f and not i
                d = 0
            if event == "clone":
                assert f and i
            self.record(
                self.kind + "_" + event.replace("+", "_lock").replace("-", "_release"),
                pc,
            )
        assert self.state() == (f, i, d), self.log

    def add_row(self, initial, keep, poison, case, result):
        self.rows.append(
            dict(
                kind=self.kind,
                dirty=initial,
                keep=keep,
                poison={0: "-", 1: "F", 2: "I", 3: "FI"}[poison],
                case=case,
                outcome=result,
                states_before_each_access=" ".join(
                    event + "@" + pc + "/" + "".join(map(str, st))
                    for event, pc, st in self.log
                ),
                end_state="".join(map(str, self.state())),
                stores=len(self.stores),
            )
        )

    def reader(self, kind, initial, keep, poison, case):
        self.prepare(kind, initial, poison)
        is_get = kind == "get"
        data, reserve = CASES[case]
        cap = len(data) + reserve
        addr = self.alloc(cap, 1) if cap else 1
        if cap:
            self.wr(addr, data + b"#" * reserve)
            self.wr(self.I + 24, struct.pack("<QQQ", cap, addr, len(data)))
            # Different current_player_count, otherwise default snapshot fields.
            self.wr(self.I + 80, struct.pack("<I", 0x613DE084))
        snapshot = self.rd(self.I + 24, 72)
        allocated = set(self.allocs)
        method = self.get if is_get else self.query
        args = (self.output, self.obj, keep) if is_get else (self.obj,)
        fail = "F" if poison & 1 else "I" if is_get and poison & 2 else ""
        self.allocations = []
        self.tracking = True
        if fail:
            self.wq(self.SP, self.END)
            self.uc.reg_write(X.UC_X86_REG_RSP, self.SP)
            for reg, value in zip(self.ARGS, args):
                self.uc.reg_write(reg, value)
            self.uc.emu_start(method, self.fail, count=20000)
            self.stop_error(kind + fail, self.F if fail == "F" else self.I, method)
        else:
            result, _ = self.invoke(method, *args)
            if is_get:
                assert result == self.output
            else:
                assert result & 255 == initial
        self.tracking = False
        assert self.rd(self.I + 24, 72) == snapshot
        assert self.rd(self.F + 17, 1) == bytes([bool(poison & 1)]) and self.rd(
            self.I + 17, 1
        ) == bytes([bool(poison & 2)])
        assert self.touched_info == (is_get and fail != "F")
        added = set(self.allocs) - allocated
        expected = ["F+"]
        if is_get and fail != "F":
            if not keep:
                expected.append("clear")
            expected.append("I+")
        if not fail:
            release = ["I-", "F-"] if self.reverse else ["F-", "I-"]
            expected += ["clone", *release] if is_get else ["read", "F-"]
        self.check_log(expected)
        dirty = initial if not is_get or fail == "F" or keep else 0
        assert self.state() == (int(bool(fail)), int(fail == "I"), dirty)
        if is_get and not fail:
            n, p, length = struct.unpack("<QQQ", self.rd(self.output, 24))
            assert n == length == len(data)
            if data:
                assert self.allocations == [(p, n, 1)]
                assert added == {p} and p != addr and self.allocs[p] == (n, 1)
                assert self.rd(p, n) == data
                self.wr(addr, bytes(n))
                assert self.rd(p, n) == data
            else:
                assert not self.allocations and not added and p == 1
            assert (
                self.rd(self.output + 24, 42) == snapshot[24:66]
                and self.rd(self.output + 66, 6) == bytes([0xED]) * 6
            )
            assert {k for pc, a, b in self.stores for k in range(a, a + b)} == set(
                range(66)
            )
            self.record("get_first_dst", self.stores[0][0])
            self.record("get_last_dst", self.stores[-1][0])
            outcome = f"clone(len={n},cap={n}," + ("private)" if data else "ptr=1)")
        else:
            assert (
                not self.allocations
                and not self.stores
                and not added
                and self.rd(self.output, 72) == bytes([0xED]) * 72
            )
            outcome = "unwrap_" + fail if fail else str(result & 255)
        self.add_row(initial, keep, poison, case, outcome)

    def run(self):
        for initial, poison in product(range(2), range(4)):
            self.reader("query", initial, "-", poison, "default")
            for keep in range(2):
                for case in CASES if not poison else ["default"]:
                    self.reader("get", initial, keep, poison, case)
        assert (
            len(self.rows) == 36
            and sum(r["outcome"].startswith("unwrap_") for r in self.rows) == 16
        )
        assert self.summary["vtable_F"] != self.summary["vtable_I"]
        locs = tuple(self.summary[f"{s}_line"] for s in ("queryF", "getF", "getI"))
        require(locs == self.expected, (self.tag, locs, self.expected))
        assert not self.size or self.ends[self.get] - self.get == self.size, (
            self.tag,
            self.ends[self.get] - self.get,
        )
        self.record("cases", len(self.rows))
        self.record("get_size", self.ends[self.get] - self.get)
        self.record("query_size", self.ends[self.query] - self.query)
        self.record("trace", sha256(render(self.rows)).hexdigest())
        return self.summary


def render(rows):
    names = tuple(rows[0])
    lines = ["\t".join(names)]
    for row in rows:
        assert tuple(row) == names
        lines.append("\t".join(str(row[k]) for k in names))
    return ("\n".join(lines) + "\n").encode("ascii")


# In order of the nonlocal disp32/rel32 operands. A Location is bound to
# the pointer seen at the guest's failing call, not to a string search.
ROLES = {
    "get": (
        "panic_count clone lock slow getF_location message vtable_F unwrap lock slow "
        "getI_location message vtable_I unwrap wake wake slow slow guard guard "
        "drop_I guard cleanup cleanup drop_F resume cleanup"
    ).split(),
    "query": (
        "panic_count lock slow queryF_location message vtable_F unwrap wake slow "
        "drop_F resume cleanup"
    ).split(),
}
SYMS = {
    "lock": "5Mutex14lock_contended",
    "wake": "5Mutex4wake",
    "slow": "11panic_count17is_zero_slow_path",
    "resume": "_Unwind_Resume",
    "cleanup": "16panic_in_cleanup",
}


def bindings(vm, fn, fields, panic):
    destinations = {"unwrap": vm.fail, "clone": vm.clone}
    for role in (
        *SYMS,
        "guard",
        "vtable_F",
        "vtable_I",
        "message",
        "queryF_location",
        "getF_location",
        "getI_location",
    ):
        if role in SYMS:
            destinations[role] = vm.sym(lambda n: n.endswith(SYMS[role]))
        elif role == "guard":
            destinations[role] = vm.sym(
                lambda n: "drop_in_place$LT$std..sync..poison..mutex..MutexGuard$LT$"
                in n
                and "..graphwar_game_info..GameInfo$GT$$GT$17h" in n
            )
        else:
            destinations[role] = vm.B + int(vm.summary[role], 16)

    for key in ("F", "I"):
        drop, size, alignment, fmt = struct.unpack(
            "<4Q", vm.rd(destinations["vtable_" + key], 32)
        )
        require((size, alignment) == (16, 8), key)
        require(
            any("PoisonError" in n and "core..fmt..Debug" in n for n in vm.text[fmt]),
            ("format", key),
        )
        # The I destructor's surviving alias differs in the two images.
        name = (
            "bool$GT$"
            if key == "F"
            else (
                "..ServerBrokerRequestConnectionClient$GT$"
                if vm.original
                else "..graphwar_game_info..GameInfo$GT$"
            )
        )
        require(
            any(
                "drop_in_place" in n
                and "PoisonError" in n
                and "MutexGuard" in n
                and name in n
                for n in vm.text[drop]
            ),
            ("drop", key),
        )
        destinations["drop_" + key] = drop

    for off, role in zip(fields, ROLES[fn], strict=True):
        p = getattr(vm, fn) + off
        addr = p + 4 + struct.unpack("<i", vm.rd(p, 4))[0]
        if role == "panic_count":
            require((addr, vm.rq(addr)) == panic, (vm.tag, fn, off, role))
        else:
            require(addr == destinations[role], (vm.tag, fn, off, role))


def compare(vm, control):
    from win_names import PE

    pe = PE(vm.path)
    ptrs = [
        (name, vm.B + pe.sec_by_idx(idx)["vaddr"] + off)
        for name, off, idx, *_ in pe.symbols()
        if idx > 0 and name.endswith("11panic_count18GLOBAL_PANIC_COUNT")
    ]
    ((name, actual),) = [(n, v) for n, v in ptrs if n.startswith("_R")]
    (slot,) = [v for n, v in ptrs if n == "__imp_" + name]
    panic = slot, actual
    pic = SimpleNamespace(vm=vm.uc, arm=False, tag=vm.tag)
    result = {}
    for fn in ROLES:
        pc = getattr(vm, fn)
        n = vm.ends[pc] - pc
        image, fields = normalize(pic, pc, n)
        match = (image, fields) == control[fn] if control else True
        expect = fn == "query" or vm.tag in (
            "candidate",
            "other",
            "interpolated",
            "w60",
        )
        require(match == expect, (vm.tag, fn, n, len(fields)))
        if match:
            require(n == (245 if fn == "query" else 715), (fn, n))
            bindings(vm, fn, fields, panic)
        result[fn] = (image, fields)
    return result


def validate(rows):
    expected = {k for k, r in releases().items() if r["os"] == "windows"}
    require(
        len(rows) == 10 and {r["build"] for r in rows} == expected, "Windows inventory"
    )
    for r in rows:
        early = r["build"] in LEGACY
        require(int(r["cases"]) == 36, "cases")
        require(
            tuple(r[k + "_line"] for k in ("queryF", "getF", "getI"))
            == (EARLY if early else TARGET),
            "lock locations",
        )
        require(
            (int(r["get_size"]), int(r["query_size"]))
            == ((700, 248) if early else (715, 245)),
            "reader extents",
        )
        # The observed straight-line success paths use these increasing RVAs.
        for method, steps in (
            ("get", "F_lock clear I_lock clone first_dst last_dst F_release I_release"),
            ("query", "F_lock read F_release"),
        ):
            base = int(r[method], 16)
            points = [
                base,
                *(int(r[method + "_" + step], 16) for step in steps.split()),
                base + int(r[method + "_size"]),
            ]
            require(
                all(a < b for a, b in zip(points, points[1:])), (r["build"], method)
            )


def histories():
    rows = []
    for tag, r in releases().items():
        if r["os"] != "windows":
            continue
        vm = Readers(tag, release_path(r, RUST), r["rust_sha256"])
        rows.append(vm.run())
        if tag == "w60":
            original = compare(vm, None)
        del vm
        gc.collect()
    validate(rows)
    return render(rows), original


def main():
    require(__debug__, "use python without -O")
    ap = ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--dump", type=Path)
    players = ap.add_mutually_exclusive_group()
    players.add_argument(
        "--players", type=Path, help="win96 output of room_reader_build.sh"
    )
    players.add_argument("--player", type=Path, help="candidate DLL only")
    args = ap.parse_args()
    rows, original = histories()
    if args.dump:
        args.dump.write_bytes(rows)
    else:
        require(TABLE.read_bytes() == rows, "Windows reader traces")
    print("Windows originals: 10 × (20 returns + 16 unwrap stops)")
    if args.players:
        paths = {t: args.players / (t + ".dll") for t in CONTROLS}
    else:
        paths = {"candidate": args.player} if args.player else {}
    for tag, path in paths.items():
        vm = Readers(tag, path)
        info = vm.run()
        result = compare(vm, original)
        print(
            tag,
            info["get_size"],
            "bytes, normalized get match:",
            result["get"] == original["get"],
            "query match:",
            result["query"] == original["query"],
        )
        del vm
        gc.collect()


if __name__ == "__main__":
    main()

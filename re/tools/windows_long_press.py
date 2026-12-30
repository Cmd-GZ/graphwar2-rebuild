"""Execute historical long-press clocks and arcs without a running Godot process."""
import argparse
import json
from hashlib import sha256
from pathlib import Path
import re
from struct import pack, unpack

from capstone import Cs, CS_ARCH_X86, CS_MODE_64, CS_OP_IMM, CS_GRP_JUMP
from capstone.x86 import X86_REG_RIP, X86_OP_MEM
from unicorn import UC_HOOK_CODE
from unicorn import x86_const as x86

from desktop_history import releases, release_path, RUST
from windows_machine import WindowsMachine
from windows_pe_check import PE
from win_names import PE as Coff

ANIM = ("graphwar_long_press_animation", "GraphwarLongPressAnimation")
BUTTON = ("graphwar_button", "GraphwarButton")
TRAIT = ("_$LT$graphwarrust.." + "..".join(ANIM)
         + "$u20$as$u20$godot_core..gen..classes..control..re_export..IControl$GT$")
SUFFIX = re.compile(r"17h[0-9a-f]{16}E(?:\.llvm\.\d+)?$")
TIME = 1_000_000_000
CLOCK = [(11, 123), (15, 789)]
FIX = Path(__file__).resolve().parents[1] / "fixtures"
FIXTURE = FIX / "long_press_truth.jsonl"
LEDGER = FIX / "windows_long_press.tsv"
COMMON = ("button_down", "button_up", "draw", "ready", "process")
EARLY = {"w45", "w47", "w48", "w50"}


def require(ok, why):
    if not ok:
        raise ValueError(why)


def symbol(*parts):
    return "_ZN" + "".join(str(len(s)) + s for s in parts)


def stems(text):
    paths = {}
    for owner, funcs in ((("graphwarrust", *ANIM), ("start", "stop")),
                         (("graphwarrust", *BUTTON), ("button_down", "button_up")),
                         ((TRAIT,), ("ready", "process", "draw"))):
        for name in funcs:
            paths[symbol(*owner, name)] = name
    result = {}
    for pc, symbols in text.items():
        for raw in symbols:
            if "GraphwarLongPressAnimation" not in raw and "GraphwarButton" not in raw:
                continue
            stem = SUFFIX.sub("", raw)
            if stem in paths:
                key = paths[stem]
                require(key not in result, f"duplicate {key}")
                result[key] = pc
    return result


def bits(v):
    return unpack("<I", pack("<f", v))[0]


class Panic(Exception):
    pass


class Animation(WindowsMachine):
    def specimen(self):
        return PE(self.path)

    def __init__(self, tag, path):
        self.path = path
        self.tag = tag
        self.old = tag in EARLY
        self.button_time, self.animation_time = (0x58, 0x10) if self.old else (0x60, 0x18)
        super().__init__()
        self.points = stems(self.text)
        self.button = self.alloc(160)
        self.anim = self.alloc(96)
        self.cell = self.alloc(96)
        self.wq(self.cell + 24, 8)
        self.wq(self.anim + 8, 6)
        self.armed = self.anim + self.animation_time
        self.pressed = self.button + self.button_time
        expect = set(COMMON)
        if tag not in ("w56", "w60"):
            expect.update(("start", "stop"))
        require(self.points.keys() == expect, (tag, self.points))
        self.entries = []
        self.trace = []
        self.arcs = []
        self.calls = []
        self.values = []
        self.parents = []
        self.observe()
        for key in ("start", "stop"):
            if key in self.points:
                addr = self.points[key]
                self.uc.hook_add(UC_HOOK_CODE, lambda *_, k=key: self.entries.append(k), begin=addr, end=addr)

    def observe(self):
        md = Cs(CS_ARCH_X86, CS_MODE_64)
        md.detail = True
        ends = dict(Coff(self.path).pdata_funcs())
        targets = set()
        self.ops = {}
        for key, pc in sorted(self.points.items()):
            rva = pc - self.pe.image_base
            code = self.pe.read(rva, ends[rva] - rva)
            ops = list(md.disasm(code, pc))
            require(sum(i.size for i in ops) == len(code), key)
            self.ops[key] = ops
            for i in ops:
                if i.mnemonic == "call" and i.operands[0].type == CS_OP_IMM:
                    targets.add(i.operands[0].imm)
        for pc in sorted(targets):
            if pc in self.points.values():
                continue
            for n in sorted(self.text.get(pc, ())):
                n = SUFFIX.sub("", n)
                if n.endswith(("6option13unwrap_failed", "6result13unwrap_failed")):
                    kind = "option" if "6option" in n else "result"
                    self.hook(pc, lambda cx, *args, kind=kind: self.panic(cx, kind))
                    break
                suffixes = ("bind_mut", "deref_mut", "base_mut", "decrement_mut", "assert_constructed",
                            "clone", "from_obj_sys_weak", "check_rtti", "class_name", "as_str",
                            "ensure_object_alive", "drop", "now", "elapsed", "queue_redraw", "draw_arc_full",
                            "set_z_index", "get_parent", "owned_cast", "get_position", "get_size",
                            "singleton", "window_get_size_full", "get_global_position")
                which = [k for k in suffixes if n.endswith(str(len(k)) + k)]
                if which:
                    name, = which
                    self.hook(pc, lambda *args, name=name: self.godot(name, *args))
                    break

    def panic(self, cx, kind):
        p = cx if kind == "option" else self.rq(self.uc.reg_read(x86.UC_X86_REG_RSP) + 40)
        file, n, line, column = unpack("<QQII", self.rd(p, 24))
        require(n < 100 and self.rd(file, n) == b"src/graphwar_long_press_animation.rs", ("file", hex(file), n))
        raise Panic(line, column)

    def godot(self, kind, cx, dx, r8, r9):
        self.trace.append(kind)
        if kind == "bind_mut":
            require(dx == self.button + 32, "animation handle")
            self.wr(cx, pack("<QQQ", self.cell, self.anim, 8))
            return cx
        if kind == "decrement_mut":
            require(dx == self.cell + 16, "release")
            self.wr(cx, pack("<I", 3))
            return cx
        if kind == "deref_mut":
            return self.anim
        if kind == "base_mut":
            require(dx == self.anim, ("base", hex(dx)))
            self.wr(cx, pack("<5Q", 0, 0, 0, 6, 15))
            return cx
        if kind == "now":
            self.calls.append("now")
            return self.values.pop(0)
        if kind == "queue_redraw":
            self.calls.append(("redraw", self.rd(self.armed, 12)))
            return
        if kind == "set_z_index":
            self.calls.append(("z", dx))
            return
        if kind in ("from_obj_sys_weak", "clone", "class_name", "as_str", "singleton"):
            return (9 if kind == "singleton" else 6), 15
        if kind == "get_parent":
            parent = self.case["parents"][len(self.parents)]
            self.parents.append(parent)
            self.wr(cx, pack("<3Q", int(bool(parent)), parent, 17))
            return cx
        if kind == "owned_cast":
            require((dx, r8) == (self.parents[-1], 17), ("parent", dx, r8))
            self.wr(cx, pack("<3Q", int(dx != 2), dx, 17))
            return cx
        if kind in ("get_position", "get_size", "get_global_position"):
            pair = {"get_position": self.case["p"], "get_size": self.case["s"],
                    "get_global_position": (self.case["global_x"], 123.5)}[kind]
            for i, v in enumerate(pair):
                self.uc.reg_write(x86.UC_X86_REG_XMM0 + i, bits(v))
            return
        if kind == "window_get_size_full":
            return self.case["window_width"] & 0xffffffff, 456
        if kind == "elapsed":
            require(self.rd(cx, 12) == pack("<QI", 15, 789), "elapsed receiver")
            return divmod(self.case["elapsed_ns"], TIME)
        if kind == "draw_arc_full":
            sp = self.uc.reg_read(x86.UC_X86_REG_RSP)
            require(self.rd(self.armed + 8, 4) == pack("<I", 789), "animation stopped while drawing")
            args = [self.uc.reg_read(x86.UC_X86_REG_XMM0 + i) & 0xffffffff for i in (1, 2, 3)]
            args.extend(self.rq(sp + i) & 0xffffffff for i in (40, 48, 72))
            args.extend(unpack("<4I", self.rd(self.rq(sp + 64), 16)))
            args.extend((self.rq(sp + 56) & 0xffffffff, self.rq(sp + 80) & 0xff))
            self.arcs.append(args)
            return
        require(kind in ("drop", "check_rtti", "assert_constructed", "ensure_object_alive"), kind)

    def shape(self, key):
        """Mask rel32 calls and RIP displacements, retaining RIP-loaded constants."""
        out = bytearray()
        calls = []
        sites = {i.address for i in self.ops[key]}
        for i in self.ops[key]:
            data = bytearray(i.bytes)
            if i.group(CS_GRP_JUMP):
                require(i.operands[0].type == CS_OP_IMM and i.operands[0].imm in sites, key)
            if i.mnemonic == "call":
                require(len(data) == 5 and data[0] == 0xE8, "expected a direct call")
                names = self.text.get(i.operands[0].imm)
                require(names, "unidentified direct call")
                calls.append(tuple(sorted(SUFFIX.sub("", n) for n in names)))
                data[1:] = bytes(4)
            if any(op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP for op in i.operands):
                off = i.disp_offset
                require(off and data[off:off+4] == pack("<i", i.disp), "invalid RIP displacement")
                data[off:off+4] = bytes(4)
                if i.mnemonic != "lea":
                    out.extend(self.rd(i.address + i.size + i.disp, i.operands[-1].size))
            out.extend(data)
        return bytes(out), calls

    def invoke_on(self, key):
        self.invoke(self.points[key], self.button if key.startswith("button_") else self.anim)

    def lifecycle(self):
        self.invoke_on("ready")
        require(self.calls == [("z", 10)], "layer")
        button = pack("<QI", *CLOCK[0])
        started = pack("<QI", *CLOCK[1])
        stopped = pack("<QI", CLOCK[1][0], TIME)
        for present in (False, True):
            self.calls.clear()
            self.entries.clear()
            self.trace.clear()
            self.values = CLOCK[:] if present else CLOCK[:1]
            marker = pack("<QI", 83, TIME)
            self.wq(self.button + 24, int(present))
            self.wr(self.armed, marker)
            self.wr(self.pressed, marker)
            self.invoke_on("button_down")
            require(self.rd(self.pressed, 12) == button and not self.values, "button press clock")
            require(self.rd(self.armed, 12) == (started if present else marker), "animation clock")
            self.invoke_on("process")
            self.invoke_on("button_up")
            require(self.rd(self.pressed, 12) == pack("<QI", CLOCK[0][0], TIME), "button release")
            require(self.rd(self.armed, 12) == (stopped if present else marker), "animation release")
            self.invoke_on("process")
            expected = ["now"]
            if present:
                expected.extend(("now", ("redraw", started), ("redraw", started), ("redraw", stopped)))
            require(self.calls == expected, self.calls)
            require(self.trace.count("bind_mut") == 2 * present, "animation handle")
            require(self.entries == (["start", "stop"] if present and self.old else []), self.entries)

        if "start" in self.points:
            self.calls.clear()
            self.values = [CLOCK[1]]
            self.invoke_on("start")
            self.invoke_on("stop")
            require(self.calls == ["now", ("redraw", started), ("redraw", stopped)], "standalone start/stop")

    def frame(self, case):
        self.case = case
        self.arcs.clear()
        self.parents.clear()
        self.trace.clear()
        elapsed = case["elapsed_ns"]
        self.wr(self.armed, pack("<QI", 15, TIME if elapsed is None else 789))
        failure = None
        try:
            self.invoke_on("draw")
        except Panic as exc:
            failure = list(exc.args)
        require(failure == case["panic"], (self.tag, "panic", failure))
        require(self.arcs == case["arcs"], (self.tag, "arc words", elapsed))
        expected = TIME if case["stopped"] else 789
        require(self.rd(self.armed, 12) == pack("<QI", 15, expected), "stop condition")
        count = 0 if elapsed is None else 1 if case["parents"][0] != 2 else 2
        require(self.parents == case["parents"][:count], "parent reads")
        require(self.trace.count("elapsed") == int(elapsed is not None and not failure), "elapsed calls")


def check():
    cases = [json.loads(line) for line in FIXTURE.read_text().splitlines()]
    require((len(cases), sum(bool(c["panic"]) for c in cases), sum(len(c["arcs"]) for c in cases))
            == (26, 4, 42), "long-press control population")
    fields = (*COMMON, "start", "stop")
    rows = ["\t".join(("build", *fields, "button_calls_start_stop"))]
    shapes = {}
    for tag, row in releases().items():
        if row["os"] != "windows":
            continue
        path = release_path(row, RUST)
        require(sha256(path.read_bytes()).hexdigest() == row["rust_sha256"], tag)
        vm = Animation(tag, path)
        vm.lifecycle()
        for case in cases:
            vm.frame(case)
        points = vm.points
        line = (tag, *(hex(points[n]) if n in points else "-" for n in fields), str(int(vm.old)))
        rows.append("\t".join(line))
        if tag in ("w56", "w57", "w60"):
            shapes[tag] = [vm.shape(name) for name in COMMON]
            require(sum(len(calls) for _, calls in shapes[tag]) == 83, "call sites")
            require([len(vm.ops[key]) for key in COMMON] == [109, 103, 260, 27, 28], "method length")
        print(tag, "26 cases, 42 arcs, 4 unwrap locations,", "calls" if vm.old else "in button")
    require(len(rows) == 11, "expected ten DLLs")
    require(shapes["w56"] == shapes["w57"] == shapes["w60"], "unexpected method change")
    return "\n".join(rows) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true")
    action.add_argument("--write", action="store_true")
    args = parser.parse_args()
    result = check()
    if args.write:
        LEDGER.write_text(result, encoding="ascii", newline="\n")
    else:
        require(result == LEDGER.read_text(encoding="ascii"), "method addresses changed")

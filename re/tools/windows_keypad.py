"""Check Windows FunctionButtonManager subscriptions at the input and fire boundaries."""
import argparse
from collections import Counter
from hashlib import sha256
from pathlib import Path
import re
from struct import pack

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_OP_REG, X86_REG_RBP, X86_REG_RIP

from desktop_history import releases, release_path, RUST
from keypad_dispatch import EDIT, IGNORE, rows
from windows_machine import WindowsMachine
from windows_pe_check import PE
from win_names import PE as Coff

MODULE = ("function_button_manager", "FunctionButtonManager")
INPUT = ("graphwar_function_input", "GraphwarFunctionInput")
BACKEND = ("graphwar_backend", "GraphwarBackend")
CLOSURE = "_$u7b$$u7b$closure$u7d$$u7d$"
READY = ("_$LT$graphwarrust..graphwar_root_node..GraphwarRootNode$u20$as$u20$"
         "godot_core..gen..classes..node..re_export..INode$GT$")
NAMES = dict(zip(EDIT, ("clear", "delete_token_at_caret", "delete_token_after_caret",
                        "move_caret_left", "move_caret_right", "move_caret_home", "move_caret_end"), strict=True))
INSERT = "insert_text_at_caret"
SUFFIX = re.compile(r"17h[0-9a-f]{16}E(?:\.llvm\.\d+)?$")
BUSY = (1 << 64) - 1
LEDGER = Path(__file__).resolve().parents[1] / "fixtures/windows_keypad.tsv"


def require(ok, why):
    if not ok:
        raise ValueError(why)


def symbol(*parts):
    return "_ZN12graphwarrust" + "".join(str(len(s)) + s for s in parts)


def identify(text):
    names = {symbol(*INPUT, name): name for name in (*NAMES.values(), INSERT)}
    names[symbol(*MODULE, "new")] = "new"
    names[symbol(*MODULE, "new", CLOSURE)] = "callback"
    names[symbol(*BACKEND, "button_pressed")] = "backend"
    names[f"_ZN{len(READY)}{READY}5ready"] = "ready"
    result = {}
    for pc, aliases in text.items():
        for name in aliases:
            if "graphwarrust" not in name:
                continue
            key = SUFFIX.sub("", name)
            if key == symbol(*MODULE, "button_pressed"):
                raise ValueError("new direct keypad method")
            if key in names:
                role = names[key]
                require(role not in result, f"duplicate {role}")
                result[role] = pc
    require(result.keys() | {"new", "ready"} == set(names.values()), "incomplete method table")
    return result


class Keypad(WindowsMachine):
    def specimen(self):
        return PE(self.path)

    def __init__(self, tag, path):
        self.path = path
        self.tag = tag
        super().__init__()
        self.points = identify(self.text)
        self.manager = self.alloc(128)
        self.cap = self.alloc(8)
        self.cell = self.alloc(80)
        self.input = self.alloc(256)
        self.textbuf = self.alloc(256)
        self.fire_target = self.alloc(16)
        self.fire_slot = self.alloc(64)
        self.context = self.alloc(16)
        self.wq(self.fire_slot + 32, self.fire_target)
        self.wq(self.manager + 48, self.context)
        self.wq(self.manager + 56, self.fire_slot)
        self.wq(self.cap, self.manager)
        self.wq(self.cell + 24, 8)
        self.calls = []
        self.attach()
        for _, name, slot in self.pe.imports():
            if name == "memcmp":
                ptr = self.alloc(16)
                self.wq(self.pe.image_base + slot, ptr)
                self.hook(ptr, self.memcmp)

    def memcmp(self, a, b, n, _):
        require(n <= 256, "memcmp width")
        x, y = self.rd(a, n), self.rd(b, n)
        return (x > y) - (x < y)

    def attach(self):
        ends = dict(Coff(self.path).pdata_funcs())
        md = Cs(CS_ARCH_X86, CS_MODE_64)
        md.detail = True

        def disasm(role):
            pc = self.points[role]
            rva = pc - self.pe.image_base
            data = self.pe.read(rva, ends[rva] - rva)
            ops = list(md.disasm(data, pc))
            require(sum(i.size for i in ops) == len(data), role)
            return ops

        # Require an address load by the constructor and the actual closure in the FnMut slot.
        hits = []
        self.owner = "new" if "new" in self.points else "ready"
        ctor = disasm(self.owner)
        for index, i in enumerate(ctor):
            if (i.mnemonic == "lea" and i.operands[1].type == X86_OP_MEM
                    and i.operands[1].mem.base == X86_REG_RIP):
                table = i.address + i.size + i.disp
                if self.rq(table + 32) == self.points["callback"]:
                    hits.append((index, table))
        # The unwind path loads the same table to drop a boxed subscriber.
        require(len(hits) == 2 and hits[0][1] == hits[1][1], "subscriber vtable")
        index, self.table = hits[0]
        require((self.rq(self.table + 8), self.rq(self.table + 16)) == (8, 8), "closure layout")
        reg = ctor[index].operands[0].reg
        sites = []
        for i in ctor[index+1:hits[1][0]]:
            if reg in i.regs_access()[1] or (i.mnemonic == "call" and reg != X86_REG_RBP):
                break
            if (i.mnemonic == "mov" and i.operands[0].type == X86_OP_MEM
                    and i.operands[0].mem.disp == 8 and i.operands[0].mem.index
                    and i.operands[1].type == X86_OP_REG and i.operands[1].reg == reg):
                sites.append(i.address)
        self.store, = sites
        self.hook(self.fire_target, lambda *args: self.sink("fire", *args))
        ops = disasm("callback")
        targets = [i.operands[0].imm for i in ops if i.mnemonic == "call" and i.operands[0].type == X86_OP_IMM]
        for name in (*NAMES.values(), INSERT):
            target = self.points[name]
            require(targets.count(target) == 1, name)
            self.hook(target, lambda *args, name=name: self.sink(name, *args))
        require(self.points["backend"] not in targets, "direct backend call")
        for pc in sorted(set(targets)):
            for symbol_name in sorted(self.text.get(pc, ())):
                name = SUFFIX.sub("", symbol_name)
                if name.endswith("8bind_mut"):
                    self.hook(pc, self.bind)
                elif name.endswith("9deref_mut"):
                    self.hook(pc, lambda *_: self.input)
                elif name.endswith("13decrement_mut"):
                    self.hook(pc, self.decrement)
                elif "godot_core..obj..guards..GdMut" in name and name.endswith("4drop"):
                    self.hook(pc, lambda *_: require(self.loan() == BUSY, "guard release"))
                elif (name.endswith("4drop") and "godot_cell..guards..MutGuard" in name
                      or "drop_in_place" in name and "godot_core..obj..guards..GdMut" in name):
                    self.hook(pc, self.drop)
                elif name.endswith("22panic_already_borrowed"):
                    self.hook(pc, self.borrow_conflict)
                else:
                    continue
                break

    def loan(self):
        return self.rq(self.manager + 16)

    def bind(self, cx, dx, *_):
        require(self.loan() == BUSY and dx == self.manager + 64, "wrong bind")
        self.calls.append("bind")
        self.wr(cx, pack("<3Q", self.cell, self.input, 8))
        return cx

    def decrement(self, cx, dx, *_):
        require(dx == self.cell + 16, "wrong cell")
        self.drop()
        self.wr(cx, pack("<I", 3))
        return cx

    def drop(self, *_):
        require(self.loan() == BUSY, "early release")
        self.calls.append("drop")

    def sink(self, name, cx, dx, r8, _):
        require(self.loan() == BUSY, "callback lifetime")
        require(cx == (self.context if name == "fire" else self.input), "edit target")
        if name in (INSERT, "fire"):
            require((dx, r8) == (self.textbuf, len(self.raw)), "different span")
            require(self.rd(dx, r8) == self.raw, "changed command")
        self.calls.append(name)

    def borrow_conflict(self, *_):
        raise Busy

    def dispatch(self, key, busy=0):
        self.calls.clear()
        self.wq(self.manager + 16, busy)
        self.raw = key.encode("utf-8")
        require(len(self.raw) <= 256, "input too long")
        self.wr(self.textbuf, self.raw.ljust(256, b"!"))
        try:
            self.invoke(self.rq(self.table + 32), self.cap, self.textbuf, len(self.raw))
        except Busy:
            require(busy and not self.calls and self.loan() == busy, "wrong conflict")
            return
        require(not busy and self.loan() == 0, "borrow not balanced")
        if key in IGNORE:
            expected = []
        elif key == "fire":
            expected = ["fire"]
        else:
            expected = ["bind", NAMES.get(key, INSERT), "drop"]
        require(self.calls == expected, (self.tag, repr(key), self.calls, expected))
        return expected[1] if len(expected) == 3 else "fire" if expected else "skip"


class Busy(Exception):
    pass


def check():
    keys = sorted({r[1] for r in rows() if r[0] == "key"})
    require(len(keys) == 324, "missing keypad controls")
    expected = Counter({name: 1 for name in NAMES.values()})
    expected.update({INSERT: 305, "fire": 1, "skip": 11})
    lines = ["build\towner\tentry\tstore\tvtable\tcallback\tbackend_button_pressed"]
    for tag, row in releases().items():
        if row["os"] != "windows":
            continue
        path = release_path(row, RUST)
        require(sha256(path.read_bytes()).hexdigest() == row["rust_sha256"], tag)
        vm = Keypad(tag, path)
        for busy in (1, BUSY):
            for key in ("fire", "C", "toggle_mute", ""):
                vm.dispatch(key, busy)
        counts = Counter(vm.dispatch(key) for key in keys)
        require(counts == expected, (tag, counts))
        points = vm.points
        values = (points[vm.owner], vm.store, vm.table, points["callback"], points["backend"])
        lines.append("\t".join([tag, vm.owner, *map(hex, values)]))
        print(tag, vm.owner, "324 commands, 8 borrow conflicts")
    require(len(lines) == 11, "expected ten Windows releases")
    return "\n".join(lines) + "\n"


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
        require(result == LEDGER.read_text(encoding="ascii"), "subscriber addresses changed")

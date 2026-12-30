"""Execute the two revival loops, substituting the registry lookups and setter.

The .45 builds also have two additional calls, one per collection. Skip them at
the caller. Count only unmodified id loads, loans and reference releases.
"""

from argparse import ArgumentParser
from pathlib import Path
import capstone as cs
from struct import pack, unpack
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from desktop_history_vm import (
    BASE,
    MASK,
    arm,
    x,
    registers,
    Image,
    LOOKUP,
    images,
    local_image,
)
from opening_history import ALIVE, AND, GAME, TURN, body, owners, verify_lines
from itch_reference import require

LIFE = ("graphwar_life_manager", "GraphwarLifeManager", "set_alive")
G, L, S, T = tuple(BASE + 0x1000 * i for i in range(1, 5))
STOP = BASE + 0x100
STACK = BASE + 0x1E000
ST = BASE + 0x8000
TT = BASE + 0xA000
ROLES = {L: "L", S: "S", T: "T"}


def q(n):
    return pack("<Q", n)


def init_table(vm, rc, base, width, rows):
    # 32 slots, with a cloned suffix so the final group is readable.
    ctrl = bytearray([255] * 32)
    for index, key in rows:
        ctrl[index] = 0x37
        vm.mem_write(
            base - (index + 1) * width, pack("<I", key) + bytes([0xFD]) * (width - 4)
        )
    vm.mem_write(base, bytes(ctrl) + bytes(ctrl[:16]))
    vm.mem_write(rc + 48, pack("<4Q", base, 31, 28 - len(rows), len(rows)))


class Revival:
    def __init__(self, img, begin, size):
        self.img = img
        self.u = u = img.vm
        self.pc, self.sp, self.ret, args = registers(img)
        self.args = (
            *args,
            arm.UC_ARM64_REG_X3
            if img.arm
            else x.UC_X86_REG_R9
            if img.win
            else x.UC_X86_REG_RCX,
        )
        self.begin = begin
        self.end = begin + size
        calls, self.locations = body(img, begin, size)
        self.counted = img.tag in ("m45", "w45", "l45")
        self.actions = {}
        # L/S/T return Life/Soldier/Target handles. V is set_alive.
        # The d/D sites are recorded but the two callees are not executed.
        self.shape = "LSdVTDV" if self.counted else "LSVTV"
        md = (
            cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
            if img.arm
            else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
        )
        md.detail = True
        self.targets = {}
        # The Linux player can cache the setter in a register for each loop.
        self.indirect = {}
        for op in md.disasm(u.mem_read(begin, size), begin):
            if op.mnemonic not in ("call", "bl", "blr"):
                continue
            if op.operands[0].type == cs.CS_OP_REG:
                name = op.reg_name(op.operands[0].reg).upper()
                self.indirect[op.address] = getattr(
                    arm if img.arm else x,
                    ("UC_ARM64_REG_" if img.arm else "UC_X86_REG_") + name,
                )
            if len(self.actions) < len(self.shape):
                self.actions[op.address] = self.shape[len(self.actions)]
        require(len(self.actions) == len(self.shape), "call count")
        self.direct = dict(calls)
        u.mem_map(BASE, 0x20000)
        u.hook_add(UC_HOOK_CODE, self.handle, begin=begin, end=begin + size - 1)
        u.hook_add(UC_HOOK_MEM_READ, self.touch, begin=ST - 256, end=ST - 1)
        u.hook_add(UC_HOOK_MEM_READ, self.touch, begin=TT - 128, end=TT - 1)
        for rc in ROLES:
            u.hook_add(UC_HOOK_MEM_WRITE, self.touch, begin=rc, end=rc + 23)

    def get(self, p):
        return unpack("<Q", self.u.mem_read(p, 8))[0]

    def emit(self, *a):
        self.trace.append((self.u.reg_read(self.pc), *a))

    def handle(self, u, pc, n, _):
        require(self.begin <= pc < self.end, ("unhandled external", hex(pc)))
        if pc not in self.actions:
            return
        args = [u.reg_read(reg) for reg in self.args]
        label = self.actions[pc]
        dst = u.reg_read(self.indirect[pc]) if pc in self.indirect else self.direct[pc]
        require(
            dst and self.targets.setdefault(label, dst) == dst,
            ("unstable destination", label, hex(pc)),
        )
        if self.img.names is not None and label in "LSTV":
            key = LIFE if label == "V" else LOOKUP
            require(dst in self.img.names[key], (key, hex(dst)))
        if label in "LST":
            require(args[0] == G + 224, ("weak", args[0], pc))
            slot = {"L": L, "S": S, "T": T}[label]
            self.emit("get", label)
            require(self.get(slot) == 2, "previous count")
            u.mem_write(slot, q(3))
            u.reg_write(self.ret, slot)
        elif label == "V":
            require(
                args[0] == L + 24 and args[2] & 255 == 1 and args[3] & 0xFFFFFFFF == 0,
                ("setter", args),
            )
            self.emit("alive", args[1] & 0xFFFFFFFF)
        else:
            self.emit("extra", label)
        u.reg_write(self.pc, pc + n)

    def touch(self, u, ty, ptr, n, v, _):
        if ty == UC_MEM_READ:
            require(n == 4, ("id width", n))
            require(
                (ST - 256 <= ptr < ST and (ST - ptr) % 8 == 0)
                or (TT - 128 <= ptr < TT and (TT - ptr) % 4 == 0),
                "id lane",
            )
            self.emit(
                "id", int.from_bytes(u.mem_read(ptr, 4), "little"), self.get(L + 16)
            )
        else:
            rc = ptr & ~4095
            require(n == 8 and ptr - rc in (0, 16), ("rc", n, ptr))
            self.emit("loan" if ptr != rc else "drop", ROLES[rc], v & MASK)

    def run(self, ss, ts, prior):
        self.trace = []
        for reg in self.args[1:]:
            self.u.reg_write(reg, 0xADA55AAD1BADBEEF)
        u = self.u
        for rc in ROLES:
            u.mem_write(rc, pack("<3Q", 2, 1, 0 if rc == L else prior))
        init_table(u, S, ST, 8, ss)
        init_table(u, T, TT, 4, ts)
        u.reg_write(self.args[0], G)
        if self.img.arm:
            u.reg_write(self.sp, STACK)
            u.reg_write(arm.UC_ARM64_REG_LR, STOP)
        else:
            u.reg_write(self.sp, STACK - 8)
            u.mem_write(STACK - 8, q(STOP))
        u.emu_start(self.begin, STOP, count=6400)
        require(u.reg_read(self.pc) == STOP, "no return")
        for rc in ROLES:
            require(
                self.get(rc) == 2 and self.get(rc + 16) == (0 if rc == L else prior),
                "final lifetime",
            )
        return self.trace


SOLDIERS = ((2, 57), (5, 58), (17, 59))
TARGETS = ((0, 100), (23, 101))
CASES = (
    (SOLDIERS, TARGETS, 0),
    ((), (), 0),
    (SOLDIERS, (), 1),
    ((), TARGETS, 2),
    (SOLDIERS, TARGETS, 2),
    (((31, 0),), ((7, 0), (31, 0xFFFFFFFF)), 0),
)


def expected_trace(ss, ts, prior, held, extra):
    out = [("get", "L")]
    for rc, rows in (("S", ss), ("T", ts)):
        out.extend((("get", rc), ("loan", rc, prior + 1)))
        if extra:
            out.append(("extra", "d" if rc == "S" else "D"))
        for _, key in rows:
            borrow = ("loan", "L", MASK)
            read = ("id", key, MASK if held else 0)
            out.extend((borrow, read) if held else (read, borrow))
            out.extend((("alive", key), ("loan", "L", 0)))
        out.append(("loan", rc, prior))
    out.extend(("drop", r, 2) for r in ("T", "S", "L"))
    return out


def compare(trace, case, held, extra):
    items = [t[1:] for t in trace]
    wanted = expected_trace(*case, held, extra)
    require(items == wanted, ("revival operations", case, items))


def run(img, begin, size, held=True):
    driver = Revival(img, begin, size)
    sites = {}
    if isinstance(img, Image) or img.tag == "a60":
        verify_lines(ALIVE, isinstance(img, Image) and img.early, driver.locations)
    for i, case in enumerate(CASES):
        trace = driver.run(*case)
        compare(trace, case, held, driver.counted)
        if not i:
            for pc, key, *fields in trace:
                if key in ("id", "alive"):
                    label = "s" if fields[0] < 100 else "t"
                    require(
                        sites.setdefault((label, key), pc) == pc, ("site", key, hex(pc))
                    )
    require(len(set(sites.values())) == 4, "two separate loops")
    require(len({driver.targets[r] for r in "LSTV"}) == 4, "distinct callees")
    return "\t".join(
        (
            img.tag,
            img.arch,
            hex(begin),
            *[hex(sites[k, op]) for k in "st" for op in ("id", "alive")],
            hex(driver.targets["V"]),
            ",".join(hex(pc) for pc, t in driver.actions.items() if t in "dD") or "-",
        )
    )


TABLE = Path(__file__).resolve().parents[1] / "fixtures/revival_history.tsv"
HEADER = (
    "build arch revive soldier_read soldier_set target_read target_set set_alive extras"
)


def check():
    rows = ["\t".join(HEADER.split())]

    def append(img):
        names, sizes = owners(img)
        pc = names[ALIVE]
        rows.append(run(img, pc, sizes[pc]))

    for img in images():
        append(img)
    append(local_image(AND, True, owners=(GAME, TURN, LIFE[:2])))
    require(
        len(rows) == 42 and len({tuple(row.split()[:2]) for row in rows[1:]}) == 41,
        "slice set",
    )
    require(
        "\n".join(rows) + "\n" == TABLE.read_text(encoding="ascii"),
        "revival_history.tsv differs",
    )
    print(
        "Checked",
        len(rows) - 1,
        "original slices,",
        len(CASES),
        "cases each. Lookup and setter calls supplied.",
    )


if __name__ == "__main__":
    args = ArgumentParser(description=__doc__)
    args.add_argument("--check", action="store_true", required=True)
    args.parse_args()
    check()

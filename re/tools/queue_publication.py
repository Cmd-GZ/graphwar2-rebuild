"""Check the game event queue's two publication orders in pinned builds.

Use valid GameStateInfo values, a wrapping VecDeque with reserved space and
a separate staging Vec. Run each library's own push, clone and flush code.
"""

from csv import DictReader
from itertools import chain
from argparse import ArgumentParser
from pathlib import Path
from hashlib import sha256
from subprocess import check_output

import capstone as cs
from unicorn import (
    UC_HOOK_CODE,
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_WRITE,
    arm64_const as arm,
)

from addr_probe import Ctx
from desktop_history import RUST, releases, release_path
from desktop_history_vm import (
    BASE,
    HIGH,
    Image,
    mac_inputs,
    mac_copies,
    images,
    local_image,
    registers,
    target,
)
from itch_reference import require
from opening_history import AND
from pending_state_history import ADD, END, SP, TABLE as STATE_TABLE, q

SEND = ADD[:2] + ("send_buffer",)
TABLE = Path(__file__).resolve().parents[1] / "fixtures/queue_publication.tsv"
QUEUE = BASE + 0x1000
SOURCE = BASE + 0x2000
MAIN = BASE + 0x3000
STAGE = BASE + 0x4000
HEAD = 5
CAP = 7
SIZE = 72


def named(path):
    return local_image(path, path == AND, owners=(ADD[:2],))


def disassembler(img):
    md = (
        cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
        if img.arm
        else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    )
    md.detail = True
    return md


def addresses(img, row=None):
    """Cross-check the real set_state call, including relocated Linux slots."""
    if img.names is not None:
        [add] = img.names[ADD]
        [send] = img.names[SEND]
    else:
        require(row and img.tag.startswith("l") and not img.early, "stripped release")
        ctx = Ctx(release_path(releases()[img.tag], RUST))
        add = int(row["emit_target"], 16)
        # The preceding FDE is a candidate. Execution must establish its role.
        ordered = sorted(dict(ctx.fde_ranges))
        index = ordered.index(add)
        require(index > 0, "no preceding FDE")
        send = ordered[index - 1]
    if row:
        pc = int(row["emit_call"], 16)
        call = next(disassembler(img).disasm(img.vm.mem_read(pc, 12), pc))
        require(
            call.mnemonic in ("call", "bl")
            and target(img.vm, call) == add == int(row["emit_target"], 16),
            "state call",
        )
    return add, send


def event(n):
    return q(HIGH + 30) + bytes([n]) + bytes([0x60 + n]) * 63


def publication(writes, slot, header, value):
    """Reject a split or partial copy, even if the final length looks right."""
    length = []
    parts = []
    covered = []
    for index, (pc, p, n, v) in enumerate(writes):
        if p == header:
            require(n == 8 and v == value, "new length")
            length.append((index, pc))
        else:
            require(slot <= p < p + n <= slot + SIZE, "slot range")
            parts.append((index, pc))
            covered.extend(range(p - slot, p + n - slot))
    require(len(length) == 1 and sorted(covered) == list(range(SIZE)), "complete slot")
    i, pc = length[0]
    require(i in (0, len(writes) - 1), "split publication")
    return ("length-first" if not i else "length-last", pc, parts[0][1], parts[-1][1])


def rebase(img):
    """Apply in-image dyld rebases before executing older Mac drop/clone tables."""
    if not (isinstance(img, Image) and img.tag.startswith("m") and img.early):
        return 0
    row = releases()[img.tag]
    data = release_path(row, RUST).read_bytes()
    require(sha256(data).hexdigest() == row["rust_sha256"], "Mac digest")
    binary = mac_inputs(data, img.tag)[img.arch]
    report = check_output(
        ["llvm-objdump", "--macho", "--dyld-info", "-"], input=binary
    ).decode()
    count = 0
    for line in report.splitlines():
        if " rebase " not in line:
            continue
        _, _, raw, word, _, address = line.split()
        pc, old, dst = (int(x, 16) for x in (raw, word, address))
        require(
            img.vm.mem_read(pc, 8) == q(old)
            and dst == (old & ((1 << 36) - 1) | ((old >> 36) & 255) << 56),
            "chained rebases",
        )
        img.vm.mem_write(pc, q(dst))
        count += 1
    require(count, "missing rebases")
    img.mac_rebased = True
    return count


class Queue:
    def __init__(self, img, where):
        self.img = img
        self.rebases = rebase(img)
        self.moves = 0
        self.add, self.send = where
        self.pc, self.sp, self.ret, self.args = registers(img)
        u = self.u = img.vm
        u.mem_map(BASE, 0x20000)
        u.mem_write(MAIN + SIZE * HEAD, event(0))
        u.hook_add(
            UC_HOOK_MEM_WRITE, self.write, begin=QUEUE, end=STAGE + CAP * SIZE - 1
        )
        u.hook_add(UC_HOOK_MEM_READ, self.flag, begin=QUEUE + 56, end=QUEUE + 56)
        self.marks = {}
        if isinstance(img, Image) and img.early and img.tag.startswith("m"):
            md = disassembler(img)
            copies = mac_copies(img)
            for pc in where:
                for op in md.disasm(u.mem_read(pc, 512), pc):
                    if op.mnemonic == "ret":
                        break
                    if (
                        op.mnemonic in ("bl", "call")
                        and op.operands[0].type == cs.CS_OP_IMM
                        and copies.get(target(u, op)) == "_memmove"
                    ):
                        u.hook_add(
                            UC_HOOK_CODE, self.copy, begin=op.address, end=op.address
                        )

    def copy(self, u, p, n, _):
        a, b, count = (u.reg_read(r) for r in self.args)
        require(
            count == SIZE
            and (MAIN <= a < MAIN + CAP * SIZE or STAGE <= a < STAGE + CAP * SIZE),
            "queue move",
        )
        self.moves += 1
        self.writes.append((p, a, count, None))
        u.mem_write(a, bytes(u.mem_read(b, count)))
        u.reg_write(self.args[0] if self.img.arm else self.ret, a)
        u.reg_write(self.pc, p + n)

    def flag(self, u, t, p, n, v, _):
        require((p, n) == (QUEUE + 56, 1), "one-byte flag")
        self.flags.append(u.reg_read(self.pc))

    def write(self, u, t, p, n, v, _):
        if not SOURCE <= p < SOURCE + SIZE:
            self.writes.append((u.reg_read(self.pc), p, n, v))

    def invoke(self, entry):
        u = self.u
        self.flags = []
        self.writes = []
        if self.img.arm:
            u.reg_write(arm.UC_ARM64_REG_LR, END)
            u.reg_write(self.sp, SP)
        else:
            u.mem_write(SP - 8, q(END))
            u.reg_write(self.sp, SP - 8)
        u.reg_write(self.args[0], QUEUE)
        u.reg_write(self.args[1], SOURCE)
        u.emu_start(entry, END, count=10000)
        require(
            u.reg_read(self.pc) == END and u.reg_read(self.sp) == SP, "queue return"
        )

    def slot(self, i):
        return MAIN + SIZE * ((HEAD + i) % CAP)

    def contents(self, enabled):
        u = self.u
        require(
            u.mem_read(QUEUE, 64)
            == q(
                CAP, MAIN, HEAD, len(self.main), CAP, STAGE, len(self.staged), enabled
            ),
            "queue fields",
        )
        for i, item in enumerate(self.main):
            require(u.mem_read(self.slot(i), 9) == event(item)[:9], "FIFO contents")
        for i, item in enumerate(self.staged):
            require(
                u.mem_read(STAGE + i * SIZE, SIZE) == event(item), "staged contents"
            )

    def push(self, item, staged):
        self.u.mem_write(QUEUE + 56, bytes([staged]))
        self.u.mem_write(SOURCE, event(item))
        sequence = self.staged if staged else self.main
        slot = STAGE + SIZE * len(sequence) if staged else self.slot(len(sequence))
        self.invoke(self.add)
        require(self.u.mem_read(slot, SIZE) == event(item), "move including padding")
        sequence.append(item)
        record = publication(
            self.writes, slot, QUEUE + (48 if staged else 24), len(sequence)
        )
        require(
            self.marks.setdefault(staged, record) == record, "inconsistent push path"
        )
        require(
            len(self.flags) == 1
            and self.flags[0] == self.marks.setdefault("flag", self.flags[0]),
            "flag read",
        )
        self.contents(staged)

    def flush(self, enabled):
        self.u.mem_write(QUEUE + 56, bytes([enabled]))
        self.invoke(self.send)
        require(not self.flags, "flush consulted staging flag")
        if not self.staged:
            if self.writes:
                require(
                    len(self.writes) == 1 and self.writes[0][1:] == (QUEUE + 48, 8, 0),
                    "empty flush",
                )
            self.contents(enabled)
            return bool(self.writes)
        require(
            self.writes and self.writes[-1][1:] == (QUEUE + 48, 8, 0),
            "clear after appends",
        )
        require(
            self.marks.setdefault("clear", self.writes[-1][0]) == self.writes[-1][0],
            "clear site",
        )
        offset = 0
        for item in self.staged:
            slot = self.slot(len(self.main))
            end = offset
            while end < len(self.writes):
                _, p, n, v = self.writes[end]
                if slot <= p < slot + SIZE or (
                    p == QUEUE + 24 and v == len(self.main) + 1
                ):
                    end += 1
                else:
                    break
            self.main.append(item)
            record = publication(
                self.writes[offset:end], slot, QUEUE + 24, len(self.main)
            )
            require(
                record == self.marks.setdefault("flush", record), "inconsistent flush"
            )
            offset = end
        require(offset + 1 == len(self.writes), "other writes")
        self.staged.clear()
        self.contents(enabled)

    def round(self, enabled):
        self.u.mem_write(QUEUE, q(CAP, MAIN, HEAD, 1, CAP, STAGE, 0, 0))
        self.main = [0]
        self.staged = []
        for n, staged in enumerate((0, 1, 0, 1, 1, 0), 1):
            self.push(n, staged)
        self.flush(enabled)
        empty = [self.flush(v) for v in (0, 1)]
        require(empty[0] == empty[1], "empty depends on flag")
        return empty[0]

    def run(self):
        empty = self.round(0)
        require(empty == self.round(1), "flush inconsistency")
        return self.marks, empty


def flag_test(img, pc):
    # Classify the predicate on the byte read at +56 on the executed path.
    words = list(disassembler(img).disasm(img.vm.mem_read(pc, 32), pc))
    op = words[0]
    if not img.arm:
        require(
            op.mnemonic == "cmp"
            and op.operands[0].type == cs.CS_OP_MEM
            and op.operands[0].mem.disp == 56
            and op.operands[1].type == cs.CS_OP_IMM,
            "x86 test",
        )
        name = {(0, "je"): "zero", (1, "jne"): "one"}.get(
            (op.operands[1].imm, words[1].mnemonic)
        )
    else:
        require(op.mnemonic == "ldrb" and op.operands[1].mem.disp == 56, "ARM test")
        r = op.operands[0].reg
        step = next(
            i for i, op in enumerate(words) if op.mnemonic in ("cmp", "tbz", "cbz")
        )
        test = words[step]
        require(test.operands[0].reg == r, "different flag register")
        if test.mnemonic == "cmp":
            require(
                test.operands[1].imm == 1 and words[step + 1].mnemonic == "b.ne",
                "ARM compare",
            )
            name = "one"
        elif test.mnemonic == "tbz":
            require(test.operands[1].imm == 0, "ARM tested bit")
            name = "bit"
        else:
            name = "zero"
    require(name, "unknown flag test")
    return name


def validate(marks, empty, early):
    order = "length-last" if early else "length-first"
    require(
        (marks[0][0], marks[1][0], marks["flush"][0]) == (order, "length-last", order),
        "publication order",
    )
    require(empty == early, "empty length write")


def measure(img, addr, early, expected):
    runner = Queue(img, addr)
    marks, empty = runner.run()
    validate(marks, empty, early)
    pred = flag_test(img, marks["flag"])
    require(pred == expected, ("flag", img.tag, img.arch, pred))
    return [
        img.tag,
        img.arch,
        *(hex(a) for a in addr),
        hex(marks["flag"]),
        pred,
        *(
            hex(v) if isinstance(v, int) else v
            for k in (0, 1, "flush")
            for v in marks[k]
        ),
        hex(marks["clear"]),
        str(int(empty)),
        str(runner.moves),
        str(runner.rebases),
    ]


def scan():
    with STATE_TABLE.open(encoding="ascii") as f:
        records = list(DictReader(f, delimiter="\t"))
    rows = {(r["build"], r["arch"]): r for r in records}
    require(len(records) == len(rows) == 41, "41 distinct state calls")
    header = [
        "build",
        "arch",
        "add",
        "send",
        "flag",
        "test",
        *(
            k + "_" + part
            for k in ("direct", "staged", "flush")
            for part in ("order", "length", "first", "last")
        ),
        "clear",
        "empty_writes",
        "moves",
        "rebases",
    ]
    lines = ["\t".join(header)]
    for img in chain(images(), (named(AND),)):
        row = rows.pop((img.tag, img.arch))
        addr = addresses(img, row)
        early = getattr(img, "early", False)
        values = measure(img, addr, early, "zero" if early else "one")
        require(len(header) == len(values), "field count")
        lines.append("\t".join(values))
    require(not rows, "coverage")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--check", required=True, action="store_true")
    cli.parse_args()
    require(
        TABLE.read_text(encoding="ascii") == scan(), "queue_publication.tsv differs"
    )
    print(
        "41 images, each with two wrapping queues, six pushes and three flushes per queue."
    )

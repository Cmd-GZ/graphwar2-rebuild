"""Check the six macOS v0 release pairs from the room worker's call to new.

No native sockets. Feed each_addr and local_addr in guest memory. Halt at the
IO error formatter or the first add_module of the returned connection owner.
"""

from argparse import ArgumentParser
from hashlib import sha256
from struct import pack
from re import fullmatch
import gc

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn import x86_const as x86, arm64_const as arm
from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_ARM, CS_MODE_64

from desktop_methods import releases, release_path, RUST, ms, mac_inputs
from macos_machine import MachMachine, mac_imports, STACK, END
from macos_closures import direct_calls
from server_constructor_loans import expected_subscriptions
from itch_reference import require as check
from listener_paths import each_addr

OWNER = (
    "graphwarrust::graphwar_server_connection_handler::GraphwarServerConnectionHandler"
)
NEW = f"<{OWNER}>::new"
THREAD = "graphwarrust::graphwar_game_server::game_server_thread"
CYCLIC = f"<alloc::rc::Rc<core::cell::RefCell<{OWNER}>>>::new_cyclic_in::<{NEW}::{{closure#0}}>"
SUB = "<graphwarrust::graphwar_event_handler::GraphwarEventHandler>::subscribe_to_event"
ADD = f"<graphwarrust::graphwar_module_container::GraphwarModuleContainer>::add_module::<{OWNER}>"
TCP = "<std::net::tcp::TcpListener>"
ERR = 0x2E00000002
MASK = (1 << 64) - 1
FD = 787
PORT = 46721


def images():
    rows = releases()
    for b in ["m60", "m53a", "m53b", "m54", "m56", "m57"]:
        row = rows[b]
        data = release_path(row, RUST).read_bytes()
        check(sha256(data).hexdigest() == row["rust_sha256"], b)
        for arch, raw in mac_inputs(data, b).items():
            yield (
                b + "-" + arch,
                ms.Mach(arch, raw, extra_crates=(b"TcpListener", b"5error", b"5Error")),
            )


def site(im, pc, target):
    sites = [s for s, d in direct_calls(im, pc) if d == target]
    check(
        len(sites) == 1, f"expected one call from {pc:#x} to {target:#x}, saw {sites}"
    )
    return sites[0]


def setup(m):
    # Begin at the worker's exclusive borrow test. Use a synthetic caller frame.
    im = m.image
    thread = im.one(THREAD)
    new = im.one(NEW)
    call = site(im, thread, new)
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if m.arm else Cs(CS_ARCH_X86, CS_MODE_64)
    rows = list(decoder.disasm_lite(im.span(thread), thread))
    (idx,) = [i for i, r in enumerate(rows) if r[0] == call]
    prev = rows[idx - 6 : idx]
    if m.arm:
        start = rows[idx - 18]
        check(start[2] == "ldr" and "#0x10" in start[3], "arm first load")
        check(
            [row[2] for row in prev] == ["ldrb", "ldrh", "ldrh", "sub", "mov", "mov"],
            "arm inputs",
        )
        q = fullmatch(r"x1, (x\d+)", prev[4][3])
        w = fullmatch(r"x2, (x\d+)", prev[5][3])
        check(q and w, "arm queue and modules")
        qr, mr = [getattr(arm, "UC_ARM64_REG_" + r[1].upper()) for r in [q, w]]
    else:
        check(
            [row[2] for row in prev]
            == ["movzx", "movzx", "movzx", "lea", "mov", "mov"],
            "x86 inputs",
        )
        q = fullmatch(r"rsi, (r\w+)", prev[4][3])
        w = fullmatch(r"rdx, (r\w+)", prev[5][3])
        spill = prev[4][3] == "rsi, qword ptr [rbp - 0x30]"
        check((q or spill) and w, "x86 queue and modules")
        qr = None if spill else getattr(x86, "UC_X86_REG_" + q[1].upper())
        mr = getattr(x86, "UC_X86_REG_" + w[1].upper())
        start = rows[idx - 13 - int(spill)]
        check(start[2:] == ("cmp", "qword ptr [rbx + 0x10], 0"), "x86 borrow")
    print(
        f"worker={thread:#x} call={call:#x} new={new:#x} "
        f"borrowed={site(im, new, im.one(each_addr('&str'))):#x} "
        f"owned={site(im, new, im.one(each_addr('alloc::string::String'))):#x} "
        f"Rc={site(im, new, im.one(CYCLIC)):#x} -> {im.one(CYCLIC):#x}"
    )
    return start[0], call + rows[idx][1], qr, mr


class Runner(MachMachine):
    def __init__(self, im):
        super().__init__(im)
        self.allocated = mac_imports(self, random_bytes=bytes(range(16)))
        self.start, self.return_pc, self.qr, self.mr = setup(self)
        self.expected = [n for n, _, _ in expected_subscriptions()]
        self.weak = self.alloc(96)
        self.queue = self.alloc(96)
        self.hm = {}
        (formatter,) = [
            n
            for n in im.names
            if n
            in (
                "<std::io::error::Error as core::fmt::Display>::fmt",
                "<core::io::error::Error as core::fmt::Display>::fmt",
            )
        ]
        check(im.one(CYCLIC) in im.starts, "cyclic entry")
        for n, tag in (
            (NEW, "new"),
            (each_addr("&str"), "borrowed"),
            (each_addr("alloc::string::String"), "owned"),
            (TCP + "::local_addr", "local"),
            (CYCLIC, "cyclic"),
            (TCP + "::set_nonblocking", "nonblock"),
            (SUB, "sub"),
            (formatter, "display"),
            (ADD, "add"),
        ):
            pc = im.one(n)
            self.register(pc, tag)
        self.register(self.return_pc, "return")
        self.uc.hook_add(
            UC_HOOK_MEM_WRITE,
            self.write,
            "loan",
            begin=self.weak + 16,
            end=self.weak + 23,
        )
        self.uc.hook_add(
            UC_HOOK_MEM_WRITE,
            self.write,
            "weak",
            begin=self.weak + 8,
            end=self.weak + 15,
        )
        self.uc.hook_add(
            UC_HOOK_MEM_WRITE, self.write, "queue", begin=self.queue, end=self.queue + 7
        )

    def register(self, pc, tag):
        check(pc not in self.hm, tag)
        self.hm[pc] = tag
        self.uc.hook_add(UC_HOOK_CODE, self.step, tag, begin=pc, end=pc)

    def write(self, u, _type, addr, size, value, tag):
        check(size == 8, (tag, size))
        self.steps.append((tag, value & MASK))

    def skip(self, v=0):
        u = self.uc
        u.reg_write(self.result, v)
        if self.arm:
            u.reg_write(self.pc, u.reg_read(arm.UC_ARM64_REG_LR))
        else:
            sp = u.reg_read(self.sp)
            u.reg_write(self.pc, self.rq(sp))
            u.reg_write(self.sp, sp + 8)

    def step(self, u, pc, size, tag):
        a, b, c, d, e, f = [u.reg_read(r) for r in self.args[:6]]
        if tag != "sub":
            self.steps.append(tag)
        if tag == "new":
            check(
                (b, c, d, e, f)
                == (
                    self.queue,
                    self.weak,
                    int(self.port is not None),
                    self.raw_port,
                    self.flag,
                ),
                "args",
            )
            self.handler = a
        elif tag in ("borrowed", "owned"):
            out = u.reg_read(arm.UC_ARM64_REG_X8) if self.arm else a
            p = a if self.arm else b
            if tag == "owned":
                cap, ptr, n = self.rq(p), self.rq(p + 8), self.rq(p + 16)
                check(self.allocated.pop(ptr) == cap and n <= cap, "owned vector")
            else:
                ptr, n = p, b if self.arm else c
            check(self.rd(ptr, n) == self.expected_addr, "bind address")
            self.wr(out, pack("<IIQ", int(self.fail), FD, ERR))
            self.skip()
        elif tag == "local":
            out = u.reg_read(arm.UC_ARM64_REG_X8) if self.arm else a
            check(self.rd(a if self.arm else b, 4) == pack("<I", FD), "local fd")
            self.wr(
                out,
                pack(
                    "<H4xH20xH2x",
                    self.family,
                    PORT if self.family == 0 else 6,
                    PORT if self.family else 28,
                ),
            )
            self.skip()
        elif tag == "cyclic":
            check(
                (self.rq(a + 8), self.rq(a + 16)) == (self.queue, self.weak),
                "cyclic references",
            )
            check(
                self.rd(self.rq(a), 2) == pack("<H", PORT)
                and self.rd(self.rq(a + 24), 1) == bytes([self.flag]),
                "port and flag",
            )
            check(self.rd(a + 32, 4) == pack("<I", FD), "listener")
        elif tag == "nonblock":
            self.rc = a - 144
            check(
                self.rd(a, 4) == pack("<I", FD) and (b & 255) == 1, "nonblock listener"
            )
            check(self.rq(self.rc + 16) == MASK, "nonblock guard")
            self.skip()
        elif tag == "sub":
            check(self.steps[-1] == "nonblock", "subscription before nonblock")
            check(
                a == self.handler and self.rq(self.rc + 16) == MASK,
                "guard during subscriptions",
            )
            self.subs.append(self.rd(b, c).decode())
            self.skip()
        elif tag == "return":
            result = u.reg_read(self.result)
            value = b if self.arm else c
            check(
                (result, value) == (int(self.fail), ERR if self.fail else self.rc),
                ("return words", result, hex(value)),
            )
        elif tag in ("display", "add"):
            check(self.rq(self.weak + 16) == MASK, "container guard")
            if tag == "display":
                check(self.rq(a) == ERR, "IO error word")
            else:
                check((a, b) == (self.weak + 24, self.rc), "add_module arguments")
                check(self.rq(b + 16) == 0, "returned guard")
            u.emu_stop()

    def case(self, port, flag, family):
        self.steps = []
        self.subs = []
        self.family = family
        fail = family is None
        self.fail, self.flag, self.port = fail, flag, port
        self.raw_port = 0xA12B if port is None else port
        self.expected_addr = f"[::]:{port or 0}".encode()
        self.wq(self.weak + 8, 14)
        self.wq(self.queue, 6)
        self.wq(self.weak + 16, 0)
        u = self.uc
        u.reg_write(self.sp, STACK - 0x4000)
        u.reg_write(arm.UC_ARM64_REG_X29 if self.arm else x86.UC_X86_REG_RBP, STACK)
        if self.qr is None:
            self.wq(STACK - 0x30, self.queue)
        else:
            u.reg_write(self.qr, self.queue)
        u.reg_write(self.mr, self.weak)
        if self.arm:
            self.wr(STACK + 16, pack("<HHB", port is not None, self.raw_port, flag))
        else:
            self.wr(STACK + 32, pack("<QQQ", port is not None, self.raw_port, flag))
        try:
            u.emu_start(self.start, END, count=25000)
        except Exception:
            print(
                "at",
                hex(u.reg_read(self.pc)),
                self.steps,
                self.subs[:3],
                self.port,
                self.flag,
                self.fail,
            )
            raise
        verify(self.steps, self.subs, self.expected, port, fail)


def verify(steps, subs, expected, port, fail):
    order = [
        ("loan", MASK),
        ("queue", 7),
        ("weak", 15),
        "new",
        "borrowed" if port is None else "owned",
    ]
    if fail:
        order += [("weak", 14), ("queue", 6), "return", "display"]
    else:
        order += ["local", "cyclic", "nonblock", "return", "add"]
    check(steps == order, ("order", steps, order))
    check(subs == ([] if fail else expected), "subscriptions")


def negatives(machine, fail):
    # Compare altered observations only after checking the original trace.
    rows = machine.steps.copy()
    cases = [(rows, machine.subs, None)]
    if fail:
        for a, b in [(5, 6), (7, 8)]:
            diff = rows.copy()
            diff[a], diff[b] = diff[b], diff[a]
            cases.append((diff, machine.subs, 0))
    else:
        cases.append((rows, machine.subs[::-1], 0))
    for steps, subs, port in cases:
        try:
            verify(steps, subs, machine.expected, port, fail)
        except ValueError:
            continue
        raise ValueError("substituted observations passed")
    return len(cases)


def main():
    check(__debug__, "run without -O to keep library invariants")
    p = ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.parse_args()
    count = errors = 0
    for tag, im in images():
        print(tag, end=" ")
        m = Runner(im)
        for port in (None, 0, 9876, 65535):
            for flag in (0, 1):
                # Cross both address layouts with the single-connection flag.
                for family in (None, 0, 1):
                    m.case(port, flag, family)
                    count += 1
                    if tag.startswith("m60-") and port == 0 and not flag:
                        errors += negatives(m, family is None)
        del m
        gc.collect()
    check(count == 288, "expected 12 x 24")
    check(errors == 14, "controls")
    print("PASS", count, "cases and", errors, "altered observations rejected")


if __name__ == "__main__":
    main()

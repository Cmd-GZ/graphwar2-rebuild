"""Exercise the two CLI call sites in local Android ARM64 and Windows x64 images.

Install a synthetic argv or UTF-16 command line. Start at the collector's stack
setup and stop on the instruction after try_parse_from. No engine or network.
"""

import argparse
import gc
from hashlib import sha256
from pathlib import Path
import re
import struct
import subprocess

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_ARM, CS_MODE_64
from unicorn import UC_HOOK_CODE, arm64_const as arm, x86_const as x86

from crossarch_emu import A64
from module_container_oracle import AndroidOracle
from player_cli_diagnostics import CASES, DIAGNOSTICS
from player_machine import rustc_196
from root_args_oracle import raw_args
from windows_codegen import REV, RUSTC
from windows_machine import WindowsMachine
from windows_pe_check import load_dll


class Android:
    dis = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    op = "bl"
    inputs = (arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1)
    pc = arm.UC_ARM64_REG_PC

    def __init__(self, path):
        self.vm = A64(path) if path else AndroidOracle()
        self.image = Path(self.vm.so)
        self.data = self.vm.data
        assert self.data[:7] == b"\x7fELF\x02\x01\x01"
        assert struct.unpack_from("<HH", self.data, 16) == (3, 183)
        assert ".note.android.ident" in self.vm.secmap
        self.new_tags = not rustc_196(self.image)

    def prepare(self, symbols):
        (self.argc,) = [
            p for p, s in symbols if s.endswith("::sys::args::unix::imp::ARGC")
        ]
        (self.argv,) = [
            p for p, s in symbols if s.endswith("::sys::args::unix::imp::ARGV")
        ]

    def setup(self, code, i):
        # The rebuilt collector returns a Vec through x8. The original uses x0.
        start, _, op, operands = code[i - 1]
        dst, src, _ = operands.split(", ")
        assert op in ("sub", "add") and dst in ("x8", "x0")
        if src == "x29":
            fp = []
            for j, (_, _, mnemonic, ins) in enumerate(code[: i - 1]):
                if mnemonic == "add" and ins.startswith("x29, sp, #"):
                    fp.append(int(ins.split("#")[1], 0))
                elif mnemonic == "mov" and ins == "x29, sp":
                    _, _, sub, split = code[j + 1]
                    assert sub == "sub" and split.startswith("sp, sp, #")
                    fp.append(int(split.split("#")[1], 0))
            (offset,) = fp
            assert 0 < offset < 0x1F00

            def frame(uc, *_):
                uc.reg_write(
                    arm.UC_ARM64_REG_X29, uc.reg_read(arm.UC_ARM64_REG_SP) + offset
                )

            self.vm.uc.hook_add(UC_HOOK_CODE, frame, begin=start, end=start)
        else:
            assert src == "sp"
        return start, arm.UC_ARM64_REG_X8 if dst == "x8" else arm.UC_ARM64_REG_X0

    def execute(self, argv, start, end):
        m = self.vm
        vec = m.alloc(8 * (len(argv) + 1))
        for i, arg in enumerate(argv):
            value = arg.encode() + b"\0"
            p = m.alloc(len(value))
            m.wr(p, value)
            m.wq(vec + i * 8, p)
        m.wq(vec + 8 * len(argv), 0)
        m.wq(self.argc, len(argv))
        m.wq(self.argv, vec)
        m.call(start, max_steps=1_000_000, stop_at=end)


class Windows:
    dis = Cs(CS_ARCH_X86, CS_MODE_64)
    op = "call"
    inputs = (x86.UC_X86_REG_RCX, x86.UC_X86_REG_RDX)
    pc = x86.UC_X86_REG_RIP

    def __init__(self, path):
        class Player(WindowsMachine):
            @staticmethod
            def specimen():
                return load_dll(path, expect_sha=False)

        self.vm = m = Player() if path else WindowsMachine()
        self.image = m.pe.path
        self.data = m.pe.data
        (pe,) = struct.unpack_from("<I", self.data, 0x3C)
        assert struct.unpack_from("<H", self.data, pe + 4) == (0x8664,)
        # Use compiler provenance, independent of the arguments being decoded.
        (rev,) = {compiler for compiler, _ in re.findall(RUSTC, self.data)}
        self.new_tags = rev != REV.encode()

    def prepare(self, symbols):
        m = self.vm
        m.memory_imports()
        (pc,) = [p for p, s in symbols if s == "GetCommandLineW"]
        self.line = m.alloc(4096)
        m.hook(pc, lambda *_: self.line)

    def setup(self, code, i):
        start, _, op, operands = code[i - 1]
        dest = "rcx"
        if op == "mov":
            lhs, dest = operands.split(", ")
            assert lhs == "rcx"
            start, _, op, operands = code[i - 2]
        assert op == "lea" and operands.startswith(dest + ", [rsp + ")
        return start, self.inputs[0]

    def execute(self, argv, start, end):
        m = self.vm
        data = (subprocess.list2cmdline(argv) + "\0").encode("utf-16le")
        assert len(data) <= 4096
        m.wr(self.line, data)
        m.uc.reg_write(x86.UC_X86_REG_RSP, m.SP - 8)
        m.uc.emu_start(start, end, count=1_000_000)
        assert m.uc.reg_read(x86.UC_X86_REG_RSP) == m.SP - 8


def strings(vm, base):
    cap, p, n = struct.unpack("<3Q", vm.rd(base, 24))
    assert n <= cap < 100
    result = []
    for i in range(n):
        size, s, k = struct.unpack("<3Q", vm.rd(p + 24 * i, 24))
        assert k <= size <= 4096
        result.append(vm.rd(s, k).decode() if k else "")
    return result


def only(values):
    (item,) = values
    return item


def run(cls, path, seen):
    target = cls(path)
    vm = target.vm
    lines = subprocess.check_output(
        ["nm", "-nC", "--defined-only", "--", target.image], text=True
    )
    assert target.image.read_bytes() == target.data
    key = sha256(target.data).hexdigest()
    assert key not in seen, ("duplicate or reference image", key)
    seen.add(key)
    symbols = [
        (int(parts[0], 16), parts[2])
        for row in lines.splitlines()
        if len(parts := row.split(None, 2)) == 3 and parts[1].lower() in "bt"
    ]
    target.prepare(symbols)

    def one(fragment, suffix):
        return only({p for p, s in symbols if fragment in s and suffix in s})

    init = one("::GraphwarRootNode as ", "::INode>::init")
    core = one("::GraphwarRootNode", "::print_help_and_exit_if_requested")
    collector = one("::GraphwarRootNode", "::user_args")
    parser = one("::derive::Parser", "::try_parse_from")
    print(cls.__name__, key, hex(collector), hex(parser))

    def collect(uc, *_):
        dest.append(uc.reg_read(reg))

    def captured(uc, *_):
        (ptr,) = dest
        collected.append(strings(vm, ptr))

    def parse(uc, *_):
        ptr = uc.reg_read(target.inputs[1])
        observed.append((strings(vm, ptr), uc.reg_read(target.inputs[0])))

    for pc, fn in [(collector, collect), (parser, parse)]:
        vm.uc.hook_add(UC_HOOK_CODE, fn, begin=pc, end=pc)
    result = {}
    for case, pc in (("core", core), ("init", init)):
        code = list(target.dis.disasm_lite(vm.rd(pc, 0x240), pc))

        def site(addr):
            return only(
                [
                    i
                    for i, (_, _, op, args) in enumerate(code)
                    if op == target.op and args.lstrip("#") == hex(addr)
                ]
            )

        i, j = site(collector), site(parser)
        assert i < j
        start, reg = target.setup(code, i)
        end = code[j + 1][0]
        after = code[i + 1][0]
        vm.uc.hook_add(UC_HOOK_CODE, captured, begin=after, end=after)
        print(
            case,
            hex(pc),
            hex(start),
            hex(end),
            [(hex(a), o) for a, _, mn, o in code[i : j + 1] if mn == target.op],
        )
        for label, argv in CASES.items():
            dest, collected, observed = [], [], []
            target.execute(argv, start, end)
            assert vm.uc.reg_read(target.pc) == end
            ((args, out),) = observed
            (initial,) = collected
            raw = raw_args(vm, out, mac=target.new_tags)
            result[(case, label)] = (initial, args, raw)
    return result


def reference(cls, seen):
    observed = run(cls, None, seen)
    expected = {}
    for label, argv in CASES.items():
        args = ["graphwar"] + (argv[argv.index("--") + 1 :] if "--" in argv else [])
        if label in ("valid", "separator", "raw"):
            config = dict(
                broker_address=None,
                crash_report_address=None,
                server_port=None if label == "raw" else 314,
                broadcast_port=42968,
                logger_port=46868,
            )
            raw = None, config
        else:
            raw = 1, None
        row = args, args, raw
        for site in ("core", "init"):
            assert observed[site, label] == row, (
                site,
                label,
                observed[site, label],
                row,
            )
        expected[label] = observed["init", label]
    print("reference", len(expected), "pairs, same arguments and parsed values")
    return expected


def compare(cls, path, expected, filtered, seen):
    observed = run(cls, path, seen)
    changed = []
    for label, (collected, args, raw) in expected.items():
        core, init = (observed[site, label] for site in ("core", "init"))
        assert core == expected[label], ("core", label, core, expected[label])
        if filtered and label in (*DIAGNOSTICS, "early"):
            _, args, raw = expected["valid"]
        want = collected, args, raw
        assert init == want, ("init", label, init, want)
        if core != init:
            changed.append(label)
    assert len(changed) == (len(DIAGNOSTICS) + 1 if filtered else 0)
    print("PASS", len(expected), "pairs, init changes:", changed)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", required=True, action="store_true")
    ap.add_argument("--player", type=Path, action="append", default=[])
    ap.add_argument(
        "--filtered",
        type=Path,
        action="append",
        default=[],
        help="Historical player whose second pass removed diagnostic options.",
    )
    args = ap.parse_args()
    if not __debug__:
        ap.error("assertions required")
    if not args.player and not args.filtered:
        ap.error("pass at least one unstripped Android ARM64 or Windows x64 player")
    seen = set()
    expected = {}
    for path in args.player + args.filtered:
        with path.open("rb") as f:
            start = f.read(4)
        if start == b"\x7fELF":
            cls = Android
        elif start.startswith(b"MZ"):
            cls = Windows
        else:
            ap.error("expected ELF or PE library")
        if cls not in expected:
            expected[cls] = reference(cls, seen)
            gc.collect()
        compare(cls, path, expected[cls], path in args.filtered, seen)
        gc.collect()


if __name__ == "__main__":
    main()

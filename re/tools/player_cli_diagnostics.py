"""Check both in-memory command-line passes at the parser boundary.

Use synthetic arguments and stop before logger construction or network access.
"""

import argparse
import gc
from pathlib import Path
import struct

from capstone.x86 import X86_OP_MEM, X86_REG_RSP, X86_REG_RDI, X86_OP_REG
from unicorn import UC_HOOK_CODE
from campaign_dispatch import calls
from campaign_join import function_insns
from player_machine import Machine, DI, SI, SP, IP, player_elf_machines, rustc_196
from root_args_oracle import Arguments, raw_args
from startup_sites import check_other_parsers, traces
from root_arg_collectors import SITES, setup
from macos_symbols import images

DIAGNOSTICS = ("--selftest", "--dump-tree", "--shots=local", "--shots=")
ORDINARY = ("--shots", "--selftest=1", "--dump-tree=1", "--shots-local", "--SELFTEST")
CASES = {
    "valid": ["exe", "--", "--server-port=314"],
    "separator": ["exe", "--selftest", "--", "--server-port=314"],
    "raw": ["exe", "--server-port=500"],
    **{opt: ["exe", "--", "--server-port=314", opt] for opt in DIAGNOSTICS + ORDINARY},
    "early": ["exe", "--", "--selftest", "--server-port=314"],
}


def compare_collectors(cases):
    mac = images()
    for name, (start, *_) in SITES.items():
        vm, install = setup(name, mac)
        for label, row in cases.items():
            install(row["argv"])
            out = vm.alloc(24)
            vm.invoke(start, out)
            cap, vec, count = struct.unpack("<3Q", vm.rd(out, 24))
            assert count == cap == len(row["user_args"])
            for index, expected in enumerate(row["user_args"]):
                size, data, n = struct.unpack("<3Q", vm.rd(vec + 24 * index, 24))
                assert n <= size and n == len(expected.encode())
                assert vm.rd(data, n) == expected.encode(), (name, label)
        print(name, hex(start), len(cases), "user argument vectors")


def reference():
    cases = {}
    for label, argv in CASES.items():
        vm = Arguments(argv)
        events = traces(
            vm, {0x3AAB20: "parse", 0x3BB8B0: "augment", 0x3BD640: "extract"}
        )
        row = vm.run()
        assert row["exit"] is None
        args = row["user_args"]
        kind = row["kind"]
        assert args == ["graphwar"] + (
            argv[argv.index("--") + 1 :] if "--" in argv else []
        )
        valid = label in ("valid", "separator", "raw")
        assert valid == (kind is None)
        assert events == (["parse", "augment"] + ["extract"] * valid) * 2
        assert row["config"]["server_port"] == (
            314 if valid and label != "raw" else None
        )
        if not valid:
            assert kind == 1 and row["raw_args"] is None
            assert len(row["logs"]) == 1 and "unexpected argument" in row["logs"][0]
        cases[label] = row
        print("Linux", label, args, kind, row["config"]["server_port"])

    compare_collectors(cases)
    check_other_parsers(list(cases.values()))
    return {
        label: (row["user_args"], (row["kind"], row["raw_args"]))
        for label, row in cases.items()
    }


class RootArgs(Machine):
    def __init__(self, path):
        super().__init__(path)
        (self.init,) = {
            p
            for p, s in self.symbols
            if "::graphwar_root_node::GraphwarRootNode as" in s
            and s.endswith("::re_export::INode>::init")
        }
        self.core = self.pick("::print_help_and_exit_if_requested")
        self.collect = self.pick("::user_args")
        (self.parser,) = {
            p
            for p, s in self.symbols
            if "::derive::Parser>::try_parse_from::" in s
            or s.endswith("::derive::Parser::try_parse_from")
        }
        self.argc = self.one("std::sys::args::unix::imp::ARGC")
        self.argv = self.one("std::sys::args::unix::imp::ARGV")
        # Newer rustc uses the same Option<String> niche as the macOS slices.
        self.new_tags = not rustc_196(path)
        self.sites_run = [self.site(pc) for pc in (self.core, self.init)]
        self.uc.hook_add(UC_HOOK_CODE, self.input, begin=self.parser, end=self.parser)

    def host(self, u, name):
        if name == "strlen":
            return Arguments.strlen(self, u)
        if name == "getenv":
            n = Arguments.strlen(self, u)
            assert self.rd(u.reg_read(DI), n) in (
                b"CLICOLOR",
                b"NO_COLOR",
                b"CLICOLOR_FORCE",
            )
            return 0
        if name == "isatty":
            return 0
        return super().host(u, name)

    def u16(self, p):
        return struct.unpack("<H", self.rd(p, 2))[0]

    def site(self, caller):
        """From the local result pointer for user_args through the parser's return."""
        cs = list(calls(self, caller))
        (begin,) = [a for a, _, p in cs if p == self.collect]
        (end,) = [b for _, b, p in cs if p == self.parser]
        assert begin < end
        seq = [i for i in function_insns(self, caller) if i.address < begin]
        get = seq[-1]
        dest = X86_REG_RDI
        if get.mnemonic == "mov":
            assert get.operands[0].reg == dest and get.operands[1].type == X86_OP_REG
            dest = get.operands[1].reg
            get = seq[-2]
        assert get.operands[0].reg == dest
        assert (
            get.mnemonic == "lea"
            and get.operands[1].type == X86_OP_MEM
            and get.operands[1].mem.base == X86_REG_RSP
        )
        print("slice", hex(caller), hex(get.address), hex(end))
        return get.address, end

    def input(self, u, *_):
        v = u.reg_read(SI)
        cap, p, count = struct.unpack("<3Q", self.rd(v, 24))
        assert count <= cap < 100
        self.results.append(
            (
                u.reg_read(DI),
                [Arguments.arg_string(self, p + i * 24) for i in range(count)],
            )
        )

    def run(self, argv, site):
        vector = self.alloc(8 * (len(argv) + 1))
        for i, value in enumerate(argv):
            raw = value.encode() + b"\0"
            data = self.alloc(len(raw))
            self.wr(data, raw)
            self.wr(vector + 8 * i, struct.pack("<Q", data))
        self.wr(self.argc, struct.pack("<Q", len(argv)))
        self.wr(self.argv, struct.pack("<Q", vector))
        self.results = []
        self.uc.reg_write(SP, self.STACK_BASE + self.STACK_SIZE - 0x2000)
        begin, end = site
        self.uc.emu_start(begin, end, timeout=5_000_000)
        assert self.uc.reg_read(IP) == end
        ((out, args),) = self.results
        return args, raw_args(self, out, mac=self.new_tags)


def compare(path, expected, filtered):
    vm = RootArgs(path)
    total = 0
    for label, argv in CASES.items():
        first, second = (vm.run(argv, site) for site in vm.sites_run)
        assert first == expected[label], (label, "core", first, expected[label])
        changed = label in (*DIAGNOSTICS, "early")
        want = expected["valid"] if changed and filtered else expected[label]
        assert second == want, (label, "init", second, want)
        total += second != first
    assert total == (len(DIAGNOSTICS) + 1 if filtered else 0)
    print("PASS", len(CASES), "pairs,", total, "changed at init")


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
        ap.error("pass at least one unstripped Linux player library")
    assert set(player_elf_machines(args.player, args.filtered).values()) == {62}
    expected = reference()
    for path in args.player + args.filtered:
        compare(path, expected, path in args.filtered)
        gc.collect()


if __name__ == "__main__":
    main()

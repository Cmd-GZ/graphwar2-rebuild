"""Run symbolized Android and MinGW installer code without loading it on the host."""

import argparse
from hashlib import sha256
from pathlib import Path
from struct import unpack_from
import subprocess

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_ARM, CS_MODE_64, CS_OP_IMM
from crossarch_emu import A64
from gdext_layout import player_layout
from hook_install_order import DX, Order, WindowsOrder, called_sites, trial
from module_container_oracle import AndroidOracle
from unicorn import arm64_const as arm
from windows_machine import WindowsMachine
from windows_pe_check import load_dll


def symbols(path):
    lines = subprocess.check_output(["nm", "-C", "--defined-only", path], text=True)
    result = {}
    for line in lines.splitlines():
        fields = line.split(None, 2)
        if len(fields) == 3 and fields[1] in ("t", "T", "d", "D"):
            result.setdefault(int(fields[0], 16), set()).add(fields[2])
    return result


def sites(m, names, entry, android):
    end = min(p for p in names if p > entry)
    assert 0 < end - entry <= 4096
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if android else Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    inside = []
    for op in md.disasm(m.rd(entry, end - entry), entry):
        if (
            op.mnemonic == ("bl" if android else "call")
            and op.operands[0].type == CS_OP_IMM
        ):
            target = op.operands[0].imm
            inside.extend((op.address, n, target) for n in names.get(target, ()))
    return called_sites(entry, inside)


class Android(A64):
    invoke = AndroidOracle.invoke


class CrossOrder(Order):
    def __init__(self, path, android):
        names = symbols(path)

        def pick(suffix):
            [pc] = [
                p
                for p, group in names.items()
                if any(n.endswith(suffix) for n in group)
            ]
            return pc

        self.events, self.locks = [], []
        self.path, self.os = "abs/测试/crash_log.txt", "Synthetic OS"
        self.mac, self.linux, self.arm = False, False, android
        self.gd = pick("::storage::BINDING")
        live = 0x14F0
        if android:
            m = self.e = Android(path)
            layout = player_layout(m.data, arch="aarch64")
            assert m.rq(layout.got) == layout.binding == self.gd
            live = layout.live
            self.args = [arm.UC_ARM64_REG_X0 + i for i in range(4)]
            self.result, self.ret2 = self.args[:2]
            self.allocations = {}
            intercept = self.intercept
            data = m.data
        else:

            class Windows(WindowsMachine):
                def specimen(self):
                    return load_dll(path, expect_sha=False)

            m = self.e = Windows()
            data = m.pe.data
            assert (
                unpack_from("<H", data, unpack_from("<I", data, 0x3C)[0] + 4)[0]
                == 0x8664
            )
            assert pick("gdext_rust_init") in m.text
            self.args, self.ret2 = m.ARGS, DX
            self.allocations = m.memory_imports()
            intercept = m.hook
        assert data == path.read_bytes()
        print(path.name, sha256(data).hexdigest())
        entry = pick("::backtracer::Backtracer>::install_panic_log_hook")
        self.install, self.register = sites(m, names, entry, android)
        self.expected = [
            pick("::backtracer::" + k) for k in ("CRASH_LOG_PATH", "OS_NAME")
        ]
        self.owners = {
            pc: group
            for pc, group in names.items()
            if any(
                "::backtracer::Backtracer>::install_panic_log_hook" in n for n in group
            )
        }
        self.installed = set()
        self.old = self.current = m.alloc(16), m.alloc(48)
        m.wr(self.gd + live, b"\1")
        drop = m.alloc(8)
        m.wq(self.gd + 0x11E0, drop)
        intercept(drop, self.drop_string)
        for pc, fn in self.stubs():
            intercept(pc, fn)
        self.watch(self.register[-1], self.locks.append)

    def string(self, ptr, text):
        if self.arm:
            super().string(ptr, text)
        else:
            WindowsOrder.string(self, ptr, text)

    def take(self, *_):
        assert self.locks == self.expected
        return super().take()

    def set(self, ptr, vt, *_):
        self.body = self.e.rq(vt + 40)
        assert self.body in self.owners
        self.installed.add(self.body)
        return super().set(ptr, vt)


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--android", type=Path)
    p.add_argument("--windows", type=Path)
    p.add_argument("--previous", action="store_true")
    args = p.parse_args()
    if not __debug__:
        p.error("assertions required")
    if not (args.android or args.windows):
        p.error("provide at least one player library")
    name = "install_panic_log_hook" + ("_with" if args.previous else "")
    for path, android in ((args.android, True), (args.windows, False)):
        if path is None:
            continue
        t = CrossOrder(path, android)
        trial(t, path.name, args.previous)
        assert t.installed == {t.body}
        assert (
            "<gw2_rebuild::backtracer::Backtracer>::" + name + "::{closure#0}"
            in t.owners[t.body]
        )
        del t
        print("PASS", "Android" if android else "Windows", "two installations")


if __name__ == "__main__":
    main()

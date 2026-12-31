"""Map a Windows room host and resolve named Rust entry points from the guest COFF."""

import struct
from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from desktop_history import releases, release_path, RUST
from itch_reference import require
from pending_state_history import check_producer
from windows_machine import WindowsMachine
from windows_pe_check import load_dll

LEGACY = {"w45", "w47", "w48", "w50"}


def releases_pe():
    for tag, r in releases().items():
        if r["os"] == "windows":
            yield tag, release_path(r, RUST), r["rust_sha256"]


class RoomImage(WindowsMachine):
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

    def proc(self, name):
        base = "_ZN12graphwarrust" if self.original else "_ZN11gw2_rebuild"
        prefix = (
            base
            + "20graphwar_game_server"
            + ("" if name == "game_server_thread" else "18GraphwarGameServer")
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
        super().__init__()
        self.B = self.pe.image_base
        pdata, size = self.pe.data_dirs[3]
        self.ends = {
            self.B + a: self.B + b
            for a, b, _ in struct.iter_unpack("<III", self.pe.read(pdata, size))
        }

    def sites(self, pc, symbol):
        for ins in self.instructions(pc):
            if ins.mnemonic == "call" and ins.op_str.startswith("0x"):
                callee = int(ins.op_str, 16)
                if any(symbol in name for name in self.text.get(callee, ())):
                    yield ins.address, callee

    def target(self, pc, symbol):
        (dest,) = {dest for _, dest in self.sites(pc, symbol)}
        return dest

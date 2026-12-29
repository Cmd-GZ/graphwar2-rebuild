"""Linux only. Return fmt::Error from a simulated Godot string formatter.

Run the actual cleanup for the matching call site, returning to the harness
before the unwinder resumes. No panic handler or OS unwinder is executed.
"""

import argparse
import gc
from pathlib import Path
import subprocess

from hook_install_order import LinuxOracle, Order, PlayerOrder
from linux_oracle import REF_DIR
from player_machine import AX, DI, DX, IP, SI, player_elf_machines
from unicorn import UC_HOOK_CODE
from v3_gap_b6_backend_drop import (
    Elf,
    disasm_x64,
    parse_elf_eh_frame,
    parse_lsda,
    resolve_x64_call,
)


class Resume(Exception):
    pass


MARKER = 0xBEEFBABE
ERROR = b"a Display implementation returned an error unexpectedly"


def sites(t, path):
    m = t.e
    elf = Elf(path or REF_DIR / "game/libgraphwarrust.so")
    eh = elf.sec(".eh_frame")
    first, last, lsda = parse_elf_eh_frame(
        elf.data, eh["offset"], eh["size"], eh["addr"]
    )[t.install]
    assert lsda
    code = disasm_x64(m.rd(first, last - first), first)
    rows = parse_lsda(elf.read(lsda, 8192), first, lsda)
    if path:
        unwrap = m.pick("core::result::unwrap_failed")
        rel = m.relative_slots
        reloc = subprocess.check_output(["readelf", "-rW", path], text=True)
        [slot] = [
            int(c[0], 16)
            for c in map(str.split, reloc.splitlines())
            if len(c) >= 5
            and c[2] == "R_X86_64_JUMP_SLOT"
            and c[4].split("@")[0] == "_Unwind_Resume"
        ]
        plt = elf.sec(".plt")
        [resume] = [
            i.address
            for i in disasm_x64(elf.read(plt["addr"], plt["size"]), plt["addr"])
            if i.mnemonic == "jmp" and resolve_x64_call(i, {slot: slot}) == (slot, slot)
        ]
    else:
        unwrap = m.rq(0x9BA678)
        assert unwrap == 0x925430 and m.rq(0x9BA5A0) == 0x528070
        rel = {0x9BA678: unwrap}
        resume, ip = 0x94B340, 0x94B3A7
        assert m.rd(ip, 3) == b"\x48\x8d\x15"
        target = ip + 7 + int.from_bytes(m.rd(ip + 3, 4), "little", signed=True)
        assert m.rd(target, 15) == b"_Unwind_Resume\0"
    pads, stops = {}, []
    boundaries = {i.address for i in code}
    for i in code:
        if i.mnemonic != "call":
            continue
        dest = resolve_x64_call(i, rel)
        if dest and dest[0] == unwrap:
            [(_, right, pad, action)] = [
                row for row in rows if row[0] <= i.address < row[1]
            ]
            assert i.address + i.size <= right and pad in boundaries and not action
            pads[i.address] = pad
        if dest and dest[0] == resume:
            stops.append(i.address)
    assert len(pads) == len(set(pads.values())) == 2 and stops
    return pads, stops


class Watch:
    def display(self, src, out, *_):
        k = self.e.rq(src)
        assert k in (1, 2)
        assert super().display(src, out) == 0
        dst = self.e.rq(out)
        p = self.e.rq(dst + 8)
        value = self.path if k == 1 else self.os
        assert self.text(dst) == value and p not in self.allocated
        self.allocated[p] = k, value.encode()
        return int(self.fail == k)

    def drop_string(self, src, *_):
        self.events.append("drop" + str(self.e.rq(src)))
        return 0

    def prepare(self, path):
        m = self.e
        self.allocated = {}
        self.seen = {}
        pads, stops = sites(self, path)

        def enter(u, pc, *_):
            assert self.fail and not self.injected
            assert (
                u.reg_read(SI) == len(ERROR)
                and m.rd(u.reg_read(DI), len(ERROR)) == ERROR
            )
            self.events.append("error")
            self.injected = True
            assert self.seen.setdefault(self.fail, pc) == pc
            u.reg_write(AX, MARKER)
            u.reg_write(DX, 0)
            u.reg_write(IP, pads[pc])

        def resume(u, pc, *_):
            assert self.injected and u.reg_read(DI) == MARKER
            self.events.append("resume")
            raise Resume

        def release(u, *_):
            p, n, a = map(u.reg_read, (DI, SI, DX))
            k, value = self.allocated.pop(p)
            assert a == 1 and n == len(value) and m.rd(p, n) == value
            self.events.append("free" + str(k))

        if path:
            address = m.one("__rustc::__rust_dealloc")
            dealloc = m.hooks[address]

            def free(u):
                release(u)
                return dealloc(u)

            self.guest.hook(address, free)
        else:
            m.trace(m.rq(0x9BA5A0), release)
        for pc in pads:
            m.uc.hook_add(UC_HOOK_CODE, enter, begin=pc, end=pc)
        for pc in stops:
            m.uc.hook_add(UC_HOOK_CODE, resume, begin=pc, end=pc)
        m.uc.ctl_flush_tb()
        self.pads = pads

    def run(self, fail, i):
        self.events.clear()
        self.path, self.os = f"path{i}λ", f"OS{i}τ"
        self.fail, self.injected = fail, False
        prev = self.current
        try:
            self.e.invoke(self.install)
        except Resume:
            assert fail
        else:
            assert not fail, "expected cleanup to reach _Unwind_Resume"
        assert self.injected == bool(fail) == (prev == self.current)
        assert set(self.allocated) == {self.e.rq(a + 8) for a in self.locks}
        assert len(self.allocated) == len(self.locks)
        for k, addr in enumerate(self.locks, start=1):
            assert self.allocated[self.e.rq(addr + 8)] == (k, self.text(addr).encode())
        return " ".join(self.events), tuple(map(self.text, self.locks))


class Original(Watch, Order):
    pass


class Player(Watch, PlayerOrder):
    pass


def run(path, previous):
    t = Player(path) if path else Original(LinuxOracle())
    t.prepare(path)
    t.initial = ["path3λ" if previous else "path2λ", "OS3τ"]
    out = []
    for i, fail in enumerate((1, 2, 0, 0, 2, 1), 1):
        row = t.run(fail, i)
        print(i, row[0], row[1])
        out.append(row)
    assert t.seen.keys() == {1, 2} and set(t.seen.values()) == t.pads.keys()
    for key, pc in t.seen.items():
        print(key, hex(pc), "->", hex(t.pads[pc]))
    retained = tuple(t.initial)
    partial = () if previous else retained[:1]
    assert [r[1] for r in out] == [(), partial, retained, retained, retained, retained]
    if previous:
        assert out[1][0].endswith("error free2 free1 drop2 drop1 resume")
        assert out[3][0].endswith("free1 free2 take set drop2 drop1")
    else:
        assert out[1][0].endswith("error free2 drop2 resume")
        assert out[3][0].endswith("free1 singleton os convert2 free2 drop2 take set")
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", type=Path, action="append", default=[])
    p.add_argument("--previous", type=Path, action="append", default=[])
    args = p.parse_args()
    if not __debug__ or not args.player:
        p.error("needs assertions and at least one player")
    assert set(player_elf_machines(args.player, args.previous).values()) == {62}
    reference = run(None, False)
    for path in args.player + args.previous:
        gc.collect()
        previous = path in args.previous
        result = run(path, previous)
        changed = [
            i
            for i, (a, b) in enumerate(zip(reference, result, strict=True), 1)
            if a != b
        ]
        assert changed == ([1, 2, 3, 4, 5, 6] if previous else []), changed
    print(
        f"PASS {len(args.player)} candidate, {len(args.previous)} earlier players, six attempts each"
    )


if __name__ == "__main__":
    main()

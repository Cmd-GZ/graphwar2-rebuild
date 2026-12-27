"""Unicorn checks using local 2.0.60 libraries only. No OS channels or workers."""

from hashlib import sha256
from pathlib import Path
from bisect import bisect
import re
import struct
import subprocess
from macos_symbols import images
from macos_machine import MachMachine, mac_imports
from windows_machine import WindowsMachine
from server_lifetime_oracle import (
    Server,
    Worker,
    LinuxOracle,
    AndroidOracle,
    DI,
    SI,
    SP,
)
from crossarch_emu import SO_LINUX, SO_ANDROID, DLL_WIN
from unicorn import UC_HOOK_CODE, arm64_const as a

if not __debug__:
    raise SystemExit("Do not use -O")


def words(*args):
    return struct.pack(f"<{len(args)}Q", *args)


SHA = {
    "linux": "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187",
    "android": "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df",
    "windows": "ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8",
    "x86_64": "eabe28f631648a491d8a4ba9e2450f06969edf9d1bb908bacae4877b4b50bbc6",
    "arm64": "a3569009a5f1aea6eaecd37d41633d8aaa8659779828967d46103243fb33ed31",
}
SEND_RECV = {
    "linux": (0x3F3890, 0x3FAF60),
    "android": (0x426798, 0x42DC7C),
    "windows": (0x180104920, 0x18010C0F0),
    "x86_64": (0xBBE40, 0xC10F0),
    "arm64": (0xD88E0, 0xDCE34),
}


def branch_calls(arch, code, base, starts, syms):
    dsts = SEND_RECV[arch]
    hits = {d: [] for d in dsts}
    if arch in ("android", "arm64"):
        for i, (ins,) in enumerate(struct.iter_unpack("<I", code[: len(code) & ~3])):
            if ins & 0x7C000000 == 0x14000000:
                pc = base + i * 4
                dst = pc + (((ins & 0x3FFFFFF) ^ 0x2000000) - 0x2000000) * 4
                if dst in hits:
                    hits[dst].append(pc)
    else:
        for m in re.finditer(rb"[\xe8\xe9]", code[:-4]):
            dst = (
                base + m.start() + 5 + struct.unpack_from("<i", code, m.start() + 1)[0]
            )
            if dst in hits:
                hits[dst].append(base + m.start())
    assert tuple(tuple(hits[d]) for d in dsts) == SITES[arch]
    for d, pcs in hits.items():
        print(arch, hex(d), len(pcs))
        for pc in pcs:
            f = starts[bisect(starts, pc) - 1] if starts else 0
            names = syms.get(f, ())
            if arch in ("android", "arm64"):
                assert code[pc - base + 3] & 0xFC == 0x94
            else:
                assert code[pc - base] == 0xE8
            print(hex(pc), hex(f), " ".join(names)[:170])


SITES = {
    "linux": ((0x3A56DE, 0x44F277, 0x44F7DF), (0x3A6D50, 0x451C95)),
    "android": ((0x39C760, 0x482A20, 0x482F04), (0x39DA74, 0x484D40)),
    "windows": (
        (0x18016F6EE, 0x18016F7BD, 0x18017012C, 0x180170BDC, 0x1801C5C2C),
        (0x180171EEB, 0x1801C71EF),
    ),
    "x86_64": ((0x3066B, 0x32489, 0x11AAEC), (0x3AA26, 0x12E83C)),
    "arm64": ((0x148ADC, 0x14A6B8, 0x15E6E0), (0x150AD8, 0x16FA34)),
}
PAYLOADS = ("alloc::string::String", "graphwarrust::graphwar_game_server::RxTxData")


def check_aliases(arch, path):
    lib = subprocess.check_output(["nm", "-C", path], text=True).splitlines()
    by_pc = {}
    for row in lib:
        if row[17:18] in ("T", "t"):
            by_pc.setdefault(int(row[:16], 16), []).append(row[19:])
    for entry, suffix in zip(
        SEND_RECV[arch], ["Sender<T>::send", "Receiver<T>::try_recv"]
    ):
        assert by_pc[entry].count("std::sync::mpmc::" + suffix) == 2
    lst, arr = (0x433870, 0x433E14) if arch == "android" else (0x180112A70, 0x180112FC0)
    for entry, kind in [(lst, "list"), (arr, "array")]:
        for ty in PAYLOADS:
            assert any(f"mpmc::{kind}::Channel<{ty}>" in n for n in by_pc[entry])
    return by_pc


def check_mac(arch, m):
    for ty in PAYLOADS:
        for field in ["Sender", "Receiver"]:
            obj = f"std::sync::mpmc::{field}<{ty}>"
            k = int(field == "Receiver")
            method = "try_recv" if k else "send"
            assert m.one(f"<{obj}>::{method}") == SEND_RECV[arch][k]
            drop = m.one(f"<{obj} as core::ops::drop::Drop>::drop")
            assert (
                drop
                == ((0xC3420, 0xC4F60) if arch == "x86_64" else (0xDEE84, 0xE043C))[k]
            )
    assert m.one("graphwarrust::graphwar_game_server::game_server_thread") == (
        0x39830 if arch == "x86_64" else 0x14FA14
    )
    by_pc = {}
    for name, pcs in m.names.items():
        for entry in pcs:
            by_pc.setdefault(entry, []).append(name)
    return by_pc


def sites():
    from addr_probe import Ctx

    for platform, path in [
        ("linux", SO_LINUX),
        ("android", SO_ANDROID),
        ("windows", DLL_WIN),
    ]:
        assert sha256(Path(path).read_bytes()).hexdigest() == SHA[platform]
        if platform == "linux":
            ctx = Ctx(path)
            assert ctx.rel[0x9BAC98] == 0x3C2530
            assert not set(ctx.rel.values()).intersection(SEND_RECV["linux"])
            sec = ctx.elf.sec(".text")
            branch_calls(
                platform,
                ctx.read(sec["addr"], sec["size"]),
                sec["addr"],
                ctx.fde_lo,
                {},
            )
            continue
        lookup = check_aliases(platform, path)
        starts = sorted(lookup)
        if platform == "windows":
            w = WindowsMachine()
            (sec,) = [s for s in w.pe.sections if s["name"] == ".text"]
            base = w.pe.image_base + sec["vaddr"]
            branch_calls(platform, w.rd(base, sec["rawsize"]), base, starts, lookup)
        else:
            base, off, n = 0x3497C0, 0x3457C0, 0x4FB4E0
            branch_calls(
                platform, Path(path).read_bytes()[off : off + n], base, starts, lookup
            )
    for arch, image in images().items():
        assert SHA[arch] == sha256(image.data).hexdigest()
        branch_calls(
            arch,
            image.data[: image.starts[-1]],
            0,
            image.starts,
            check_mac(arch, image),
        )


TEXTS = ["level_1", "raw_中文", "", "关卡\x00X", "name_α", "reset_modes", "stop"]


def setup(name, vm):
    is_win = name == "windows"
    arm = name == "arm64"
    if name in ("linux", "android"):
        room = Server(vm)
        room.start()
        room.check_capture()
        return (
            room.slot,
            room.captured[-1] + 16,
            room.input,
            room.setup,
            room.read,
            room.result,
        )
    if is_win:
        vm.memory_imports()
    else:
        mac_imports(vm, mutexes={})
    be = vm.alloc(0x300)
    slot = be + 0x60
    rx = vm.alloc(16)
    dst = vm.alloc(32)
    src = vm.alloc(64)
    vm.wq(be + (0x1E8 if is_win else 0x1E0), 1)
    # Single list (tag 1), no waiting threads, one owner for each half.
    counter = (vm.alloc(0x300) + 127) & -128
    vm.wr(counter + 0x180, words(1, 1))
    vm.wr(slot, words(1, counter))
    vm.wr(rx, words(1, counter))
    if is_win:

        def check_wait(client, *_):
            assert client == be + 0x1E8

        vm.hook(0x180131AD0, check_wait)
        backend = vm.method(
            ("graphwar_backend", "GraphwarBackend"), "setup_level", 0x12E3F0
        )
    else:

        def wait(u, *_):
            assert u.reg_read(vm.args[0]) == be + 0x1E0
            if arm:
                u.reg_write(vm.pc, u.reg_read(a.UC_ARM64_REG_LR))
            else:
                sp = u.reg_read(vm.sp)
                u.reg_write(vm.sp, sp + 8)
                u.reg_write(vm.pc, vm.rq(sp))

        pc = vm.image.one(
            "<graphwarrust::graphwar_game_client::GraphwarGameClient>::wait_for_players"
        )
        vm.uc.hook_add(UC_HOOK_CODE, wait, begin=pc, end=pc)
        backend = vm.image.one(
            "<graphwarrust::graphwar_backend::GraphwarBackend>::setup_level"
        )

    def send(cmd):
        data = cmd.encode()
        vm.wr(src, data or b"!")
        vm.invoke(backend, be, src, len(data))

    def read():
        pc = SEND_RECV[name][1]
        if arm:
            vm.uc.reg_write(a.UC_ARM64_REG_X8, dst)
            vm.invoke(pc, rx)
        else:
            vm.invoke(pc, dst, rx)
        cap, p, n = struct.unpack("<3Q", vm.rd(dst, 24))
        if cap >= 1 << 63:
            return cap
        return vm.rd(p, n).decode()

    return slot, rx, src, send, read, dst


def run(name, vm):
    s, rx, src, send, read, dst = setup(name, vm)
    c = vm.rq(s + 8)
    assert vm.rd(s, 16) == vm.rd(rx, 16) == words(1, c)
    pcs = []

    def edge(u, addr, *_):
        pcs.append(addr)

    for pc in SEND_RECV[name]:
        vm.uc.hook_add(UC_HOOK_CODE, edge, begin=pc, end=pc)
    vm.uc.ctl_flush_tb()
    for text in TEXTS:
        send(text)
    block = vm.rq(c + 8)

    assert block and vm.rq(c + 0x88) == block

    def submitted(cell, key):
        cap, ptr, n, tag = struct.unpack("<4Q", vm.rd(cell, 32))
        assert n == cap == len(key) and tag == 1
        assert (ptr != src and vm.rd(ptr, n) == key) if key else ptr == 1
        return words(cap, ptr, n)

    header = vm.rd(block, 32)
    if NEGATIVE:
        for offset in [0, 16, 24]:
            vm.wq(block + offset, 0)
            try:
                submitted(block, TEXTS[0].encode())
            except AssertionError:
                pass
            else:
                raise AssertionError(f"accepted wrong slot field {offset}")
            finally:
                vm.wr(block, header)
    for i, t in enumerate(TEXTS):
        want = submitted(block + i * 32, t.encode())
        assert read() == t
        assert vm.rd(dst, 24) == want
    empty = read()
    assert empty == ((1 << 64) - 1 if name in ("x86_64", "arm64") else (1 << 63))
    print(name, len(TEXTS), "messages + exhausted queue", hex(empty))
    assert pcs == [SEND_RECV[name][0]] * len(TEXTS) + [SEND_RECV[name][1]] * (
        len(TEXTS) + 1
    )


def runtime():
    run("linux", LinuxOracle())
    run("android", AndroidOracle())
    run("windows", WindowsMachine())
    for name, im in images().items():
        run(name, MachMachine(im, lse=True))


def linux_worker():
    vm = Worker()
    vm.occupied = False
    vm.life = s = Server(vm)
    s.start(None)
    s.check_capture()
    texts = ["noop", "name_问\x00号", "reset_modes", "level_0", "", "stop", "name_完成"]
    for text in texts:
        s.setup(text)
    sender = vm.rd(s.slot, 16)
    assert sender == vm.rd(s.captured[0] + 16, 16)
    assert sender != vm.rd(s.slot + 16, 16)
    block = vm.rq(vm.rq(s.slot + 8) + 8)
    headers = [vm.rd(block + i * 32, 24) for i in range(len(texts))]
    seen = []

    def verify_receiver(argument):
        assert vm.rd(argument, 16) == sender

    if NEGATIVE:
        try:
            verify_receiver(s.slot + 16)
        except AssertionError:
            pass
        else:
            raise AssertionError("accepted the opposite channel")

    def entering(uc, _):
        verify_receiver(uc.reg_read(SI))
        assert uc.reg_read(DI) == uc.reg_read(SP) + 0xE8

    def leaving(uc, _):
        out = uc.reg_read(SP) + 0xE8
        if vm.rq(out) == 1 << 63:
            seen.append("empty")
            return
        assert vm.rd(out, 24) == headers[len(seen)]
        seen.append(s.string(out))

    vm.trace(0x451C95, entering)
    vm.trace(0x451C9A, leaving)
    vm.invoke_sparse(0x438830, s.captured[0], timeout_us=5_000_000)
    assert seen == texts + ["empty"], seen
    assert s.port() == 9876
    assert s.snapshot()["info"]["room_name"] == "完成"
    assert s.sret(0x3FAF60, 0, s.slot + 16) == 1 << 63
    s.stop()
    print("linux worker", seen)


if __name__ == "__main__":
    import argparse

    options = argparse.ArgumentParser(description=__doc__)
    options.add_argument("--check", required=True, action="store_true")
    options.add_argument("--negative", action="store_true")
    NEGATIVE = options.parse_args().negative
    sites()
    runtime()
    linux_worker()
    if NEGATIVE:
        print("PASS 15 wrong cell words and one swapped channel rejected")

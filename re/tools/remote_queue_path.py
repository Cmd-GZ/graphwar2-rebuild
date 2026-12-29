"""Compare three queue-only downlink arms with each image's own add_event."""
import argparse
import struct
import subprocess
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from unicorn import arm64_const as arm, x86_const as x86

from linux_oracle import LinuxOracle
from macos_machine import MachMachine, mac_imports
from macos_symbols import images
from module_container_oracle import AndroidOracle

TAGS = (5, 14, 71)  # NewConnection -> ConnectedToServer, EntityRemoved, ChatMessage
HEAD = 1 << 63
# For each downlink tag, read of buffering, return PC from add_event (0 if no call).
PINS = {
    "Linux": ((0x3E386D, 0), (0x3E348A, 0), (0x3E3269, 0)),
    "Android": ((0x3E7B20, 0), (0x3E77F0, 0), (0x3E7634, 0)),
    "Mac-x86_64": ((0x4C530, 0x18DC54), (0x4C530, 0x18D743), (0x4C530, 0x18D553)),
    "Mac-arm64": ((0xEDB38, 0x92ABC), (0xEDB38, 0x92714), (0xEDB38, 0x92570)),
}
PUSH_RET = {5: 0x3E439C, 14: 0x3E438C, 71: 0x3E4375}


def references():
    yield "Linux", LinuxOracle(), 0x3E2830, 0x3D3530, False
    yield "Android", AndroidOracle(), 0x3E6DF0, 0x3D7A40, True
    for image in images().values():
        vm = MachMachine(image, lse=True)
        mac_imports(vm)
        remote = image.one("<graphwarrust::graphwar_remote_event_handler::GraphwarRemoteEventHandler>::handle_server_remote_event")
        add = image.one("<graphwarrust::graphwar_event_queue::GraphwarEventQueue>::add_event")
        yield f"Mac-{image.arch}", vm, remote, add, vm.arm


def player(path, kind):
    if kind == 62:
        from player_machine import Machine
        vm = Machine(path)
        one = vm.pick
    else:
        from replay_seek_pair import ArmPlayer
        assert kind == 183
        vm = ArmPlayer(str(path))
        raw = subprocess.check_output(["nm", "-C", "--defined-only", path], text=True)
        symbols = [row.split(None, 2) for row in raw.splitlines()]

        def one(suffix):
            pc, = {int(p, 16) for p, _, name in symbols if name.endswith(suffix)}
            return pc

    remote = one(("::GraphwarRemoteEventHandler>::handle_server_remote_event",
                  "::GraphwarRemoteEventHandler::handle_server_remote_event"))
    add = one(("::GraphwarEventQueue>::add_event", "::GraphwarEventQueue::add_event"))
    return "/".join(path.parts[-3:]), vm, remote, add, kind == 183


def run(name, vm, remote, add, a64, expect=None):
    print(f"{name} remote={remote:#x} add={add:#x}")
    queue = LinuxOracle.rc(vm, 64) + 24
    handle = vm.alloc(8)
    vm.wr(handle, struct.pack("<Q", queue - 24))
    event, message = vm.alloc(72), vm.alloc(8)
    vm.wr(message, b"abcdefg!")
    fifo, staged = vm.alloc(3 * 72), vm.alloc(3 * 72)
    pc_reg = arm.UC_ARM64_REG_PC if a64 else x86.UC_X86_REG_RIP
    arg_reg = arm.UC_ARM64_REG_X0 if a64 else x86.UC_X86_REG_RDI

    def access(uc, kind, addr, n, val, _):
        pc = uc.reg_read(pc_reg)
        if kind == UC_MEM_READ:
            if addr <= queue + 56 < addr + n:
                # Zero can mean either before acquisition or after release.
                assert not writes and locks in ([], [2**64 - 1]), "late buffering read"
                assert vm.rd(queue + 56, 1) == bytes([buffered])
                borrow = vm.rq(queue - 8)
                assert borrow == (2**64 - 1 if locks else 0)
                reads.append((pc, borrow))
        elif addr == queue - 8:
            assert n == 8
            locks.append(val & (2**64 - 1))
        elif addr in (queue + 24, queue + 48):
            assert len(reads) == 1, "append without a buffering read"
            assert locks == ([2**64 - 1] if downlink else [])
            assert vm.rq(queue - 8) == (2**64 - 1 if downlink else 0)
            assert n == 8 and val == 2
            writes.append((addr - queue, pc))

    def entry(uc, pc, *_):
        assert uc.reg_read(arg_reg) == queue
        ret = uc.reg_read(arm.UC_ARM64_REG_LR) if a64 else vm.rq(uc.reg_read(x86.UC_X86_REG_RSP))
        (calls if pc == add else pushes).append(ret)

    vm.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, access, begin=queue-8, end=queue+63)
    vm.uc.hook_add(UC_HOOK_CODE, entry, begin=add, end=add)
    if name == "Linux":
        vm.uc.hook_add(UC_HOOK_CODE, entry, begin=0x509760, end=0x509760)
    for index, tag in enumerate(TAGS):
        out = 7 if tag == 5 else tag
        body = struct.pack("<QQQI", 8, message, 8, 12345) if tag == 71 else struct.pack("<I", 12345)
        for buffered in (0, 1):
            # A nonempty queue wrapping to slot 0 and a distinct stage with a live slot 0.
            # Reserve space so no allocator is on the append path.
            results = []
            for downlink in (False, True):
                vm.wr(queue, struct.pack("<8Q", 3, fifo, 2, 1, 3, staged, 1, buffered))
                prev = struct.pack("<QI", HEAD + 14, 999).ljust(72, b"\0")
                vm.wr(fifo, bytes([0xDA])*144 + prev)
                vm.wr(staged, prev + bytes([0xCD])*144)
                head = struct.pack("<Q", HEAD + (tag if downlink else out))
                vm.wr(event, (head + body).ljust(72, b"\0"))
                reads, writes, locks, calls, pushes = [], [], [], [], []
                if downlink:
                    vm.invoke(remote, event, handle, 0)
                else:
                    vm.invoke(add, queue, event)
                assert locks == ([2**64-1, 0] if downlink else [])
                assert vm.rq(queue-8) == 0
                assert vm.rd(queue, 64) == struct.pack("<8Q", 3, fifo, 2, 2-buffered, 3, staged, 1+buffered, buffered)
                assert vm.rd(fifo+72, 144) == bytes([0xDA])*72 + prev
                assert vm.rd(staged, 72) == prev and vm.rd(staged+144, 72) == bytes([0xCD])*72
                unused, pad = (fifo, 0xDA) if buffered else (staged+72, 0xCD)
                assert vm.rd(unused, 72) == bytes([pad])*72
                dst = staged+72 if buffered else fifo
                live = vm.rd(dst, 8+len(body))
                assert live == struct.pack("<Q", HEAD+out) + body
                assert vm.rd(message, 8) == b"abcdefg!"
                results.append((vm.rd(queue, 64), live))
                (flag_pc, borrow), = reads
                assert borrow in (0, 2**64 - 1)
                (offset, len_pc), = writes
                assert offset == (48 if buffered else 24)
                if not downlink:
                    assert len(calls) == 1 and not pushes and borrow == 0
                    direct = (flag_pc, len_pc)
                    continue
                assert len(calls) <= 1
                assert bool(calls) == ((flag_pc, len_pc) == direct)
                if name in PINS:
                    # Two Android arms read buffering before the mutable flag store.
                    assert (borrow == 0) == (name == "Android" and tag in (5, 14))
                    ref_pc, ref_ret = PINS[name][index]
                    assert flag_pc == ref_pc and calls == ([ref_ret] if ref_ret else [])
                if expect is not None:
                    assert bool(calls) == expect, (name, tag, calls, expect)
                if name == "Linux":
                    assert pushes == ([] if buffered else [PUSH_RET[tag]])
                print(f"  tag={tag:2} stage={buffered} flag={flag_pc:#x} len={len_pc:#x}"
                      f" add_ret={calls[0] if calls else 0:#x} push_ret={pushes[0] if pushes else 0:#x}"
                      f" borrow_at_flag={-int(bool(borrow))}")
            assert results[0] == results[1]


def main():
    if not __debug__:
        raise SystemExit("assertions required")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--through", type=Path, action="append", default=[], help="expect named add_event")
    ap.add_argument("--folded", type=Path, action="append", default=[], help="expect distinct flag test")
    args = ap.parse_args()
    paths = args.through + args.folded
    if paths:
        from player_machine import player_elf_machines
        kinds = player_elf_machines(paths)
    for item in references():
        run(*item)
    for path in paths:
        run(*player(path, kinds[path]), expect=path in args.through)
    print(f"checked {4+len(paths)} images x {len(TAGS)} tags x 2 modes, each versus direct add_event")


if __name__ == "__main__":
    main()

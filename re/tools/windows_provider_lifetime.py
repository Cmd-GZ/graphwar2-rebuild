"""Windows 2.0.60 provider admission and GameInfo ownership. In-memory peers only.

From repository root, set PYTHONPATH=re/tools and use the reference venv.
"""

import argparse
import hashlib
import struct

from linux_oracle import _require as check
from unicorn import UC_HOOK_CODE, x86_const
from windows_providers_oracle import (
    HIGH,
    NEXT_ID,
    SECOND,
    B,
    Providers,
    frame,
    info,
    removed,
    version,
)

if not __debug__:
    raise SystemExit("Run without -O (base oracle uses assert)")

DLL = "ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8"
MAPPED = ("[::1]:1111", "192.0.2.1:1111")
PUBLIC = "203.0.113.7:1111"


def addresses(case):
    return (PUBLIC, PUBLIC) if case == "pending" else MAPPED


ADMISSION = [
    0x1AC1F1,
    0x1AC21F,
    0x1AC27C,
    0x1AC29C,
    0x1AC2A7,
    0x1AC2D8,
    0x19E912,
    0x19E9AE,
    0x19E9E3,
    0x19E9FF,
    0x1AC2E9,
    0x1AC175,
]
READ = 0x19EC0E
DROP = 0x19EBFE
PUSH = 0x19EBF0
PAYLOAD = [READ, 0x19ECAC, 0x19F170, 0x19F18F]
BODY = [READ, DROP] + PAYLOAD + [PUSH, DROP] + PAYLOAD + [0x19F1AF, PUSH, DROP, READ]
DISCARD = [0x19F33D, 0x19F33D, 0x19F364, 0xF8AF4, 0x810A3, 0x810F8]
TAILS = {
    "limit": [0x19F28D, 0x19F299, 0x19F378],
    "pending": [0x19F2CF],
    "timeout": [0x19F28D, 0x19F299, 0x19F2C5] + DISCARD,
    "reset": [0x19F28D, 0x19F30A] + DISCARD,
}


def capture(case):
    src, dst = addresses(case)
    p = Providers()
    vm = p.vm
    live = p.platform.allocations
    check(hashlib.sha256(vm.pe.data).hexdigest() == DLL)
    path, size, line, col = struct.unpack("<QQII", vm.rd(B + 0x14E5F78, 24))
    check((vm.rd(path, size), line, col) == (b"src/server_broker_provider_connection.rs", 27, 39))
    check(vm.rd(B + 0x14E6558, 43) == b"called `Result::unwrap()` on an `Err` value")
    traces, names, dropped, original, inserts, errors = [], [], [], [], [], []
    msg = []

    def room(at):
        ptr = vm.rq(at + 8)
        check(ptr in live)
        return ptr, p.string(at), p.read_address(at + 24)

    def trace(uc, pc, *_):
        rva = pc - B
        traces.append(rva)
        a, b, c, d = (uc.reg_read(r) for r in vm.ARGS)
        if rva == 0x1AC21F:
            inner = b"\x14New connection from \xc0\x01.\0"
            check(vm.rd(b, len(inner)) == inner)
        elif rva == 0x1AC27C:
            template = b"\x01[\xc02] src/server_broker_room_provider_handler.rs:51 - \xc0\x01\n\0"
            check(vm.rd(a, len(template)) == template)
            time, utc, s, display = struct.unpack("<4Q", vm.rd(b, 32))
            check(vm.rd(time, 12) == p.platform.stamp)
            check((utc, display) == (B + 0x128EB0, B + 0x1A67D0))
            check(p.string(s) == "New connection from [::ffff:192.0.2.1]:1070.")
            msg.append(vm.rq(s + 8))
        elif rva == 0x1AC29C:
            check([a] == msg and live[a] == (b, c) and c == 1)
        elif rva == 0x1AC2A7:
            check(msg[0] not in live and p.u32(NEXT_ID) == 1)
        elif rva == 0x1AC2D8:
            check(b == 70 and p.u32(NEXT_ID) == 2)
        elif rva == 0x19E9FF:
            check(vm.rd(b, c) == b"::1")
        elif rva == 0x19ECAC:
            original.append(room(b))
        elif rva == 0x19F170:
            names.append(room(b))
        elif rva == 0x19F18F:
            inserts.append(room(d))
            check(p.read_address(c) == dst)
            check(all(at in live for at in (names[-1][0], original[-1][0])))
        elif rva == PUSH:
            idx = uc.reg_read(x86_const.UC_X86_REG_RAX)
            check(room(b + idx * 8) == names[-1])
            check(original[-1][0] in live and inserts[-1][0] in live)
        elif rva == DROP:
            if vm.rq(a) >> 63:
                check(vm.rq(a) == HIGH + 0x41)  # VersionInfo
            else:
                check(room(a) == original[-1])
        elif rva == READ and original:
            check(original[-1][0] not in live)
        elif rva == 0x19F1AF:
            check(room(a) == inserts[0])
        elif rva == 0x19F28D:
            errors.append(a)
        elif rva in (0x19F378, 0x19F2C5, 0x19F30A):
            check(errors == [vm.rq(a)])
        elif rva == 0x19F33D:
            dropped.append(room(a))
        elif rva == 0x810A3:
            check(a == 70 and not p.peers[70].closed)
        elif rva == 0x810F8:
            check(p.peers[70].closed and room(a + 32) == inserts[1])

    for off in set(ADMISSION + BODY + sum(TAILS.values(), [])):
        vm.uc.hook_add(UC_HOOK_CODE, trace, begin=B + off, end=B + off)
    accepted = p.step(accept={70: "::ffff:192.0.2.1"})
    check(accepted["connections"] == {1: [70, "192.0.2.1:1070", 0]})
    check(traces == ADMISSION)
    traces.clear()
    peer = p.peers[70]
    peer.input = b"".join(frame(s.encode()) for s in (version("windows"), info("A", src), info("B", src)))
    # Leave the next body incomplete, with the full length header available.
    if case == "pending":
        peer.input += frame(info("C", src).encode())[:-1]
    if case == "reset":
        peer.end = "ConnectionReset"
    p.ns = 60 * SECOND + (case == "timeout")
    vm.invoke(p.poll, p.vec, p.obj)
    check(len(p.platform.outputs) == p.platform.clocks == 1)
    check(p.elapsed_calls == ([] if case == "reset" else [p.ns]))
    table = p.entries(p.obj + 8, 136)
    start = vm.rq(p.vec + 8)
    check(inserts[0][0] not in live)
    if case in ("reset", "timeout"):
        check(not table and peer.closed and p.events() == [removed(dst)])
        check(dropped == names and all(r[0] not in live for r in names + inserts))
    else:
        (pair,) = table
        (kv,) = p.entries(pair + 8 + 56, 104)
        check(room(kv + 32) == inserts[1] and not peer.closed)
        check(vm.rq(p.vec + 16) == 2 and [room(start), room(start + 72)] == names)
    return traces, original, names, inserts


def verify(case, traces, original, names, inserts):
    src, dst = addresses(case)
    check(traces == BODY + TAILS[case], [hex(n) for n in traces])
    for triplet in zip(original, names, inserts, strict=True):
        check(len({ptr for ptr, *_ in triplet}) == 3)
    for array, addr in ((original, src), (names, dst), (inserts, dst)):
        check([(n, at) for _, n, at in array] == [("A", addr), ("B", addr)])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    for case in TAILS:
        traces, original, names, inserts = capture(case)
        verify(case, traces, original, names, inserts)
        print(case, "tail", " ".join(hex(k) for k in traces[len(BODY) :]))
        if case == "limit":
            print(
                "A/B name storage (in, out, table)",
                [[hex(row[0]) for row in group] for group in zip(original, names, inserts)],
            )
            if args.negative:
                for t, n in (
                    (traces, [(original[0][0], "A", MAPPED[1]), names[1]]),
                    (traces[:-2] + traces[-2:][::-1], names),
                ):
                    try:
                        verify(case, t, original, n, inserts)
                    except AssertionError:
                        continue
                    raise AssertionError("missed negative control")
                print("rejected input reuse and reversed WouldBlock order")


if __name__ == "__main__":
    main()

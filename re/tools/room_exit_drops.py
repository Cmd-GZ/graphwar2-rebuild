"""Locate and exercise the room worker's destructor in the original releases."""

from argparse import ArgumentParser
import gc
from pathlib import Path
from struct import pack
import capstone as cs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as arm
from desktop_history_vm import BASE, registers, target
from queue_publication import disassembler
from room_registration_history import calls, originals
from desktop_history import releases
from itch_reference import require


def direct(i):
    if i.mnemonic not in ("call", "bl"):
        return False
    o = i.operands[0]
    return o.type == cs.CS_OP_IMM or (
        o.type == cs.CS_OP_MEM and o.mem.base == cs.x86.X86_REG_RIP
    )


def find(img):
    names, worker, ops, _, sites, spans = calls(img)
    md = disassembler(img)
    # Both the successful arm and cleanup reference the same destructor. Find the
    # callee through those two edges before checking symbols where available.
    candidates = {}
    for i in ops[sites[-1] :]:
        if not direct(i):
            continue
        pc = target(img.vm, i)
        if pc not in spans or not 110 <= spans[pc] <= 1050:
            continue
        if pc in candidates:
            candidates[pc][1].append(i.address)
            continue
        dec = list(md.disasm(img.vm.mem_read(pc, spans[pc]), pc))
        offsets = {
            o.mem.disp for ins in dec for o in ins.operands if o.type == cs.CS_OP_MEM
        }
        if not {24, 32, 88, 96, 104} <= offsets:
            continue
        candidates[pc] = (dec, [i.address])

    def is_data(ops):
        return (
            any(
                i.mnemonic == "dec" and i.operands[0].type == cs.CS_OP_MEM
                for i in ops[:19]
            )
            or img.arm
        )

    viable = [
        (pc, dec, refs)
        for pc, (dec, refs) in candidates.items()
        if len(refs) == 2 and is_data(dec) and pc
    ]
    [(pc, dec, refs)] = viable
    require(
        any(i.mnemonic == "ret" for i in ops if refs[0] < i.address < refs[1]),
        "worker return",
    )
    if img.tag.startswith("l") and not img.early:
        require(not names.get(pc), "stripped")
    else:
        require(
            "drop" in names[pc] and "graphwar_game_server::GameServerData" in names[pc],
            names[pc],
        )
    return worker, pc, dec, refs


FRAME = BASE + 0x200
BUCKETS = BASE + 0x1000
NAME = BASE + 0x2000
QUEUE, HANDLER, MODULES, INFO, FLAG = [BASE + 0x3000 + i * 0x200 for i in range(5)]
STACK = BASE + 0xC000
EXIT = BASE + 0xE000


def record(img):
    u = img.vm
    w, drop, ops, refs = find(img)
    u.mem_map(BASE, 0x10000)
    pc, sp, _, args = registers(img)

    def words(*v):
        return pack("<" + "Q" * len(v), *v)

    def at():
        return u.reg_read(pc)

    def value(a):
        return int.from_bytes(u.mem_read(a, 8), "little")

    calls = {i.address: i for i in ops if direct(i)}

    def wr(u, _, a, n, v, data):
        if a not in watched:
            return
        require(
            n == 8 and v == value(a) - 1, (img.tag, hex(at()), hex(a), value(a), n, v)
        )
        actual.append((next(watched[a]), at()))

    def step(u, a, size, data):
        # Both allocations live in guest memory. Intercept deallocation only.

        if a not in calls:
            return
        v, n, align = [u.reg_read(r) for r in args]
        if v == NAME:
            require((n, align) == (cap, 1), (img.tag, n, align))
            actual.append(("name", a))
        elif v == BUCKETS:
            require((n, align) == (448 + 8 + group, group), (img.tag, n, align))
            actual.append(("table", a))
        else:
            raise ValueError((img.tag, hex(drop), hex(a), hex(v), n, align, actual))
        frees.add(target(u, calls[a]))
        u.reg_write(pc, a + size)

    u.hook_add(UC_HOOK_MEM_WRITE, wr, begin=QUEUE, end=FLAG + 16)
    u.hook_add(UC_HOOK_CODE, step, begin=drop, end=ops[-1].address)
    group = 8 if img.arm else 16
    frees = set()
    out = []
    # Distinct counters separate field offsets even though the two queue
    # references alias in the assembled server. No callback entries are live.
    for cap, separate in [(23, False), (23, True), (0, False)]:
        handler = HANDLER if separate else QUEUE
        actual = []
        watched = {
            QUEUE: iter(["queue"] if separate else ["queue", "handler"]),
            MODULES: iter(["modules"]),
            INFO: iter(["info"]),
            FLAG: iter(["flag"]),
        }
        if separate:
            watched[HANDLER] = iter(["handler"])
        initial = {QUEUE: 11, HANDLER: 13, MODULES: 17, INFO: 19, FLAG: 23}
        for a, count in initial.items():
            u.mem_write(a, words(count, 1))
        u.mem_write(BUCKETS + 448, b"\xff" * (8 + group))
        u.mem_write(NAME, b"room")
        u.mem_write(
            FRAME,
            words(
                cap,
                NAME if cap else 1,
                4 if cap else 0,
                QUEUE,
                handler,
                BUCKETS + 448,
                7,
                7,
                0,
                0,
                0,
                MODULES,
                INFO,
                FLAG,
                0,
            ),
        )
        u.reg_write(sp, STACK if img.arm else STACK - 8)
        if img.arm:
            u.reg_write(arm.UC_ARM64_REG_LR, EXIT)
        else:
            u.mem_write(STACK - 8, words(EXIT))
        u.reg_write(args[0], FRAME)
        try:
            u.emu_start(drop, EXIT, count=1500)
        except Exception as e:
            raise RuntimeError((img.tag, img.arch, hex(drop), hex(at()), actual)) from e
        want = (
            ["queue", "handler", "table", "modules"]
            + (["name"] if cap else [])
            + ["info", "flag"]
        )
        require(
            at() == EXIT and [k for k, _ in actual] == want,
            (img.tag, hex(at()), actual),
        )
        require(
            all(
                value(p) == n - [QUEUE, handler, MODULES, INFO, FLAG].count(p)
                for p, n in initial.items()
            ),
            img.tag,
        )
        out.append(dict(actual))
    require(
        out[0] == out[1]
        and out[-1] == {k: v for k, v in out[0].items() if k != "name"},
        img.tag,
    )
    [dealloc] = frees
    base = getattr(img, "base", 0)
    return (
        img.tag,
        img.arch,
        *[hex(a - base) for a in (w, *refs, drop, *out[0].values(), dealloc)],
    )


TABLE = Path(__file__).resolve().parents[1] / "fixtures/room_exit_drops.tsv"
FIELDS = "build arch worker call_1 call_2 destructor queue handler table modules name info flag dealloc".split()


def validate(rows):
    expected = {("a60", "arm64")}
    for tag, r in releases().items():
        expected.add((tag, "x86_64"))
        if r["os"] == "macos" and tag != "m45":
            expected.add((tag, "arm64"))
    require(
        len(rows) == len(expected) == 41 and {(r[0], r[1]) for r in rows} == expected,
        "missing or duplicate slice",
    )
    for tag, arch, *values in rows:
        require(len(values) == len(FIELDS) - 2, (tag, arch, "columns"))
        w, s1, s2, drop, *sites, release = [int(v, 16) for v in values]
        require(
            0 < w < s1 < s2 and release > 0 and sites == sorted(set(sites)),
            (tag, arch, "sites"),
        )
        require(
            drop > 0 and all(drop < p < drop + 1050 for p in sites),
            (tag, arch, "drop extent"),
        )


def main():
    p = ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true")
    a = p.parse_args()
    require(__debug__, "run without -O")
    rows = []
    for img in originals():
        row = record(img)
        rows.append(row)
        print(*row[:2], row[5], flush=True)
        del img
        gc.collect()
    validate(rows)
    data = "".join("\t".join(v) + "\n" for v in [FIELDS, *rows]).encode("ascii")
    if a.write:
        TABLE.write_bytes(data)
    else:
        require(TABLE.read_bytes() == data, "room destructor ledger")
    print(len(rows), "images, 3 paths each")


if __name__ == "__main__":
    main()

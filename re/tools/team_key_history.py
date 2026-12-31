"""Check enum-key representation and palette lookup in archived game images.

Supply ordinary HashMap storage and a fixed RandomState. Run the caller up
to the first call after the lookup. Color selection is tested separately.
"""

from argparse import ArgumentParser
from pathlib import Path
from hashlib import sha256
from itertools import islice
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, arm64_const as arm
from desktop_history_vm import (
    BASE,
    registers,
    call_resolver,
    source_groups,
    target,
    local_image,
    images,
)
from pending_fire_history import lookup
from pending_state_history import SP, END, q, NAME, check_platform, check_producer
from queue_publication import disassembler
from removed_history import GS
from itch_reference import require
from opening_history import AND
from ending_player import PROFILES

REFERENCE = (0xFAAC27D4701CC339, 0xCA32BBA0C5EBBB02)
BYTE = (0x5F1591C4754FE0B4, 0x4B90027AD2C777AA)
MASK = (1 << 64) - 1
STATES = ((11, 22), (22, 11), (0, 0), (MASK, 1 << 63))

TABLE = Path(__file__).resolve().parents[1] / "fixtures/team_key_history.tsv"
CHG = NAME + ("request_change_team",)
COLOR = ("graphwar_color_manager", "GraphwarColorManager", "add_team_color")
REF = [
    (306, 113),
    (308, 49),
    (316, 34),
    (318, 119),
    (319, 35),
    (321, 123),
    (322, 55),
    (323, 38),
]
C, M, K, CTRL, PAL = [BASE + 4096 * i for i in range(2, 7)]


def first_calls(img, pc, n):
    ops = disassembler(img).disasm(img.vm.mem_read(pc, 2048), pc)
    calls = list(
        islice(
            (
                (op.address, target(img.vm, op), op.size)
                for op in ops
                if op.mnemonic in ("bl", "call")
            ),
            n,
        )
    )
    require(len(calls) == n, "short body")
    return calls


def sites(img):
    change = (
        lookup(img, CHG)
        if img.names is not None
        else source_groups(img.tag, GS, {CHG: REF})[CHG]
    )
    site, paint, _ = first_calls(img, change, 5)[4]
    if img.names is not None:
        require(lookup(img, COLOR) == paint, ("paint call", img.tag))
    call, h, n = first_calls(img, paint, 1)[0]
    return change, site, paint, call, h, n


def binaries():
    yield from images(apple_atomics=True)
    yield local_image(AND, True, owners=(NAME, COLOR[:2]))


def invoke(img, entry, *args):
    u = img.vm
    pc, sp, ret, params = registers(img)
    for reg, value in zip(params, args):
        u.reg_write(reg, value)
    u.reg_write(sp, SP if img.arm else SP - 8)
    if img.arm:
        u.reg_write(arm.UC_ARM64_REG_LR, END)
    else:
        u.mem_write(SP - 8, q(END))
    u.emu_start(entry, END, count=3000)
    return u.reg_read(pc), u.reg_read(ret)


def seed(u, rows):
    tags = bytearray([255] * 32)
    u.mem_write(CTRL - 1024, b"\xaa" * 1024)
    for k, h in rows.items():
        i = h & 31
        require(tags[i] == 255, "colliding test setup")
        tags[i] = h >> 57
        p = PAL + 16 * k
        u.mem_write(p, bytes((10, 20 + k, 30, 40, 50 + k, 60)))
        u.mem_write(CTRL - 32 * (i + 1), q(k, 2, p, 2))
    u.mem_write(CTRL, bytes(tags + tags[:16]))
    u.mem_write(C + 96, q(CTRL, 31, 28 - len(rows), len(rows), 11, 22))


def check_write(reads, writes, k, width):
    require(reads == [(0, 1)], "enum field read")
    require(writes == [k.to_bytes(width, "little")], ("input to Hasher", k, writes))


def check_access(records, key, index, hit):
    require(records and records[0][0] == index, "control group")
    fields = [(p, n) for p, n in records if p < 0]
    start = -32 * (index + 1)
    if hit:
        require(fields and fields[0] == (start, 1), "one-byte bucket key")
        require(
            all(start + 8 <= p < p + n <= start + 32 for p, n in fields[1:]),
            ("bucket bounds", key, records),
        )
    else:
        require(not fields, "bucket read after miss")


class Probe:
    def __init__(self, img):
        self.img = img
        u = self.u = img.vm
        u.mem_map(BASE, 0x20000)
        self.change, self.paint_call, self.paint, self.call, self.h, n = sites(img)
        _, _, self.ret, self.args = registers(img)
        self.control = []
        self.reads = []
        self.writes = []

        u.hook_add(UC_HOOK_MEM_READ, self.key_read, begin=K, end=K + 7)
        u.hook_add(UC_HOOK_MEM_READ, self.bucket, begin=CTRL - 1024, end=CTRL + 47)
        # Record the input to the first write in the standard library helper.
        [self.transfer] = first_calls(img, self.h, 1)
        p = self.transfer[0]
        u.hook_add(UC_HOOK_CODE, self.transfer_key, begin=p, end=p)
        u.hook_add(UC_HOOK_CODE, self.returned, begin=self.call + n, end=self.call + n)
        self.called = call_resolver(img, disassembler(img))
        self.after = None
        self.value = None
        u.hook_add(UC_HOOK_CODE, self.next_call)
        u.ctl_flush_tb()

    def key_read(self, u, t, p, n, v, _):
        self.reads.append((p - K, n))

    def bucket(self, u, t, p, n, v, _):
        self.control.append((p - CTRL, n))

    def transfer_key(self, u, p, n, _):
        b = u.reg_read(self.args[1])
        c = u.reg_read(self.args[2])
        require(SP - 1024 <= b <= SP - 1 and c in (1, 8), "discriminant argument")
        self.writes.append(bytes(u.mem_read(b, c)))

    def returned(self, u, p, n, _):
        self.value = u.reg_read(self.ret)

    def next_call(self, u, p, n, _):
        if self.value is not None and self.called(p, n) is not None:
            self.after = p
            u.emu_stop()

    def direct(self, k, state, width):
        self.u.mem_write(M, q(*state))
        self.u.mem_write(K, q(0xA1B2C3D4E5F60000 | k))
        self.reads.clear()
        self.writes.clear()
        pc, value = invoke(self.img, self.h, M, K)
        require(pc == END, "key helper did not return")
        check_write(self.reads, self.writes, k, width)
        return value

    def pool(self, k, hashes, keys, positive, width):
        seed(self.u, keys)
        self.control.clear()
        self.writes.clear()
        self.value = self.after = None
        pc, _ = invoke(self.img, self.paint, C + 24, 21, k)
        require(
            pc == self.after
            and self.value == hashes[k]
            and self.writes == [k.to_bytes(width, "little")],
            "palette lookup",
        )
        check_access(self.control, k, hashes[k] & 31, positive)
        return pc


def run(img, width):
    require(width in (1, 8), "tested widths")
    p = Probe(img)
    vals = [p.direct(k, s, width) for s in STATES for k in (0, 1)]
    expected = REFERENCE if width == 8 else BYTE
    require(tuple(vals[:2]) == expected, "team key results")
    positions = []
    for k in (0, 1):
        own = p.pool(k, expected, dict(enumerate(expected)), True, width)
        miss = p.pool(k, expected, {1 - k: expected[1 - k]}, False, width)
        require(own != miss, "miss must take a different path")
        real = p.pool(k, expected, dict(enumerate(REFERENCE)), width == 8, width)
        require(real == (own if width == 8 else miss), "reference table")
        positions.append((own, miss))
    require(positions[0] == positions[1], "draw paths")
    row = (
        p.change,
        p.paint_call,
        p.paint,
        p.call,
        p.h,
        p.transfer[0],
        p.transfer[1],
        *positions[0],
    )
    return row, q(*vals)


HASHES = {
    1: "77c31bfc76171defa05abc32b7aef7c659f8dc7a6457421cebdac31ffae50ce6",
    8: "2aa4e97a6b418ac81c7279ef9c0087e77eefcf985c96b55829d992a04b0fded7",
}


def scan():
    lines = [
        "build arch change color_call color lookup hash_one write_call write_target present absent results_sha256".replace(
            " ", "\t"
        )
    ]
    seen = set()
    reference = None
    for img in binaries():
        key = (img.tag, img.arch)
        require(key not in seen, key)
        seen.add(key)
        row, result = run(img, 8)
        if reference is None:
            reference = result
        digest = sha256(result).hexdigest()
        require(result == reference and digest == HASHES[8], key)
        lines.append("\t".join([*key, *map(hex, row), digest]))
    require(len(seen) == 41, "missing platform")
    return "\n".join(lines) + "\n"


def validate(path, width, profile):
    img = local_image(path, False, owners=(NAME, COLOR[:2]))
    check_platform(img, profile, path)
    check_producer(profile, path.read_bytes())
    row, result = run(img, width)
    digest = sha256(result).hexdigest()
    require(digest == HASHES[width], "unexpected hash results")
    print(path.name, profile, width, *map(hex, row), digest)


def main():
    parser = ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true")
    group.add_argument("--players", nargs=2, metavar=("PROFILE", "BUILD_DIR"))
    group.add_argument("--linux-player", type=Path)
    args = parser.parse_args()
    if args.check:
        require(
            TABLE.read_text(encoding="ascii") == scan(), "team_key_history.tsv differs"
        )
        print(
            "41 images, each with 8 direct calls and 6 color lookups before the next call"
        )
    elif args.players:
        profile, root = args.players
        require(profile in PROFILES, "profile")
        ext = ".dll" if profile == "win96" else ".so"
        for label, width in [("baseline", 1), ("candidate", 8)]:
            validate(Path(root) / (label + ext), width, profile)
    else:
        validate(args.linux_player, 8, "linux99")


if __name__ == "__main__":
    main()

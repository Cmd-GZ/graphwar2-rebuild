"""Check GameClient lookups across releases and optional matched player pairs.

The Linux runs use the actual container and tick handler. On Windows the
registry lookup is a stub and the state getter is real. Stop before unwinding.
No sockets or host threads are used.
"""

from argparse import ArgumentParser
from collections import Counter
import gc
import subprocess
from hashlib import sha256
from itertools import chain
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_CODE
from unicorn import x86_const as x

from client_frame_clock import Case, Run, U64, normalized
from desktop_history_vm import (
    BASE,
    images,
    local_image,
    source_locations,
    source_references,
    target,
)
from effect_replacement_history import AND, PROFILES, machine
from itch_reference import require
from linux_oracle import REF_DIR
from server_accept_sites import LinuxElf, decode

FILE = b"src/graphwar_game_client.rs"
CLIENT = ("graphwar_game_client", "GraphwarGameClient")
HANDLER = ("graphwar_client_connection_handler", "GraphwarClientConnectionHandler")
STATE = "get_connection_state"
NEW = tuple((line, 17) for line in range(53, 75))
FRAME = ((130, 41), (130, 86), (132, 28))
TICK = ((139, 41), (139, 86), (140, 22))
GENERIC = ((152, 22), (152, 49))
WAIT = ((101, 61), (103, 48)) + 2 * GENERIC
RELEASE = {
    *NEW,
    (84, 22),
    (93, 57),
    *WAIT,
    (118, 57),
    *FRAME,
    *TICK,
    (159, 41),
    (164, 37),
    (164, 97),
    (165, 34),
    (173, 41),
    (178, 37),
    (178, 97),
    (179, 34),
    *((line, 26) for line in range(186, 223, 4)),
    (227, 40),
    (228, 26),
    (234, 57),
    (235, 30),
    (241, 57),
    (242, 30),
}

# The pre-change build shares the generic lookup in both clock paths.
OLD_GET = ((337, 22), (337, 49))
OLD = {
    *((line, 26) for line in range(30, 87, 7)),
    *(
        (line, 17)
        for line in (
            142,
            143,
            146,
            151,
            154,
            157,
            158,
            161,
            164,
            167,
            170,
            171,
            174,
            177,
            180,
            183,
            186,
            189,
            192,
            195,
            198,
            201,
            224,
            321,
        )
    ),
    (213, 40),
    (277, 42),
    (281, 26),
    (303, 25),
    *OLD_GET,
    (343, 14),
    (358, 27),
    (363, 23),
    (363, 67),
    (367, 18),
    (380, 27),
    (385, 23),
    (385, 67),
    (389, 18),
    (403, 31),
    (405, 26),
    (416, 31),
    (418, 26),
    (430, 27),
    (431, 26),
    (438, 26),
}


def shift(points, early):
    return (
        tuple((r - (2 if r <= 103 else 3), c) for r, c in points)
        if early
        else tuple(points)
    )


def check_sites(found, *, win=False, early=False, old=False):
    require(not (old and early), "incompatible layouts")
    wanted = set(OLD if old else shift(RELEASE, early))
    if win:
        wanted.add((314, 14) if old else (121 if early else 124, 53))
    require(len(wanted) == 59 + win - 4 * old, "location table")
    require(
        set(found) == wanted,
        ("missing", sorted(wanted - set(found)), "extra", sorted(set(found) - wanted)),
    )


def linux_groups(tag, early):
    hits, lengths = source_references(tag, FILE)
    require(hits.keys() <= lengths.keys(), (tag, "unowned references"))
    check_sites(set(chain.from_iterable(hits.values())), early=early)
    groups = (
        NEW,
        FRAME,
        TICK,
        TICK + 2 * GENERIC,
        WAIT + (FRAME + TICK if early else ()),
    )
    entries = []
    for keys in groups:
        (entry,) = [
            pc
            for pc, rows in hits.items()
            if sorted(rows) == sorted(shift(keys, early))
        ]
        entries.append(entry)
    if tag == "l60":
        require(entries == [0x517690, 0x518400, 0x518240, 0x3D61A0, 0x516FD0], entries)
        for pc in (0x516450, 0x5164B0):
            require(sorted(hits[pc]) == list(GENERIC), hex(pc))
        # Audit multiplicity too. fn_locations alone would discard repeated LEAs.
        elf = LinuxElf(REF_DIR / "game/libgraphwarrust.so")
        for pc, rows in hits.items():
            actual = []
            for ins in elf.disasm_fde(pc):
                addr = elf.rip_target(ins)
                loc = elf.location_at(addr) if addr is not None else None
                if loc and loc[0] == FILE.decode():
                    actual.append(loc[1:])
            require(Counter(rows) == Counter(actual), (hex(pc), rows, actual))
    print(tag, len(hits), "Linux groups,", sum(map(len, hits.values())), "references")


class Clock(Run):
    """Distinguish frame entry, a nested tick, and a direct tick call."""

    def __init__(self, path, phase, fault):
        super().__init__(path, Case("due"), unit=True)
        self.phase, self.fault, self.armed = phase, fault, False
        if phase == "tick":
            (self.frame,) = (
                pc for pc, name in self.methods.items() if name == "client_tick"
            )
            self.args = (self.m.client,)
        if phase == "frame":
            self.arm()

    def arm(self):
        require(not self.armed, "second tick")
        self.armed = True
        if self.fault == "reader":
            self.m.wr(self.h + 16, pack("<Q", 1))
        elif self.fault == "writer":
            self.m.wr(self.reg + 16, pack("<Q", U64))
        elif self.fault == "missing":
            # Simulate an empty table before the actual typed lookup.
            require(self.m.rq(self.reg + 48) == 22, "registry count")
            self.m.wr(self.reg + 48, pack("<Q", 0))

    def hook(self, u, pc, *args):
        if self.phase != "frame" and self.methods.get(pc) == "client_tick":
            self.arm()
        super().hook(u, pc, *args)


def clock_check(result, phase, fault, old=False):
    actions = [name for name, _ in result["actions"]]
    prefix = {
        "frame": [],
        "nested": ["get", "poll", "client_tick"],
        "tick": ["client_tick"],
    }[phase]
    if fault == "ok":
        direct = phase == "tick"
        expected = ["client_tick", "get", "tick"]
        if not direct:
            expected = [
                "get",
                "poll",
                *expected,
                "pump",
                "cb.0.3",
                "cb.0.50",
                "cb.0.37",
                "cb.0.51",
                "cb.0.54",
                "get_wk",
                "cb.0.60",
                "poll",
            ]
        require(actions == expected, actions)
        require(result["panic"] is None and result["tick"] == 1, result)
        require(result["after"] == result["base"], result)
        require(
            result["queues"] == (int(direct), 0)
            and result["events"] == ([] if direct else [(0, 1)]),
            result,
        )
        return
    sites = FRAME if phase == "frame" else TICK
    if old:
        sites = (*OLD_GET, (303, 25) if phase == "frame" else (343, 14))
    kind, site = {
        "reader": ("exclusive", sites[2]),
        "writer": ("shared", sites[0]),
        "missing": ("unwrap", sites[1]),
    }[fault]
    expected = (kind, FILE.decode(), *site)
    require(result["panic"] == expected, (result["panic"], expected))
    require(
        actions == prefix + (["panic"] if fault == "writer" else ["get", "panic"]),
        actions,
    )
    clock = (1 + (phase == "nested") + (fault == "reader"), 3, int(fault == "reader"))
    registry = (1, 20, U64 if fault == "writer" else int(fault == "missing"))
    require(result["after"] == (clock, registry, *result["base"][2:]), result)
    require(
        result["tick"] == 0 and result["queues"] == (0, 0) and not result["events"],
        result,
    )


def clocks(path=None, old=False):
    answers = {}
    for phase in ("frame", "nested", "tick"):
        for fault in ("ok", "reader", "writer", "missing"):
            if phase == "nested" and fault == "ok":
                continue  # Covered by the successful full frame.
            run = Clock(path, phase, fault)
            result = run.run()
            require(run.armed, (phase, fault))
            clock_check(result, phase, fault, old)
            answers[phase, fault] = normalized(result)
            del run
            gc.collect()
    return answers


MAX = (1 << 63) - 1
STATES = (
    *((s, 0, 0, False) for s in range(4)),
    (1, 2, 1, False),
    (0, 0, 0, True),
    (0, U64, 0, False),
    (0, MAX, 0, False),
    (0, 0, U64, False),
    (0, 0, MAX, False),
)


def state_check(case, sites, raw, stop, status, log, returned):
    value, reg, handler, missing = case
    wanted = [("lookup", reg + 1, 2, handler)]
    if reg in (U64, MAX):
        outcome = sites[0], (reg, 2, handler), []
    elif missing:
        outcome = sites[1], (reg + 1, 2, handler), wanted
    elif handler in (U64, MAX):
        outcome = sites[2], (reg, 3, handler), wanted
    else:
        wanted.append(("state", reg, 3, handler + 1, raw))
        outcome = None, (reg, 2, handler), wanted
        require(returned == value, ("state", returned, value))
    require((stop, status, log) == outcome, (case, stop, status, log, outcome))


def windows(img, records, *, player=False, old=False):
    """Stub get_module and observe the real state read under a shared borrow."""
    u = img.vm
    (pc,) = img.names[(*CLIENT, STATE)]
    code = decode(u.mem_read(pc, 188), pc)
    getter, handler, *_ = [target(u, i) for i in code if i.mnemonic == "call"]
    owner = (HANDLER[0], HANDLER[1] + "<S>") if player else HANDLER
    require(set(img.names[(*owner, STATE)]) == {handler}, (img.tag, hex(handler)))
    ref = {p: key for key, p in records.items()}
    locs = {}
    for i in code:
        if i.mnemonic == "lea" and i.reg_name(i.operands[1].mem.base) == "rip":
            dest = i.address + i.size + i.disp
            if dest in ref:
                locs[i.address] = ref[dest]
    expected = (
        (*OLD_GET, (314, 14))
        if old
        else shift((*GENERIC, (124, 53)), not player and img.early)
    )
    require(tuple(locs.values()) == expected, (img.tag, locs, expected))
    if img.tag == "w60":
        require(
            (pc, getter, handler) == (0x1801321D0, 0x18004FD60, 0x180180AA0),
            "PE entries",
        )
        require(tuple(i - pc for i in locs) == (0x7A, 0x88, 0x96), locs)
    raw = img.tag in ("w45", "w47", "w48")
    stack, end = BASE + 0x10008, BASE + 0x15800
    client, reg, conn, state = (BASE + 0x1000 * i for i in range(1, 5))
    u.mem_map(BASE, 0x17000)

    def read(p):
        return unpack("<Q", u.mem_read(p, 8))[0]

    def put(p, v):
        u.mem_write(p, pack("<Q", v))

    def counts():
        return read(reg + 16), read(conn), read(conn + 16)

    def observe(vm, ip, *_):
        nonlocal stop
        if ip in locs:
            stop = locs[ip]
            vm.emu_stop()
            return
        arg = vm.reg_read(x.UC_X86_REG_RCX)
        if ip == getter:
            require(arg == reg + 24, "bad registry")
            log.append(("lookup", *counts()))
            p = vm.reg_read(x.UC_X86_REG_RSP)
            if not missing:
                put(conn, read(conn) + 1)
            vm.reg_write(x.UC_X86_REG_RAX, 0 if missing else conn)
            vm.reg_write(x.UC_X86_REG_RIP, read(p))
            vm.reg_write(x.UC_X86_REG_RSP, p + 8)
        else:
            require(ip == handler and arg in (state, conn + 24), "bad receiver")
            log.append(("state", *counts(), arg == state))

    for addr in (getter, handler, *locs):
        u.hook_add(UC_HOOK_CODE, observe, begin=addr, end=addr)
    u.ctl_flush_tb()
    put(client + 64, reg)
    put(conn + 96, state)
    for case in STATES:
        value, r, h, missing = case
        log = []
        stop = None
        put(conn, 2)
        put(reg + 16, r)
        put(conn + 16, h)
        put(state + 16, value << 16)
        put(stack, end)
        u.reg_write(x.UC_X86_REG_RSP, stack)
        u.reg_write(x.UC_X86_REG_RCX, client)
        u.emu_start(pc, end, count=2000)
        if stop is None:
            require(u.reg_read(x.UC_X86_REG_RIP) == end, "no return")
        require(read(state + 16) == value << 16, "state or lock changed")
        state_check(
            case, expected, raw, stop, counts(), log, u.reg_read(x.UC_X86_REG_RAX) & 255
        )
    print(img.tag, hex(pc), "state" if raw else "handler", len(STATES), "checks")


def history():
    seen = set()
    groups = Counter()
    linux = 0
    for img in chain(images(), [machine(AND)]):
        key = img.tag, img.arch
        require(key not in seen, key)
        seen.add(key)
        records = source_locations(img, {FILE: 0})[0]
        check_sites(records, win=img.win, early=img.early)
        groups[img.early, img.win] += 1
        if img.tag.startswith("l"):
            linux += 1
            linux_groups(img.tag, img.early)
        if img.win:
            windows(img, records)
        del img
        gc.collect()
    require(
        linux == 11
        and groups
        == {(True, False): 12, (True, True): 4, (False, False): 19, (False, True): 6},
        groups,
    )
    result = clocks()
    print(len(seen), "release images,", len(result), "Linux clock cases")
    return result


def check_mangling(profile, symbols):
    """Verify the constructor spelling independently of the output directory."""
    owner = "::".join(("gw2_rebuild", *CLIENT))
    old, new = owner + "::new", f"<{owner}>::new"
    anchors = [s for s in symbols if s in (old, new)]
    require(anchors == [old if profile.endswith("96") else new], (profile, anchors))


def players(root, reference):
    digests = set()
    for profile in (*PROFILES, "linux96v0"):
        win = profile == "win96"
        ext = "dll" if win else "so"
        for role in ("baseline", "candidate"):
            old = role == "baseline"
            path = root / profile / f"{role}.{ext}"
            digest = sha256(path.read_bytes()).hexdigest()
            require(digest not in digests, ("duplicate", profile, role))
            digests.add(digest)
            image = machine(path, profile.removesuffix("v0"))
            symbols = subprocess.check_output(
                ["nm", "-C", "--defined-only", path], text=True
            )
            check_mangling(
                profile,
                (s.split(maxsplit=2)[-1] for s in symbols.splitlines() if s.strip()),
            )
            records = source_locations(image, {FILE: 0})[0]
            check_sites(records, win=win, old=old)
            del image
            if win:
                image = local_image(
                    path, owners=[CLIENT, (HANDLER[0], HANDLER[1] + "<S>")]
                )
                windows(image, records, player=True, old=old)
                del image
            elif profile in ("linux99", "linux96v0"):
                # Compare after checking the full trap locations in each build.
                actual = clocks(path, old)
                require(
                    actual == reference,
                    (
                        path,
                        [key for key in reference if actual.get(key) != reference[key]],
                    ),
                )
            print(profile, role, len(records), "locations", digest)
            gc.collect()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument(
        "--players", type=Path, help="all six pairs from game_client_build.sh"
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("run with assertions enabled")
    reference = history()
    if args.players:
        players(args.players, reference)
        print(
            "Six player pairs, two Linux clock pairs and one Windows getter pair checked"
        )
    else:
        print("Reference only. Player pairs not run.")

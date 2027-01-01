"""Measure EntityDrawer::process owner and borrow lifetimes in Linux release libraries.

Run the ordinary client, caches and managers in guest memory with inert engine calls.
The baseline and extended-borrow control must match their own *distinct* event
orders. Only --candidate is required to reproduce the original order.
"""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path

from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE

from entity_source_gap import LinuxElf, linux
from entity_sprite_lifetime import Original, Player, frames, verify
from linux_oracle import REF_DIR, SHA256, _require as check, emu
from player_machine import IP

LIB = REF_DIR / "game/libgraphwarrust.so"
ROLES = "baseline", "candidate", "borrowed"
# Each + / - is a write of one more / less to the previous value.
ORDER = """
+backend +backend.ref +loader +play +loader.ref +play.ref names
+pos +pos.ref +life +life.ref +tick now clean
+pos +pos.ref -pos.ref -pos -tick -life.ref -life -pos.ref -pos
-play.ref -loader.ref -play -loader -backend.ref -backend
""".split()
SITES = (
    ("backend", 589, 58),
    ("loader", 597, 71),
    ("play", 597, 102),
    ("pos", 60, 39),
    ("life", 63, 41),
    ("tick", 66, 41),
    ("pos", 151, 39),
)


def expected(role):
    events = ORDER.copy()
    if role == "baseline":
        events.remove("-tick")
        events.insert(events.index("clean"), "-tick")
    if role == "borrowed":
        events.insert(events.index("now"), "+tick.ref")
        events.insert(events.index("-tick"), "-tick.ref")
    return events


def locations(reads):
    """Resolve the borrow checks actually reached, including both columns of 597."""
    slots, entries, edges = linux()  # Includes a known indirect call as a control.
    entry = entries["process"]
    elf = LinuxElf(LIB)
    calls = edges(entry)
    ins = {i.address: i for i in elf.disasm_fde(entry)}

    def after(i):
        return ins[i.address + i.size]

    for (pc, obj), (name, line, col) in zip(reads, SITES, strict=True):
        load = ins[pc]
        check(obj == name and "+ 0x10]" in load.op_str, (obj, load.op_str))
        cmp = load if load.mnemonic == "cmp" else after(load)
        if cmp.mnemonic == "movabs":  # The second position check reloads isize::MAX.
            cmp = after(cmp)
        branch = after(cmp)
        check(cmp.mnemonic == "cmp" and branch.mnemonic == "jae", hex(pc))
        ref = ins[int(branch.op_str, 0)]
        check(slots[elf.rip_target(ref)] == (line, col), (obj, hex(ref.address)))
        call = after(ref)
        if call.mnemonic == "jmp":
            call = ins[int(call.op_str, 0)]
        check(calls[call.address] == 0x925320, ("borrow failure", obj))
        print(f"{obj} {pc:#x} -> {ref.address:#x} {line}:{col}")
    check((calls[0x4B55A0], calls[0x4B55BB]) == (0x527740, 0x526D80), "play and loader drops")


class Monitor:
    def __init__(self, vm):
        self.vm = vm
        self.enabled = False
        self.events = []
        self.reads = []
        life = vm.watched[1] if isinstance(vm, Original) else vm.managers[11] - 24
        self.owners = dict(
            backend=vm.owner,
            loader=vm.loader,
            play=vm.play,
            pos=vm.pos - 24,
            life=life,
            tick=vm.tick - 24,
        )
        check(len(set(self.owners.values())) == 6, "aliased managers")
        for name, obj in self.owners.items():
            self.watch(obj, name, UC_HOOK_MEM_WRITE, self.count)
            self.watch(obj + 16, name + ".ref", UC_HOOK_MEM_WRITE, self.count)
            self.watch(obj + 16, name, UC_HOOK_MEM_READ, self.check_read)
        self.watch(vm.play + 0xA1, "names", UC_HOOK_MEM_READ, self.field)
        self.watch(vm.tick + 64, "now", UC_HOOK_MEM_READ, self.field)
        self.watch(vm.scene + 0x108, "clean", UC_HOOK_MEM_WRITE, self.field)
        self.original = vm.process
        vm.process = self.process

    def watch(self, addr, name, hook, callback):
        self.vm.uc.hook_add(hook, callback, name, begin=addr, end=addr)

    def count(self, uc, access, addr, size, value, name):
        if self.enabled:
            delta = value - self.vm.rq(addr)
            check(size == 8 and abs(delta) == 1, (name, delta))
            self.events.append((uc.reg_read(IP), ("+" if delta == 1 else "-") + name))
            if name == "pos.ref" and delta == 1:
                self.positions += 1

    def check_read(self, uc, access, addr, size, value, name):
        # Count only the acquisition path. Reads in a decrement also touch +16.
        if self.enabled and self.positions < 2:
            check(size == 8, (name, size))
            self.reads.append((uc.reg_read(IP), name))

    def field(self, uc, access, addr, size, value, name):
        if self.enabled:
            check(size == (4 if name == "now" else 1), (name, size))
            check(name != "clean" or value == 0, ("dirty", value))
            self.events.append((uc.reg_read(IP), name))

    def process(self, *args):
        check(not self.events, "repeated process")
        before = [self.vm.rd(p, 24) for p in self.owners.values()]
        self.positions = 0
        self.enabled = True
        try:
            self.original(*args)
        finally:
            self.enabled = False
        check(before == [self.vm.rd(p, 24) for p in self.owners.values()], "owner counts")


def run(args, role, path, mode, ref=None):
    vm = Player(path) if path else Original()
    monitor = Monitor(vm)
    records = {}
    cases = [("pristine", 0, [])]
    if not args.empty:
        cases.extend(frames())
    check(len(cases) == (1 if args.empty else 31), len(cases))
    for case, tick, events in cases:
        check(case not in records, ("duplicate case", case))
        monitor.events.clear()
        monitor.reads.clear()
        record = vm.run(mode, case, tick, events)
        if case == "pristine":
            if args.trace:
                print(" ".join(f"{pc:#x}:{label}" for pc, label in monitor.events))
            if not path and mode == "per-event":
                locations(monitor.reads)
        observed = [label for pc, label in monitor.events]
        check(observed == expected(role), (role, mode, case, observed))
        check(
            [k for _, k in monitor.reads] == [k for k, _, _ in SITES], ("read order", monitor.reads)
        )
        if ref is not None:
            check(record == ref[case], ("frame state", role, mode, case))
        records[case] = record
    if not args.empty:
        verify(mode, records)
    print(
        f"{role} {mode} entry={vm.entry:#x} frames={len(records)} events/frame={len(expected(role))}"
    )
    return records


# Only the tick read changes its spelling. Use the same column checks for every other operation.
SOURCES = {
    "baseline": "8706b095fbfab65cff99bcf599396a3a144e7124853a1ef7484b2b89d1927ac2",
    "candidate": "41d0b069a320725ef43bd4804a6da0ce5233c4e28168f0decd56d3ff0a30d280",
    "borrowed": "9fb511f428e15d1e89adb359bd62a5f35f8e6bcbd18f170424db647fe6f5edc1",
}


def builds(profile, folder):
    import entity_drawer_groups as groups
    from subprocess import check_output

    for role, digest in SOURCES.items():
        text = (folder / (role + ".rs")).read_bytes()
        check(sha256(text).hexdigest() == digest, (role, "source changed"))
        lib = folder / (role + ".so")
        groups.check_producer(profile, lib.read_bytes())
        sites = groups.bs.elf_locations(lib, groups.FILES)[groups.MODULE]
        index = groups.align(text.decode().splitlines(), sites)
        order = groups.check_order("candidate", index)
        symbols = check_output(["llvm-nm", "--defined-only", lib], text=True)
        groups.check_labels("candidate", groups.labels(symbols, "gw2_rebuild"))
        print(profile, role, len(sites), "sites, inversions (total, other)", order)
        yield role, lib


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--empty", action="store_true", help="use only the empty frame")
    parser.add_argument("--trace", action="store_true")
    for role in ROLES:
        parser.add_argument("--" + role, action="append", type=Path, default=[])
    parser.add_argument("--linux96v0", type=Path)
    parser.add_argument("--linux99", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    emu.SO = str(LIB)
    players = [(role, path) for role in ROLES for path in getattr(args, role)]
    for key in ("linux96v0", "linux99"):
        if folder := getattr(args, key):
            players.extend(builds(key, folder))
    hashes = {SHA256, *(sha256(p.read_bytes()).hexdigest() for _, p in players)}
    check(len(hashes) == len(players) + 1, "duplicate player or original")
    print("Linux original", SHA256)
    for mode in ("per-event",) if args.empty else ("per-event", "per-batch"):
        ref = run(args, "original", None, mode)
        for role, path in players:
            run(args, role, path, mode, ref)


if __name__ == "__main__":
    main()

"""Check save_game's epoch and serialization error locations against the Linux image.

Probe both field results when the compiler keeps two fallible map writes.
The serializer error is injected after a successful field write.
"""

from argparse import ArgumentParser
from pathlib import Path
from unittest.mock import patch

from player_machine import R8
from recorder_epoch import SOURCE, Epoch
from replay_storage_pair import (
    AX,
    PENDING,
    SP,
    UNWRAP,
    Recorder,
    check,
    failure,
    player_sites,
    site_decoder,
)
from unicorn import UC_HOOK_CODE

EVENT = 0x3D59C4
TICK = 0x3D59EB
ORIGINAL = (150, 81), (156, 74)
BEFORE = (179, 18), (64, 37)
AFTER = (173, 18), (205, 37)


def tick_return(vm):
    body, target = site_decoder(vm)
    save = body(vm.s.save)
    helpers = [
        n
        for _, n in vm.symbols
        if "graphwar_game_recorder::" in n
        and n.endswith(("::save_game_text", "::to_json_line", "::write_text", "::write_game"))
    ]
    assert not helpers, helpers
    [vector] = [
        p
        for p, n in vm.symbols
        if n
        in (
            "serde_json::ser::to_vec",
            "serde_json::ser::to_vec::<gw2_rebuild::graphwar_game_recorder::EventInfo>",
        )
        and any(target(i) == p for i in save)
    ]
    line = body(vector)
    [j] = [j for j, i in enumerate(line) if i.address == vm.s.serde_return]
    hits = []
    for k, i in enumerate(line):
        if i.mnemonic != "call":
            continue
        ns = {n for p, n in vm.symbols if p == target(i)}
        if any("SerializeMap" in n and "serialize_entry" in n for n in ns):
            assert k >= 4
            key, length = line[k - 4], line[k - 2]
            assert key.mnemonic == "lea" and key.op_str.startswith("rsi, [rip ")
            assert length.mnemonic == "mov" and length.op_str.startswith("edx, ")
            data = vm.rd(key.address + key.size + key.operands[1].mem.disp, length.operands[1].imm)
            hits.append((i.address + i.size, data))
    if hits:
        assert len(hits) == 2 and [data for _, data in hits] == [b"event", b"tick"], hits
        assert j >= 1 and hits[0][0] == line[j].address
        return hits[-1][0]
    assert any("::Serialize>::serialize::" in n for p, n in vm.symbols if p == target(line[j - 1]))
    targets = {target(i) for i in line}
    assert any("<u32 as itoa::Unsigned>::fmt" == n and p in targets for p, n in vm.symbols)
    return None


def reject(label, vm, path, word):
    try:
        player_sites(vm, path)
    except AssertionError as exc:
        assert word in str(exc), (label, exc)
        print(path.parent.name, label, "rejected at", word)
        return
    raise AssertionError(("unexpected acceptance", label))


def controls(p, profile):
    vm = Recorder(p)
    decode, target = site_decoder(vm)
    body = decode(vm.s.save)
    edges = {target(i) for i in body}
    [(pc, name)] = [
        (p, n) for p, n in vm.symbols if p in edges and n.startswith("serde_json::ser::to_vec")
    ]
    helper = (
        "gw2_rebuild::graphwar_game_recorder::GraphwarGameRecorder::"
        if profile == "linux96"
        else "<gw2_rebuild::graphwar_game_recorder::GraphwarGameRecorder>::"
    ) + "save_game_text"
    with patch.object(vm, "symbols", [*vm.symbols, (pc, helper)]):
        reject("ambiguous", vm, p, "recorder text route")
    with patch.object(
        vm,
        "symbols",
        [(a, (helper + "typo") if a == pc and n == name else n) for a, n in vm.symbols],
    ):
        reject("missing", vm, p, "recorder text route")
    read = vm.rd

    def substituted(address, v):
        def amended(addr, n):
            data = read(addr, n)
            if addr <= address < addr + n:
                j = address - addr
                return data[:j] + bytes((v,)) + data[j + 1 :]
            return data

        return amended

    [entry] = [i.address for i in body if i.mnemonic == "call" and target(i) == pc]
    [opened] = [i.address for i in body if i.mnemonic == "call" and target(i) == vm.s.open]
    [object_move] = [
        i
        for i in body
        if opened < i.address < entry
        and i.mnemonic == "mov"
        and i.op_str.startswith("qword ptr [rsp +")
        and i.op_str.endswith("], 1")
    ]
    where = object_move.address + object_move.size - 4
    assert read(where, 4) == bytes([1, 0, 0, 0])
    with patch.object(vm, "rd", substituted(where, 2)):
        reject("incorrect String pointer", vm, p, "recorder String initialization")
    code = decode(pc)
    [j] = [j for j, i in enumerate(code) if i.address == vm.s.serde_return]
    branch = code[j + 1]
    relay = branch.operands[0].imm if branch.mnemonic == "jne" else branch.address + branch.size
    assert read(relay, 4) == bytes.fromhex("48894308")
    with patch.object(vm, "rd", substituted(relay + 3, 16)):
        reject("incorrect Err slot", vm, p, "to_vec error")


class Field(Recorder):
    def __init__(self, path, field, direct):
        self.direct = direct
        self.location = None
        self.destination = None
        super().__init__(path)
        if self.ref:
            check(self.s.serde_return == EVENT)
            self.tick_site = TICK
        elif direct:
            self.tick_site = tick_return(self)
        else:
            self.tick_site = None
        self.target = self.s.serde_return
        if field == "tick":
            self.target = self.tick_site
            check(self.tick_site is not None, "no tick error edge")
            self.uc.hook_add(
                UC_HOOK_CODE, self.serde_result, begin=self.tick_site, end=self.tick_site
            )
            self.uc.ctl_flush_tb()

    def serde_result(self, u, pc, *_):
        check(u.reg_read(AX) == 0, "expected success before injection")
        if pc == self.target:
            super().serde_result(u, pc)

    def panic(self, u):
        loc = u.reg_read(R8)
        check(self.rd(self.rq(loc), self.rq(loc + 8)) == SOURCE, "wrong panic source")
        pc = self.rq(u.reg_read(SP))
        self.destination = (pc, loc)
        if self.ref:
            check(self.destination == (0x3D5F19, 0x953300))
        elif self.direct:
            body, target = site_decoder(self)
            check(
                any(
                    i.mnemonic == "call" and i.address + i.size == pc and target(i) == self.s.panic
                    for i in body(self.s.save)
                ),
                "not a save_game error edge",
            )
        self.location = self.u32(loc + 16), self.u32(loc + 20)
        super().panic(u)


def verify(path, expected, direct=None):
    epoch, serial = expected
    # Older builds serialize through a helper. Only the new pair checks
    # if both field writes reach the same unwrap in save_game.
    both = path is None or direct in ("linux96", "linux96v0")
    destinations = set()
    for site in ("event", "tick") if both else ("event",):
        trial = Field(path, site, direct)
        check((trial.tick_site is not None) == both, ("unexpected tick site", path))
        check(trial.step("甲", 44)["entries"] == PENDING[:1])
        result = trial.step(6, 45, "serde")
        check({k: result[k] for k in ("outcome", "entries", "log")} == failure("serde", False))
        check(trial.location == serial, (site, trial.location, serial))
        destinations.add(trial.destination)
    check(len(destinations) == 1, ("distinct serialization errors", destinations))
    if direct and not both:
        print(direct, "tick injection NOT RUN (no separate fallible tick map write)")
    t = Epoch(path, -1)
    check(t.step("甲", 44)["entries"] == PENDING[:1])
    row = t.step(6, 45)
    check(row["outcome"] == "panic entry" and row["entries"] == PENDING)
    check(row["log"][-1] == ("panic", UNWRAP))
    check(t.location == epoch, (t.location, epoch))
    print(path or "reference", epoch, serial, "gap", serial[0] - epoch[0])


def main():
    ap = ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", required=True, action="store_true")
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--managers", type=Path, help="output of manager_order_build.sh")
    group.add_argument("--write-pair", type=Path, help="output of recorder_write_build.sh")
    ap.add_argument(
        "--negative", action="store_true", help="reject four incorrect routes per new Linux library"
    )
    args = ap.parse_args()
    if not __debug__:
        ap.error("require assertions")
    if args.negative and not args.write_pair:
        ap.error("--negative needs --write-pair")
    verify(None, ORIGINAL)
    if args.managers or args.write_pair:
        for profile in ("linux96", "linux96v0", "linux99"):
            root = (args.managers or args.write_pair) / profile
            if args.managers:
                verify(root / "baseline.so", BEFORE)
                verify(root / "candidate.so", AFTER)
            else:
                verify(root / "baseline.so", AFTER)
                verify(root / "candidate.so", ORIGINAL, profile)
                if args.negative:
                    controls(root / "candidate.so", profile)
    else:
        print("Player checks NOT RUN")
    if not args.negative:
        print("Negative controls NOT RUN")


if __name__ == "__main__":
    main()

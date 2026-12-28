"""Replay captured TickReply body values, watching which live field the guest reads."""

from pathlib import Path
import argparse
import json
from unicorn import UC_HOOK_MEM_READ
from player_machine import player_elf_machines
from remote_server_lifetime import (
    Trace,
    Room,
    OriginalRoom,
    LEADER,
    HIGH,
    repeated,
    frame,
    SI,
    IP,
)
from linux_oracle import ROOT, _require as check


class Reply(Trace):
    def __init__(self, game, names):
        super().__init__(game, names)
        self.reads = []
        self.sent = []
        address = game.tick + 64
        game.uc.hook_add(UC_HOOK_MEM_READ, self.read_tick, begin=address, end=address)
        game.uc.ctl_flush_tb()

    def read_tick(self, u, kind, p, size, val, _):
        if self.active and self.tag == 1:
            check(p == self.m.tick + 64 and size == 4)
            self.reads.append((hex(u.reg_read(IP)), self.m.u32(p)))

    def reply(self, u, pc, *_):
        if self.active and self.tag == 1:
            address = u.reg_read(SI)
            check(self.m.rq(address) == HIGH + 2)
            self.sent.append((hex(pc), self.m.u32(address + 8)))

    def probe(self, data):
        pre = repeated()
        for tick in (1, 2):
            self.step(tick, *next(pre))
        records = []
        for raw in data:
            t = json.loads(raw)["TickReply"]["current_tick"]
            self.reads.clear()
            self.sent.clear()
            _, out, _, cases = self.step(t, [], {LEADER: frame("TickRequest") * 2})
            expected = (len(raw).to_bytes(2, "big") + raw) * 2
            check(len(cases) == 2 and all(x["tag"] == 1 for x in cases))
            check(out[LEADER] == expected)
            check(
                [n for pc, n in self.reads] == [t, t]
                and [n for pc, n in self.sent] == [t, t]
            )
            records.append((self.reads[0], self.sent[0], len(expected)))
        print(records)


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--check", action="store_true", required=True)
    cli.add_argument("--player", action="append", type=Path, required=True)
    args = cli.parse_args()
    if not __debug__:
        cli.error("machine checks require assertions")
    check(set(player_elf_machines(args.player).values()) == {62}, "Linux x86-64 players required")
    raw = [
        s
        for s in (ROOT / "fixtures/protocol_match.jsonl").read_bytes().splitlines()
        if s.startswith(b'{"TickReply"')
    ]
    check([json.loads(s)["TickReply"]["current_tick"] for s in raw] == [6, 61, 124])
    ref = OriginalRoom(78901)
    names = [ref.types[a][0] for _, a, _, _ in ref.registry]
    Reply(ref, names).probe(raw)
    for p in args.player:
        Reply(Room(p, 78901), names).probe(raw)


if __name__ == "__main__":
    main()

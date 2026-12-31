"""Check save_game's epoch and serialization error locations against the Linux image.

Only the original image exposes separate fixed sites for both fields here.
The serializer error is injected after a successful field write.
"""

from argparse import ArgumentParser
from pathlib import Path

from unicorn import UC_HOOK_CODE

from player_machine import R8
from recorder_epoch import Epoch, SOURCE
from replay_storage_pair import AX, PENDING, SP, UNWRAP, Recorder, check, failure

EVENT = 0x3D59C4
TICK = 0x3D59EB
ORIGINAL = (150, 81), (156, 74)
BEFORE = (179, 18), (64, 37)
AFTER = (173, 18), (205, 37)


class Field(Recorder):
    def __init__(self, path, field):
        self.target = field
        self.location = None
        super().__init__(path)
        if self.ref:
            check(self.s.serde_return == EVENT)
            self.uc.hook_add(UC_HOOK_CODE, self.serde_result, begin=TICK, end=TICK)
            self.uc.ctl_flush_tb()

    def serde_result(self, u, pc, *_):
        check(u.reg_read(AX) == 0, "expected success before injection")
        if self.ref and pc != self.target:
            return
        super().serde_result(u, pc)

    def panic(self, u):
        loc = u.reg_read(R8)
        check(self.rd(self.rq(loc), self.rq(loc + 8)) == SOURCE, "wrong panic source")
        if self.ref:
            check((self.rq(u.reg_read(SP)), loc) == (0x3D5F19, 0x953300))
        self.location = self.u32(loc + 16), self.u32(loc + 20)
        super().panic(u)


def verify(path, expected):
    epoch, serial = expected
    for site in [EVENT, TICK] if path is None else [None]:
        trial = Field(path, site)
        check(trial.step("甲", 44)["entries"] == PENDING[:1])
        result = trial.step(6, 45, "serde")
        check(
            {k: result[k] for k in ("outcome", "entries", "log")}
            == failure("serde", False)
        )
        check(trial.location == serial, (site, trial.location, serial))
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
    ap.add_argument("--managers", type=Path, help="output of manager_order_build.sh")
    args = ap.parse_args()
    if not __debug__:
        ap.error("require assertions")
    verify(None, ORIGINAL)
    if args.managers:
        for profile in ("linux96", "linux96v0", "linux99"):
            root = args.managers / profile
            verify(root / "baseline.so", BEFORE)
            verify(root / "candidate.so", AFTER)
    else:
        print("Player checks NOT RUN")


if __name__ == "__main__":
    main()

"""Track the live filename and the reader's GameName allocation through row creation.

The Linux original decodes two titles from gzip; the candidate loader supplies
one synthetic title at the same boundary. The queued filename edit is a
controlled input after loading. Only the negative control edits a label.
"""
from argparse import ArgumentParser
from pathlib import Path

from replay_control_oracle import named, packed
from player_machine import DI, SP
from replay_row_lifetime import Browser, Row


class ClonedTitle(AssertionError):
    pass


def observe(m, vector):
    count, data = m.rq(vector + 16), m.rq(vector + 8)
    assert count == (2 if isinstance(m, Row) else 1)
    names = []
    for i in range(count):
        e = data + 80 * i
        assert m.rq(e) == 2**63 + 29
        assert m.rq(e + 24) == 4
        names.append(m.rq(e + 16))
    assert m.rd(names[-1], 4) == b"game"
    assert len(set(names)) == count
    m.last_title = names[-1]
    assert m.rd(m.pending_name, 3) == m.rd(m.entry_name, 3) == b"123"
    if m.change:
        # The row's copy and the reader's argument must stay unchanged.
        m.wr(m.pending_name, b"456")
        assert m.rd(m.entry_name, 3) == b"123"


class Original(Row):
    def __init__(self):
        super().__init__()
        self.trace(0x4C70F7, lambda u, pc: observe(self, u.reg_read(SP) + 0x198))

    def update(self, names):
        if names:
            self.storage = {"123": packed([named("base"), named("game")])}
        return super().update(names)


class Candidate(Browser):
    def load_game(self, u):
        vector = super().load_game(u)
        observe(self, vector)
        return vector


def trial(path, change, clone):
    m = Original() if path is None else Candidate(path)
    m.change = change
    wanted = b"1970-01-01 00:07:36" if change else b"1970-01-01 00:02:03"
    m.args.RAW = {**m.args.RAW, 2: wanted}
    remember = m.args.remember
    titles, released = [], []

    def check(arg):
        if m.idx == 3:
            p = m.rq(arg + 8)
            assert m.rd(p, 4) == b"game"
            if clone:
                spare = m.alloc(4)
                m.wr(spare, m.rd(p, 4))
                assert spare != p and m.rd(spare, 4) == b"game"
                m.wr(arg + 8, spare.to_bytes(8, "little"))
            if m.rq(arg + 8) != m.last_title:
                raise ClonedTitle("GameName lost its reader allocation")
            titles.append(p)
        remember(arg)

    def release(u, *_):
        if u.reg_read(DI) == getattr(m, "last_title", None):
            assert titles == [m.last_title]
            released.append(m.last_title)

    m.args.remember = check
    if path is None:
        m.trace(m.rq(0x9BA5A0), release)
        m.case()
    else:
        free = m.args.free

        def tracked_free(u):
            release(u)
            free(u)

        m.args.free = tracked_free
        m.observe_case()
    assert titles == released == [m.last_title]
    return wanted.decode()


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--player", type=Path, action="append", required=True)
    args = parser.parse_args()
    if not __debug__:
        parser.error("requires assertions")
    for p in [None, *args.player]:
        for change in False, True:
            print(p or "Linux original", change, trial(p, change, False))
        try:
            trial(p, False, True)
        except ClonedTitle:
            print("same bytes, different buffer rejected")
        else:
            raise AssertionError("missed a copied game name")
    print("PASS Linux original and", len(args.player), "player images")


if __name__ == "__main__":
    main()

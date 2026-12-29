"""Observe live first-level life writes, Tick order and exact point storage."""

from unicorn import UC_HOOK_CODE

from history_recording_pair import arm_owner
from life_delivery_matrix import state
from linux_oracle import LinuxOracle
from player_machine import DX, SI, SP
from prefire_life import watch
from room_cycle_oracle import digest

# The stored vectors of the first campaign_cycle_truth game, in shot order.
PATHS = {"0": "01deb178de0d5498", "-0.142*x": "f3131c99040a1ec7"}


def vectors(m, path, *, room=False, sizes=(4405,)):
    """Keep every binary64 pair for direct comparison, independently of the digest."""
    if not path:
        pc = 0x456810
    elif room and m._legacy:
        pc = m.one(arm_owner("GraphwarFunctionManager") + "::set_function_points")
    else:
        pc = m.pick("::GraphwarFunctionManager>::set_function_points")
    points = []

    def store(u, *_):
        if not path:
            assert m.rq(u.reg_read(SP)) == (0x471A8D if room else 0x3E44D9)
        vec = u.reg_read(DX)
        assert u.reg_read(SI) & 0xFFFFFFFF == 92
        count = m.rq(vec + 16)
        assert count in sizes and count <= m.rq(vec)
        points.append(m.rd(m.rq(vec + 8), count * 16))

    m.uc.hook_add(UC_HOOK_CODE, store, begin=pc, end=pc)
    m.uc.ctl_flush_tb()
    return points


def callbacks(m, life, due):
    (entry,) = [p for p in LinuxOracle.buckets(m, m.handler + 8, 56) if m.rq(p) == 0]
    sites = {}
    for slot in LinuxOracle.buckets(m, entry + 8, 24):
        ident = m.u32(slot)
        if ident in (3, 50):
            assert m.rq(m.rq(slot + 8)) + 24 == (m.conn if ident == 3 else life)
        sites[m.rq(m.rq(slot + 16) + 32)] = ident
    assert len(sites) == 6 and set(sites.values()) == {3, 37, 50, 51, 54, 60}
    observed = []

    def called(u, pc, *_):
        if m.u32(m.tick + 64) == due:
            observed.append(sites[pc])

    for pc in sites:
        m.uc.hook_add(UC_HOOK_CODE, called, begin=pc, end=pc)
    return observed


def expected(t, due):
    if t == 1:
        return {}, {}, {}
    if due and t >= due:
        return {92: 1, 93: 0}, {93: due}, {}
    pending = {due: [93]} if due and t >= due - 137 else {}
    return {92: 1, 93: 1}, {}, pending


class Contacts:
    def __init__(self, r, c, path, case):
        self.r, self.c, self.path = r, c, path
        self.case = case
        self.room_life = r.manager("life_manager") if path else r.managers[11]
        self.client_life = c.managers[11] if path else c.registry[10][3] + 24
        self.due = case.end - 129 if case.win else None
        self.before = []
        self.order = callbacks(c, self.client_life, self.due)
        self.calls, self.suppressed = watch(c, path)

        def at_receipt(u, *_):
            if c.u32(c.tick + 64) == self.due:
                self.before.append(state(c, self.client_life))

        c.uc.hook_add(UC_HOOK_CODE, at_receipt, begin=c.remote_pc, end=c.remote_pc)
        self.room_points = vectors(r, path, room=True)
        self.client_points = vectors(c, path)

    def step(self, t):
        after = expected(t, self.due)
        assert state(self.r, self.room_life) == after, ("room life", t)
        assert state(self.c, self.client_life) == after, ("client life", t)
        assert (
            len(self.room_points)
            == len(self.client_points)
            == int(t >= 3) + int(t >= 271)
        )

    def finish(self, order):
        case, due = self.case, self.due
        assert self.room_points == self.client_points
        assert [digest(b) for b in self.room_points] == [
            PATHS[arg] for arg in case.inputs
        ]
        if due is None:
            assert not (self.order or self.before or self.calls or self.suppressed)
        else:
            assert self.order == order, ("callback order", self.order, order)
            life_first = order.index(50) < order.index(3)
            assert case.copies == 1 + life_first
            assert self.before == [expected(due if life_first else due - 1, due)], (
                self.before
            )
            assert [(t, sid) for t, sid, _ in self.calls] == [(due, 93)] * case.copies
            assert len({pc for _, _, pc in self.calls}) == case.copies
            if not self.path:
                assert [pc for _, _, pc in self.calls] == [0x4540AF, 0x3E443A][
                    : case.copies
                ]
                assert self.suppressed == ([] if life_first else [(due, 93)])
        return self.room_points

"""Linux runs the full draw. Android runs its manager-to-removal block.
Use real table insertions on both platforms and replace only engine calls
and external services supplied by the existing client probes.
"""
from plane_draw_oracle import Shot, DI, SI
from plane_init_oracle import Init
from function_data_oracle import Functions, ArmClient, a64c
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_RSP as SP
import struct

EXTRA = [0xffffffff, 0x80000000, 231, 0x80000001, 214, 0, 1, 77, 0x7fffffff]
ACTIVE = [210, 0xffffffff, 0x80000000, 0]


class Lines(Shot):
    def record(self, label):
        if not getattr(self, 'recording', False):
            return
        super().record(label)
        if label == 'remove':
            self.removed.append(self.uc.reg_read(SI) & 0xffffffff)
        if label == 'free':
            self.freed.append(self.rq(self.uc.reg_read(DI)))


class Attached(Functions):
    def __init__(self, shot):
        self.arm = False
        self.e = shot
        self.manager = shot.fm
        self.data = shot.functions + 24


class Handles(Init):
    line = 23

    def create_line(self):
        self.line += 1
        self.uc.reg_write(a64c.UC_ARM64_REG_X1, self.line + 100)
        return self.line


def run(arm, extra, active):
    if arm:
        e = ArmClient()
        f = Functions(e)
        d = Handles(e)
        d.run(0)
        scene = d.scene
        d.hook(None, 0x7c9338, lambda: e.freed.append(e.rq(d.arg(0))))
        fp = e.alloc(256) + 192
    else:
        e = Lines()
        f = Attached(e)
        scene = e.scene
    drawer = scene + 128
    assert (e.rq(drawer + 32), e.rq(drawer + 40)) == (808, 17)
    point = e.alloc(16)
    e.wr(point, struct.pack('<2d', 2., 3.))
    for key in extra:
        e.invoke(0x390b40 if arm else 0x498c70, drawer, key, point, 1, 0, 0x41327f)
    for key in active:
        if key == 210 and not arm:
            continue
        f.update('set', key, 'x')
        f.update('points', key, 214)
        f.update('active', key, 100)

    def table(initial=False):
        ctrl, mask = e.rq(drawer), e.rq(drawer + 8)
        assert mask < 128
        entries = {}
        for i, byte in enumerate(e.rd(ctrl, mask + 1)):
            if byte < 128:
                p = ctrl - 48 * (i + 1)
                key, line = e.u32(p), e.rq(p + 8)
                assert e.rq(p + 16) == line + 100
                if initial:
                    color = (1., 0., 1., 1.) if key == 210 else (127/255, 50/255, 65/255, 1.)
                    assert e.rd(p + 24, 16) == struct.pack('<4f', *color)
                    assert e.rq(p + 40) == int(key == 210)
                entries[key] = line
        assert len(entries) == e.rq(drawer + 24)
        return entries

    assert table(initial=True) == dict(zip([210, *extra], range(24, 25 + len(extra)), strict=True))

    def watch(uc, pc, *_):
        if pc == 0x4bc9c0:
            uc.reg_write(a64c.UC_ARM64_REG_X19, scene)
            uc.reg_write(a64c.UC_ARM64_REG_X29, fp)
            uc.reg_write(a64c.UC_ARM64_REG_X20, tick)
            uc.reg_write(a64c.UC_ARM64_REG_X25, f.manager - 24)
        elif pc == 0x390a2c:
            e.removed.append(uc.reg_read(a64c.UC_ARM64_REG_X1) & 0xffffffff)
        elif pc in (0x3bf010, 0x3b3324):
            out = uc.reg_read(a64c.UC_ARM64_REG_X8 if arm else DI)
            it = uc.reg_read(a64c.UC_ARM64_REG_X0 if arm else SI)
            link = uc.reg_read(a64c.UC_ARM64_REG_X30) if arm else e.rq(uc.reg_read(SP))
            assert link == (0x4bca1c if arm else 0x4b63a7)
            assert e.rq(it) == e.rq(drawer) and e.rq(it + 32) == len(before)
            e.dest = out
        else:
            cap, p, n = struct.unpack('<3Q', e.rd(e.dest, 24))
            assert cap == n == len(before)
            ids = [e.u32(p + 4*i) for i in range(n)]
            assert ids == list(before)
            seen.append(ids)

    for pc in ([0x4bc9c0, 0x3b3324, 0x4bca1c, 0x390a2c] if arm else [0x3bf010, 0x4b63a7]):
        e.uc.hook_add(UC_HOOK_CODE, watch, begin=pc, end=pc)

    frames = []
    for tick in (101, 168, 169):
        e.removed, e.freed, seen = [], [], []
        before = table()
        if arm:
            e.call(0x4bc9c0, stop_at=0x4bcac8, max_steps=500_000)
            assert e.uc.reg_read(a64c.UC_ARM64_REG_PC) == 0x4bcac8
        else:
            e.recording = True
            e.actions, e.row = [], dict(indices=[], added=[])
            e.ftick = tick + 0.25
            e.wr(e.tick + 64, struct.pack('<I', tick))
            e.invoke(0x4b5df0, scene)
        assert seen == [list(before)]
        assert e.removed == [key for key in before if tick != 101 or key not in active]
        assert e.freed == [before[key] for key in e.removed]
        assert set(table()) == (set(active) if tick == 101 else set())
        frames.append(dict(tick=tick, keys=seen[0], removed=e.removed, freed=e.freed, kept=list(table())))
    return frames

#!/usr/bin/env python3
"""Exercise GraphwarPlayScreenControl::process in the original Linux ELF."""
import argparse
import struct

from unicorn.x86_const import UC_X86_REG_RCX as CX, UC_X86_REG_R8 as R8
from entity_ring_oracle import Ring, DI, SI, DX, initial


LOOKUP = dict(Tick=0x46aa50, Turn=0x46b740, GameState=0x46be70, Function=0x46bb90,
              History=0x46b010, Soldier=0x46a770, Mode=0x46abc0, Name=0x46ba20, Color=0x46b5d0)


class Panel(Ring):
    def __init__(self):
        super().__init__()
        self.ctrl, self.loader = self.alloc(144), self.rc(0x400)
        self.wq(self.ctrl + 16, self.loader)
        for off in (0x258, 0x268):
            self.wr(self.loader + off, struct.pack('<QQ', off, off + 1))
        self.cells = {'modules': self.modules, 'loader': self.loader}
        for _, add, _, rc in self.registry:
            key = self.types[add][0].removeprefix("Graphwar").removesuffix("Manager").removesuffix("Handler")
            self.cells["History" if key == "FunctionHistoryRecorder" else key] = rc
        assert set(LOOKUP) <= self.cells.keys(), self.cells
        self.events = []
        self.logging = False
        assert self.rq(0x9bac98) == 0x3c2530
        for key, pc in LOOKUP.items():
            self.trace(pc, lambda uc, addr, n=key: self.event("get:"+n))
        for pc in (0x405d20, 0x4061a0, 0x407630, 0x4079b0, self.rq(0x9ba8b8)):
            self.hook(pc, lambda _: 0)
        self.hook(0x3ec130, lambda uc: self.event("timer", self.string(uc.reg_read(SI))))
        self.hook(0x3ec410, lambda uc: self.event("timer", self.rd(uc.reg_read(SI), uc.reg_read(DX)).decode()))
        self.hook(0x3d9590, self.entry)
        self.hook(0x41ce80, self.clone_texture)
        self.hook(0x3ec6f0, self.set_icon)
        for slot, fun in [(0x9ba908, lambda _: self.event("clear")), (0x9bb040, self.get_icon),
                          (0x9bad68, lambda _: 1), (0x9bb048, self.disabled), (0x9bb050, self.set_disabled),
                          (0x9bafe8, lambda uc: uc.reg_write(DX, 0) or 0)]:
            self.hook(self.rq(slot), fun)

    def active(self):
        return {k: self.rq(v + 16) for k, v in self.cells.items() if self.rq(v + 16)}

    def event(self, name, *args):
        if self.logging:
            self.events.append((name, args, self.active()))

    def string(self, addr):
        cap, p, n = struct.unpack('<3Q', self.rd(addr, 24))
        assert n <= cap < 1024, (cap, p, n)
        return self.rd(p, n).decode() if n else ''

    def entry(self, uc):
        self.event("entry", self.string(uc.reg_read(SI)), self.string(uc.reg_read(DX)),
                   uc.reg_read(CX) & 255, struct.unpack('<4I', self.rd(uc.reg_read(R8), 16)))

    def clone_texture(self, uc):
        p = uc.reg_read(DI)
        self.event("clone", self.rq(p))
        uc.reg_write(DX, self.rq(p + 8))
        return self.rq(p)

    def get_icon(self, uc):
        self.event("get_icon", self.icon)
        self.wr(uc.reg_read(DI), struct.pack('<3Q', int(bool(self.icon)), self.icon, self.icon + 1))

    def set_icon(self, uc):
        self.icon = self.rq(uc.reg_read(SI))
        self.event("set_icon", self.icon)

    def disabled(self, uc):
        self.event("disabled", self.flag)
        return self.flag

    def set_disabled(self, uc):
        self.flag = uc.reg_read(SI) & 1
        self.event("set_disabled", self.flag)

    def run(self, view=True, dirty=1, toggle=0, last=2, icon=0, disabled=0, refresh=None):
        self.icon, self.flag = icon, disabled
        self.wr(self.ctrl, struct.pack("<II", int(refresh is not None), refresh or 0))
        self.wr(self.ctrl + 0x88, bytes([view, 1, toggle, dirty, last]))
        self.events.clear()
        self.logging = True
        self.invoke(0x3dcbb0, self.ctrl, self.owner+24)
        self.logging = False
        assert not self.active(), self.active()
        return self.events.copy()


def events():
    yield from initial()
    for owner in (7, 11):
        yield "NameInfo", dict(entity_id=owner, name="P"+str(owner))
        yield "FunctionInfo", dict(owner_id=owner+100, function="x"+str(owner), corrected_function=f"x+{owner}")
    yield "EndOfTurnInfo", dict(end_of_turn_tick=3730, time_mode="Timer1m")


def expect(view, redraw, waiting, ode, timer, paused, icon, disabled):
    result = []

    def event(name, *args, held=()):
        result.append((name, args, dict.fromkeys(held, 1)))

    def get(*managers):
        for key in managers:
            event("get:" + key, held=["modules"])

    def append(owner, current):
        color = [7, 121, 238] if owner == 7 else [50, 50, 50]
        words = struct.unpack("<4I", struct.pack("<4f", *(v / 255 for v in color), 1.))
        guards = ["Turn", "Soldier", "Function", "Name"] if current else ["History", "Name"]
        event("entry", f"P{owner}", f"x{owner}" if current else f"x+{owner}", ode, words, held=guards)

    get("Tick", "Turn")
    if not timer:
        get("GameState")
    event("timer", ("  3  ", "01:00", "00:00")[timer])
    get("Tick", "GameState")
    if redraw:
        if view:
            get("Function", "History", "Turn", "Soldier", "Mode", "Name", "Color")
        event("clear")
        if view:
            if waiting:
                append(7, True)
                append(11, True)
            append(11, False)
            append(7, False)
    get("Tick")
    texture = 0x258 if paused else 0x268
    event("clone", texture, held=["loader"])
    event("get_icon", icon)
    event("clone", texture)
    if icon != texture:
        event("set_icon", texture)
    get("Mode")
    event("disabled", disabled)
    if disabled == ode:
        event("set_disabled", 1 - ode)
    return result


def check_clock_icons():
    case = Panel()
    case.feed(list(initial()))
    for nanos, selected in [(0, 0x258), (1, 0x258), (16_666_667, 0x258),
                            (999_999_999, 0x258), (10**9, 0x268)]:
        case.wr(case.tick + 40, struct.pack("<I", nanos))
        for current in (0, 0x258, 0x268):
            events = case.run(icon=current)
            assert [v[0] for k, v, _ in events if k == "clone"] == [selected, selected]
            assert [v[0] for k, v, _ in events if k == "set_icon"] == (
                [] if current == selected else [selected]
            )
    print("5 clock encodings x 3 current icons matched")


def matrix():
    from itertools import product

    case = Panel()
    case.feed(list(events()))
    gs = case.cells["GameState"]
    case.wr(gs + 0xe0, struct.pack("<2I", 1, 8))
    case.wr(gs + 0x130, struct.pack("<I", 5))
    total = rows = 0
    for timer, ode, waiting in product(range(3), range(2), range(2)):
        case.feed([
            ("EndOfTurnInfo", dict(end_of_turn_tick=3730 if timer else 0,
                                    time_mode="Timer1m" if timer else "TimerInf")),
            ("FunctionModeInfo", dict(function_mode="DiffEqFunction" if ode else "NormalFunction")),
        ])
        state = 2 if waiting else 5
        case.wr(gs + 0x138, bytes([state]))
        tick = 3800 if timer == 2 else 130
        case.wr(case.tick + 64, struct.pack("<I", tick))
        causes = [(0, 0, state, None), (0, 0, state, tick + 1), (0, 0, state, tick),
                  (1, 0, state, None), (0, 1, state, None), (0, 0, 1, None)]
        for view, paused, (dirty, toggle, last, refresh) in product(range(2), range(2), causes):
            case.wr(case.tick + 40, struct.pack("<I", 0 if paused else 10**9))
            icon = (0, 0x258, 0x268)[rows % 3]
            disabled = rows % 2
            observed = case.run(view, dirty, toggle, last, icon, disabled, refresh)
            wanted = expect(view, bool(dirty or toggle or last != state or refresh == tick),
                            waiting, ode, timer, paused, icon, disabled)
            assert observed == wanted, (rows, observed, wanted)
            assert case.rd(case.ctrl, 8) == struct.pack("<2I", int(refresh is not None), refresh or 0)
            assert case.rd(case.ctrl + 0x88, 5) == bytes([view, 1, 0, 0, state])
            total += len(observed)
            rows += 1
    return rows, total


SITES = (0x3dcc92, 0x3dcce4, 0x3dcefa, 0x3dd069, 0x3dd0be, 0x3dd15a, 0x3dd191,
         0x3dd1c8, 0x3dd1ff, 0x3dd236, 0x3dd26d, 0x3dd2a4, 0x3ddcaa, 0x3de2d5)


def missing(site):
    from unicorn.x86_const import UC_X86_REG_RAX as AX

    class Missing(Exception):
        pass

    case = Panel()
    case.feed(list(initial()))
    op, rel = struct.unpack('<Bi', case.rd(site, 5))
    assert op == 0xe8 and site + 5 + rel in LOOKUP.values()
    case.trace(site + 5, lambda uc, pc: uc.reg_write(AX, 0))

    def denied(uc):
        name, size, line, col = struct.unpack('<2Q2I', case.rd(uc.reg_read(DI), 24))
        raise Missing(case.rd(name, size).decode(), line, col)

    case.hook(case.rq(0x9ba870), denied)
    try:
        case.run()
    except Missing as e:
        return e.args
    raise AssertionError(hex(site))


def boundaries():
    case = Panel()
    case.wq(case.owner + 0x1f8, 0)
    assert not case.run()  # no client, no manager or UI calls
    case.wr(case.owner + 0x1f8, case.rd(case.client, 72))
    case.feed([e for e in events() if e[0] not in ("NameInfo", "EndOfTurnInfo")])
    data = case.run()
    assert ("timer", ("     ",), {}) in data
    assert not any(k == "entry" for k, *_ in data)
    case.feed([("NameInfo", dict(entity_id=7, name=""))])
    case.wr(case.tick + 64, struct.pack("<I", 130))
    case.run(refresh=130)
    case.events.clear()
    case.logging = True
    case.invoke(0x3dcbb0, case.ctrl, case.owner + 24)
    assert [v[:2] for k, v, _ in case.events if k == "entry"] == [("", "x7"), ("", "x+7")]
    assert not case.active()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    if not __debug__:
        raise SystemExit("Enable assertion checks")
    print("PlayScreen: %d frames, %d observations" % matrix())
    boundaries()
    check_clock_icons()
    for site in SITES:
        assert missing(site) == ("src/graphwar_game_client.rs", 152, 49)
    print("14 required lookups, no client, missing/empty names, repeated refresh OK")

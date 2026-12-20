#!/usr/bin/env python3
"""Follow the two slots of the Plane, EntityDrawer, EffectDrawer and Backend callbacks.

Observe the tables actually installed by Linux ready and subscribe_to_event_with_id.
Run each reusable / consuming pair against the same controlled input. On Android
and Mach-O verify ordered references in the owning method and named closure bodies.
"""
import argparse
import struct

from addr_probe import Ctx, SO_DEFAULT
from backend_subscription_oracle import Probe, PROXY
from button_callbacks import refs, render_rows, slots
from effect_drawer_oracle import Drawer
from itch_reference import ROOT, require
from macos_history import tsv
from module_container_oracle import AndroidOracle
from plane_oracle import PlaneOracle, cases, DI, SI, DX, R8, CX, HIGH_BIT

OUT = ROOT / 'fixtures/drawer_callbacks.tsv'
PLANE = 'graphwar_plane', 'GraphwarPlane', 'ready'
ENTITY = 'entity_drawer', 'EntityDrawer', 'ready'
EFFECT = 'effect_drawer', 'EffectDrawer', 'ready'
BACKEND = 'graphwar_backend', 'GraphwarBackend', 'subscribe_to_event_with_id'
PARENTS = {
    PLANE: (0x4b7a70, [('add_obstacle_event', 40), ('destroy_obstacle_event', 41),
                       ('clear_obstacles_event', 39)]),
    EFFECT: (0x4e25b0, [('effect_info_event', 44), ('tick_event', 0)]),
    ENTITY: (0x4b4130, [('pos_info_event', 26), ('life_info_event', 27),
                        ('entity_removed_event', 14), ('skin_graphics_info_event', 51),
                        ('face_graphics_info_event', 53), ('hat_graphics_info_event', 55)]),
    BACKEND: (0x515320, [('event_proxy', None)]),
}


def check_drawer_roots():
    """Intercept unwrap_failed after the typed root lookup returns None."""
    from entity_layout_oracle import Layout

    class MissingRoot(Exception):
        pass

    def unwrap(uc):
        loc = uc.reg_read(DI)
        path = g.rd(g.rq(loc), g.rq(loc + 8))
        raise MissingRoot(path, *struct.unpack('<II', g.rd(loc + 16, 8)))

    for cls, pc, line, col in [
            (Drawer, 0x4e25b0, 479, 129), (Drawer, 0x4e2f80, 509, 133), (Drawer, 0x4e1520, 530, 125),
            (PlaneOracle, 0x4b4130, 532, 129), (Layout, 0x4b4b60, 587, 133), (Layout, 0x4b2890, 606, 133)]:
        g = cls()
        if cls == PlaneOracle:
            g.hook(0x4b1800, g.plane_base)
            g.hook(0x44b3c0, g.cast)
            g.hook(0x409a10, g.plane_node)
        g.hook(0x3ab590, lambda uc: g.wq(uc.reg_read(DI), 0))
        g.hook(g.rq(0x9ba870), unwrap)
        path = b'src/effect_drawer.rs' if cls == Drawer else b'src/entity_drawer.rs'
        try:
            g.invoke(pc, g.scene, xmm=[1./60.], max_steps=2000000)
        except MissingRoot as error:
            assert error.args == (path, line, col), error.args
        else:
            raise AssertionError(f'{pc:#x} ignored the missing root')
    print('6 missing drawer roots matched Linux panic locations')


def installed(g, key):
    captures = {}

    def subscribe(u, pc):
        role = g.rd(u.reg_read(SI), u.reg_read(DX)).decode()
        require(role not in captures, f'duplicate {role}')
        captures[role] = u.reg_read(R8), u.reg_read(CX)

    g.trace(0x514b40, subscribe)
    if key == ENTITY:
        g.hook(0x4b1800, g.plane_base)
        g.hook(0x44b3c0, g.cast)
        g.hook(0x409a10, g.plane_node)
        g.invoke(0x4b4130, g.scene)
        assert g.calls == ['on_resized', 'resized'] and g.rd(g.scene + 0x108, 1) == b'\x01'
        assert len({env for _, env in captures.values()}) == 6
    elif key == PLANE:
        g.frame(*next(cases()))
        assert g.rects() == []
    else:
        g.run('ready')
    assert list(captures) == [role for role, _ in PARENTS[key][1]]
    return captures


def drawer(g, key):
    captures = installed(g, key)
    additions = []
    for name, tag in PARENTS[key][1]:
        vt, env = captures[name]
        size, once, body = slots(g.rd, vt)
        assert size == 24
        ev = g.alloc(72)
        for i, pc in enumerate((body, once)):
            x, y = (1., 2.) if tag == 40 else (-1., -2.)
            g.wr(ev, struct.pack('<Q3d', HIGH_BIT + tag, x, y, 0.875))
            if key == ENTITY:
                g.wr(g.scene + 0x108, b'\x00')
                before = g.rd(g.scene, 0x110)
            if key == EFFECT:
                g.wr(ev + 24, struct.pack('<I', 17 + i))
                g.visits.clear()
            # The consuming call owns a separate copy of the mocked Gd.
            copy = g.alloc(size)
            g.wr(copy, g.rd(env, size))
            g.invoke(pc, copy if pc == once else env, ev)
            if key == ENTITY:
                assert g.rd(g.scene, 0x110) == before[:0x108] + b'\x01' + before[0x109:]
            elif key == PLANE:
                if tag == 39:
                    additions = [(0, 0, 1000, 600)]
                else:
                    additions.append((500, 320, 540, 360) if tag == 40 else (460, 240, 500, 280))
                assert g.rects() == additions
            else:
                assert body in g.visits
                count = i + 1 if tag == 44 else 2
                assert g.rq(g.scene + 16) == count
                assert list(struct.unpack('<' + 'I' * count, g.rd(g.rq(g.scene + 8), count * 4))) == [17, 18][:count]
        yield vt


def registrations():
    """Observe the Rc passed to the helper, including calls without a client."""
    g, records = Probe(), []

    def entry(u, pc):
        assert u.reg_read(DI) == g.table
        name = g.rd(u.reg_read(DX), u.reg_read(CX)).decode()
        records.append((g.rq(g.table), g.rq(g.table + 16), g.rq(g.table + 48),
                        u.reg_read(SI), name, u.reg_read(R8)))

    g.trace(0x515320, entry)
    first, second = ('tick_event', 1), ('effect_info_event', 2)
    for args, refs_before, borrow, length, live, expected, refs_after in (
            (('tick_event', 10), [2], 0, 1, False, [first], 1),
            (('effect_info_event', 20), [2], 0, 2, False, [second], 1),
            (('again',), [2, 2], 1, 2, False, [first, second], 1),
            (('open',), [2, 3], 1, 2, True, [first, second], 3),
            (('again',), [4, 5], 1, 2, True, [first, second], 5),
            (('tick_event', 30), [6], 0, 3, True, [('tick_event', 76)], 6),
            (('stop',), [], 0, 3, False, [], 1)):
        records.clear()
        g.run(*args)
        assert [item[:4] for item in records] == [
            (n, borrow, length, g.client if live else 0) for n in refs_before]
        # Hash-map iteration order is immaterial. Preserve duplicates and IDs.
        assert sorted(item[4:] for item in records) == sorted(expected)
        assert (g.rq(g.table), g.rq(g.table + 16), g.rq(g.table + 48)) == (refs_after, 0, length)


def proxies(g):
    g.subscribe_probe('tick_event', 17)
    key, = [row[0] for row in g.entries()]
    seen = []
    g.trace(0x515320, lambda u, pc: seen.append(u.reg_read(R8)))
    g.start([])
    assert seen == [key]
    p, = list(g.proxies())
    assert p[2] == key
    size, once, body = slots(g.rd, PROXY)
    assert size == 16
    for pc in (body, once):
        for slot in (key, 999):
            before = g.rq(g.table)
            g.wq(g.table, before + 1)
            env, ev = g.alloc(16), g.alloc(72)
            g.wr(env, struct.pack('<QQ', g.table, slot))
            g.wr(ev, struct.pack('<QQ', HIGH_BIT, 43))
            g.invoke(pc, env, ev)
            assert g.notifications == ([(17, 0, 43)] if slot == key else [])
            g.notifications.clear()
            assert g.rq(g.table + 16) == 0 and g.rq(g.table) == before + int(pc == body)
            if pc == body:
                g.invoke(g.rq(PROXY), env)
                assert g.rq(g.table) == before
    yield PROXY


def rows():
    registrations()
    ctx, a = Ctx(SO_DEFAULT), AndroidOracle()
    symbols = list(tsv('denom_outside.tsv'))
    for key, (caller, roles) in PARENTS.items():
        g = {PLANE: PlaneOracle, ENTITY: PlaneOracle, EFFECT: Drawer, BACKEND: Probe}[key]()
        tables = proxies(g) if key == BACKEND else drawer(g, key)
        lo, hi = ctx.fde_extent(caller)
        assert lo == caller
        local = refs(False, lo, g.rd(lo, hi - lo))
        group = [r for r in symbols if tuple(r[k] for k in ('module', 'owner', 'method')) == key]
        outer, = [r for r in group if r['form'] == 'business']
        arm = int(outer['android_addr'], 16)
        children = {int(r['android_addr'], 16) for r in group if r['form'] == 'closure'}
        peer = [v for v in refs(True, arm, a.rd(arm, int(outer['st_size']))) if
                0x800000 <= v < 0x900000 and not v % 8 and a.rq(v + 32) in children]
        assert {a.rq(v + 32) for v in peer} == children
        for n, ((name, _), vt, arm_vt) in enumerate(zip(roles, tables, peer, strict=True)):
            size, once, body = slots(g.rd, vt)
            assert vt in local and all(ctx.fde_extent(p)[0] == p for p in (once, body))
            arm_size, arm_once, arm_body = slots(a.rd, arm_vt)
            assert size == arm_size
            yield key, n, name, size, (caller, vt, once, body), (arm, arm_vt, arm_once, arm_body)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument('--write', action='store_true')
    choice.add_argument('--check', action='store_true')
    parser.add_argument('--history', action='store_true')
    args = parser.parse_args()
    check_drawer_roots()
    data = render_rows(list(rows()), args.history, events=True).encode()
    if args.write:
        OUT.write_bytes(data)
    else:
        require(OUT.read_bytes() == data, 'event callback table differs')
    print(OUT.name, 'matches Linux execution and cross-platform references')

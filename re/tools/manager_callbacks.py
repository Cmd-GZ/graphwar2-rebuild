#!/usr/bin/env python3
"""Pair manager event closures with their actual WeakCaller method arguments.

Execute the installed ELF tables and the corresponding named Mach-O pairs.
Older builds identify otherwise inlined methods. The live table exercises at
the end compare only defined fields and never call the game's panic routine.
"""
import csv
import io
import struct

from unicorn import UC_HOOK_CODE, x86_const as x86

from addr_probe import Ctx, SO_DEFAULT
from button_callbacks import mac_tables, method_name, refs, slots
from linux_oracle import ROOT, fixture_mode, jsonl
from macos_history import TARGET, load, require, tsv
from macos_machine import MachMachine
from manager_constructor_oracle import ArmClient, Constructors, X86Client, constructor_rows
from weak_callbacks import observe_weak
from weak_specializations import EVENT, OWNER

OUT = ROOT / 'fixtures/manager_callbacks.tsv'
TRUTH = OUT.with_name('manager_callback_truth.jsonl')
GAME = ('graphwar_game_client', 'GraphwarGameClient', 'new')
TARGETS = {'GraphwarTargetManager': 4, 'GraphwarEntityEffectManager': 8}


def installed(vm, records):
    """Retain repeated registrations by label, e.g. the 24 forwarded requests."""
    result = {}
    for i, label, table in vm.subscriptions:
        key = (records[i]['name'], label)
        require(key not in result, f'duplicate {key}')
        result[key] = table
    return result


def dispatchers():
    return {(r['type'], r['method']): int(r['linux'], 16)
            for r in tsv('weak_specializations.tsv') if r['linux'] != '-'}


def elf_rows(linux, android):
    ctx = Ctx(SO_DEFAULT)
    records = constructor_rows(linux, android)
    x, a = linux.e, android.e
    xt, at = installed(x, records), installed(a, records)
    weak = dispatchers()
    symbols = {int(r['android_addr'], 16): r for r in tsv('denom_outside.tsv')}
    arm_weak = {pc for pc, r in symbols.items() if r['owner'] == 'WeakCaller'
                and r['method'] in ('call', 'call_0')}
    require(xt.keys() == at.keys(), 'subscription mismatch')
    for r in records:
        owner, parent = r['name'], r['registered_by']
        if not r['subscriptions']:
            continue
        xc = r['linux']['ctor'][1] if r['linux']['ctor'] else 0x517690
        ac = r['arm64']['ctor'][1] if r['arm64']['ctor'] else 0x409c70
        xr = refs(False, xc, x.rd(xc, ctx.fde_extent(xc)[1] - xc))
        ar = refs(True, ac, a.rd(ac, int(symbols[ac]['st_size'])))
        groups = {}
        for (_, label), trace, peer in zip(r['subscriptions'], r['linux']['callbacks'],
                                          r['arm64']['callbacks'], strict=True):
            tables = (xt[owner, label], at[owner, label])
            groups.setdefault((*tables, *trace, peer), []).append(label)
        # The new() closures follow the Rc::new_cyclic closure in the named builds.
        for n, (group, consumers) in enumerate(groups.items(), start=int(parent == 'new')):
            xv, av, body, generic, target, event, peer = group
            size, xo, xb = slots(x.rd, xv)
            length, ao, ab = slots(a.rd, av)
            require(xv in xr and av in ar and size == length == 8 and xb == body and ab == peer,
                    f'{owner} registration')
            require(all(ctx.fde_extent(p)[0] == p for p in (xo, xb, target)), f'{owner} FDE')
            key = symbols[ab]['module'], owner, parent
            require(symbols[ab]['form'] == 'closure' and symbols[ab]['owner'] == owner
                    and symbols[ab]['method'] == parent, f'{key} Android')
            kind = 'call' if event else 'call_0'
            require(weak[owner, kind] == generic, f'{key} WeakCaller type')
            require(observe_weak(x, [generic], xo, xb) == (generic, target, event), f'{key} Linux')
            other = observe_weak(a, arm_weak, ao, ab, arm=True)
            name = None
            if other:
                aw, dest, passed = other
                sym = symbols[dest]
                require(passed == event and symbols[aw]['method'] == kind and sym['owner'] == owner
                        and sym['module'] == key[0] and sym['form'] == 'business', f'{key} Android target')
                name = sym['method']
            yield (key, n, ','.join(consumers), size, (xc, xv, xo, xb), (ac, av, ao, ab),
                   (generic, target, event), other, name)


def mac_callback_tables(image, rows):
    callers = {}
    for key, *_ in rows:
        ctor = key[:2] + ('new',)
        if key[1] == 'GraphwarComputerPlayerManager' and method_name(ctor) not in image.names:
            ctor = GAME
        callers[key] = ctor
    return mac_tables(image, rows, events=True, callers=callers)


def mac_rows(vm, image, rows):
    tables = mac_callback_tables(image, rows)
    weak = {p for k, values in image.names.items() if k.startswith(OWNER + '::call') for p in values}
    for local, row in zip(tables, rows, strict=True):
        key, n = row[:2]
        trace = observe_weak(vm, weak, *local[2:], arm=vm.arm)
        name = None
        if trace:
            pc, addr, passed = trace
            kind = 'call' if passed else 'call_0'
            arg = ', ' + EVENT if passed else ''
            symbol = f'{OWNER}::{kind}::<graphwarrust::{key[0]}::{key[1]}{arg}>'
            require(passed == row[6][2] and image.one(symbol) == pc, f'{image.arch} {key} #{n}')
            prefix = method_name((*key[:2], ''))
            name, = [k[len(prefix):] for k, adds in image.names.items() if k.startswith(prefix) and addr in adds]
            require(name.isidentifier(), f'unexpected method {name}')
        yield local, trace, name


def handler_inputs(vm):
    """Private queue, handler and weak container for an original constructor."""
    queue, handler, container, ctrl = [vm.alloc(n) for n in (88, 56, 72, 32)]
    vm.wr(ctrl, b'\xff' * 32)
    vm.wr(queue, struct.pack('<11Q', 2, 1, 0, 16, vm.alloc(16 * 72), 15, 0, 0, 8, 0, 0))
    vm.wr(container, struct.pack('<9Q', 1, 2, 0, ctrl, 0, 0, 0, 12, 22))
    vm.wr(handler, struct.pack('<7Q', queue, ctrl, 0, 0, 0, 13, 22))
    return handler, queue, container


def create_pair(vm, new):
    """Create a manager with two subscriptions in a fresh real handler."""
    handler, queue, container = handler_inputs(vm)
    rc = vm.invoke(new, handler, queue, container)
    require(vm.rq(rc) == 1 and vm.rq(rc + 32) == queue and vm.rq(handler + 32) == 2, 'constructor')
    return rc + 24, queue


def sync_pair(owner, arch, image=None):
    rows = [r for r in tsv('manager_callbacks.tsv') if r['owner'] == owner]
    require([r['consumer'] for r in rows] == ['new_connection_event', 'entity_removed_event'], owner)
    module = rows[0]['module']
    if image is not None:
        key = module, owner, rows[0]['method']
        spec = [(key, int(r['ordinal']), r['consumer'], 8) for r in rows]
        records = mac_tables(image, spec, events=True, callers={key: (module, owner, 'new')})
        entries = [loc[-1] for loc in records]
    else:
        entries = [int(r[arch + '_body'], 16) for r in rows]
    return dict(zip(('send', 'remove'), entries, strict=True))


def seed_map(linux, vm, table, width, entries, *, hash_one=0x47dec0):
    # Use the original Linux hash routine for the key type (u32 by default).
    # Mirrored control bytes allow 8- and 16-byte probes.
    ctrl = vm.alloc(32 * width + 48) + 32 * width
    state = bytearray([255] * 32)
    key, seed = linux.alloc(4), linux.alloc(16)
    linux.wr(seed, struct.pack('<QQ', 11, 22))
    require(len(entries) <= 28, 'table too large')
    for k, bucket in entries.items():
        require(len(bucket) == width, 'bucket size')
        linux.wr(key, struct.pack('<I', k))
        h = linux.invoke(hash_one, seed, key)
        j = h & 31
        while state[j] != 255:
            j = (j + 1) & 31
        state[j] = h >> 57
        vm.wr(ctrl - width * (j + 1), bucket)
    vm.wr(ctrl, bytes(state + state[:16]))
    vm.wr(table, struct.pack('<6Q', ctrl, 31, 28 - len(entries), len(entries), 11, 22))


def seed_table(linux, vm, rc, width, keys):
    entries = {k: struct.pack('<II', k, i % 4)[:width] for i, k in enumerate(keys)}
    seed_map(linux, vm, rc + 48, width, entries)


def live(linux, vm, owner, tables, keys, head, operations):
    width = TARGETS[owner]
    rc, q, buf, evt, env = (vm.alloc(n) for n in (96, 88, 72 * 64, 72, 8))
    vm.wq(env, rc)
    vm.wr(rc, struct.pack('<6Q', 1, 5, 0, rc, q, 0))
    vm.wr(q, struct.pack('<11Q', 2, 1, 0, 64, buf, head, 0, 0, 8, 0, 0))
    seed_table(linux, vm, rc, width, keys)
    steps = []
    remaining = 5
    for mode, tag, entity in operations:
        vm.wr(evt, struct.pack('<QI', (1 << 63) + tag, entity).ljust(72, b'\0'))
        consuming = mode.endswith('_once')
        label = 'entity_removed_event' if mode.startswith('remove') else 'new_connection_event'
        local = tables[owner, label]
        vm.invoke(local[2 if consuming else 3], env, evt)
        remaining -= int(consuming)
        require(vm.rd(rc, 24) == struct.pack('<3Q', 1, remaining, 0), f'{owner} live borrow')
        count = vm.rq(q + 48)
        require(count <= 64 and vm.rq(q + 40) == head and vm.rq(q + 16) == 0, f'{owner} queue')
        fields = []
        for ix in range(count):
            p = buf + ((head + ix) % 64) * 72
            kind, key, code = struct.unpack('<QIB', vm.rd(p, 13))
            require(kind == (1 << 63) + (23 if width == 4 else 56), f'{owner} tag')
            fields.append([kind - (1 << 63), key] + ([code] if width == 8 else []))
        steps.append(dict(mode=mode, tag=tag, entity=entity, length=vm.rq(rc + 72), emitted=fields))
        vm.wq(q + 48, 0)
    return dict(owner=owner, keys=keys, head=head, steps=steps)


def cases(linux, vm, rows, locations):
    tables = {(r[0][1], r[2]): loc for r, loc in zip(rows, locations, strict=True)}
    maximum = 0xffff_ffff
    for owner in TARGETS:
        yield live(linux, vm, owner, tables, [], 0, [('send', 5, 1), ('remove_once', 14, 9)])
        yield live(linux, vm, owner, tables, [17], 63, [
            ('send_once', 5, 7), ('remove', 14, 17), ('send', 5, 0)])
        # The last send is deliberately misrouted to distinguish call_0 from
        # an extra tag guard in the target. Normal event routing uses tag 5.
        yield live(linux, vm, owner, tables, [0, 17, maximum, 9, 4, 1], 62, [
            ('send', 5, 1), ('remove', 14, 7), ('send', 5, 2), ('remove', 14, 0),
            ('remove', 14, 0), ('remove_once', 14, maximum), ('send_once', 5, 0),
            ('send', 14, 17)])


def check_wrong_tag(vm, methods, *, tag=5):
    """Stop before panic formatting, without continuing into unwinding."""
    seen = []

    def trap(u, *args):
        p = u.reg_read(x86.UC_X86_REG_RDI)
        n = u.reg_read(x86.UC_X86_REG_RSI)
        seen.append((vm.rq(u.reg_read(x86.UC_X86_REG_RSP)) - 6, vm.rd(p, n)))
        u.reg_write(x86.UC_X86_REG_RAX, p)  # Emu.call dereferences RAX on stop.
        u.emu_stop()

    hook = vm.uc.hook_add(UC_HOOK_CODE, trap, begin=0x925660, end=0x925660)
    try:
        for addr, site in methods:
            event = vm.alloc(72)
            vm.wr(event, struct.pack('<Q', (1 << 63) + tag).ljust(72, b'\0'))
            vm.call(addr, [vm.alloc(192), event])
            require(seen == [(site, b'explicit panic')], f'{addr:#x} {seen}')
            seen.clear()
    finally:
        vm.uc.hook_del(hook)


def report(rows, history):
    out = io.StringIO()
    writer = csv.writer(out, delimiter='\t', lineterminator='\n')
    sources = ('linux', 'android', 'mac_x86_64', 'mac_arm64')
    fields = ['module', 'owner', 'method', 'ordinal', 'consumer', 'capture_bytes']
    fields += [f'{s}_{part}' for s in sources for part in ('caller', 'vt', 'once', 'body')]
    fields += ['target', 'takes_event', 'linux_weak', 'linux_target', 'android_weak', 'android_target']
    writer.writerow(fields + list(history))
    for i, (key, n, labels, size, x, a, primary, peer, name) in enumerate(rows):
        targets = [data[i] for data in history.values()]
        known = {s for s in [name] + [s for _, _, s in targets] if s}
        require(len(known) == 1 and all(history['2.0.53_' + arch][i][1] for arch in ('x86_64', 'arm64')),
                f'{key} #{n} named target mismatch {known}')
        mac = [history[TARGET + '_' + arch][i][0] for arch in ('x86_64', 'arm64')]
        entries = [hex(p) for table in (x, a, *mac) for p in table]
        direct = [hex(t[1]) if t else '-' for _, t, _ in targets]
        writer.writerow([*key, n, labels, size, *entries, known.pop(), int(primary[2]),
                         hex(primary[0]), hex(primary[1]), hex(peer[0]) if peer else '-',
                         hex(peer[1]) if peer else '-', *direct])
    return out.getvalue().encode()


def main():
    write = fixture_mode(__doc__)
    linux, android = Constructors(X86Client()), Constructors(ArmClient())
    rows = list(elf_rows(linux, android))
    x, a = linux.e, android.e
    truth = list(cases(x, x, rows, [r[4] for r in rows]))
    require(truth == list(cases(x, a, rows, [r[5] for r in rows])), 'Android live cases')
    history = {}
    for version, pair in load()[0].items():
        for arch, image in pair.items():
            vm = MachMachine(image, lse=True)
            data = list(mac_rows(vm, image, rows))
            history[version + '_' + arch] = data
            require(truth == list(cases(x, vm, rows, [r[0] for r in data])), f'{version} {arch} live')
            print(version, arch, 'WeakCaller entries reached:', sum(bool(t) for _, t, _ in data))
    methods = [row[6][1] for row in rows if row[0][1] in TARGETS and row[2] == 'entity_removed_event']
    check_wrong_tag(x, zip(sorted(methods), (0x4658c8, 0x478448), strict=True))
    raw = report(rows, history)
    if write:
        OUT.write_bytes(raw)
    require(OUT.read_bytes() == raw, f'{OUT.name} differs')
    jsonl(TRUTH, truth, write)
    print(len(rows), 'pairs,', sum(r[6][2] for r in rows), 'forward events,',
          sum(bool(r[7]) for r in rows), 'Android WeakCaller entries reached')


if __name__ == '__main__':
    main()

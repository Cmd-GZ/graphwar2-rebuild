#!/usr/bin/env python3
"""Run the 2.0.60 macOS player profile constructor, reader and writer in Unicorn.

Check the first new/load/save steps of the Linux corpus and trace focused
lifetime cases on both original Mach-O slices. Darwin allocation and Godot
calls are simulated. No real profile, OS environment or unwinding is tested.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import struct
import subprocess

from unicorn import UC_HOOK_CODE, arm64_const as arm

from itch_reference import DYLIB, MAC, ROOT, require
from macos_closures import direct_calls
from macos_machine import END, MachMachine, mac_imports
from macos_symbols import Mach, slices

PROFILE = '<graphwarrust::graphwar_player_config::GraphwarPlayerConfig>::'
RESERVE = '<alloc::raw_vec::RawVecInner<_>>::reserve::do_reserve_and_handle::<alloc::alloc::Global>'
DISPLAY = '<godot_core::builtin::strings::gstring::GString as core::fmt::Display>::fmt'
DEFAULTS = ('yellow', 'regular_eyes', 'soldier_helmet')
BLANK = ('', *DEFAULTS, *DEFAULTS, 0, True, False)
POISON = b'\xcc' * 176
FILE, OS = 100, 200


def fields(state):
    return (state['name'], *state['saved'], *state['active'], state['counter'],
            state['unlocked'], state['muted'])


class Profile:
    def __init__(self, image):
        e = self.e = MachMachine(image, lse=True)
        self.allocated = mac_imports(e)
        self.starts = {op: image.one(PROFILE + op) for op in ('new', 'load', 'save')}
        targets = {pc for op in ('load', 'save') for _, pc in direct_calls(image, self.starts[op])}

        def callee(name):
            # Several monomorphizations can have the same demangled name.
            hits = targets & image.names[name]
            require(len(hits) == 1, f'{image.arch}: expected one direct callee for {name}')
            return next(iter(hits))

        def bind(pc, callback, *, observe=False):
            def dispatch(uc, address, size, data):
                value = callback(*(uc.reg_read(r) for r in e.args[:4]))
                if observe:
                    return
                if e.arm:
                    dest = uc.reg_read(arm.UC_ARM64_REG_LR)
                else:
                    sp = uc.reg_read(e.sp)
                    dest = e.rq(sp)
                    uc.reg_write(e.sp, sp + 8)
                uc.reg_write(e.result, value or 0)
                uc.reg_write(e.pc, dest)
            e.uc.hook_add(UC_HOOK_CODE, dispatch, begin=pc, end=pc)

        file = 'godot_core::gen::classes::file_access::re_export::FileAccess'
        ref = 'godot_core::gen::classes::ref_counted::re_export::RefCounted'
        os = 'godot_core::gen::classes::os::re_export::Os'
        for kind in (file, ref, os):
            bind(callee(f'<godot_core::obj::raw_gd::RawGd<{kind}>>::check_rtti'), lambda *_: None)
        bind(callee(f'<{file}>::open::<&str>'), self.open)
        bind(callee(f'<{file}>::get_as_text'), self.read)
        bind(callee(f'<{file}>::store_string::<&alloc::string::String>'), self.store)
        bind(callee(f'<{file}>::close'), self.close)
        bind(callee(f'<{ref}>::unreference'), self.unref)
        bind(callee(f'<{os} as godot_core::obj::traits::Singleton>::singleton'), self.singleton)
        bind(callee(f'<{os}>::has_environment::<&str>'), self.has)
        bind(callee(f'<{os}>::get_environment::<&str>'), self.get)
        bind(callee(DISPLAY), self.fmt)
        bind(callee('<godot_ffi::binding::single_threaded::BindingStorage>::ensure_main_thread'),
             lambda *_: self.events.append('main-thread'))
        bind(self.starts['load'], self.loading, observe=True)
        bind(self.starts['save'], self.enter_save, observe=True)
        bind(callee('<alloc::string::String as core::clone::Clone>::clone'), self.clone, observe=True)
        bind(callee('__rustc::__rust_dealloc'), self.dealloc, observe=True)
        bind(callee(RESERVE), self.reserve, observe=True)

        # Mach indexes text symbols only. Read the data symbol from this same slice.
        table = subprocess.check_output(['llvm-objdump', '--macho', '--syms', '-'], input=image.data)
        binding, = [int(line.split()[0], 16) for line in table.splitlines()
                    if b'__DATA,__data' in line and b'9godot_ffi' in line
                    and line.endswith(b'14BindingStorage7storage7BINDING')]
        e.wr(binding + 0x14f0, b'\1')  # initialized
        e.wq(binding + 0x11e0, END + 0x100)  # GString destructor
        e.wq(binding + 0x418, END + 0x200)  # object_destroy
        bind(END + 0x100, self.drop)
        bind(END + 0x200, self.destroy)

    def string(self, addr):
        cap, ptr, size = struct.unpack('<3Q', self.e.rd(addr, 24))
        require(ptr and size <= cap < 4096 and (not cap or self.allocated[ptr] == cap),
                'bad live String')
        return self.e.rd(ptr, size).decode() if size else ''

    def put(self, addr, text):
        raw = text.encode()
        size = len(raw)
        ptr = self.e.alloc(size) if size else 1
        if size:
            self.allocated[ptr] = size
            self.e.wr(ptr, raw)
        self.e.wr(addr, struct.pack('<3Q', size, ptr, size))
        return ptr if size else None

    def profile(self, addr):
        return (tuple(self.string(addr + i * 24) for i in range(7))
                + struct.unpack('<IBB', self.e.rd(addr + 168, 6)))

    def enter_save(self, addr, *_):
        require(self.saving and addr == self.out, 'unexpected save receiver')
        self.at_save.append(self.profile(addr))

    def loading(self, addr, *_):
        require(self.constructing or addr == self.out, 'unexpected load receiver')
        self.config = addr
        self.events.append(('load', self.profile(addr)))

    def open(self, a, b, c, d):
        if self.e.arm:
            out, path, n, mode = self.e.uc.reg_read(arm.UC_ARM64_REG_X8), a, b, c
        else:
            out, path, n, mode = a, b, c, d
        require(self.e.rd(path, n) == b'user://player.config' and mode == (2 if self.saving else 1),
                'bad path/mode')
        self.events.append('read' if mode == 1 else 'write')
        ok = self.content is not None if mode == 1 else self.writable
        self.e.wr(out, struct.pack('<3Q', 1, FILE, FILE + 1) if ok else bytes(24))

    def read(self, obj, *_):
        require(self.e.rq(obj) == FILE and self.content is not None, 'unexpected get_as_text')
        self.events.append('text')
        return 1

    def singleton(self, *_):
        self.events.append('singleton')
        self.e.uc.reg_write(self.e.args[1 if self.e.arm else 2], OS + 1)
        return OS

    def key(self, op, obj, p, n):
        require(self.e.rd(obj, 16) == struct.pack('<2Q', OS, OS + 1), 'wrong OS handle')
        key = self.e.rd(p, n).decode()
        self.events.append((op, key))
        return key

    def has(self, obj, p, n, _):
        return int(self.key('has', obj, p, n) in self.env)

    def get(self, obj, p, n, _):
        self.value = self.env[self.key('get', obj, p, n)]
        return 2

    def fmt(self, obj, formatter, *_):
        kind, dst = self.e.rq(obj), self.e.rq(formatter)
        require(kind in (1, 2) and self.e.rq(dst + 16) == 0, 'bad GString conversion')
        self.events.append(('fmt', kind))
        ptr = self.put(dst, self.content if kind == 1 else self.value)
        if kind == 1:
            self.watched = ptr
        else:
            self.env_name = self.e.rd(dst, 24)

    def drop(self, obj, *_):
        kind = self.e.rq(obj)
        if kind == 2:
            require(self.e.rd(self.config, 24) == self.env_name, 'name not set at environment drop')
        self.events.append(('drop', kind))

    def clone(self, a, b, *_):
        require(self.events[-1] == ('drop', 1), 'clone outside parsing/commit phase')
        src = a if self.e.arm else b
        value = self.string(src)
        self.clones.append(value)
        if value:
            self.sources[self.e.rq(src + 8)] = value

    def reserve(self, buf, n, extra, _):
        if self.saving:
            cap = self.e.rq(buf)
            require(self.writable and self.events == ['write'], 'reserve outside open/store')
            require(self.e.rq(buf + 16) == n and n <= cap < n + extra, 'reserve length differs')
            self.growth.append((cap, n, extra))

    def store(self, obj, text, *_):
        require(self.e.rq(obj) == FILE, 'bad store handle')
        self.capacity = self.e.rq(text)
        self.watched = self.e.rq(text + 8)
        self.events.append(('store', self.string(text)))
        return int(self.stored)

    def close(self, obj, *_):
        require(self.e.rq(obj) == FILE and (not self.watched or self.watched in self.allocated),
                'close after buffer release or bad handle')
        if self.constructing:
            require(self.e.rd(self.out, 176) == POISON, 'new returned profile before close')
        self.events.append(('close', self.profile(self.config)))

    def dealloc(self, ptr, size, align, _):
        if ptr == self.watched:
            require(self.allocated[ptr] == size and align == 1, 'unexpected text deallocation')
            self.events.append('free')
        if ptr in self.sources:
            self.dropped.append(self.sources.pop(ptr))

    def unref(self, obj, *_):
        require(self.e.rq(obj) == FILE and self.watched not in self.allocated,
                'unreference before buffer release or bad handle')
        self.events.append('unref')
        return int(self.last_ref)

    def destroy(self, obj, *_):
        require(obj == FILE, 'wrong object destroyed')
        self.events.append('destroy')

    def run(self, op, initial, result, *, content=None, env=None, calls=(), last_ref=False,
            writable=False, stored=True, text=None, out=None):
        self.events, self.growth, self.clones, self.at_save = [], [], [], []
        self.sources, self.dropped = {}, []
        self.watched = self.value = self.env_name = self.capacity = None
        self.content, self.env, self.last_ref = content, env, last_ref
        self.writable, self.stored = writable, stored
        self.constructing, self.saving = op == 'new', op == 'save'
        e = self.e
        if out is None:
            self.allocated.clear()  # forget only the previous profile's owned strings
            out = e.alloc(176)
            e.wr(out, POISON)
            if not self.constructing:
                for i, value in enumerate(initial[:7]):
                    self.put(out + 24 * i, value)
                e.wr(out + 168, struct.pack('<IBB', *initial[7:]))
        self.config = self.out = out
        args = [out]
        if self.constructing and e.arm:
            e.uc.reg_write(arm.UC_ARM64_REG_X8, out)
            args.clear()
        e.invoke(self.starts[op], *args)

        require(self.at_save == ([initial] if self.saving else []), 'unexpected save entry')
        release = ['unref'] + (['main-thread', 'destroy'] if last_ref else [])
        if op == 'save':
            expected = ['write']
            if writable:
                expected += [('store', text), ('close', initial), 'free', *release]
                require(len(self.growth) > 1 and self.growth[0] == (0, 0, 6),
                        f'unexpected reserve calls: {self.growth}')
        else:
            expected = [('load', initial), 'read']
            if content is not None:
                at_close = ('', *result[1:]) if calls else result
                expected += ['text', ('fmt', 1), ('drop', 1), ('close', at_close)]
                expected += (['free'] if content else []) + release
            for action, key in calls:
                expected += ['singleton', (action, key)]
                if action == 'get':
                    expected += [('fmt', 2), ('drop', 2)]
        require(self.events == expected, f'{op} events {self.events!r} != {expected!r}')
        actual = self.profile(out)
        require(actual == result, f'{op} result {actual!r} != {result!r}')
        if self.env_name is not None:
            require(e.rd(out, 24) == self.env_name, 'returned name differs from Display result')
        live = [e.rq(p + 8) for p in range(out, out + 168, 24) if e.rq(p)]
        require(len(set(live)) == len(live) and set(live) == set(self.allocated), 'profile ownership')
        return out


def check(image, rows, trace):
    probe = Profile(image)
    counts, inputs = Counter(), set()
    for i, row in enumerate(rows, 1):
        step = row['steps'][0]
        op = step['method']
        if op not in probe.starts:
            continue
        initial = BLANK if op == 'new' else fields(row['initial'])
        try:
            require((row['initial'] is None) == (op == 'new'), 'unexpected initial state')
            require(step['value'] == '', f'unexpected argument for {op}')
            data = (row['opened'] if op == 'save'
                    else (row['file_text'], tuple(sorted(row['env'].items()))))
            key = (op, initial, data)
            require(key not in inputs, 'duplicate first-step input')
            inputs.add(key)
            text, = step['writes'] or [None]
            probe.run(op, initial, fields(step['state']), content=row['file_text'], env=row['env'],
                      calls=step['env_calls'], writable=row['opened'], text=text)
            opens = (probe.events.count('read'), probe.events.count('write'))
            require(opens == (step['read_opens'], step['write_opens']), 'open counts differ')
            details = [event for event in probe.events if isinstance(event, tuple)]
            require(sum(op == 'close' for op, _ in details) == step['closes'], 'close count')
            require([v for op, v in details if op == 'store'] == step['writes'], 'writes differ')
            calls = [[op, v] for op, v in details if op in ('has', 'get')]
            require(calls == step['env_calls'], 'environment calls differ')
            require(probe.at_save == [fields(state) for state in step['at_save']], 'save state')
        except Exception as err:
            raise RuntimeError(f'{image.arch}: player_config_truth.jsonl line {i}') from err
        counts[op] += 1
    require(counts == {'new': 28, 'load': 7, 'save': 10}, f'incomplete corpus: {counts}')

    # Exercise close and both reference-count branches with distinct saved/active triples.
    fallback = [('has', 'USERNAME'), ('has', 'USER')]
    active = ('blue', 'eyes', 'cap')
    cases = [
        (None, {}, 'player', DEFAULTS, False, [], fallback),
        ('', {}, 'player', DEFAULTS, False, [], fallback),
        ('name: Ada\nskin: blue\nface: eyes\nhat: cap\nmuted: true\n', {'USER': 'no'},
         'Ada', active, True, ['Ada', *active], []),
        ('muted: INVALID\n', {}, 'player', DEFAULTS, False, [], fallback),
        ('name:   \n', {'USER': 'second'}, 'second', DEFAULTS, False, [''], fallback + [('get', 'USER')]),
        ('not a key\n', {'USERNAME': '', 'USER': 'ignored'}, '', DEFAULTS, False, [],
         [('has', 'USERNAME'), ('get', 'USERNAME')]),
        (None, {'PLAYER': 'ignored'}, 'player', DEFAULTS, False, [], fallback),
    ]
    for index, (content, env, name, saved, muted, clones, calls) in enumerate(cases, 1):
        final = (name, *saved, *saved, 0, True, muted)
        preview = (name, *saved, *('X' + s[1:] for s in saved), 0, True, muted)
        text = 'name: %s\nskin: %s\nface: %s\nhat: %s\nmuted: %s\n' % (
            name, *saved, 'true' if muted else 'false')
        for last in (False, True):
            out = probe.run('new', BLANK, final, content=content, env=env, calls=calls, last_ref=last)
            expected = clones + list(saved) if content is not None else []
            require(probe.clones == expected and probe.dropped == [s for s in clones if s],
                    f'case {index} clones {probe.clones!r}, released sources {probe.dropped!r}')
            if trace:
                print(image.arch, index, 'new', last, probe.events, probe.clones, '->', name)
            for offset in (96, 120, 144):
                probe.e.wr(probe.e.rq(out + offset + 8), b'X')
            for opened, stored in ((False, False), (True, False), (True, True)):
                probe.run('save', preview, preview, writable=opened, stored=stored, text=text,
                          last_ref=last, out=out)
                if trace:
                    print(image.arch, index, 'save', last, opened, stored, probe.events, probe.growth)

    # Same growing buffer as the Linux lifetime probe, including the final capacity.
    pink = ('FALLBACK-12345678', 'pink', *DEFAULTS[1:], *DEFAULTS, 0, True, False)
    text = 'name: FALLBACK-12345678\nskin: pink\nface: regular_eyes\nhat: soldier_helmet\nmuted: false\n'
    probe.run('save', pink, pink, writable=True, text=text)
    require(probe.growth == [(0, 0, 6), (8, 6, 17), (23, 23, 1), (46, 41, 12)] and probe.capacity == 92,
            f'pink reserve calls {probe.growth}, capacity {probe.capacity}')
    starts = ' '.join(f'{key}={pc:#x}' for key, pc in probe.starts.items())
    print(f'2.0.60 {image.arch} {starts}: {dict(counts)} first steps match Linux, '
          f'{len(cases)} lifetime cases × 2 reference settings × (1 new + 3 save), pink save 8/23/46/92')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', required=True)
    parser.add_argument('--dylib', type=Path, default=MAC / DYLIB)
    parser.add_argument('--trace', action='store_true', help='show lifetime events and reserve calls')
    args = parser.parse_args()
    require(__debug__, 'Run without -O: shared MachMachine checks require assertions')
    # slices() checks size and SHA-256 from itch_reference.tsv before parsing either image.
    parts = slices(args.dylib)
    rows = (ROOT / 'fixtures/player_config_truth.jsonl').read_text(encoding='utf-8')
    cases = [json.loads(line) for line in rows.splitlines()]
    for arch, data in parts.items():
        image = Mach(arch, data, extra_crates=(b'godot_core', b'godot_ffi', b'alloc', b'rustc'))
        check(image, cases, args.trace)


if __name__ == '__main__':
    main()

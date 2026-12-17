#!/usr/bin/env python3
"""Original player-config state/load/serialization oracle. Only allocator and Godot/OS seams are mocked.

Core constructor (new), loader (load), setters, lock/unlock and save serialization execute pinned Linux machine code.
No Godot rendering, real filesystem/OS process environment or failure-unwinding equivalence is claimed.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent
SO = REPO_ROOT / '.reference/upstream/libgraphwarrust.so'
SHA256 = '9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187'
sys.path.insert(0, str(REPO_ROOT / '.reference/analysis-repo/analysis'))
import emu
emu.SO = str(SO)
from unicorn import UcError
from unicorn.x86_const import (
    UC_X86_REG_RDI,
    UC_X86_REG_RSI,
    UC_X86_REG_RDX,
    UC_X86_REG_RCX,
    UC_X86_REG_R8,
    UC_X86_REG_RIP,
)

OUT = ROOT / 'fixtures/player_config_truth.jsonl'
DEFAULTS = ['yellow', 'regular_eyes', 'soldier_helmet']
METHODS = {
    'new': 0x416350,
    'load': 0x4166b0,
    'on_text_change': 0x4efd70,
    'toggle_mute': 0x3b0830,
    'hat': 0x417c70,
    'face': 0x417d50,
    'skin': 0x417e20,
    'lock': 0x4173f0,
    'unlock': 0x417ba0,
    'save': 0x417560,
}
GSTRING_DROP_HOOK = emu.TRAP + 0x8000


class Oracle(emu.Emu):
    def __init__(self, opened=True, file_text=None, env=None):
        super().__init__()
        assert hashlib.sha256(self.data).hexdigest() == SHA256
        self.opened = opened
        self.file_text = file_text
        self.env = dict(env or {})
        self.writes = []
        self.at_save = []
        self.read_opens = 0
        self.write_opens = 0
        self.closes = 0
        self.env_calls = []
        self.gstrings = {}
        self.dropped_gstrings = set()
        self.next_gstring = 0x10000
        # Allocate RcInner<RefCell<GraphwarPlayerConfig>> so both direct &mut self methods
        # and PlayerShowcase::on_text_change (0x4efd70) operate on the exact same payload.
        self.rc_inner = self.alloc(0x18 + 0xb0)
        self.wq(self.rc_inner, 2)       # strong = 2
        self.wq(self.rc_inner + 8, 1)   # weak = 1
        self.wq(self.rc_inner + 16, 0)  # RefCell borrow = 0
        self.p = self.rc_inner + 0x18
        self.wr(self.p, bytes(0xb0))
        self.fake_root = self.alloc(0x1720)
        self.wr(self.fake_root, bytes(0x1720))
        self.wq(self.fake_root + 0x16a8, self.rc_inner)
        # RcInner<RefCell<GraphwarAudioControl>> at root+0x16f0 for GraphwarRootNode::process_button_pressed("toggle_mute").
        self.audio_rc = self.alloc(0x18 + 0xf0)
        self.wr(self.audio_rc, bytes(0x18 + 0xf0))
        self.wq(self.audio_rc, 2)       # strong = 2
        self.wq(self.audio_rc + 8, 1)   # weak = 1
        self.wq(self.audio_rc + 16, 0)  # RefCell borrow = 0
        self.wq(self.fake_root + 0x16f0, self.audio_rc)
        self.fake_borrow_state = self.alloc(0x40)
        self.wr(self.fake_borrow_state, bytes(0x40))
        self.fake_showcase = self.alloc(0x40)
        self.wr(self.fake_showcase, bytes(0x40))
        self.wq(self.fake_showcase + 8, 0x7777)

        # Allocator & panic/unwind hooks (only memory allocator & unexpected-panic guards).
        self.hook(0x528060, lambda uc: self.alloc(uc.reg_read(UC_X86_REG_RDI)))
        self.hook(0x528070, lambda uc: None)
        self.hook(0x528080, self.rust_realloc)
        self.hook(0x528090, self.rust_alloc_zeroed)
        self.hook(0x5280a0, lambda uc: None)
        for panic_addr in (0x94b340, 0x925430, 0x8cf4b0, 0x91dd8c, 0x9254ab, 0x9252f0, 0x925410, 0x525bd0):
            self.hook(panic_addr, lambda uc, a=panic_addr: (_ for _ in ()).throw(
                RuntimeError(f'unexpected panic/unwind at {a:#x}')))

        # Godot FileAccess, GString, BindingStorage, Os, and PlayerShowcase root-lookup seams.
        self.hook(0x3eacf0, self.open_file)
        self.hook(0x4076e0, lambda uc: None)  # RawGd::<FileAccess>::check_rtti
        self.hook(0x8b46b0, self.get_as_text)  # FileAccess::get_as_text
        self.hook(0x89d700, self.gstring_display_fmt)  # <GString as Display>::fmt
        self.hook(0x3ea440, self.store_string)  # FileAccess::store_string
        self.hook(0x8b4f10, self.close_file)  # FileAccess::close
        self.hook(0x405d20, lambda uc: None)  # RawGd::check_rtti (Drop)
        self.hook(0x88d750, lambda uc: 0)     # RefCounted::unreference (fake handle)
        self.hook(0x8ba080, self.os_singleton)  # Os::singleton
        self.hook(0x4072a0, lambda uc: None)  # RawGd::<Os>::check_rtti
        self.hook(0x39f850, self.os_has_environment)  # Os::has_environment
        self.hook(0x39f570, self.os_get_environment)  # Os::get_environment
        self.hook(0x89b170, lambda uc: None)  # InitTracker::assert_constructed
        self.hook(0x44ac60, self.from_obj_sys_weak)  # Gd::from_obj_sys_weak
        self.hook(0x4066c0, lambda uc: None)  # RawGd::check_rtti (PlayerShowcase)
        self.hook(0x447e20, self.owned_cast)  # Gd::owned_cast
        self.hook(0x3ab590, self.get_root_node)  # GraphwarNodes::get_node_by_name("GraphwarRootNode")
        self.hook(0x4095a0, self.bind_root)   # RawGd::<GraphwarRootNode>::bind
        self.hook(0x8cac40, self.decrement_shared)  # BorrowState::decrement_shared
        self.hook(0x8bc7a0, self.string_from_gstring)  # String::from(GString)
        self.hook(0x4c11d0, self.audio_set_muted)  # GraphwarAudioControl::set_muted (Godot AudioServer/MuteButton seam)

        binding = self.rq(0x9ba6b0)
        self.wr(binding + 0x14f0, b'\x01')  # BindingStorage::is_live = true
        self.wq(binding + 0x11e0, GSTRING_DROP_HOOK)  # GString destructor fn ptr
        self.hook(GSTRING_DROP_HOOK, self.drop_gstring)

        self.trace(0x417560, lambda uc, _: self.at_save.append(self.state()))

    def rust_realloc(self, uc):
        old_ptr = uc.reg_read(UC_X86_REG_RDI)
        old_size = uc.reg_read(UC_X86_REG_RSI)
        new_size = uc.reg_read(UC_X86_REG_RCX)
        new_ptr = self.alloc(max(1, new_size))
        copy_len = min(old_size, new_size)
        if copy_len:
            self.wr(new_ptr, self.rd(old_ptr, copy_len))
        return new_ptr

    def rust_alloc_zeroed(self, uc):
        size = uc.reg_read(UC_X86_REG_RDI)
        ptr = self.alloc(max(1, size))
        if size:
            self.wr(ptr, bytes(size))
        return ptr

    def alloc_gstring(self, value):
        token = self.next_gstring
        self.next_gstring += 8
        self.gstrings[token] = value
        return token

    def drop_gstring(self, uc):
        token = self.rq(uc.reg_read(UC_X86_REG_RDI))
        assert token in self.gstrings and token not in self.dropped_gstrings, f'bad GString drop {token:#x}'
        self.dropped_gstrings.add(token)

    def string(self, addr, value):
        data = value.encode('utf-8')
        if not data:
            self.wq(addr, 0)
            self.wq(addr + 8, 1)
            self.wq(addr + 16, 0)
            return
        ptr = self.alloc(len(data))
        self.wr(ptr, data)
        for offset, n in enumerate((len(data), ptr, len(data))):
            self.wq(addr + offset * 8, n)

    def read_string(self, addr):
        length = self.rq(addr + 16)
        if length == 0:
            return ''
        return self.rd(self.rq(addr + 8), length).decode('utf-8')

    def open_file(self, uc):
        out, path, size, mode = (uc.reg_read(r) for r in (UC_X86_REG_RDI, UC_X86_REG_RSI, UC_X86_REG_RDX, UC_X86_REG_RCX))
        assert self.rd(path, size) == b'user://player.config'
        if mode == 2:
            self.write_opens += 1
            ok = bool(self.opened)
        elif mode == 1:
            self.read_opens += 1
            ok = self.file_text is not None
        else:
            raise AssertionError(f'unexpected FileAccess mode {mode}')
        self.wq(out, int(ok))
        self.wq(out + 8, 0x1234)
        self.wq(out + 16, 0x5678)

    def get_as_text(self, uc):
        assert self.file_text is not None
        return self.alloc_gstring(self.file_text)

    def gstring_display_fmt(self, uc):
        gstr_ptr = uc.reg_read(UC_X86_REG_RDI)
        fmt_ptr = uc.reg_read(UC_X86_REG_RSI)
        token = self.rq(gstr_ptr)
        assert token in self.gstrings and token not in self.dropped_gstrings
        dst_str = self.rq(fmt_ptr)
        assert self.rq(dst_str + 16) == 0, 'expected fresh destination String for GString::to_string'
        self.string(dst_str, self.gstrings[token])
        return 0

    def store_string(self, uc):
        self.writes.append(self.read_string(uc.reg_read(UC_X86_REG_RSI)))

    def close_file(self, uc):
        self.closes += 1

    def os_singleton(self, uc):
        uc.reg_write(UC_X86_REG_RDX, 0xaaaa)
        return 0xbbbb

    def os_has_environment(self, uc):
        key = self.rd(uc.reg_read(UC_X86_REG_RSI), uc.reg_read(UC_X86_REG_RDX)).decode('utf-8')
        self.env_calls.append(['has', key])
        return int(key in self.env)

    def os_get_environment(self, uc):
        key = self.rd(uc.reg_read(UC_X86_REG_RSI), uc.reg_read(UC_X86_REG_RDX)).decode('utf-8')
        self.env_calls.append(['get', key])
        return self.alloc_gstring(self.env.get(key, ''))

    def from_obj_sys_weak(self, uc):
        uc.reg_write(UC_X86_REG_RDX, 0x3333)
        return 0x2222

    def owned_cast(self, uc):
        out = uc.reg_read(UC_X86_REG_RDI)
        self.wq(out, 0)  # Ok
        self.wq(out + 8, uc.reg_read(UC_X86_REG_RSI))
        self.wq(out + 16, uc.reg_read(UC_X86_REG_RDX))

    def get_root_node(self, uc):
        out = uc.reg_read(UC_X86_REG_RDI)
        name = self.rd(uc.reg_read(UC_X86_REG_RCX), uc.reg_read(UC_X86_REG_R8))
        assert name == b'GraphwarRootNode'
        self.wq(out, 1)  # Some
        self.wq(out + 8, 0x4444)
        self.wq(out + 16, 0x5555)
        self.wq(out + 24, 0x6666)

    def bind_root(self, uc):
        uc.reg_write(UC_X86_REG_RDX, self.fake_root)
        return self.fake_borrow_state

    def decrement_shared(self, uc):
        out = uc.reg_read(UC_X86_REG_RDI)
        self.wq(out, 3)  # Ok

    def string_from_gstring(self, uc):
        out = uc.reg_read(UC_X86_REG_RDI)
        token = uc.reg_read(UC_X86_REG_RSI)
        assert token in self.gstrings and token not in self.dropped_gstrings
        self.dropped_gstrings.add(token)
        self.string(out, self.gstrings[token])
        return out

    def audio_set_muted(self, uc):
        audio_self = uc.reg_read(UC_X86_REG_RDI)
        muted = uc.reg_read(UC_X86_REG_RSI) & 1
        assert audio_self == self.audio_rc + 0x18
        self.wr(audio_self + 0xd0, bytes((muted,)))

    def init(self, state):
        if state is None:
            self.wr(self.p, b'\xaa' * 0xb0)
            self.wr(self.audio_rc + 0x18 + 0xd0, b'\x00')
            return
        self.string(self.p, state['name'])
        for i, item in enumerate(state['saved'] + state['active']):
            self.string(self.p + 24 + i * 24, item)
        self.wr(self.p + 0xa8, state['counter'].to_bytes(4, 'little') + bytes((state['unlocked'], state['muted'])))
        # Sync GraphwarAudioControl.muted (+0xd0) with initial config.muted.
        self.wr(self.audio_rc + 0x18 + 0xd0, bytes((state['muted'],)))

    def state(self):
        return dict(name=self.read_string(self.p), saved=[self.read_string(self.p + 24 + i * 24) for i in range(3)],
                    active=[self.read_string(self.p + 0x60 + i * 24) for i in range(3)],
                    counter=int.from_bytes(self.rd(self.p + 0xa8, 4), 'little'),
                    unlocked=bool(self.rd(self.p + 0xac, 1)[0]), muted=bool(self.rd(self.p + 0xad, 1)[0]))

    def invoke(self, name, value=''):
        if name == 'on_text_change':
            args = [self.fake_showcase, self.alloc_gstring(value)]
        elif name == 'toggle_mute':
            cmd = b'toggle_mute'
            cmd_ptr = self.alloc(len(cmd))
            self.wr(cmd_ptr, cmd)
            args = [self.fake_root, cmd_ptr, len(cmd)]
        else:
            args = [self.p]
            if name in ('skin', 'face', 'hat'):
                arg = self.alloc(24)
                self.string(arg, value)
                args.append(arg)
        try:
            self.call(METHODS[name], args, max_steps=5000000)
        except UcError:
            # Upstream Emu.call tries to dereference the return register even for ().
            if self.uc.reg_read(UC_X86_REG_RIP) != 0xdeadbeef:
                raise
        assert self.uc.reg_read(UC_X86_REG_RIP) == 0xdeadbeef, 'instruction budget exhausted'
        assert len(self.dropped_gstrings) == len(self.gstrings), 'leaked GString handle'
        assert self.rq(self.rc_inner) == 2 and self.rq(self.rc_inner + 16) == 0, 'Rc/RefCell count mismatch'
        assert self.rq(self.audio_rc) == 2 and self.rq(self.audio_rc + 16) == 0, 'audio Rc/RefCell count mismatch'


def cases():
    initial = dict(name='CG', saved=['red', 'cat_eyes', 'crown'], active=['blue', 'regular_eyes', 'no_hat'],
                   counter=7, unlocked=True, muted=False)
    for unlocked in (False, True):
        for method in ('hat', 'face', 'skin', 'lock', 'unlock', 'save'):
            for value in (['', 'novel_帽子', 'a' * 160] if method in ('hat', 'face', 'skin') else ['']):
                for opened in (False, True):
                    s = dict(initial, saved=list(initial['saved']), active=list(initial['active']), unlocked=unlocked,
                             counter=0xffffffff if not value else 7)
                    yield s, [(method, value)], opened, None, {}
    for muted in (False, True):
        for name in ('', '玩家\nname: x', 'a' * 180):
            s = dict(initial, name=name, muted=muted)
            yield s, [('save', '')], True, None, {}
    yield initial, [('lock', ''), ('hat', 'preview'), ('skin', 'green'), ('unlock', ''), ('face', 'new_face'), ('save', '')], True, None, {}

    # GraphwarPlayerConfig::new (0x416350) — OS fallback chain when file is missing.
    for env in (
        {'USERNAME': 'WinUser', 'USER': 'UnixUser'},
        {'USERNAME': '玩家_1'},
        {'USERNAME': '  padded_name  '},
        {'USERNAME': '', 'USER': 'UnixUser'},
        {'USER': 'UnixUser'},
        {'USER': '  unix_pad  '},
        {'USER': ''},
        {},
    ):
        yield None, [('new', '')], True, None, env

    # GraphwarPlayerConfig::new (0x416350) — file reading, parsing, whitespace, malformed, muted, duplicates, Unicode.
    load_files = [
        ('', {'USER': 'FromEmptyFile'}),
        ('name: Alice\nskin: red\nface: cat_eyes\nhat: crown\nmuted: true\n', {'USERNAME': 'Ignored'}),
        ('name: Bob\r\nskin: blue\r\nface: laser\r\nhat: top_hat\r\nmuted: false', {}),
        ('skin: green\n', {'USER': 'OnlySkin'}),
        ('name: OnlyName\n', {'USERNAME': 'Ignored'}),
        ('  \t name \u3000 : \u00a0  Spaced Name \t\u2003 \n\tskin :  dark_blue \nface:wide_eyes\nhat:\tcrown\nmuted:   true  \n', {}),
        ('name:   \t\u3000  \nskin: purple\n', {'USER': 'WhitespaceNameFallback'}),
        ('no_colon_line\nskin=wrong_sep\n:\n   \nunknown: ignored\nNAME: Upper\nSkin: Mixed\nunlocked: false\nname: Valid\n', {}),
        ('name: first:second:third\nskin: a:b:c:d:e:f\nface: x:y\nhat: p:q:r:s:t\n', {}),
        ('name: First\nname: Second\nskin: red\nskin: cyan\nmuted: true\nmuted: false\n', {}),
        ('name: First\nname:   \n', {'USERNAME': 'AfterEmptyOverride'}),
        ('name: 玩家🎮\nskin: 皮肤_红\nface: 脸_猫\nhat: 帽子_王冠\nmuted: true\n', {}),
        ('name: BareCR\rInside\nskin: ' + 's' * 40 + '\nface: ' + 'f' * 40 + '\nhat: ' + 'h' * 40 + '\n', {}),
        ('name: MutedTrue\nmuted: true\n', {}),
        ('name: MutedUpper\nmuted: true\nmuted: TRUE\n', {}),
        ('name: MutedOne\nmuted: true\nmuted: 1\n', {}),
        ('name: MutedFalsX\nmuted: true\nmuted: falsX\n', {}),
        ('name: MutedTruX\nmuted: true\nmuted: truX\n', {}),
        ('name: MutedEmpty\nmuted: true\nmuted:   \n', {}),
    ]
    for file_text, env in load_files:
        yield None, [('new', '')], True, file_text, env

    # Direct GraphwarPlayerConfig::load (0x4166b0) on pre-existing states (locked vs unlocked, pre-set name/counter/muted).
    locked = dict(name='', saved=['orig_s', 'orig_f', 'orig_h'], active=['cur_s', 'cur_f', 'cur_h'],
                  counter=42, unlocked=False, muted=True)
    yield locked, [('load', '')], True, 'name: LName\nskin: new_s\nface: new_f\nhat: new_h\nmuted: false\n', {}
    yield locked, [('load', '')], True, 'skin: only_s\nmuted: invalid\n', {'USER': 'LockedFallback'}
    yield locked, [('load', '')], True, None, {'USER': 'MissingLocked'}

    unlocked_diff = dict(name='KeepMe', saved=['orig_s', 'orig_f', 'orig_h'], active=['cur_s', 'cur_f', 'cur_h'],
                         counter=99, unlocked=True, muted=True)
    yield unlocked_diff, [('load', '')], True, '', {'USERNAME': 'Unused'}
    yield unlocked_diff, [('load', '')], True, None, {'USERNAME': 'Unused'}
    yield unlocked_diff, [('load', '')], True, 'skin: fresh_s\n', {'USERNAME': 'Unused'}
    yield unlocked_diff, [('load', '')], True, 'name:   \n', {'USERNAME': 'ClearedToEnv'}

    # Multi-step: new -> mutate -> save (proving new() produces an unlocked state whose setters save).
    yield None, [('new', ''), ('skin', 'green'), ('lock', ''), ('hat', 'preview'), ('save', '')], True, 'name: SeqUser\nskin: red\nmuted: true\n', {}

    # PlayerShowcase::on_text_change (0x4efd70) — proves inlined set_name writes name, calls save() BEFORE counter += 1,
    # runs regardless of selection_unlocked, wraps u32::MAX, and tolerates open_write failure.
    for unlocked in (False, True):
        for opened in (False, True):
            for new_name in ('', '玩家_新名', 'a\nb'):
                s = dict(initial, saved=list(initial['saved']), active=list(initial['active']),
                         unlocked=unlocked, counter=0xffffffff if not new_name else 7)
                yield s, [('on_text_change', new_name)], opened, None, {}

    # GraphwarRootNode::process_button_pressed("toggle_mute") (0x3b0830) — proves inlined set_muted flips muted,
    # calls save() BEFORE counter += 1, runs regardless of selection_unlocked, wraps u32::MAX, and tolerates open_write failure.
    for unlocked in (False, True):
        for opened in (False, True):
            for muted in (False, True):
                s = dict(initial, saved=list(initial['saved']), active=list(initial['active']),
                         unlocked=unlocked, muted=muted, counter=0xffffffff if muted else 7)
                yield s, [('toggle_mute', '')], opened, None, {}


def render():
    assert hashlib.sha256(SO.read_bytes()).hexdigest() == SHA256
    rows = []
    for initial, ops, opened, file_text, env in cases():
        g = Oracle(opened=opened, file_text=file_text, env=env)
        g.init(initial)
        steps = []
        for method, value in ops:
            g.invoke(method, value)
            steps.append(dict(
                method=method,
                value=value,
                state=g.state(),
                at_save=g.at_save[:],
                writes=g.writes[:],
                read_opens=g.read_opens,
                write_opens=g.write_opens,
                closes=g.closes,
                env_calls=g.env_calls[:],
            ))
        rows.append(dict(initial=initial, opened=opened, file_text=file_text, env=env, steps=steps))
    return ''.join(json.dumps(r, ensure_ascii=False, sort_keys=True) + '\n' for r in rows)


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--check', action='store_true')
    args = ap.parse_args()
    result = render()
    if args.check:
        assert OUT.read_text() == result, 'original fixture changed'
    else:
        OUT.write_text(result)
    print(f'original config: {len(result.splitlines())} scenarios; fixture ' + ('matches' if args.check else 'written'))

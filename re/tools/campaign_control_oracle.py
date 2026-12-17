#!/usr/bin/env python3
"""Original GraphwarCampaignControl machine-code oracle (Linux x86-64).

Only the Rust allocator shims and Godot engine/I/O seams (`FileAccess`,
`GString::fmt`, `GraphwarNodes::get_node_by_name`, `CanvasItem::set_visible`,
`RawGd::check_rtti`, `RefCounted::unreference`, and Godot binding teardown) are
mocked. All parsing, monotonic save decisions, `show_hide_campaign_levels`
looping/predicate logic, and `u32` formatting run pinned Linux x86-64 machine
code from `libgraphwarrust.so`.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct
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
    UC_X86_REG_RAX,
    UC_X86_REG_RBX,
    UC_X86_REG_RCX,
    UC_X86_REG_RDI,
    UC_X86_REG_RDX,
    UC_X86_REG_RIP,
    UC_X86_REG_RSI,
    UC_X86_REG_R8,
)

OUT = ROOT / 'fixtures/campaign_control_truth.jsonl'

ADDR_GET_LEVEL_AS_INT = 0x417ef0
ADDR_GET_CURRENT_LEVEL = 0x418170
ADDR_LOAD_CURRENT_LEVEL_START = 0x3a3ec5  # inlined in GraphwarRootNode::ready
ADDR_LOAD_CURRENT_LEVEL_END = 0x3a3edf
ADDR_SAVE_CURRENT_LEVEL = 0x4183b0
ADDR_SHOW_HIDE_LEVELS = 0x418820

BINDING_ADDR = 0x9c18f0
STUB_GSTRING_DROP = 0x2000f000
STUB_OBJ_DESTROY = 0x2000f008

LOCATION_SHOW_HIDE_UNWRAP = 0x955598


class PanicTrap(Exception):
    def __init__(self, kind, location=None):
        super().__init__(kind)
        self.kind = kind
        self.location = location


class Oracle(emu.Emu):
    def __init__(self, file_text=None, write_ok=True, missing_node=None):
        super().__init__()
        assert hashlib.sha256(self.data).hexdigest() == SHA256
        self.file_text = file_text  # Optional[str]: None means file does not exist
        self.write_ok = write_ok
        self.missing_node = missing_node

        self.opens = []            # list of [mode, ok]
        self.active_mode = None
        self.closes = 0
        self.writes = []           # list of str written to store_string
        self.visibility = []       # list of [node_name, visible_bool]
        self.show_hide_limits = [] # traced u32 argument passed to 0x418820

        self._next_gstring_id = 0x1000
        self._gstrings = {}
        self._next_node_ptr = 0x60000
        self._node_names = {}

        # Fake RcBox<RefCell<GraphwarCampaignControl>> (0x28 B); GraphwarCampaignControl
        # sits at +0x18 (16 B: root_node Gd<Node> ptr + instance_id).
        self.rc_cell = self.alloc(0x28)
        self.wr(self.rc_cell, bytes(0x28))
        self.ctrl = self.rc_cell + 0x18
        self.wq(self.ctrl, 0x1111)
        self.wq(self.ctrl + 8, 0x2222)

        # Mark Godot binding as live and install dummy destroy callbacks.
        self.wr(BINDING_ADDR + 0x14f0, b'\x01')
        self.wq(BINDING_ADDR + 0x11e0, STUB_GSTRING_DROP)
        self.wq(BINDING_ADDR + 0x418, STUB_OBJ_DESTROY)
        self.hook(STUB_GSTRING_DROP, lambda uc: None)
        self.hook(STUB_OBJ_DESTROY, lambda uc: None)

        # Rust allocator shims (std StrSearcher / Vec / u32::_fmt / RawVec run natively)
        self.hook(0x528060, self._rust_alloc)
        self.hook(0x528070, lambda uc: None)
        self.hook(0x528080, self._rust_realloc)
        self.hook(0x528090, self._rust_alloc_zeroed)
        self.hook(0x5280a0, lambda uc: None)

        # Godot engine / I/O boundary mocks
        self.hook(0x3eacf0, self._file_open)
        self.hook(0x8b46b0, self._file_get_as_text)
        self.hook(0x3ea720, self._file_store_string)
        self.hook(0x8b4f10, self._file_close)
        self.hook(0x89d700, self._gstring_display_fmt)
        self.hook(0x3ab390, self._get_node_by_name)
        self.hook(0x8ab200, self._canvas_set_visible)

        # RawGd RTTI checks and RefCounted::unreference
        for rtti in (0x4076e0, 0x407630, 0x4068f0, 0x405d20):
            self.hook(rtti, lambda uc: None)
        self.hook(0x88d750, lambda uc: 0)

        # Panic / error traps
        self.hook(0x925410, self._panic_option_unwrap)
        self.hook(0x925430, lambda uc: (_ for _ in ()).throw(PanicTrap('result_unwrap')))
        self.hook(0x8cf4b0, lambda uc: (_ for _ in ()).throw(PanicTrap('not_live')))
        self.hook(0x91dd8c, lambda uc: (_ for _ in ()).throw(PanicTrap('alloc_error')))
        self.hook(0x94b340, lambda uc: (_ for _ in ()).throw(PanicTrap('unwind')))

        self.trace(ADDR_SHOW_HIDE_LEVELS, lambda uc, _: self.show_hide_limits.append(uc.reg_read(UC_X86_REG_RSI) & 0xffffffff))

    def _rust_alloc(self, uc):
        return self.alloc(uc.reg_read(UC_X86_REG_RDI))

    def _rust_alloc_zeroed(self, uc):
        size = uc.reg_read(UC_X86_REG_RDI)
        p = self.alloc(size)
        self.wr(p, bytes(size))
        return p

    def _rust_realloc(self, uc):
        ptr = uc.reg_read(UC_X86_REG_RDI)
        old_size = uc.reg_read(UC_X86_REG_RSI)
        new_size = uc.reg_read(UC_X86_REG_RCX)
        p = self.alloc(new_size)
        if ptr and old_size:
            self.wr(p, self.rd(ptr, min(old_size, new_size)))
        return p

    def _panic_option_unwrap(self, uc):
        loc = uc.reg_read(UC_X86_REG_RDI)
        raise PanicTrap('option_unwrap', loc)

    def _alloc_rust_string(self, text: str):
        data = text.encode('utf-8')
        buf = self.alloc(max(1, len(data))) if data else 1
        if data:
            self.wr(buf, data)
        addr = self.alloc(24)
        self.wq(addr, len(data))
        self.wq(addr + 8, buf)
        self.wq(addr + 16, len(data))
        return addr, buf, len(data)

    def _file_open(self, uc):
        out, path_ptr, path_len, mode = (
            uc.reg_read(r) for r in (UC_X86_REG_RDI, UC_X86_REG_RSI, UC_X86_REG_RDX, UC_X86_REG_RCX)
        )
        assert self.rd(path_ptr, path_len) == b'user://campaign.save'
        assert mode in (1, 2), f'unexpected FileAccess mode {mode}'
        assert self.active_mode is None, 'overlapping FileAccess handles'
        ok = (self.file_text is not None) if mode == 1 else bool(self.write_ok)
        self.opens.append([mode, ok])
        if ok:
            self.active_mode = mode
            self.wq(out, 1)
            self.wq(out + 8, 0x3333)
            self.wq(out + 16, 0x4444)
        else:
            self.wq(out, 0)
            self.wq(out + 8, 0)
            self.wq(out + 16, 0)

    def _file_get_as_text(self, uc):
        assert self.active_mode == 1
        assert self.file_text is not None
        gid = self._next_gstring_id
        self._next_gstring_id += 1
        self._gstrings[gid] = self.file_text
        return gid

    def _gstring_display_fmt(self, uc):
        gstr_ptr = uc.reg_read(UC_X86_REG_RDI)
        fmt_ptr = uc.reg_read(UC_X86_REG_RSI)
        gid = self.rq(gstr_ptr)
        text = self._gstrings[gid]
        out_string = self.rq(fmt_ptr)
        data = text.encode('utf-8')
        if data:
            buf = self.alloc(len(data))
            self.wr(buf, data)
            self.wq(out_string, len(data))
            self.wq(out_string + 8, buf)
            self.wq(out_string + 16, len(data))
        else:
            self.wq(out_string, 0)
            self.wq(out_string + 8, 1)
            self.wq(out_string + 16, 0)
        return 0  # fmt::Result::Ok

    def _file_store_string(self, uc):
        assert self.active_mode == 2
        ptr = uc.reg_read(UC_X86_REG_RSI)
        length = uc.reg_read(UC_X86_REG_RDX)
        text = self.rd(ptr, length).decode('utf-8')
        self.writes.append(text)
        self.file_text = text

    def _file_close(self, uc):
        assert self.active_mode in (1, 2)
        self.active_mode = None
        self.closes += 1

    def _get_node_by_name(self, uc):
        out = uc.reg_read(UC_X86_REG_RDI)
        root_ptr = uc.reg_read(UC_X86_REG_RSI)
        root_id = uc.reg_read(UC_X86_REG_RDX)
        name_ptr = uc.reg_read(UC_X86_REG_RCX)
        name_len = uc.reg_read(UC_X86_REG_R8)
        assert (root_ptr, root_id) == (0x1111, 0x2222)
        name = self.rd(name_ptr, name_len).decode('utf-8')
        if name == self.missing_node:
            self.wq(out, 0)
            self.wq(out + 8, 0)
            self.wq(out + 16, 0)
            return
        nptr = self._next_node_ptr
        self._next_node_ptr += 16
        self._node_names[nptr] = name
        self.wq(out, 1)
        self.wq(out + 8, nptr)
        self.wq(out + 16, nptr + 1)

    def _canvas_set_visible(self, uc):
        gd_ptr = uc.reg_read(UC_X86_REG_RDI)
        visible = uc.reg_read(UC_X86_REG_RSI) & 0xff
        nptr = self.rq(gd_ptr)
        name = self._node_names[nptr]
        self.visibility.append([name, bool(visible)])

    def _run_void(self, addr, args):
        try:
            self.call(addr, args, max_steps=2000000)
        except UcError:
            if self.uc.reg_read(UC_X86_REG_RIP) != 0xdeadbeef:
                raise
        assert self.uc.reg_read(UC_X86_REG_RIP) == 0xdeadbeef, 'instruction budget exhausted'

    def _run_opt_u32(self, addr, args):
        self._run_void(addr, args)
        tag = self.uc.reg_read(UC_X86_REG_RAX) & 0xffffffff
        val = self.uc.reg_read(UC_X86_REG_RDX) & 0xffffffff
        assert tag in (0, 1), f'unexpected Option<u32> tag {tag}'
        return val if tag == 1 else None

    def call_get_level_as_int(self, text: str):
        _, buf, length = self._alloc_rust_string(text)
        return self._run_opt_u32(ADDR_GET_LEVEL_AS_INT, [buf, length])

    def call_get_current_level(self):
        return self._run_opt_u32(ADDR_GET_CURRENT_LEVEL, [])

    def call_load_current_level(self):
        # Executes the exact inlined GraphwarCampaignControl::load_current_level
        # sequence in GraphwarRootNode::ready (0x3a3ec5..0x3a3edf).
        self.uc.reg_write(UC_X86_REG_RBX, self.rc_cell)
        stop_trace = lambda uc, _: uc.emu_stop()
        self.traces.setdefault(ADDR_LOAD_CURRENT_LEVEL_END, []).append(stop_trace)
        try:
            try:
                self.call(ADDR_LOAD_CURRENT_LEVEL_START, [], max_steps=2000000)
            except UcError:
                if self.uc.reg_read(UC_X86_REG_RIP) != ADDR_LOAD_CURRENT_LEVEL_END:
                    raise
            assert self.uc.reg_read(UC_X86_REG_RIP) == ADDR_LOAD_CURRENT_LEVEL_END
        finally:
            self.traces[ADDR_LOAD_CURRENT_LEVEL_END].remove(stop_trace)

    def call_save_current_level(self, text: str):
        str_addr, _, _ = self._alloc_rust_string(text)
        self._run_void(ADDR_SAVE_CURRENT_LEVEL, [self.ctrl, str_addr])

    def call_show_hide_campaign_levels(self, max_visible: int):
        self._run_void(ADDR_SHOW_HIDE_LEVELS, [self.ctrl, max_visible & 0xffffffff])


def render():
    assert hashlib.sha256(SO.read_bytes()).hexdigest() == SHA256
    rows = []

    # 1. get_level_as_int (0x417ef0)
    parse_inputs = [
        'level_0', 'level_1', 'level_9', 'level_10', 'level_19', 'level_20', 'level_21',
        '0', '20', '_7', 'a_b_12', '__007', 'level_000', 'level__5',
        'level_+5', 'level_+0', 'level_+', 'level_-1', 'level_-0', 'level_++5',
        'level_20\n', 'level_20\r\n', 'level_20 ', ' level_20', 'level_ 20', 'level_0\x00',
        'level_99999999', 'level_100000000', 'level_4294967295', 'level_4294967296',
        'level_99999999999999999999',
        '', '_', 'level_', 'level_abc', 'level_1a', 'garbage', 'level_中文', '关卡_3',
    ]
    for text in parse_inputs:
        o = Oracle()
        got = o.call_get_level_as_int(text)
        rows.append(dict(op='get_level_as_int', input=text, result=got))

    # 2. get_current_level (0x418170)
    for file_text in (
        None, '', 'level_0', 'level_7', 'level_20', 'level_4294967295', 'level_+3',
        'level_20\n', 'level_5\r\n', 'garbage', 'level_', 'level_4294967296',
    ):
        o = Oracle(file_text=file_text)
        got = o.call_get_current_level()
        assert o.active_mode is None
        rows.append(dict(
            op='get_current_level',
            file_text=file_text,
            result=got,
            opens=o.opens,
            closes=o.closes,
        ))

    # 2b. load_current_level (inlined in GraphwarRootNode::ready 0x3a3ec5..0x3a3edf)
    for file_text in (
        None, '', 'level_0', 'level_5', 'level_19', 'level_20',
        'level_20\n', 'garbage', 'level_4294967295',
    ):
        o = Oracle(file_text=file_text)
        o.call_load_current_level()
        assert o.active_mode is None
        rows.append(dict(
            op='load_current_level',
            file_text=file_text,
            opens=o.opens,
            closes=o.closes,
            show_hide_limits=o.show_hide_limits,
            visibility=o.visibility,
        ))

    # 3. show_hide_campaign_levels (0x418820)
    for limit in (0, 1, 10, 19, 20, 21, 0xffffffff):
        o = Oracle()
        o.call_show_hide_campaign_levels(limit)
        rows.append(dict(
            op='show_hide_campaign_levels',
            limit=limit,
            visibility=o.visibility,
        ))

    # 3b. Missing node panic boundary verification (src/graphwar_campaign_control.rs:94)
    o = Oracle(missing_node='level_5')
    try:
        o.call_show_hide_campaign_levels(10)
        raise AssertionError('expected option_unwrap panic when level_5 is missing')
    except PanicTrap as exc:
        assert exc.kind == 'option_unwrap' and exc.location == LOCATION_SHOW_HIDE_UNWRAP
        rows.append(dict(
            op='show_hide_missing_node',
            limit=10,
            missing_node='level_5',
            panic=exc.kind,
            visibility_before_panic=o.visibility,
        ))

    # 4. save_current_level (0x4183b0)
    save_cases = [
        # Missing existing file
        (None, 'level_0', True),
        (None, 'level_0', False),
        (None, 'level_20', True),
        (None, 'garbage', True),
        (None, 'level_4294967295', True),
        # Valid existing file: level_5
        ('level_5', 'level_6', True),
        ('level_5', 'level_6', False),
        ('level_5', 'level_5', True),
        ('level_5', 'level_3', True),
        ('level_5', 'level_0', True),
        ('level_5', 'garbage', True),
        ('level_5', 'level_6\n', True),
        ('level_5', 'level_+8', True),
        ('level_5', 'level_20', True),
        # Max campaign level: level_20
        ('level_20', 'level_20', True),
        ('level_20', 'level_19', True),
        ('level_20', 'level_21', True),
        # Corrupt / trailing-newline existing file
        ('level_20\n', 'level_0', True),
        ('level_20\n', 'also_bad', True),
        ('', 'level_0', True),
        ('corrupt', 'level_0', True),
        ('corrupt', 'also_bad', True),
    ]
    for existing, new_text, write_ok in save_cases:
        o = Oracle(file_text=existing, write_ok=write_ok)
        o.call_save_current_level(new_text)
        assert o.active_mode is None
        rows.append(dict(
            op='save_current_level',
            existing=existing,
            new_text=new_text,
            write_ok=write_ok,
            opens=o.opens,
            closes=o.closes,
            writes=o.writes,
            final_file=o.file_text,
            show_hide_limits=o.show_hide_limits,
            visibility=o.visibility,
        ))

    # 5. Multi-step progression sequence on a single persistent mock file
    o = Oracle(file_text=None, write_ok=True)
    seq_ops = [
        ('get', None),
        ('save', 'level_0'),
        ('get', None),
        ('save', 'level_0'),
        ('save', 'level_3'),
        ('save', 'level_1'),
        ('save', 'level_20'),
        ('save', 'level_20'),
        ('get', None),
    ]
    steps = []
    for kind, arg in seq_ops:
        prev_opens = len(o.opens)
        prev_writes = len(o.writes)
        prev_limits = len(o.show_hide_limits)
        if kind == 'get':
            res = o.call_get_current_level()
        else:
            o.call_save_current_level(arg)
            res = None
        assert o.active_mode is None
        steps.append(dict(
            kind=kind,
            arg=arg,
            result=res,
            opens=o.opens[prev_opens:],
            writes=o.writes[prev_writes:],
            show_hide_limits=o.show_hide_limits[prev_limits:],
            file_text=o.file_text,
        ))
    rows.append(dict(op='sequence', steps=steps))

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
    print(f'original campaign_control: {len(result.splitlines())} scenarios; fixture ' + ('matches' if args.check else 'written'))

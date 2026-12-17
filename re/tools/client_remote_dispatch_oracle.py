#!/usr/bin/env python3
"""Original Linux x86-64 machine-code oracle for GraphwarRemoteEventHandler::handle_client_remote_event (0x3dee00)
and GraphwarRemoteEventHandler::is_leader (0x3e5910).

Executes the pinned Linux ELF 0x3dee00 and 0x3e5910 directly under Unicorn across:
- 16 direct is_leader(0x3e5910) cases (empty table, single player, multi-group 32-bucket hashbrown
  table, duplicate minimum connection_id, unsigned u32::MAX comparisons, key-vs-value discrimination);
- all 25 explicit C2S arms of handle_client_remote_event (0x3dee00) across leader/non-leader,
  owner/non-owner/unknown-player, banned/unbanned, version match/mismatch, Setup/non-Setup,
  SynchronizingResults/non-SynchronizingResults, sync_waiting retain compaction, 12-char UTF-8
  GameNameRequest truncation, multi-soldier graphics fanout, buffering=0/1 EventQueue paths,
  and stream write Ok/Err;
- all 49 diagnostic-default tags (including out-of-range tags 0, 71, 72, 73) plus 3 GameInfo niche
  encodings (raw tag without MSB -> normalized tag 62).

Only module lookup, out-of-line manager/stream callees, allocator/drop/panic, and diagnostic
print/time seams are intercepted. ALL jump-table dispatch, real 0x3e5910 is_leader scans, real
0x47dec0 SipHash + inlined hashbrown PlayerManager lookups, NewConnectionRequest "2.0" check &
21-byte rejection strings, ConnectionRemoved reason=None/caller_id forging defense, GameNameRequest
12-char UTF-8 boundary truncation, FunctionsCalculated inlined Vec::retain compaction & empty gate,
inlined Setup state guards, multi-soldier graphics loops, and EventQueue Vec/VecDeque (0x509760)
pushes execute original Linux machine code.
"""
import argparse
import hashlib
import json
import re
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent
SO = REPO_ROOT / '.reference/upstream/libgraphwarrust.so'
OUT = ROOT / 'fixtures/client_remote_dispatch_truth.jsonl'
SHA256 = '9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187'
BASE = 1 << 63
HANDLER = 0x3dee00
IS_LEADER = 0x3e5910
HASH_ONE = 0x47dec0

sys.path.insert(0, str(REPO_ROOT / '.reference/analysis-repo/analysis'))
import emu
emu.SO = str(SO)
from unicorn import UcError
from unicorn.x86_const import (
    UC_X86_REG_RAX, UC_X86_REG_RDI, UC_X86_REG_RSI, UC_X86_REG_RDX,
    UC_X86_REG_RCX, UC_X86_REG_R8, UC_X86_REG_R9, UC_X86_REG_RIP,
)

# 8 get_module_wk::<M> monomorphizations called by 0x3dee00 and 0x3e5910
X86_WK = {
    0x46c7c0: 'GraphwarGameStateManager',
    0x46d040: 'GraphwarTickHandler',
    0x46d260: 'GraphwarBanList',
    0x46d480: 'GraphwarGraphicsManager',
    0x46d8c0: 'GraphwarPlayerManager',
    0x46df20: 'GraphwarNameManager',
    0x46e360: 'GraphwarRankManager',
    0x46e580: 'GraphwarSoldierManager',
}

EXPLICIT_CLIENT_TAGS = [
    1, 4, 6, 8, 9, 11, 12, 16, 17, 18, 19, 20, 21, 22, 31, 32, 34, 38,
    50, 52, 54, 59, 66, 68, 70,
]

GAME_STATE_NAMES = [
    'Connecting', 'Setup', 'WaitingForFunctions', 'CalculatingResults',
    'SynchronizingResults', 'ExecutingResults', 'EndingGame', 'Disconnected',
]


def load_event_names(oracle):
    names = []
    for tag in range(74):
        slot = 0x961608 + tag * 16
        ptr = oracle.rq(slot)
        length = oracle.rq(slot + 8)
        assert 0 < length < 100
        names.append(oracle.rd(ptr, length).decode('ascii'))
    assert len(set(names)) == 74
    assert names[1] == 'TickRequest' and names[4] == 'NewConnectionRequest' and names[70] == 'ChatMessageRequest'
    return names


class ClientRemoteDispatchOracle(emu.Emu):
    def __init__(self):
        super().__init__()
        assert hashlib.sha256(self.data).hexdigest() == SHA256
        self.event_names = load_event_names(self)
        self.base_heap_ptr = self.heap_ptr
        self._install_hooks()

    def _call_raw(self, addr, args_regs, max_steps=200000):
        try:
            self.call(addr, args_regs, max_steps=max_steps)
        except UcError:
            if self.uc.reg_read(UC_X86_REG_RIP) != 0xdeadbeef:
                raise
        assert self.uc.reg_read(UC_X86_REG_RIP) == 0xdeadbeef, f'did not return cleanly from {addr:#x}'
        return self.uc.reg_read(UC_X86_REG_RAX)

    def _alloc_rc_box(self, size):
        p = self.alloc(size)
        self.wr(p, bytes(size))
        self.wq(p + 0x00, 10)  # strong_count (>1 so drop_slow never triggers)
        self.wq(p + 0x08, 1)   # weak_count
        self.wq(p + 0x10, 0)   # RefCell borrow = 0 (unused)
        return p

    def _populate_player_manager(self, pm_box, players, num_buckets=32):
        """Populate a real hashbrown HashMap<u32, u32> inside GraphwarPlayerManager using real 0x47dec0 SipHash."""
        assert num_buckets in (16, 32)
        mask = num_buckets - 1
        # Fixed deterministic RandomState keys at +0x50..+0x60
        self.wq(pm_box + 0x50, 0x0123456789abcdef)
        self.wq(pm_box + 0x58, 0xfedcba9876543210)
        if not players:
            self.wq(pm_box + 0x30, 0)
            self.wq(pm_box + 0x38, 0)
            self.wq(pm_box + 0x48, 0)
            return

        # Buckets (num_buckets * 8 bytes) lie immediately BEFORE 16-byte aligned ctrl
        buckets_bytes = num_buckets * 8
        raw = self.alloc(buckets_bytes + num_buckets + 32)
        # Ensure ctrl is 16-byte aligned (required by movdqa in 0x3e5910!)
        ctrl = (raw + buckets_bytes + 15) & ~15
        ctrl_arr = bytearray([0xff] * (num_buckets + 16))
        key_buf = self.alloc(16)

        for player_id, conn_id in players:
            self.wr(key_buf, struct.pack('<I', player_id))
            h = self._call_raw(HASH_ONE, [pm_box + 0x50, key_buf])
            h2 = (h >> 57) & 0x7f
            # Hashbrown quadratic group probing matching 0x3def99..0x3deffc
            group = h & mask
            stride = 0
            placed = False
            for _ in range(num_buckets):
                for offset in range(16):
                    slot = (group + offset) & mask
                    if ctrl_arr[slot] == 0xff:
                        ctrl_arr[slot] = h2
                        if slot < 16:
                            ctrl_arr[num_buckets + slot] = h2
                        bucket_addr = ctrl - (slot + 1) * 8
                        self.wr(bucket_addr, struct.pack('<II', player_id, conn_id))
                        placed = True
                        break
                if placed:
                    break
                stride += 16
                group = (group + stride) & mask
            assert placed, 'hashbrown table unexpectedly full'

        self.wr(ctrl, bytes(ctrl_arr))
        self.wq(pm_box + 0x30, ctrl)
        self.wq(pm_box + 0x38, mask)
        self.wq(pm_box + 0x48, len(players))

    def _reset_case(self, setup):
        self.heap_ptr = self.base_heap_ptr
        self.sizes.clear()
        self.setup = setup
        self.modules_queried = []
        self.calls = []
        self.stream_writes = []
        self.logs = []
        self.mgr_rc = {}

        # Allocate shared Rc<RefCell<GraphwarEventQueue>> (+0x58 bytes)
        self.eq_rc = self._alloc_rc_box(0x60)
        self.eq_slot_ptr = self.alloc(8)
        self.wq(self.eq_slot_ptr, self.eq_rc)
        # Initialize VecDeque (+0x18..+0x38) with cap=8, ptr=buf, head=0, len=0
        vd_buf = self.alloc(8 * 0x48)
        self.wr(vd_buf, bytes(8 * 0x48))
        self.wq(self.eq_rc + 0x18, 8)
        self.wq(self.eq_rc + 0x20, vd_buf)
        self.wq(self.eq_rc + 0x28, 0)
        self.wq(self.eq_rc + 0x30, 0)
        # Initialize secondary Vec (+0x38..+0x50) with cap=8, ptr=buf, len=0
        vec_buf = self.alloc(8 * 0x48)
        self.wr(vec_buf, bytes(8 * 0x48))
        self.wq(self.eq_rc + 0x38, 8)
        self.wq(self.eq_rc + 0x40, vec_buf)
        self.wq(self.eq_rc + 0x48, 0)
        # Buffering flag (+0x50): 0 = VecDeque path (0x509760), 1 = Vec path
        self.wr(self.eq_rc + 0x50, bytes([int(setup.get('queue_buffering', 0))]))

        # Allocate dummy stream_buffer pointer (rdx) and Weak container pointer (r8)
        self.stream_ptr = self.alloc(16)
        self.wr(self.stream_ptr, bytes(16))
        self.wk_ptr = self.alloc(16)
        self.wr(self.wk_ptr, bytes(16))

        # Pre-allocate all 8 manager Rc boxes
        for name in X86_WK.values():
            box = self._alloc_rc_box(0x160)
            self.wq(box + 0x20, self.eq_rc)
            self.wq(box + 0xf0, self.eq_rc)
            self.mgr_rc[name] = box

        # Configure GraphwarTickHandler (+0x58 = current_tick: u32)
        th = self.mgr_rc['GraphwarTickHandler']
        self.wr(th + 0x58, struct.pack('<I', int(setup.get('current_tick', 100))))

        # Configure GraphwarGameStateManager:
        # +0x78/+0x80/+0x88 = sync_waiting: Vec<u32> (data +0x60/+0x68/+0x70)
        # +0x138 = game_state: u8 (data +0x120)
        gsm = self.mgr_rc['GraphwarGameStateManager']
        sw = setup.get('sync_waiting', [])
        if sw:
            sbuf = self.alloc(len(sw) * 4)
            self.wr(sbuf, struct.pack(f'<{len(sw)}I', *sw))
            self.wq(gsm + 0x78, len(sw))
            self.wq(gsm + 0x80, sbuf)
            self.wq(gsm + 0x88, len(sw))
        else:
            self.wq(gsm + 0x78, 0)
            self.wq(gsm + 0x80, 4)
            self.wq(gsm + 0x88, 0)
        self.wr(gsm + 0x138, bytes([int(setup.get('game_state', 1))]))

        # Configure GraphwarPlayerManager real hashbrown table!
        pm = self.mgr_rc['GraphwarPlayerManager']
        players = setup.get('players', [])
        num_buckets = int(setup.get('player_buckets', 32))
        self._populate_player_manager(pm, players, num_buckets=num_buckets)

    def _write_rust_string(self, addr, s):
        raw = s.encode('utf-8')
        if raw:
            ptr = self.alloc(len(raw))
            self.wr(ptr, raw)
            self.wq(addr + 0, len(raw))  # cap
            self.wq(addr + 8, ptr)       # ptr
            self.wq(addr + 16, len(raw)) # len
        else:
            self.wq(addr + 0, 0)
            self.wq(addr + 8, 1)
            self.wq(addr + 16, 0)

    def _write_rust_option_string(self, addr, opt_s):
        if opt_s is None:
            self.wq(addr + 0, BASE)
            self.wq(addr + 8, 0)
            self.wq(addr + 16, 0)
        else:
            self._write_rust_string(addr, opt_s)

    def _read_rust_string(self, addr):
        ptr = self.rq(addr + 8)
        length = self.rq(addr + 16)
        return self.rd(ptr, length).decode('utf-8') if length else ''

    def _read_rust_option_string(self, addr):
        cap = self.rq(addr)
        if cap == BASE:
            return None
        return self._read_rust_string(addr)

    def _decode_raw_event(self, addr):
        raw_tag = self.rq(addr)
        tag = (raw_tag ^ BASE) if (raw_tag & BASE) else 62
        name = self.event_names[tag] if 0 <= tag < 74 else f'Unknown({tag})'
        payload = {}
        if tag == 2:  # TickReply
            payload['current_tick'] = struct.unpack('<I', self.rd(addr + 8, 4))[0]
        elif tag == 5:  # NewConnection
            payload['connection_id'] = struct.unpack('<I', self.rd(addr + 8, 4))[0]
        elif tag == 6:  # ConnectionRemoved
            payload['reason'] = self._read_rust_option_string(addr + 8)
            payload['connection_id'] = struct.unpack('<I', self.rd(addr + 0x20, 4))[0]
        elif tag == 10:  # BotAdded
            cid, pid, lvl = struct.unpack('<III', self.rd(addr + 8, 12))
            payload = dict(connection_id=cid, player_id=pid, level=lvl)
        elif tag == 71:  # ChatMessage
            msg = self._read_rust_string(addr + 8)
            eid = struct.unpack('<I', self.rd(addr + 0x20, 4))[0]
            payload = dict(entity_id=eid, message=msg)
        return dict(tag=tag, event=name, payload=payload)

    def _install_hooks(self):
        # Allocator / dealloc / clone / drop / unwind / panic
        self.hook(0x528060, lambda uc: self.alloc(uc.reg_read(UC_X86_REG_RDI)))
        self.hook(0x528070, lambda uc: None)  # __rust_dealloc
        self.hook(0x5280a0, lambda uc: None)  # __rust_no_alloc_shim_is_unstable_v2
        self.hook(0x3e6830, lambda uc: None)  # drop_in_place<GraphwarEvent>
        self.hook(0x3e6970, lambda uc: None)  # drop_in_place<NewConnectionRequestEvent>
        self.hook(0x3e6430, lambda uc: self.calls.append(dict(
            method='drop_in_place<io::Error>',
            args=dict(err_raw=self.rq(uc.reg_read(UC_X86_REG_RDI))),
        )))
        self.hook(0x94b340, lambda uc: (_ for _ in ()).throw(RuntimeError('unexpected unwind')))
        self.hook(0x9252f0, lambda uc: (_ for _ in ()).throw(RuntimeError('unexpected RefCell borrow_mut panic')))
        self.hook(0x925320, lambda uc: (_ for _ in ()).throw(RuntimeError('unexpected RefCell borrow panic')))
        self.hook(0x925410, lambda uc: (_ for _ in ()).throw(RuntimeError('unexpected Option::unwrap panic')))
        self.hook(0x925660, lambda uc: (_ for _ in ()).throw(RuntimeError('unexpected char_boundary panic')))
        self.hook(0x91dd8c, lambda uc: (_ for _ in ()).throw(RuntimeError('unexpected RawVec capacity overflow')))

        # String::clone (0x91e260): rdi=out_string_ptr, rsi=src_string_ptr
        def hook_string_clone(uc):
            out = uc.reg_read(UC_X86_REG_RDI)
            src = uc.reg_read(UC_X86_REG_RSI)
            self._write_rust_string(out, self._read_rust_string(src))
        self.hook(0x91e260, hook_string_clone)

        # Diagnostic Utc::now / format_inner / _print
        # chrono::DateTime<Utc> is 12 bytes (3 x u32); writing 16 bytes would clobber adjacent stack locals!
        def hook_utc_now(uc):
            out = uc.reg_read(UC_X86_REG_RDI)
            self.wr(out, bytes(12))
        self.hook(0x74b510, hook_utc_now)

        def hook_format_inner(uc):
            out = uc.reg_read(UC_X86_REG_RDI)
            fmt_pieces = uc.reg_read(UC_X86_REG_RSI)
            args_ptr = uc.reg_read(UC_X86_REG_RDX)
            prefix = self.rd(fmt_pieces, 64)
            if b"Client event handler can't handle event" in prefix:
                tag_ptr = self.rq(args_ptr)
                norm_tag = self.rq(tag_ptr)
                self._write_rust_string(out, f'default_unhandled:{norm_tag}')
            elif b'sent request with incorrect player id' in prefix:
                p0 = self.rq(args_ptr)
                p1 = self.rq(args_ptr + 0x10)
                a0 = struct.unpack('<I', self.rd(p0, 4))[0]
                a1 = struct.unpack('<I', self.rd(p1, 4))[0]
                self._write_rust_string(out, f'incorrect_player_id:{a0}:{a1}')
            elif b'sent request with incorrect id' in prefix:
                p0 = self.rq(args_ptr)
                p1 = self.rq(args_ptr + 0x10)
                a0 = struct.unpack('<I', self.rd(p0, 4))[0]
                a1 = struct.unpack('<I', self.rd(p1, 4))[0]
                self._write_rust_string(out, f'incorrect_id:{a0}:{a1}')
            else:
                raise RuntimeError(f'unexpected format_inner template {prefix!r}')
        self.hook(0x91ded0, hook_format_inner)

        def hook_print(uc):
            fmt = uc.reg_read(UC_X86_REG_RDI)
            args = uc.reg_read(UC_X86_REG_RSI)
            hdr = self.rd(fmt, 64)
            m = re.search(rb'graphwar_remote_event_handler\.rs:(\d+)', hdr)
            loc = f'line_{m.group(1).decode()}' if m else 'other'
            if loc == 'line_155':
                # NewConnectionRequest bad major_version prints only timestamp + file:line (no format_inner!)
                self.logs.append(dict(kind='incompatible_version_log', loc=loc))
            else:
                msg_ptr = self.rq(args + 0x10)
                msg = self._read_rust_string(msg_ptr)
                self.logs.append(dict(kind=msg, loc=loc))
        self.hook(0x906630, hook_print)

        # 8 get_module_wk::<M> hooks
        for va, name in X86_WK.items():
            def make_wk(mgr_name):
                def _h(uc):
                    self.modules_queried.append(mgr_name)
                    box = self.mgr_rc[mgr_name]
                    self.wq(box, self.rq(box) + 1)
                    return box
                return _h
            self.hook(va, make_wk(name))

        def rec(method, args):
            self.calls.append(dict(method=method, args=args))

        # 0x3d89e0 GraphwarStreamBuffer::write_event(stream_buf: rdi, event: rsi) -> Result<(), io::Error>
        # Ok(()) returns 0 in rax; Err(e) returns non-zero niche pointer in rax (dropped by 0x3e6430)
        def hook_stream_write(uc):
            assert uc.reg_read(UC_X86_REG_RDI) == self.stream_ptr
            ev_ptr = uc.reg_read(UC_X86_REG_RSI)
            decoded = self._decode_raw_event(ev_ptr)
            self.stream_writes.append(decoded)
            rec('GraphwarStreamBuffer::write_event', decoded)
            return int(self.setup.get('stream_write_err', 0))
        self.hook(0x3d89e0, hook_stream_write)

        # 0x44e820 GraphwarBanList::is_connection_banned(self: rdi, connection_id: esi) -> bool
        def hook_is_banned(uc):
            assert uc.reg_read(UC_X86_REG_RDI) == self.mgr_rc['GraphwarBanList'] + 0x18
            cid = uc.reg_read(UC_X86_REG_RSI) & 0xffffffff
            banned = bool(self.setup.get('is_banned', False))
            rec('GraphwarBanList::is_connection_banned', dict(connection_id=cid, returned=banned))
            return 1 if banned else 0
        self.hook(0x44e820, hook_is_banned)

        # 0x455660 GraphwarSoldierManager::get_soldiers_from_owner(out: rdi, self: rsi, owner_id: edx) -> Vec<u32>
        def hook_get_soldiers(uc):
            out = uc.reg_read(UC_X86_REG_RDI)
            assert uc.reg_read(UC_X86_REG_RSI) == self.mgr_rc['GraphwarSoldierManager'] + 0x18
            oid = uc.reg_read(UC_X86_REG_RDX) & 0xffffffff
            soldiers = list(self.setup.get('owned_soldiers', []))
            rec('GraphwarSoldierManager::get_soldiers_from_owner', dict(owner_id=oid, returned=soldiers))
            if soldiers:
                buf = self.alloc(len(soldiers) * 4)
                self.wr(buf, struct.pack(f'<{len(soldiers)}I', *soldiers))
                self.wq(out + 0, len(soldiers))
                self.wq(out + 8, buf)
                self.wq(out + 16, len(soldiers))
            else:
                self.wq(out + 0, 0)
                self.wq(out + 8, 4)
                self.wq(out + 16, 0)
        self.hook(0x455660, hook_get_soldiers)

        # 0x468a50/0x468b60/0x468c70 GraphwarGraphicsManager::set_{hat,face,skin}_graphics(self: rdi, id: esi, s_ptr: rdx)
        for va, mname in (
            (0x468a50, 'GraphwarGraphicsManager::set_hat_graphics'),
            (0x468b60, 'GraphwarGraphicsManager::set_face_graphics'),
            (0x468c70, 'GraphwarGraphicsManager::set_skin_graphics'),
        ):
            def make_gfx(mn):
                def _h(uc):
                    assert uc.reg_read(UC_X86_REG_RDI) == self.mgr_rc['GraphwarGraphicsManager'] + 0x18
                    rec(mn, dict(
                        entity_id=uc.reg_read(UC_X86_REG_RSI) & 0xffffffff,
                        graphics_str=self._read_rust_string(uc.reg_read(UC_X86_REG_RDX)),
                    ))
                return _h
            self.hook(va, make_gfx(mname))

        # 0x519350 GraphwarNameManager::set_name(self: rdi, entity_id: esi, name_ptr: rdx)
        def hook_set_name_mgr(uc):
            assert uc.reg_read(UC_X86_REG_RDI) == self.mgr_rc['GraphwarNameManager'] + 0x18
            rec('GraphwarNameManager::set_name', dict(
                entity_id=uc.reg_read(UC_X86_REG_RSI) & 0xffffffff,
                name=self._read_rust_string(uc.reg_read(UC_X86_REG_RDX)),
            ))
        self.hook(0x519350, hook_set_name_mgr)

        # 0x455090 GraphwarRankManager::set_rank(self: rdi, entity_id: esi, is_some: edx, rank: ecx)
        def hook_set_rank(uc):
            assert uc.reg_read(UC_X86_REG_RDI) == self.mgr_rc['GraphwarRankManager'] + 0x18
            is_some = (uc.reg_read(UC_X86_REG_RDX) & 0xffffffff) == 1
            rec('GraphwarRankManager::set_rank', dict(
                entity_id=uc.reg_read(UC_X86_REG_RSI) & 0xffffffff,
                rank=(uc.reg_read(UC_X86_REG_RCX) & 0xffffffff) if is_some else None,
            ))
        self.hook(0x455090, hook_set_rank)

        # 15 GraphwarGameStateManager callees
        def assert_gsm(uc):
            assert uc.reg_read(UC_X86_REG_RDI) == self.mgr_rc['GraphwarGameStateManager'] + 0x18

        # 0x4739c0 GSM::request_new_player(self: rdi, connection_id: esi) -> Option<u32> in (rax=0|1, rdx=pid)
        def hook_req_new_player(uc):
            assert_gsm(uc)
            cid = uc.reg_read(UC_X86_REG_RSI) & 0xffffffff
            pid = self.setup.get('new_player_id', None)
            rec('GraphwarGameStateManager::request_new_player', dict(connection_id=cid, returned=pid))
            if pid is None:
                uc.reg_write(UC_X86_REG_RDX, 0)
                return 0
            uc.reg_write(UC_X86_REG_RDX, int(pid))
            return 1
        self.hook(0x4739c0, hook_req_new_player)

        # 0x474a10 GSM::add_soldier_to_player(self: rdi, player_id: esi)
        self.hook(0x474a10, lambda uc: (assert_gsm(uc), rec('GraphwarGameStateManager::add_soldier_to_player', dict(
            player_id=uc.reg_read(UC_X86_REG_RSI) & 0xffffffff,
        )))[1])

        # 0x473e50 GSM::request_change_team(self: rdi, player_id: esi)
        self.hook(0x473e50, lambda uc: (assert_gsm(uc), rec('GraphwarGameStateManager::request_change_team', dict(
            player_id=uc.reg_read(UC_X86_REG_RSI) & 0xffffffff,
        )))[1])

        # 0x475590 GSM::request_remove_player(self: rdi, player_id: esi)
        self.hook(0x475590, lambda uc: (assert_gsm(uc), rec('GraphwarGameStateManager::request_remove_player', dict(
            player_id=uc.reg_read(UC_X86_REG_RSI) & 0xffffffff,
        )))[1])

        # 0x476830 GSM::remove_soldier_from_player(self: rdi, player_id: esi)
        self.hook(0x476830, lambda uc: (assert_gsm(uc), rec('GraphwarGameStateManager::remove_soldier_from_player', dict(
            player_id=uc.reg_read(UC_X86_REG_RSI) & 0xffffffff,
        )))[1])

        # 0x4764b0/0x477410/0x476730/0x4765f0 GSM::request_{axis,function,turn,time}_mode_change(self: rdi)
        for va, mname in (
            (0x4764b0, 'GraphwarGameStateManager::request_axis_mode_change'),
            (0x477410, 'GraphwarGameStateManager::request_function_mode_change'),
            (0x476730, 'GraphwarGameStateManager::request_turn_mode_change'),
            (0x4765f0, 'GraphwarGameStateManager::request_time_mode_change'),
        ):
            def make_mode(mn):
                return lambda uc: (assert_gsm(uc), rec(mn, {}))[1]
            self.hook(va, make_mode(mname))

        # 0x478010 GSM::set_name(self: rdi, name_ptr: rsi)
        def hook_gsm_set_name(uc):
            assert_gsm(uc)
            rec('GraphwarGameStateManager::set_name', dict(
                game_name=self._read_rust_string(uc.reg_read(UC_X86_REG_RSI)),
            ))
        self.hook(0x478010, hook_gsm_set_name)

        # 0x474490 GSM::setup_and_start_game(self: rdi)
        self.hook(0x474490, lambda uc: (assert_gsm(uc), rec('GraphwarGameStateManager::setup_and_start_game', {}))[1])

        # 0x4754c0 GSM::request_fire_function(self: rdi, player_id: esi)
        self.hook(0x4754c0, lambda uc: (assert_gsm(uc), rec('GraphwarGameStateManager::request_fire_function', dict(
            player_id=uc.reg_read(UC_X86_REG_RSI) & 0xffffffff,
        )))[1])

        # 0x475f50 GSM::request_update_function(self: rdi, player_id: esi, func_ptr: rdx, func_len: rcx)
        def hook_req_update_fn(uc):
            assert_gsm(uc)
            pid = uc.reg_read(UC_X86_REG_RSI) & 0xffffffff
            fp = uc.reg_read(UC_X86_REG_RDX)
            fl = uc.reg_read(UC_X86_REG_RCX)
            fn_s = self.rd(fp, fl).decode('utf-8') if fl else ''
            rec('GraphwarGameStateManager::request_update_function', dict(player_id=pid, function=fn_s))
        self.hook(0x475f50, hook_req_update_fn)

        # 0x472470 GSM::execute_results(self: rdi)
        self.hook(0x472470, lambda uc: (assert_gsm(uc), rec('GraphwarGameStateManager::execute_results', {}))[1])

        # 0x477fa0 GSM::set_lock(self: rdi, lock: sil)
        self.hook(0x477fa0, lambda uc: (assert_gsm(uc), rec('GraphwarGameStateManager::set_lock', dict(
            lock=bool(uc.reg_read(UC_X86_REG_RSI) & 1),
        )))[1])

    def _build_event_bytes(self, tag, payload, raw_tag_override=None):
        ev = self.alloc(0x48)
        self.wr(ev, bytes(0x48))
        self.wq(ev, raw_tag_override if raw_tag_override is not None else (BASE | tag))
        if tag == 1:  # TickRequest
            pass
        elif tag == 4:  # NewConnectionRequest
            self._write_rust_string(ev + 0x08, payload['major_version'])
            self._write_rust_string(ev + 0x20, payload['minor_version'])
        elif tag == 6:  # ConnectionRemoved
            self._write_rust_option_string(ev + 0x08, payload['reason'])
            self.wr(ev + 0x20, struct.pack('<I', payload['connection_id']))
        elif tag == 8:  # NewPlayerRequest
            self.wr(ev + 0x08, struct.pack('<I', payload['connection_id']))
        elif tag == 9:  # NewBotRequest
            self.wr(ev + 0x08, struct.pack('<II', payload['connection_id'], payload['level']))
        elif tag in (11, 12, 16, 17, 32):  # ChangeTeam / RemovePlayer / AddSoldier / RemoveSoldier / FunctionFire
            self.wr(ev + 0x08, struct.pack('<I', payload['player_id']))
        elif tag in (18, 19, 20, 21, 31, 38):  # empty body requests + FunctionsCalculated
            pass
        elif tag == 22:  # GameNameRequest
            self._write_rust_string(ev + 0x08, payload['game_name'])
        elif tag == 34:  # FunctionUpdateRequest
            self._write_rust_string(ev + 0x08, payload['function'])
            self.wr(ev + 0x20, struct.pack('<I', payload['player_id']))
        elif tag in (50, 52, 54):  # Skin/Face/HatGraphicsRequest
            self._write_rust_string(ev + 0x08, payload['graphics_str'])
            self.wr(ev + 0x20, struct.pack('<I', payload['entity_id']))
        elif tag == 59:  # NameRequest
            self._write_rust_string(ev + 0x08, payload['name'])
            self.wr(ev + 0x20, struct.pack('<I', payload['entity_id']))
        elif tag == 66:  # RankRequest
            rk = payload['rank']
            self.wr(ev + 0x08, struct.pack('<III', 0 if rk is None else 1, 0 if rk is None else rk, payload['entity_id']))
        elif tag == 68:  # LockRequest
            self.wr(ev + 0x08, bytes([int(payload['lock'])]))
        elif tag == 70:  # ChatMessageRequest
            self._write_rust_string(ev + 0x08, payload['message'])
            self.wr(ev + 0x20, struct.pack('<I', payload['entity_id']))
        return ev

    def run_is_leader_case(self, label, connection_id, players, num_buckets=32):
        self._reset_case(dict(players=players, player_buckets=num_buckets))
        rax = self._call_raw(IS_LEADER, [self.wk_ptr, connection_id])
        pm = self.mgr_rc['GraphwarPlayerManager']
        assert self.rq(pm + 0x10) == 0, f'PlayerManager borrow leaked on {label}'
        return dict(
            kind='is_leader',
            label=label,
            connection_id=connection_id,
            players=players,
            is_leader=bool(rax & 1),
        )

    def run_dispatch_case(self, label, connection_id, tag, payload, setup=None, raw_tag_override=None):
        setup = setup or {}
        self._reset_case(setup)
        ev_ptr = self._build_event_bytes(tag, payload, raw_tag_override=raw_tag_override)
        self._call_raw(HANDLER, [connection_id, ev_ptr, self.stream_ptr, self.eq_slot_ptr, self.wk_ptr])

        # Verify ALL RefCell borrows returned cleanly to 0!
        assert self.rq(self.eq_rc + 0x10) == 0, f'event_queue borrow leaked on {label}'
        for mname, box in self.mgr_rc.items():
            assert self.rq(box + 0x10) == 0, f'{mname} borrow leaked on {label}'

        # Collect directly pushed events from VecDeque (+0x30 len) and Vec (+0x48 len)
        direct_queue = []
        vd_len = self.rq(self.eq_rc + 0x30)
        vd_ptr = self.rq(self.eq_rc + 0x20)
        for i in range(vd_len):
            direct_queue.append(self._decode_raw_event(vd_ptr + i * 0x48))
        vec_len = self.rq(self.eq_rc + 0x48)
        vec_ptr = self.rq(self.eq_rc + 0x40)
        for i in range(vec_len):
            direct_queue.append(self._decode_raw_event(vec_ptr + i * 0x48))

        # Collect inlined GSM sync_waiting state for tag 38
        inline_writes = {}
        if tag == 38:
            gsm = self.mgr_rc['GraphwarGameStateManager']
            sw_len = self.rq(gsm + 0x88)
            sw_ptr = self.rq(gsm + 0x80)
            sw_after = list(struct.unpack(f'<{sw_len}I', self.rd(sw_ptr, sw_len * 4))) if sw_len else []
            inline_writes['gsm.sync_waiting'] = sw_after

        return dict(
            kind='handle_client_remote_event',
            label=label,
            connection_id=connection_id,
            tag=tag,
            event=self.event_names[tag],
            payload=payload,
            setup=setup,
            modules_queried=self.modules_queried,
            calls=self.calls,
            inline_writes=inline_writes,
            stream_writes=self.stream_writes,
            direct_queue=direct_queue,
            logs=self.logs,
        )


def build_cases(oracle):
    rows = []

    # ------------------------------------------------------------------
    # Part A: Direct 0x3e5910 is_leader machine-code cases (16 cases)
    # ------------------------------------------------------------------
    for cid in (0, 1, 7, 0xffffffff):
        rows.append(oracle.run_is_leader_case(f'is_leader_empty_conn_{cid}', cid, []))

    rows.append(oracle.run_is_leader_case('is_leader_single_hit', 50, [[10, 50]]))
    rows.append(oracle.run_is_leader_case('is_leader_single_miss_below', 49, [[10, 50]]))
    rows.append(oracle.run_is_leader_case('is_leader_single_miss_above', 51, [[10, 50]]))
    rows.append(oracle.run_is_leader_case('is_leader_single_miss_player_id', 10, [[10, 50]]))

    multi_players = [[233, 704], [11, 5], [7, 900], [99, 12], [5, 704]]
    rows.append(oracle.run_is_leader_case('is_leader_multi_min_hit', 5, multi_players, num_buckets=32))
    rows.append(oracle.run_is_leader_case('is_leader_multi_other_conn_miss', 12, multi_players, num_buckets=32))
    rows.append(oracle.run_is_leader_case('is_leader_multi_higher_conn_miss', 704, multi_players, num_buckets=32))
    rows.append(oracle.run_is_leader_case('is_leader_multi_player_id_trap', 11, multi_players, num_buckets=32))

    rows.append(oracle.run_is_leader_case('is_leader_dup_min_hit', 10, [[1, 10], [2, 10], [3, 20]]))
    rows.append(oracle.run_is_leader_case('is_leader_dup_min_other_miss', 20, [[1, 10], [2, 10], [3, 20]]))
    rows.append(oracle.run_is_leader_case('is_leader_u32_max_sole', 0xffffffff, [[1, 0xffffffff]]))
    rows.append(oracle.run_is_leader_case('is_leader_u32_max_vs_zero', 0xffffffff, [[1, 0xffffffff], [2, 0]]))

    # Standard 2-player roster: player 101 -> conn 10 (leader), player 102 -> conn 20 (non-leader)
    std_players = [[101, 10], [102, 20]]

    # ------------------------------------------------------------------
    # Part B: All 25 explicit C2S arms of 0x3dee00
    # ------------------------------------------------------------------
    # 1. Tag 1 TickRequest
    rows.append(oracle.run_dispatch_case('tick_request_zero', 10, 1, {}, setup=dict(current_tick=0)))
    rows.append(oracle.run_dispatch_case('tick_request_ok', 20, 1, {}, setup=dict(current_tick=12345)))
    rows.append(oracle.run_dispatch_case('tick_request_write_err_dropped', 20, 1, {}, setup=dict(current_tick=999, stream_write_err=0x2)))

    # 2. Tag 4 NewConnectionRequest
    for buf in (0, 1):
        rows.append(oracle.run_dispatch_case(
            f'new_conn_ok_buf{buf}', 42, 4,
            dict(major_version='2.0', minor_version='60'),
            setup=dict(is_banned=False, queue_buffering=buf),
        ))
    rows.append(oracle.run_dispatch_case(
        'new_conn_minor_ignored', 42, 4,
        dict(major_version='2.0', minor_version='anything_else'),
        setup=dict(is_banned=False),
    ))
    for buf in (0, 1):
        rows.append(oracle.run_dispatch_case(
            f'new_conn_banned_buf{buf}', 42, 4,
            dict(major_version='2.0', minor_version='60'),
            setup=dict(is_banned=True, queue_buffering=buf),
        ))
    for buf in (0, 1):
        rows.append(oracle.run_dispatch_case(
            f'new_conn_bad_ver_buf{buf}', 42, 4,
            dict(major_version='1.9', minor_version='60'),
            setup=dict(is_banned=True, queue_buffering=buf),
        ))
    for bad_ver in ('', '2.', '2.1', '2.0.1'):
        rows.append(oracle.run_dispatch_case(
            f'new_conn_bad_ver_{bad_ver or "empty"}', 42, 4,
            dict(major_version=bad_ver, minor_version='60'),
            setup=dict(is_banned=False),
        ))

    # 3. Tag 6 ConnectionRemoved (ignores payload connection_id & reason!)
    for buf in (0, 1):
        rows.append(oracle.run_dispatch_case(
            f'conn_removed_forged_buf{buf}', 42, 6,
            dict(connection_id=999, reason='forged reason'),
            setup=dict(queue_buffering=buf),
        ))
    rows.append(oracle.run_dispatch_case(
        'conn_removed_none_reason', 42, 6,
        dict(connection_id=42, reason=None),
    ))

    # 4. Tag 8 NewPlayerRequest
    rows.append(oracle.run_dispatch_case('new_player_wrong_id', 10, 8, dict(connection_id=99)))
    rows.append(oracle.run_dispatch_case(
        'new_player_rejected_none', 10, 8, dict(connection_id=10),
        setup=dict(game_state=1, new_player_id=None),
    ))
    rows.append(oracle.run_dispatch_case(
        'new_player_ok_setup', 10, 8, dict(connection_id=10),
        setup=dict(game_state=1, new_player_id=301),
    ))
    rows.append(oracle.run_dispatch_case(
        'new_player_ok_non_setup', 10, 8, dict(connection_id=10),
        setup=dict(game_state=2, new_player_id=301),
    ))

    # 5. Tag 9 NewBotRequest
    rows.append(oracle.run_dispatch_case(
        'new_bot_non_leader_same_id', 20, 9, dict(connection_id=20, level=3),
        setup=dict(players=std_players, game_state=1, new_player_id=302),
    ))
    rows.append(oracle.run_dispatch_case(
        'new_bot_non_leader_wrong_id_silent', 20, 9, dict(connection_id=99, level=3),
        setup=dict(players=std_players, game_state=1),
    ))
    rows.append(oracle.run_dispatch_case(
        'new_bot_leader_wrong_id', 10, 9, dict(connection_id=99, level=3),
        setup=dict(players=std_players, game_state=1),
    ))
    rows.append(oracle.run_dispatch_case(
        'new_bot_leader_rejected_none', 10, 9, dict(connection_id=10, level=5),
        setup=dict(players=std_players, game_state=1, new_player_id=None),
    ))
    for buf in (0, 1):
        rows.append(oracle.run_dispatch_case(
            f'new_bot_leader_ok_setup_buf{buf}', 10, 9, dict(connection_id=10, level=4),
            setup=dict(players=std_players, game_state=1, new_player_id=302, queue_buffering=buf),
        ))
    rows.append(oracle.run_dispatch_case(
        'new_bot_leader_ok_non_setup', 10, 9, dict(connection_id=10, level=2),
        setup=dict(players=std_players, game_state=2, new_player_id=302),
    ))

    # 6. Tag 11 ChangeTeamRequest
    rows.append(oracle.run_dispatch_case('change_team_leader', 10, 11, dict(player_id=102), setup=dict(players=std_players)))
    rows.append(oracle.run_dispatch_case('change_team_non_leader', 20, 11, dict(player_id=102), setup=dict(players=std_players)))
    rows.append(oracle.run_dispatch_case('change_team_empty_players', 10, 11, dict(player_id=102), setup=dict(players=[])))

    # 7. Tag 12 RemovePlayerRequest
    rows.append(oracle.run_dispatch_case('remove_player_leader', 10, 12, dict(player_id=102), setup=dict(players=std_players)))
    rows.append(oracle.run_dispatch_case('remove_player_non_leader', 20, 12, dict(player_id=102), setup=dict(players=std_players)))

    # 8. Tag 16 AddSoldierRequest (leader + Setup guard)
    rows.append(oracle.run_dispatch_case('add_soldier_non_leader_setup', 20, 16, dict(player_id=101), setup=dict(players=std_players, game_state=1)))
    rows.append(oracle.run_dispatch_case('add_soldier_leader_setup', 10, 16, dict(player_id=101), setup=dict(players=std_players, game_state=1)))
    rows.append(oracle.run_dispatch_case('add_soldier_leader_waiting', 10, 16, dict(player_id=101), setup=dict(players=std_players, game_state=2)))
    rows.append(oracle.run_dispatch_case('add_soldier_leader_connecting', 10, 16, dict(player_id=101), setup=dict(players=std_players, game_state=0)))

    # 9. Tag 17 RemoveSoldierRequest (leader + Setup guard)
    rows.append(oracle.run_dispatch_case('remove_soldier_non_leader_setup', 20, 17, dict(player_id=101), setup=dict(players=std_players, game_state=1)))
    rows.append(oracle.run_dispatch_case('remove_soldier_leader_setup', 10, 17, dict(player_id=101), setup=dict(players=std_players, game_state=1)))
    rows.append(oracle.run_dispatch_case('remove_soldier_leader_waiting', 10, 17, dict(player_id=101), setup=dict(players=std_players, game_state=2)))

    # 10-13. Tags 18/19/20/21 Mode change requests (leader gated)
    for tag, mlabel in ((18, 'axis'), (19, 'function'), (20, 'turn'), (21, 'time')):
        rows.append(oracle.run_dispatch_case(f'{mlabel}_mode_leader', 10, tag, {}, setup=dict(players=std_players)))
        rows.append(oracle.run_dispatch_case(f'{mlabel}_mode_non_leader', 20, tag, {}, setup=dict(players=std_players)))

    # 14. Tag 22 GameNameRequest (leader gated + 12-char UTF-8 truncation!)
    rows.append(oracle.run_dispatch_case('game_name_non_leader', 20, 22, dict(game_name='Ignored'), setup=dict(players=std_players)))
    for glabel, gname in (
        ('empty', ''),
        ('len1', 'A'),
        ('len11', '12345678901'),
        ('len12_exact', '123456789012'),
        ('len13_trunc', '1234567890123'),
        ('len21_trunc', 'Graphwar Arena Deluxe'),
        ('utf8_12_exact', 'éüñαβγ中文字🚀🎯✨'),
        ('utf8_14_trunc', 'éüñαβγ中文字🚀🎯✨XY'),
        ('emoji_13_trunc', '😀😀😀😀😀😀😀😀😀😀😀😀😀'),
    ):
        rows.append(oracle.run_dispatch_case(
            f'game_name_leader_{glabel}', 10, 22, dict(game_name=gname),
            setup=dict(players=std_players),
        ))

    # 15. Tag 31 GameStartRequest (leader + Setup guard)
    rows.append(oracle.run_dispatch_case('game_start_non_leader_setup', 20, 31, {}, setup=dict(players=std_players, game_state=1)))
    rows.append(oracle.run_dispatch_case('game_start_leader_setup', 10, 31, {}, setup=dict(players=std_players, game_state=1)))
    rows.append(oracle.run_dispatch_case('game_start_leader_waiting', 10, 31, {}, setup=dict(players=std_players, game_state=2)))
    rows.append(oracle.run_dispatch_case('game_start_leader_ending', 10, 31, {}, setup=dict(players=std_players, game_state=6)))

    # 16. Tag 32 FunctionFireRequest (player owner check)
    rows.append(oracle.run_dispatch_case('fn_fire_empty_table', 10, 32, dict(player_id=101), setup=dict(players=[])))
    rows.append(oracle.run_dispatch_case('fn_fire_unknown_player', 10, 32, dict(player_id=999), setup=dict(players=std_players)))
    rows.append(oracle.run_dispatch_case('fn_fire_wrong_owner', 10, 32, dict(player_id=102), setup=dict(players=std_players)))
    rows.append(oracle.run_dispatch_case('fn_fire_owner_ok_non_leader', 20, 32, dict(player_id=102), setup=dict(players=std_players)))

    # 17. Tag 34 FunctionUpdateRequest (player owner check)
    rows.append(oracle.run_dispatch_case('fn_update_unknown_player', 10, 34, dict(player_id=999, function='sin(x)'), setup=dict(players=std_players)))
    rows.append(oracle.run_dispatch_case('fn_update_wrong_owner', 10, 34, dict(player_id=102, function='sin(x)'), setup=dict(players=std_players)))
    rows.append(oracle.run_dispatch_case('fn_update_owner_ok', 20, 34, dict(player_id=102, function='cos(x) + 1'), setup=dict(players=std_players)))
    rows.append(oracle.run_dispatch_case('fn_update_owner_empty_fn', 20, 34, dict(player_id=102, function=''), setup=dict(players=std_players)))

    # 18. Tag 38 FunctionsCalculated (SynchronizingResults==4 guard + inlined retain + execute_results)
    for st in (0, 1, 2, 3, 5, 6, 7):
        rows.append(oracle.run_dispatch_case(
            f'fn_calc_wrong_state_{st}_{GAME_STATE_NAMES[st]}', 10, 38, {},
            setup=dict(game_state=st, sync_waiting=[10]),
        ))
    rows.append(oracle.run_dispatch_case(
        'fn_calc_sync_already_empty', 10, 38, {},
        setup=dict(game_state=4, sync_waiting=[]),
    ))
    rows.append(oracle.run_dispatch_case(
        'fn_calc_sync_not_present', 99, 38, {},
        setup=dict(game_state=4, sync_waiting=[10, 20]),
    ))
    rows.append(oracle.run_dispatch_case(
        'fn_calc_sync_partial_dedup', 10, 38, {},
        setup=dict(game_state=4, sync_waiting=[10, 20, 10, 30]),
    ))
    rows.append(oracle.run_dispatch_case(
        'fn_calc_sync_last_single', 42, 38, {},
        setup=dict(game_state=4, sync_waiting=[42]),
    ))
    rows.append(oracle.run_dispatch_case(
        'fn_calc_sync_last_dups', 10, 38, {},
        setup=dict(game_state=4, sync_waiting=[10, 10, 10]),
    ))
    rows.append(oracle.run_dispatch_case(
        'fn_calc_sync_odd_middle', 3, 38, {},
        setup=dict(game_state=4, sync_waiting=[1, 2, 3, 4, 5]),
    ))
    rows.append(oracle.run_dispatch_case(
        'fn_calc_sync_even_last', 4, 38, {},
        setup=dict(game_state=4, sync_waiting=[1, 2, 3, 4]),
    ))

    # 19-21. Tags 50/52/54 Skin/Face/HatGraphicsRequest (owner check + player + soldiers fanout)
    for tag, glabel, sample in (
        (50, 'skin', 'bot_2'),
        (52, 'face', 'asian'),
        (54, 'hat', 'wizard_hat'),
    ):
        rows.append(oracle.run_dispatch_case(
            f'{glabel}_gfx_unknown_player', 10, tag,
            dict(entity_id=999, graphics_str=sample),
            setup=dict(players=std_players, owned_soldiers=[301]),
        ))
        rows.append(oracle.run_dispatch_case(
            f'{glabel}_gfx_wrong_owner', 10, tag,
            dict(entity_id=102, graphics_str=sample),
            setup=dict(players=std_players, owned_soldiers=[301]),
        ))
        rows.append(oracle.run_dispatch_case(
            f'{glabel}_gfx_owner_0_soldiers', 20, tag,
            dict(entity_id=102, graphics_str=sample),
            setup=dict(players=std_players, owned_soldiers=[]),
        ))
        rows.append(oracle.run_dispatch_case(
            f'{glabel}_gfx_owner_3_soldiers', 20, tag,
            dict(entity_id=102, graphics_str=sample),
            setup=dict(players=std_players, owned_soldiers=[301, 302, 303]),
        ))

    # 22. Tag 59 NameRequest (owner check, NO truncation in handler!)
    rows.append(oracle.run_dispatch_case('name_req_unknown_player', 10, 59, dict(entity_id=999, name='Alice'), setup=dict(players=std_players)))
    rows.append(oracle.run_dispatch_case('name_req_wrong_owner', 10, 59, dict(entity_id=102, name='Alice'), setup=dict(players=std_players)))
    rows.append(oracle.run_dispatch_case('name_req_owner_ok_long', 20, 59, dict(entity_id=102, name='VeryLongPlayerName12345'), setup=dict(players=std_players)))

    # 23. Tag 66 RankRequest (owner check, None & Some)
    rows.append(oracle.run_dispatch_case('rank_req_unknown_player', 10, 66, dict(entity_id=999, rank=1500), setup=dict(players=std_players)))
    rows.append(oracle.run_dispatch_case('rank_req_wrong_owner', 10, 66, dict(entity_id=102, rank=1500), setup=dict(players=std_players)))
    rows.append(oracle.run_dispatch_case('rank_req_owner_none', 20, 66, dict(entity_id=102, rank=None), setup=dict(players=std_players)))
    rows.append(oracle.run_dispatch_case('rank_req_owner_some', 20, 66, dict(entity_id=102, rank=1650), setup=dict(players=std_players)))

    # 24. Tag 68 LockRequest (leader gated)
    rows.append(oracle.run_dispatch_case('lock_req_non_leader', 20, 68, dict(lock=True), setup=dict(players=std_players)))
    rows.append(oracle.run_dispatch_case('lock_req_leader_true', 10, 68, dict(lock=True), setup=dict(players=std_players)))
    rows.append(oracle.run_dispatch_case('lock_req_leader_false', 10, 68, dict(lock=False), setup=dict(players=std_players)))

    # 25. Tag 70 ChatMessageRequest (direct entity_id == connection_id check, NO PlayerManager lookup!)
    rows.append(oracle.run_dispatch_case('chat_req_wrong_id', 10, 70, dict(entity_id=20, message='hi'), setup=dict(players=std_players)))
    for buf in (0, 1):
        rows.append(oracle.run_dispatch_case(
            f'chat_req_ok_no_players_buf{buf}', 77, 70,
            dict(entity_id=77, message='hello -skip'),
            setup=dict(players=[], queue_buffering=buf),
        ))

    # ------------------------------------------------------------------
    # Part C: ALL 49 diagnostic-default tags + 3 GameInfo niche encodings
    # ------------------------------------------------------------------
    explicit_set = set(EXPLICIT_CLIENT_TAGS)
    assert len(explicit_set) == 25
    for tag in range(74):
        if tag not in explicit_set:
            rows.append(oracle.run_dispatch_case(
                f'default_tag_{tag}_{oracle.event_names[tag]}', 10, tag, {},
            ))
    for niche_raw in (0, 1, (1 << 63) - 1):
        rows.append(oracle.run_dispatch_case(
            f'default_niche_gameinfo_{niche_raw:#x}', 10, 62, {},
            raw_tag_override=niche_raw,
        ))

    return rows


def render():
    assert hashlib.sha256(SO.read_bytes()).hexdigest() == SHA256
    oracle = ClientRemoteDispatchOracle()
    rows = build_cases(oracle)
    return ''.join(json.dumps(r, ensure_ascii=False, sort_keys=True) + '\n' for r in rows), len(rows)


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--check', action='store_true')
    args = ap.parse_args()
    output, count = render()
    if args.check:
        assert OUT.read_text(encoding='utf-8') == output, 'client remote dispatch truth fixture stale; rerun without --check'
        print(f'OK: {count} machine-code cases match fixtures/client_remote_dispatch_truth.jsonl (read only)')
    else:
        OUT.write_text(output, encoding='utf-8')
        print(f'Wrote {count} machine-code cases to {OUT}')

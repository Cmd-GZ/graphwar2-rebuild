#!/usr/bin/env python3
"""Original Linux x86-64 machine-code oracle for GraphwarRemoteEventHandler::handle_server_remote_event (0x3e2830).

Executes the pinned Linux ELF 0x3e2830 directly under Unicorn across all 74 GraphwarEvent tags
(all 41 explicit arms with guard/branch matrices + all 33 diagnostic-default arms + 3 GameInfo
niche encodings). Only module lookup, out-of-line manager callees, HashMap::insert, allocator,
and diagnostic print/time seams are intercepted; all jump-table dispatch, payload decoding,
inlined guards (TickReply game_state check, LifeInfo hashbrown pending_deaths scan,
DestroyObstacle hashbrown queued_destructions scan, FunctionPoints Team1/Team2 Vec::retain
clipping via real 0x3cae50, BotAdded 6-tier difficulty table, EndOfTurnInfo TimerInf check,
FunctionFire inlined Vec::retain compaction, NewConnection->ConnectedToServer tag 5->7
remapping, and EventQueue Vec/VecDeque push via real 0x509760) execute original machine code.
"""
import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent
SO = REPO_ROOT / '.reference/upstream/libgraphwarrust.so'
OUT = ROOT / 'fixtures/remote_dispatch_truth.jsonl'
SHA256 = '9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187'
BASE = 1 << 63
HANDLER = 0x3e2830

sys.path.insert(0, str(REPO_ROOT / '.reference/analysis-repo/analysis'))
import emu
emu.SO = str(SO)
from unicorn import UcError
from unicorn.x86_const import (
    UC_X86_REG_RAX, UC_X86_REG_RDI, UC_X86_REG_RSI, UC_X86_REG_RDX,
    UC_X86_REG_RCX, UC_X86_REG_R8, UC_X86_REG_R9, UC_X86_REG_RIP,
)

# 20 get_module_wk::<M> monomorphizations (src/graphwar_module_container.rs)
X86_WK = {
    0x46d260: 'GraphwarBanList',
    0x46dd00: 'GraphwarColorManager',
    0x46c5a0: 'GraphwarComputerPlayerManager',
    0x46cc00: 'GraphwarEffectManager',
    0x46dae0: 'GraphwarEntityEffectManager',
    0x46e9c0: 'GraphwarFunctionManager',
    0x46c7c0: 'GraphwarGameStateManager',
    0x46d480: 'GraphwarGraphicsManager',
    0x46d6a0: 'GraphwarLifeManager',
    0x46e140: 'GraphwarModeManager',
    0x46df20: 'GraphwarNameManager',
    0x46ebe0: 'GraphwarObstacleManager',
    0x46c9e0: 'GraphwarPlanePosManager',
    0x46d8c0: 'GraphwarPlayerManager',
    0x46e360: 'GraphwarRankManager',
    0x46e580: 'GraphwarSoldierManager',
    0x46ee00: 'GraphwarTargetManager',
    0x46e7a0: 'GraphwarTeamManager',
    0x46d040: 'GraphwarTickHandler',
    0x46ce20: 'GraphwarTurnManager',
}

GAME_STATE_NAMES = [
    'Connecting', 'Setup', 'WaitingForFunctions', 'CalculatingResults',
    'SynchronizingResults', 'ExecutingResults', 'EndingGame', 'Disconnected',
]
TEAM_NAMES = ['Team1', 'Team2']
AXIS_MODE_NAMES = ['NoAxis', 'OnlyMain', 'EveryFive', 'EveryUnit']
FUNCTION_MODE_NAMES = ['NormalFunction', 'DiffEqFunction']
TURN_MODE_NAMES = ['SequentialTurns', 'SimultaneousTurns']
TIME_MODE_NAMES = ['Timer30s', 'Timer1m', 'Timer2m', 'Timer3m', 'Timer5m', 'TimerInf']
EFFECT_TYPE_NAMES = ['ExplosionEffect', 'DeathEffect', 'SparkEffect', 'AshEffect']


def load_event_names(oracle):
    # Read serde VARIANTS @0x961608 from already-relocated ELF memory
    names = []
    for tag in range(74):
        slot = 0x961608 + tag * 16
        ptr = oracle.rq(slot)
        length = oracle.rq(slot + 8)
        assert 0 < length < 100
        names.append(oracle.rd(ptr, length).decode('ascii'))
    assert len(set(names)) == 74
    assert names[2] == 'TickReply' and names[26] == 'PosInfo' and names[71] == 'ChatMessage'
    return names


class RemoteDispatchOracle(emu.Emu):
    def __init__(self):
        super().__init__()
        assert hashlib.sha256(self.data).hexdigest() == SHA256
        self.event_names = load_event_names(self)
        self.base_heap_ptr = self.heap_ptr
        self._install_hooks()

    def _reset_case(self, setup):
        self.heap_ptr = self.base_heap_ptr
        self.sizes.clear()
        self.setup = setup
        self.modules_queried = []
        self.calls = []
        self.emitted_events = []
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
        # Buffering flag (+0x50): 0 = VecDeque path, 1 = Vec path
        self.wr(self.eq_rc + 0x50, bytes([int(setup.get('queue_buffering', 0))]))

        # Allocate Weak container dummy pointer (passed as rdx)
        self.wk_ptr = self.alloc(16)
        self.wr(self.wk_ptr, bytes(16))

        # Pre-allocate all 20 manager Rc boxes with accurate internal layout offsets
        for name in X86_WK.values():
            box = self._alloc_rc_box(0x160)
            # EventQueue Rc pointer lives at +0x20 for standard managers and +0xf0 for GSM
            self.wq(box + 0x20, self.eq_rc)
            self.wq(box + 0xf0, self.eq_rc)
            self.mgr_rc[name] = box

        # Configure GraphwarGameStateManager mock state
        gsm = self.mgr_rc['GraphwarGameStateManager']
        # +0x18..+0x30 = game_name: String (empty)
        self.wq(gsm + 0x18, 0)
        self.wq(gsm + 0x20, 1)
        self.wq(gsm + 0x28, 0)
        # +0x60..+0x78 = pending_fire: Vec<u32>
        pf = setup.get('pending_fire', [])
        if pf:
            pbuf = self.alloc(len(pf) * 4)
            self.wr(pbuf, struct.pack(f'<{len(pf)}I', *pf))
            self.wq(gsm + 0x60, len(pf))
            self.wq(gsm + 0x68, pbuf)
            self.wq(gsm + 0x70, len(pf))
        else:
            self.wq(gsm + 0x60, 0)
            self.wq(gsm + 0x68, 4)
            self.wq(gsm + 0x70, 0)
        # +0xc0..+0xd8 = disconnection_reason: Option<String> (initial None niche = BASE)
        self.wq(gsm + 0xc0, BASE)
        self.wq(gsm + 0xc8, 0)
        self.wq(gsm + 0xd0, 0)
        # +0xe0..+0xe8 = turn_limit: Option<u32> (initial None = 0, 0)
        self.wr(gsm + 0xe0, struct.pack('<II', 0, 0))
        # +0x130 = turn_count: u32
        self.wr(gsm + 0x130, struct.pack('<I', 0))
        # +0x136 = lock: bool
        self.wr(gsm + 0x136, bytes([0]))
        # +0x138 = game_state: u8
        self.wr(gsm + 0x138, bytes([int(setup.get('game_state', 1))]))

        # Configure GraphwarTickHandler mock state (+0x58 = current_tick: u32)
        th = self.mgr_rc['GraphwarTickHandler']
        self.wr(th + 0x58, struct.pack('<I', int(setup.get('current_tick', 100))))

        # Configure GraphwarModeManager mock state (+0x30 time, +0x31 axis, +0x32 function)
        mm = self.mgr_rc['GraphwarModeManager']
        self.wr(mm + 0x30, bytes([
            int(setup.get('time_mode', 1)),
            int(setup.get('axis_mode', 3)),
            int(setup.get('function_mode', 0)),
        ]))

        # Configure GraphwarLifeManager pending_deaths hashbrown table (+0x30 ctrl, +0x48 items)
        lm = self.mgr_rc['GraphwarLifeManager']
        pd = setup.get('pending_deaths', [])
        if pd:
            # Build a real 16-slot hashbrown table with 1 bucket at slot 0 containing `pd`
            # Backwards buckets occupy 16*32 = 0x200 bytes immediately BEFORE ctrl!
            tbl = self.alloc(0x200 + 32)
            ctrl = tbl + 0x200
            self.wr(ctrl, bytes([0x05]) + bytes([0x80] * 31))
            vec_p = self.alloc(len(pd) * 4)
            self.wr(vec_p, struct.pack(f'<{len(pd)}I', *pd))
            # Bucket 0 sits at [ctrl - 0x20 .. ctrl]: key@ctrl-0x20, cap@ctrl-0x18, ptr@ctrl-0x10, len@ctrl-0x08
            self.wr(ctrl - 0x20, struct.pack('<I', 777))
            self.wq(ctrl - 0x18, len(pd))
            self.wq(ctrl - 0x10, vec_p)
            self.wq(ctrl - 0x08, len(pd))
            self.wq(lm + 0x30, ctrl)
            self.wq(lm + 0x48, 1)
        else:
            self.wq(lm + 0x30, 0)
            self.wq(lm + 0x48, 0)

        # Configure GraphwarObstacleManager queued_destructions hashbrown table (+0x38 ctrl, +0x50 items)
        om = self.mgr_rc['GraphwarObstacleManager']
        qd = setup.get('queued_destructions', [])
        if qd:
            tbl = self.alloc(0x200 + 32)
            ctrl = tbl + 0x200
            self.wr(ctrl, bytes([0x07]) + bytes([0x80] * 31))
            vec_p = self.alloc(len(qd) * 24)
            for idx, (x, y, r) in enumerate(qd):
                self.wr(vec_p + idx * 24, struct.pack('<ddd', x, y, r))
            self.wr(ctrl - 0x20, struct.pack('<I', 888))
            self.wq(ctrl - 0x18, len(qd))
            self.wq(ctrl - 0x10, vec_p)
            self.wq(ctrl - 0x08, len(qd))
            self.wq(om + 0x38, ctrl)
            self.wq(om + 0x50, 1)
        else:
            self.wq(om + 0x38, 0)
            self.wq(om + 0x50, 0)

    def _alloc_rc_box(self, size):
        p = self.alloc(size)
        self.wr(p, bytes(size))
        self.wq(p + 0x00, 10)  # strong_count (kept >1 so drop_slow never triggers)
        self.wq(p + 0x08, 1)   # weak_count
        self.wq(p + 0x10, 0)   # RefCell borrow = 0 (unused)
        return p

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
            self.wq(addr + 0, BASE)  # niche None in cap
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
        if tag in (5, 7, 14, 23, 25, 33, 58):
            payload['u32_0'] = struct.unpack('<I', self.rd(addr + 8, 4))[0]
        elif tag in (13, 15, 28, 36, 43):
            a, b = struct.unpack('<II', self.rd(addr + 8, 8))
            payload['u32_0'], payload['u32_1'] = a, b
        elif tag == 29:
            payload['game_name'] = self._read_rust_string(addr + 8)
        elif tag == 44:
            x, y, eid, st, et = struct.unpack('<ddIIB', self.rd(addr + 8, 25))
            payload = dict(pos_x=x, pos_y=y, effect_id=eid, start_tick=st, effect_type=et)
        elif tag in (45, 46, 48, 69):
            payload['u8_0'] = self.rd(addr + 8, 1)[0]
        elif tag == 56:
            eid, et = struct.unpack('<IB', self.rd(addr + 8, 5))
            payload = dict(entity_id=eid, effect_type=et)
        elif tag == 57:
            t, v = struct.unpack('<II', self.rd(addr + 8, 8))
            payload = dict(turn_limit=(v if t == 1 else None))
        elif tag == 61:
            eid, r, g, b = struct.unpack('<IBBB', self.rd(addr + 8, 7))
            payload = dict(entity_id=eid, r=r, g=g, b=b)
        elif tag == 71:
            msg = self._read_rust_string(addr + 8)
            eid = struct.unpack('<I', self.rd(addr + 0x20, 4))[0]
            payload = dict(entity_id=eid, message=msg)
        return dict(tag=tag, event=name, payload=payload)

    def _install_hooks(self):
        # Allocator / dealloc / clone / drop / unwind / panic
        self.hook(0x528060, lambda uc: self.alloc(uc.reg_read(UC_X86_REG_RDI)))
        self.hook(0x528070, lambda uc: None)  # __rust_dealloc
        self.hook(0x5280a0, lambda uc: None)
        self.hook(0x3e6830, lambda uc: None)  # drop_in_place<GraphwarEvent>
        self.hook(0x94b340, lambda uc: (_ for _ in ()).throw(RuntimeError('unexpected unwind')))
        self.hook(0x9252f0, lambda uc: (_ for _ in ()).throw(RuntimeError('unexpected RefCell borrow_mut panic')))
        self.hook(0x925320, lambda uc: (_ for _ in ()).throw(RuntimeError('unexpected RefCell borrow panic')))
        self.hook(0x925410, lambda uc: (_ for _ in ()).throw(RuntimeError('unexpected Option::unwrap panic')))

        # String::clone (0x91e260): rdi=out_string_ptr, rsi=src_string_ptr
        def hook_string_clone(uc):
            out = uc.reg_read(UC_X86_REG_RDI)
            src = uc.reg_read(UC_X86_REG_RSI)
            self._write_rust_string(out, self._read_rust_string(src))
        self.hook(0x91e260, hook_string_clone)

        # Diagnostic Utc::now / format_inner / _print
        def hook_utc_now(uc):
            out = uc.reg_read(UC_X86_REG_RDI)
            self.wr(out, bytes(16))
        self.hook(0x74b510, hook_utc_now)

        def hook_format_inner(uc):
            out = uc.reg_read(UC_X86_REG_RDI)
            fmt_pieces = uc.reg_read(UC_X86_REG_RSI)
            # Capture the exact template prefix byte/string so we distinguish ConnectionRemoved vs Default
            prefix = self.rd(fmt_pieces, 48)
            if b"Server event handler can't handle event" in prefix:
                self._write_rust_string(out, 'default_unhandled')
            else:
                self._write_rust_string(out, 'connection_removed_log')
        self.hook(0x91ded0, hook_format_inner)

        def hook_print(uc):
            fmt = uc.reg_read(UC_X86_REG_RDI)
            args = uc.reg_read(UC_X86_REG_RSI)
            # args+0x10 points to the formatted String from format_inner
            msg_ptr = self.rq(args + 0x10)
            msg = self._read_rust_string(msg_ptr)
            hdr = self.rd(fmt, 64)
            loc = 'line_465' if b':465' in hdr else ('line_129' if b':129' in hdr else 'other')
            self.logs.append(dict(kind=msg, loc=loc))
        self.hook(0x906630, hook_print)

        # 20 get_module_wk::<M> hooks
        for va, name in X86_WK.items():
            def make_wk(mgr_name):
                def _h(uc):
                    self.modules_queried.append(mgr_name)
                    box = self.mgr_rc[mgr_name]
                    # Increment strong_count like Rc::clone so caller's dec won't hit 0
                    self.wq(box, self.rq(box) + 1)
                    return box
                return _h
            self.hook(va, make_wk(name))

        # GraphwarEventQueue::add_event (0x3d3530 via GOT 0x9bac80)
        def hook_add_event(uc):
            ev_ptr = uc.reg_read(UC_X86_REG_RSI)
            self.emitted_events.append(self._decode_raw_event(ev_ptr))
        self.hook(0x3d3530, hook_add_event)

        # Out-of-line manager method hooks (record exact ABI arguments!)
        def rec(method, args):
            self.calls.append(dict(method=method, args=args))

        # 0x3c17d0 GraphwarTeamManager::add_to_team(self, entity_id: u32, team: u8)
        self.hook(0x3c17d0, lambda uc: rec('GraphwarTeamManager::add_to_team', dict(
            entity_id=uc.reg_read(UC_X86_REG_RSI) & 0xffffffff,
            team=uc.reg_read(UC_X86_REG_RDX) & 0xff,
        )))
        # 0x3c1980 GraphwarTeamManager::remove_from_team(self, entity_id: u32)
        self.hook(0x3c1980, lambda uc: rec('GraphwarTeamManager::remove_from_team', dict(
            entity_id=uc.reg_read(UC_X86_REG_RSI) & 0xffffffff,
        )))
        # 0x3c2120 GraphwarTeamManager::get_team(self, entity_id: u32) -> u8 (0=Team1, 1=Team2, 2=None)
        def hook_get_team(uc):
            eid = uc.reg_read(UC_X86_REG_RSI) & 0xffffffff
            ret = int(self.setup.get('get_team_return', 0))
            rec('GraphwarTeamManager::get_team', dict(entity_id=eid, returned=ret))
            return ret
        self.hook(0x3c2120, hook_get_team)

        # 0x3c64c0 GraphwarPlanePosManager::set_position (x86_64: PosDef via pointer)
        def hook_set_position(uc):
            eid = uc.reg_read(UC_X86_REG_RSI) & 0xffffffff
            p = uc.reg_read(UC_X86_REG_RDX)
            x, y, r = struct.unpack('<ddd', self.rd(p, 24))
            rec('GraphwarPlanePosManager::set_position', dict(entity_id=eid, pos_x=x, pos_y=y, radius=r))
        self.hook(0x3c64c0, hook_set_position)

        # 0x3f17a0 GraphwarObstacleManager::add_obstacle(self, pos: &(f64,f64), radius: xmm0)
        def hook_add_obstacle(uc):
            p = uc.reg_read(UC_X86_REG_RSI)
            x, y = struct.unpack('<dd', self.rd(p, 16))
            r = self.xmm_get(0)
            rec('GraphwarObstacleManager::add_obstacle', dict(pos_x=x, pos_y=y, radius=r))
        self.hook(0x3f17a0, hook_add_obstacle)

        # 0x3f19a0 GraphwarObstacleManager::clear_obstacles(self)
        self.hook(0x3f19a0, lambda uc: rec('GraphwarObstacleManager::clear_obstacles', {}))

        # 0x3f1b30 GraphwarObstacleManager::destroy_obstacle(self, pos: &(f64,f64), radius: xmm0)
        def hook_destroy_obstacle(uc):
            p = uc.reg_read(UC_X86_REG_RSI)
            x, y = struct.unpack('<dd', self.rd(p, 16))
            r = self.xmm_get(0)
            rec('GraphwarObstacleManager::destroy_obstacle', dict(pos_x=x, pos_y=y, radius=r))
        self.hook(0x3f1b30, hook_destroy_obstacle)

        # 0x3f20f0 GraphwarObstacleManager::queue_destroy_obstacle(self, pos: &(f64,f64), radius: xmm0, tick: edx)
        def hook_queue_destroy(uc):
            p = uc.reg_read(UC_X86_REG_RSI)
            x, y = struct.unpack('<dd', self.rd(p, 16))
            r = self.xmm_get(0)
            tick = uc.reg_read(UC_X86_REG_RDX) & 0xffffffff
            rec('GraphwarObstacleManager::queue_destroy_obstacle', dict(pos_x=x, pos_y=y, radius=r, tick=tick))
        self.hook(0x3f20f0, hook_queue_destroy)

        # 0x453de0 GraphwarLifeManager::set_queued_death(self, entity_id: esi, tick: edx)
        self.hook(0x453de0, lambda uc: rec('GraphwarLifeManager::set_queued_death', dict(
            entity_id=uc.reg_read(UC_X86_REG_RSI) & 0xffffffff,
            tick=uc.reg_read(UC_X86_REG_RDX) & 0xffffffff,
        )))

        # 0x454b40 GraphwarLifeManager::set_alive(self, entity_id: esi, alive: dl, has_death_tick: ecx, death_tick: r8d)
        self.hook(0x454b40, lambda uc: rec('GraphwarLifeManager::set_alive', dict(
            entity_id=uc.reg_read(UC_X86_REG_RSI) & 0xffffffff,
            alive=bool(uc.reg_read(UC_X86_REG_RDX) & 1),
            death_tick=(uc.reg_read(UC_X86_REG_R8) & 0xffffffff) if (uc.reg_read(UC_X86_REG_RCX) & 1) else None,
        )))

        # 0x455090 GraphwarRankManager::set_rank(self, entity_id: esi, op: edx, rank: ecx)
        self.hook(0x455090, lambda uc: rec('GraphwarRankManager::set_rank', dict(
            entity_id=uc.reg_read(UC_X86_REG_RSI) & 0xffffffff,
            rank=(uc.reg_read(UC_X86_REG_RCX) & 0xffffffff) if (uc.reg_read(UC_X86_REG_RDX) & 0xffffffff) == 1 else None,
        )))

        # 0x455b60 GraphwarFunctionManager::get_function(out: rdi, self: rsi, owner_id: edx) -> Option<Vec<Token>>
        def hook_get_function(uc):
            out = uc.reg_read(UC_X86_REG_RDI)
            oid = uc.reg_read(UC_X86_REG_RDX) & 0xffffffff
            has_fn = bool(self.setup.get('has_function', True))
            rec('GraphwarFunctionManager::get_function', dict(owner_id=oid, returned_some=has_fn))
            if has_fn:
                buf = self.alloc(16)
                self.wr(buf, bytes(16))
                self.wq(out + 0, 1)    # cap=1 (non-niche => Some)
                self.wq(out + 8, buf)  # ptr
                self.wq(out + 16, 1)   # len=1
            else:
                self.wq(out + 0, BASE) # niche None
                self.wq(out + 8, 0)
                self.wq(out + 16, 0)
        self.hook(0x455b60, hook_get_function)

        # 0x455e30 GraphwarFunctionManager::set_function(self: rdi, owner_id: esi, fn_ptr: rdx, fn_len: rcx, corr_ptr: r8, corr_len: r9)
        def hook_set_function(uc):
            oid = uc.reg_read(UC_X86_REG_RSI) & 0xffffffff
            fp, fl = uc.reg_read(UC_X86_REG_RDX), uc.reg_read(UC_X86_REG_RCX)
            cp, cl = uc.reg_read(UC_X86_REG_R8), uc.reg_read(UC_X86_REG_R9)
            fn_s = self.rd(fp, fl).decode('utf-8') if fl else ''
            corr_s = (self.rd(cp, cl).decode('utf-8') if cl else '') if cp != 0 else None
            rec('GraphwarFunctionManager::set_function', dict(owner_id=oid, function=fn_s, corrected_function=corr_s))
        self.hook(0x455e30, hook_set_function)

        # 0x3c2530 GraphwarShotCalculator::calculate_function(out: rdi, fn_ptr: rsi, team_flip: edx, fn_mode: ecx, start_x: xmm0, start_y: xmm1, step: xmm2)
        def hook_calc_fn(uc):
            out = uc.reg_read(UC_X86_REG_RDI)
            team = uc.reg_read(UC_X86_REG_RDX) & 0xff
            fmode = uc.reg_read(UC_X86_REG_RCX) & 0xff
            sx, sy, step = self.xmm_get(0), self.xmm_get(1), self.xmm_get(2)
            rec('GraphwarShotCalculator::calculate_function', dict(
                team=team, function_mode=fmode, start_x=sx, start_y=sy, step=step,
            ))
            # Return synthetic trajectory points so REAL 0x3cae50 Vec::retain runs on them!
            pts = self.setup.get('calc_points', [(-10.0, 0.0), (-5.0, 1.0), (0.0, 2.0), (5.0, 3.0), (10.0, 4.0)])
            buf = self.alloc(max(1, len(pts)) * 16)
            for idx, (px, py) in enumerate(pts):
                self.wr(buf + idx * 16, struct.pack('<dd', px, py))
            self.wq(out + 0, len(pts))
            self.wq(out + 8, buf)
            self.wq(out + 16, len(pts))
        self.hook(0x3c2530, hook_calc_fn)

        # 0x456810 GraphwarFunctionManager::set_function_points(self: rdi, owner_id: esi, vec_ptr: rdx)
        def hook_set_fn_points(uc):
            oid = uc.reg_read(UC_X86_REG_RSI) & 0xffffffff
            vp = uc.reg_read(UC_X86_REG_RDX)
            ptr, length = self.rq(vp + 8), self.rq(vp + 16)
            pts = [list(struct.unpack('<dd', self.rd(ptr + i * 16, 16))) for i in range(length)]
            rec('GraphwarFunctionManager::set_function_points', dict(owner_id=oid, points=pts))
        self.hook(0x456810, hook_set_fn_points)

        # 0x456b80 GraphwarFunctionManager::set_function_active_tick(self: rdi, owner_id: esi, is_some: edx, tick: ecx)
        self.hook(0x456b80, lambda uc: rec('GraphwarFunctionManager::set_function_active_tick', dict(
            owner_id=uc.reg_read(UC_X86_REG_RSI) & 0xffffffff,
            active_tick=(uc.reg_read(UC_X86_REG_RCX) & 0xffffffff) if (uc.reg_read(UC_X86_REG_RDX) & 0xffffffff) == 1 else None,
        )))

        # 0x462d20 GraphwarTurnManager::set_turn_mode(self, mode: sil)
        self.hook(0x462d20, lambda uc: rec('GraphwarTurnManager::set_turn_mode', dict(
            turn_mode=uc.reg_read(UC_X86_REG_RSI) & 0xff,
        )))
        # 0x463170 GraphwarTurnManager::set_end_of_turn_tick(self, timer_on: esi, tick: edx)
        self.hook(0x463170, lambda uc: rec('GraphwarTurnManager::set_end_of_turn_tick', dict(
            timer_on=uc.reg_read(UC_X86_REG_RSI) & 0xffffffff,
            tick=uc.reg_read(UC_X86_REG_RDX) & 0xffffffff,
        )))
        # 0x4638f0 GraphwarTurnManager::set_turn(self, player_id: esi, soldier_id: edx)
        self.hook(0x4638f0, lambda uc: rec('GraphwarTurnManager::set_turn', dict(
            player_id=uc.reg_read(UC_X86_REG_RSI) & 0xffffffff,
            soldier_id=uc.reg_read(UC_X86_REG_RDX) & 0xffffffff,
        )))

        # 0x468a50/0x468b60/0x468c70 GraphwarGraphicsManager::set_{hat,face,skin}_graphics(self, id: esi, s_ptr: rdx)
        for va, mname in (
            (0x468a50, 'GraphwarGraphicsManager::set_hat_graphics'),
            (0x468b60, 'GraphwarGraphicsManager::set_face_graphics'),
            (0x468c70, 'GraphwarGraphicsManager::set_skin_graphics'),
        ):
            def make_gfx(mn):
                return lambda uc: rec(mn, dict(
                    entity_id=uc.reg_read(UC_X86_REG_RSI) & 0xffffffff,
                    graphics_str=self._read_rust_string(uc.reg_read(UC_X86_REG_RDX)),
                ))
            self.hook(va, make_gfx(mname))

        # 0x4780c0 GraphwarGameStateManager::set_state(self, state: sil)
        self.hook(0x4780c0, lambda uc: rec('GraphwarGameStateManager::set_state', dict(
            game_state=uc.reg_read(UC_X86_REG_RSI) & 0xff,
        )))
        # 0x478fc0 GraphwarComputerPlayerManager::add_computer_player(self, player_id: esi, level: edx, elite: ecx, per_slot: r8d, limit: r9d)
        self.hook(0x478fc0, lambda uc: rec('GraphwarComputerPlayerManager::add_computer_player', dict(
            player_id=uc.reg_read(UC_X86_REG_RSI) & 0xffffffff,
            level=uc.reg_read(UC_X86_REG_RDX) & 0xffffffff,
            elite_count=uc.reg_read(UC_X86_REG_RCX) & 0xffffffff,
            per_slot_individuals=uc.reg_read(UC_X86_REG_R8) & 0xffffffff,
            limit=uc.reg_read(UC_X86_REG_R9) & 0xffffffff,
        )))
        # 0x519350 GraphwarNameManager::set_name(self, entity_id: esi, name_ptr: rdx)
        self.hook(0x519350, lambda uc: rec('GraphwarNameManager::set_name', dict(
            entity_id=uc.reg_read(UC_X86_REG_RSI) & 0xffffffff,
            name=self._read_rust_string(uc.reg_read(UC_X86_REG_RDX)),
        )))

        # Inlined HashMap::insert helpers called by inlined setters inside 0x3e2830:
        # 0x442330 HashMap<u32, u32>::insert (PlayerInfo / SoldierInfo)
        def hook_hm_u32_u32(uc):
            m = uc.reg_read(UC_X86_REG_RDI)
            k = uc.reg_read(UC_X86_REG_RSI) & 0xffffffff
            v = uc.reg_read(UC_X86_REG_RDX) & 0xffffffff
            if m == self.mgr_rc['GraphwarPlayerManager'] + 0x30:
                rec('GraphwarPlayerManager::add_player[inlined]', dict(player_id=k, connection_id=v))
            elif m == self.mgr_rc['GraphwarSoldierManager'] + 0x30:
                rec('GraphwarSoldierManager::add_soldier[inlined]', dict(soldier_id=k, player_id=v))
            else:
                raise RuntimeError(f'unexpected map ptr {m:#x} in 0x442330')
            return 0
        self.hook(0x442330, hook_hm_u32_u32)

        # 0x43e390 HashSet<u32>::insert (TargetInfo)
        def hook_hs_u32(uc):
            assert uc.reg_read(UC_X86_REG_RDI) == self.mgr_rc['GraphwarTargetManager'] + 0x30
            rec('GraphwarTargetManager::add_target[inlined]', dict(
                target_id=uc.reg_read(UC_X86_REG_RSI) & 0xffffffff,
            ))
            return 1
        self.hook(0x43e390, hook_hs_u32)

        # 0x441e30 HashMap<u32, EffectType>::insert (EntityEffectInfo)
        def hook_hm_u32_u8(uc):
            assert uc.reg_read(UC_X86_REG_RDI) == self.mgr_rc['GraphwarEntityEffectManager'] + 0x30
            rec('GraphwarEntityEffectManager::set_entity_effect[inlined]', dict(
                entity_id=uc.reg_read(UC_X86_REG_RSI) & 0xffffffff,
                effect_type=uc.reg_read(UC_X86_REG_RDX) & 0xff,
            ))
            return 0
        self.hook(0x441e30, hook_hm_u32_u8)

        # 0x441fd0 HashMap<u32, EffectState>::insert (EffectInfo)
        def hook_hm_effect(uc):
            assert uc.reg_read(UC_X86_REG_RSI) == self.mgr_rc['GraphwarEffectManager'] + 0x30
            eid = uc.reg_read(UC_X86_REG_RDX) & 0xffffffff
            vp = uc.reg_read(UC_X86_REG_RCX)
            x, y, st, et = struct.unpack('<ddIB', self.rd(vp, 21))
            rec('GraphwarEffectManager::add_effect[inlined]', dict(
                effect_id=eid, pos_x=x, pos_y=y, start_tick=st, effect_type=et,
            ))
        self.hook(0x441fd0, hook_hm_effect)

        # 0x43e770 HashMap<u32, GraphwarColor>::insert (ColorInfo)
        def hook_hm_color(uc):
            assert uc.reg_read(UC_X86_REG_RDI) == self.mgr_rc['GraphwarColorManager'] + 0x30
            eid = uc.reg_read(UC_X86_REG_RSI) & 0xffffffff
            c = uc.reg_read(UC_X86_REG_RDX) & 0xffffff
            rec('GraphwarColorManager::set_color[inlined]', dict(
                entity_id=eid, r=c & 0xff, g=(c >> 8) & 0xff, b=(c >> 16) & 0xff,
            ))
            return 0
        self.hook(0x43e770, hook_hm_color)

    def _build_event_bytes(self, tag, payload, raw_tag_override=None):
        ev = self.alloc(0x48)
        self.wr(ev, bytes(0x48))
        self.wq(ev, raw_tag_override if raw_tag_override is not None else (BASE | tag))
        if tag == 2:  # TickReply
            self.wr(ev + 8, struct.pack('<I', payload['current_tick']))
        elif tag == 5:  # NewConnection
            self.wr(ev + 8, struct.pack('<I', payload['connection_id']))
        elif tag == 6:  # ConnectionRemoved
            self._write_rust_option_string(ev + 8, payload['reason'])
            self.wr(ev + 0x20, struct.pack('<I', payload['connection_id']))
        elif tag == 10:  # BotAdded
            self.wr(ev + 8, struct.pack('<III', payload['connection_id'], payload['player_id'], payload['level']))
        elif tag == 13:  # PlayerInfo
            self.wr(ev + 8, struct.pack('<II', payload['player_id'], payload['connection_id']))
        elif tag == 14:  # EntityRemoved
            self.wr(ev + 8, struct.pack('<I', payload['entity_id']))
        elif tag == 15:  # SoldierInfo
            self.wr(ev + 8, struct.pack('<II', payload['soldier_id'], payload['player_id']))
        elif tag == 23:  # TargetInfo
            self.wr(ev + 8, struct.pack('<I', payload['target_id']))
        elif tag == 24:  # TeamInfo
            self.wr(ev + 8, struct.pack('<IB', payload['entity_id'], payload['team']))
        elif tag == 25:  # RemoveTeam
            self.wr(ev + 8, struct.pack('<I', payload['entity_id']))
        elif tag == 26:  # PosInfo
            self.wr(ev + 8, struct.pack('<dddI', payload['pos_x'], payload['pos_y'], payload['radius'], payload['entity_id']))
        elif tag == 27:  # LifeInfo
            self.wr(ev + 8, struct.pack('<IB', payload['entity_id'], int(payload['alive'])))
        elif tag == 28:  # LifeQueuedDeath
            self.wr(ev + 8, struct.pack('<II', payload['entity_id'], payload['tick']))
        elif tag == 29:  # GameNameInfo
            self._write_rust_string(ev + 8, payload['game_name'])
        elif tag == 30:  # GameStateInfo
            self.wr(ev + 8, bytes([payload['game_state']]))
        elif tag == 33:  # FunctionFire
            self.wr(ev + 8, struct.pack('<I', payload['soldier_id']))
        elif tag == 35:  # FunctionInfo
            self._write_rust_string(ev + 8, payload['function'])
            self._write_rust_option_string(ev + 0x20, payload['corrected_function'])
            self.wr(ev + 0x38, struct.pack('<I', payload['owner_id']))
        elif tag == 36:  # FunctionActive
            self.wr(ev + 8, struct.pack('<II', payload['owner_id'], payload['active_tick']))
        elif tag == 37:  # FunctionPoints
            self.wr(ev + 8, struct.pack('<dddI', payload['start_x'], payload['start_y'], payload['end_x'], payload['owner_id']))
        elif tag == 39:  # ClearObstacles
            pass
        elif tag in (40, 41):  # AddObstacle / DestroyObstacle
            self.wr(ev + 8, struct.pack('<ddd', payload['pos_x'], payload['pos_y'], payload['radius']))
        elif tag == 42:  # QueueDestroyObstacle
            self.wr(ev + 8, struct.pack('<dddI', payload['pos_x'], payload['pos_y'], payload['radius'], payload['tick']))
        elif tag == 43:  # TurnInfo
            self.wr(ev + 8, struct.pack('<II', payload['player_id'], payload['soldier_id']))
        elif tag == 44:  # EffectInfo
            self.wr(ev + 8, struct.pack('<ddIIB', payload['pos_x'], payload['pos_y'], payload['effect_id'], payload['start_tick'], payload['effect_type']))
        elif tag == 45:  # AxisModeInfo
            self.wr(ev + 8, bytes([payload['axis_mode']]))
        elif tag == 46:  # FunctionModeInfo
            self.wr(ev + 8, bytes([payload['function_mode']]))
        elif tag == 47:  # TurnModeInfo
            self.wr(ev + 8, bytes([payload['turn_mode']]))
        elif tag == 48:  # TimeModeInfo
            self.wr(ev + 8, bytes([payload['time_mode']]))
        elif tag == 49:  # EndOfTurnInfo
            self.wr(ev + 8, struct.pack('<IB', payload['end_of_turn_tick'], payload['time_mode']))
        elif tag in (51, 53, 55):  # Skin/Face/HatGraphicsInfo
            self._write_rust_string(ev + 8, payload['graphics_str'])
            self.wr(ev + 0x20, struct.pack('<I', payload['entity_id']))
        elif tag == 56:  # EntityEffectInfo
            self.wr(ev + 8, struct.pack('<IB', payload['entity_id'], payload['effect_type']))
        elif tag == 57:  # TurnLimitInfo
            tl = payload['turn_limit']
            self.wr(ev + 8, struct.pack('<II', 0 if tl is None else 1, 0 if tl is None else tl))
        elif tag == 58:  # TurnCountInfo
            self.wr(ev + 8, struct.pack('<I', payload['turn_count']))
        elif tag == 60:  # NameInfo
            self._write_rust_string(ev + 8, payload['name'])
            self.wr(ev + 0x20, struct.pack('<I', payload['entity_id']))
        elif tag == 61:  # ColorInfo
            self.wr(ev + 8, struct.pack('<IBBB', payload['entity_id'], payload['r'], payload['g'], payload['b']))
        elif tag == 67:  # RankInfo
            rk = payload['rank']
            self.wr(ev + 8, struct.pack('<III', 0 if rk is None else 1, 0 if rk is None else rk, payload['entity_id']))
        elif tag == 69:  # LockInfo
            self.wr(ev + 8, bytes([int(payload['lock'])]))
        elif tag == 71:  # ChatMessage
            self._write_rust_string(ev + 8, payload['message'])
            self.wr(ev + 0x20, struct.pack('<I', payload['entity_id']))
        return ev

    def run_case(self, label, tag, payload, setup=None, raw_tag_override=None):
        setup = setup or {}
        self._reset_case(setup)
        ev_ptr = self._build_event_bytes(tag, payload, raw_tag_override=raw_tag_override)
        try:
            self.call(HANDLER, [ev_ptr, self.eq_slot_ptr, self.wk_ptr], max_steps=100000)
        except UcError:
            if self.uc.reg_read(UC_X86_REG_RIP) != 0xdeadbeef:
                raise
        assert self.uc.reg_read(UC_X86_REG_RIP) == 0xdeadbeef, f'did not return cleanly for {label}'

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

        # Collect inlined state writes observed on manager boxes
        inline_writes = {}
        th_tick = struct.unpack('<I', self.rd(self.mgr_rc['GraphwarTickHandler'] + 0x58, 4))[0]
        if th_tick != int(setup.get('current_tick', 100)):
            inline_writes['tick_handler.current_tick'] = th_tick

        mm = self.mgr_rc['GraphwarModeManager']
        tm, am, fm = self.rd(mm + 0x30, 3)
        if tm != int(setup.get('time_mode', 1)):
            inline_writes['mode_manager.time_mode'] = tm
        if am != int(setup.get('axis_mode', 3)):
            inline_writes['mode_manager.axis_mode'] = am
        if fm != int(setup.get('function_mode', 0)):
            inline_writes['mode_manager.function_mode'] = fm

        gsm = self.mgr_rc['GraphwarGameStateManager']
        gname = self._read_rust_string(gsm + 0x18)
        if gname:
            inline_writes['gsm.game_name'] = gname
        disc_reason = self._read_rust_option_string(gsm + 0xc0)
        if disc_reason is not None or (tag == 6 and payload.get('reason') is None):
            inline_writes['gsm.disconnection_reason'] = disc_reason
        tl_tag, tl_val = struct.unpack('<II', self.rd(gsm + 0xe0, 8))
        if tag == 57:
            inline_writes['gsm.turn_limit'] = tl_val if tl_tag == 1 else None
        tc = struct.unpack('<I', self.rd(gsm + 0x130, 4))[0]
        if tag == 58:
            inline_writes['gsm.turn_count'] = tc
        lk = bool(self.rd(gsm + 0x136, 1)[0])
        if tag == 69:
            inline_writes['gsm.lock'] = lk
        if tag == 33:
            pf_len = self.rq(gsm + 0x70)
            pf_ptr = self.rq(gsm + 0x68)
            pf_after = list(struct.unpack(f'<{pf_len}I', self.rd(pf_ptr, pf_len * 4))) if pf_len else []
            inline_writes['gsm.pending_fire'] = pf_after

        return dict(
            label=label,
            tag=tag,
            event=self.event_names[tag],
            payload=payload,
            setup=setup,
            modules_queried=self.modules_queried,
            calls=self.calls,
            inline_writes=inline_writes,
            emitted_events=self.emitted_events,
            direct_queue=direct_queue,
            logs=self.logs,
        )


def build_cases(oracle):
    rows = []
    # 1. Tag 2 TickReply across ALL 8 GameState values (proving (state & 6) != 4 guard!)
    for st in range(8):
        rows.append(oracle.run_case(
            f'tick_reply_state_{st}_{GAME_STATE_NAMES[st]}',
            2, dict(current_tick=555), setup=dict(game_state=st, current_tick=100),
        ))

    # 2. Tag 5 NewConnection (both VecDeque buffering=0 and Vec buffering=1 paths -> tag 7 ConnectedToServer!)
    for buf in (0, 1):
        rows.append(oracle.run_case(
            f'new_connection_buf{buf}',
            5, dict(connection_id=42), setup=dict(queue_buffering=buf),
        ))

    # 3. Tag 6 ConnectionRemoved (reason=None and reason=Some)
    rows.append(oracle.run_case('connection_removed_none', 6, dict(connection_id=7, reason=None)))
    rows.append(oracle.run_case('connection_removed_some', 6, dict(connection_id=7, reason='kicked by host')))

    # 4. Tag 10 BotAdded across ALL 6 level tiers (exact boundary values!)
    for lvl in (0, 3, 4, 10, 11, 25, 26, 100, 101, 250, 251, 999):
        rows.append(oracle.run_case(
            f'bot_added_level_{lvl}',
            10, dict(connection_id=999, player_id=77, level=lvl),
        ))

    # 5. Tag 13 PlayerInfo
    rows.append(oracle.run_case('player_info', 13, dict(player_id=229, connection_id=228)))

    # 6. Tag 14 EntityRemoved (both buffering=0 and buffering=1)
    for buf in (0, 1):
        rows.append(oracle.run_case(
            f'entity_removed_buf{buf}',
            14, dict(entity_id=231), setup=dict(queue_buffering=buf),
        ))

    # 7. Tag 15 SoldierInfo
    rows.append(oracle.run_case('soldier_info', 15, dict(soldier_id=230, player_id=229)))

    # 8. Tag 23 TargetInfo
    rows.append(oracle.run_case('target_info', 23, dict(target_id=232)))

    # 9. Tag 24 TeamInfo (Team1 & Team2)
    for tm in (0, 1):
        rows.append(oracle.run_case(f'team_info_{TEAM_NAMES[tm]}', 24, dict(entity_id=229, team=tm)))

    # 10. Tag 25 RemoveTeam
    rows.append(oracle.run_case('remove_team', 25, dict(entity_id=231)))

    # 11. Tag 26 PosInfo
    rows.append(oracle.run_case('pos_info', 26, dict(entity_id=230, pos_x=-5.25, pos_y=-9.5, radius=0.5)))

    # 12. Tag 27 LifeInfo (guard: empty pending, other pending, matching pending; alive=true/false)
    rows.append(oracle.run_case('life_info_alive_true', 27, dict(entity_id=230, alive=True), setup=dict(current_tick=321)))
    rows.append(oracle.run_case('life_info_alive_false', 27, dict(entity_id=230, alive=False), setup=dict(current_tick=321)))
    rows.append(oracle.run_case('life_info_skipped_pending', 27, dict(entity_id=230, alive=False), setup=dict(current_tick=321, pending_deaths=[100, 230, 300])))
    rows.append(oracle.run_case('life_info_other_pending', 27, dict(entity_id=230, alive=False), setup=dict(current_tick=321, pending_deaths=[100, 300])))

    # 13. Tag 28 LifeQueuedDeath
    rows.append(oracle.run_case('life_queued_death', 28, dict(entity_id=230, tick=900)))

    # 14. Tag 29 GameNameInfo
    rows.append(oracle.run_case('game_name_info', 29, dict(game_name='Math Arena')))

    # 15. Tag 30 GameStateInfo
    for st in (1, 2, 6):
        rows.append(oracle.run_case(f'game_state_info_{GAME_STATE_NAMES[st]}', 30, dict(game_state=st)))

    # 16. Tag 33 FunctionFire (inlined retain removing ALL duplicates + empty list)
    rows.append(oracle.run_case('function_fire_dedup_retain', 33, dict(soldier_id=10), setup=dict(pending_fire=[10, 20, 10, 30, 10])))
    rows.append(oracle.run_case('function_fire_empty', 33, dict(soldier_id=99), setup=dict(pending_fire=[])))

    # 17. Tag 35 FunctionInfo (corrected=None and corrected=Some)
    rows.append(oracle.run_case('function_info_no_corr', 35, dict(owner_id=230, function='sin(x)', corrected_function=None)))
    rows.append(oracle.run_case('function_info_with_corr', 35, dict(owner_id=230, function='x', corrected_function='x + 1.500')))

    # 18. Tag 36 FunctionActive
    rows.append(oracle.run_case('function_active', 36, dict(owner_id=230, active_tick=615)))

    # 19. Tag 37 FunctionPoints (team=None, func=None, Team1/Team2 directional retain + asymmetric/empty range)
    pts = [(-8.0, 0.0), (-5.0, 1.0), (0.0, 2.0), (4.0, 3.0), (7.0, 4.0)]
    rows.append(oracle.run_case('function_points_no_team', 37, dict(owner_id=230, start_x=-5.0, start_y=1.0, end_x=4.0), setup=dict(get_team_return=2, has_function=True, calc_points=pts)))
    rows.append(oracle.run_case('function_points_no_func', 37, dict(owner_id=230, start_x=-5.0, start_y=1.0, end_x=4.0), setup=dict(get_team_return=0, has_function=False, calc_points=pts)))
    rows.append(oracle.run_case('function_points_team1_normal', 37, dict(owner_id=230, start_x=-5.0, start_y=1.0, end_x=4.0), setup=dict(get_team_return=0, has_function=True, function_mode=0, calc_points=pts)))
    rows.append(oracle.run_case('function_points_team2_diffeq', 37, dict(owner_id=230, start_x=4.0, start_y=3.0, end_x=-5.0), setup=dict(get_team_return=1, has_function=True, function_mode=1, calc_points=pts)))
    rows.append(oracle.run_case('function_points_team1_inverted_empty', 37, dict(owner_id=230, start_x=4.0, start_y=3.0, end_x=-5.0), setup=dict(get_team_return=0, has_function=True, function_mode=0, calc_points=pts)))
    rows.append(oracle.run_case('function_points_team2_inverted_empty', 37, dict(owner_id=230, start_x=-5.0, start_y=1.0, end_x=4.0), setup=dict(get_team_return=1, has_function=True, function_mode=0, calc_points=pts)))

    # 20. Tag 39 ClearObstacles
    rows.append(oracle.run_case('clear_obstacles', 39, {}))

    # 21. Tag 40 AddObstacle
    rows.append(oracle.run_case('add_obstacle', 40, dict(pos_x=1.5, pos_y=-2.5, radius=3.0)))

    # 22. Tag 41 DestroyObstacle (guard: empty queued, matching queued, non-matching queued)
    rows.append(oracle.run_case('destroy_obstacle_no_queue', 41, dict(pos_x=1.5, pos_y=-2.5, radius=0.5)))
    rows.append(oracle.run_case('destroy_obstacle_skipped_queued', 41, dict(pos_x=1.5, pos_y=-2.5, radius=0.5), setup=dict(queued_destructions=[(0.0, 0.0, 1.0), (1.5, -2.5, 0.5)])))
    rows.append(oracle.run_case('destroy_obstacle_diff_radius', 41, dict(pos_x=1.5, pos_y=-2.5, radius=0.5), setup=dict(queued_destructions=[(1.5, -2.5, 1.0)])))

    # 23. Tag 42 QueueDestroyObstacle
    rows.append(oracle.run_case('queue_destroy_obstacle', 42, dict(pos_x=1.5, pos_y=-2.5, radius=0.5, tick=1200)))

    # 24. Tag 43 TurnInfo
    rows.append(oracle.run_case('turn_info', 43, dict(player_id=229, soldier_id=230)))

    # 25. Tag 44 EffectInfo
    rows.append(oracle.run_case('effect_info', 44, dict(effect_id=234, pos_x=2.5, pos_y=0.75, effect_type=0, start_tick=1281)))

    # 26. Tag 45 AxisModeInfo (all 4)
    for m in range(4):
        rows.append(oracle.run_case(f'axis_mode_{AXIS_MODE_NAMES[m]}', 45, dict(axis_mode=m), setup=dict(axis_mode=(m + 1) % 4)))

    # 27. Tag 46 FunctionModeInfo (both)
    for m in range(2):
        rows.append(oracle.run_case(f'function_mode_{FUNCTION_MODE_NAMES[m]}', 46, dict(function_mode=m), setup=dict(function_mode=1 - m)))

    # 28. Tag 47 TurnModeInfo (both)
    for m in range(2):
        rows.append(oracle.run_case(f'turn_mode_{TURN_MODE_NAMES[m]}', 47, dict(turn_mode=m)))

    # 29. Tag 48 TimeModeInfo (all 6)
    for m in range(6):
        rows.append(oracle.run_case(f'time_mode_{TIME_MODE_NAMES[m]}', 48, dict(time_mode=m), setup=dict(time_mode=(m + 1) % 6)))

    # 30. Tag 49 EndOfTurnInfo (all 6 TimeModes -> 0..=4 timer_on=1, 5 TimerInf timer_on=0!)
    for m in range(6):
        rows.append(oracle.run_case(f'end_of_turn_{TIME_MODE_NAMES[m]}', 49, dict(end_of_turn_tick=4500, time_mode=m)))

    # 31-33. Tags 51/53/55 Skin/Face/HatGraphicsInfo (including bot_ skin proving NO direct EntityEffectManager call!)
    rows.append(oracle.run_case('skin_graphics_human', 51, dict(entity_id=229, graphics_str='face_paint_2')))
    rows.append(oracle.run_case('skin_graphics_bot', 51, dict(entity_id=230, graphics_str='bot_3')))
    rows.append(oracle.run_case('face_graphics', 53, dict(entity_id=229, graphics_str='asian')))
    rows.append(oracle.run_case('hat_graphics', 55, dict(entity_id=229, graphics_str='asian_hat')))

    # 34. Tag 56 EntityEffectInfo
    rows.append(oracle.run_case('entity_effect_info', 56, dict(entity_id=230, effect_type=3)))

    # 35. Tag 57 TurnLimitInfo (None & Some)
    rows.append(oracle.run_case('turn_limit_none', 57, dict(turn_limit=None)))
    rows.append(oracle.run_case('turn_limit_some', 57, dict(turn_limit=12)))

    # 36. Tag 58 TurnCountInfo
    rows.append(oracle.run_case('turn_count_info', 58, dict(turn_count=7)))

    # 37. Tag 60 NameInfo
    rows.append(oracle.run_case('name_info', 60, dict(entity_id=229, name='cmdgz')))

    # 38. Tag 61 ColorInfo
    rows.append(oracle.run_case('color_info', 61, dict(entity_id=229, r=125, g=104, b=0)))

    # 39. Tag 67 RankInfo (None & Some)
    rows.append(oracle.run_case('rank_info_none', 67, dict(entity_id=229, rank=None)))
    rows.append(oracle.run_case('rank_info_some', 67, dict(entity_id=229, rank=1450)))

    # 40. Tag 69 LockInfo (false & true)
    rows.append(oracle.run_case('lock_info_false', 69, dict(lock=False)))
    rows.append(oracle.run_case('lock_info_true', 69, dict(lock=True)))

    # 41. Tag 71 ChatMessage (both buffering=0 and buffering=1)
    for buf in (0, 1):
        rows.append(oracle.run_case(
            f'chat_message_buf{buf}',
            71, dict(entity_id=229, message='hello -skip'), setup=dict(queue_buffering=buf),
        ))

    # 42. ALL 33 diagnostic-default tags + 3 GameInfo niche encodings (raw tag without MSB -> tag 62)
    explicit_set = {
        2, 5, 6, 10, 13, 14, 15, 23, 24, 25, 26, 27, 28, 29, 30, 33, 35, 36, 37,
        39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 51, 53, 55, 56, 57, 58, 60,
        61, 67, 69, 71,
    }
    assert len(explicit_set) == 41
    for tag in range(74):
        if tag not in explicit_set:
            rows.append(oracle.run_case(f'default_tag_{tag}_{oracle.event_names[tag]}', tag, {}))
    for niche_raw in (0, 1, (1 << 63) - 1):
        rows.append(oracle.run_case(f'default_niche_gameinfo_{niche_raw:#x}', 62, {}, raw_tag_override=niche_raw))

    return rows


def render():
    assert hashlib.sha256(SO.read_bytes()).hexdigest() == SHA256
    oracle = RemoteDispatchOracle()
    rows = build_cases(oracle)
    return ''.join(json.dumps(r, ensure_ascii=False, sort_keys=True) + '\n' for r in rows), len(rows)


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--check', action='store_true')
    args = ap.parse_args()
    output, count = render()
    if args.check:
        assert OUT.read_text(encoding='utf-8') == output, 'remote dispatch truth fixture stale; rerun without --check'
        print(f'OK: {count} machine-code cases match fixtures/remote_dispatch_truth.jsonl (read only)')
    else:
        OUT.write_text(output, encoding='utf-8')
        print(f'Wrote {count} machine-code cases to {OUT}')

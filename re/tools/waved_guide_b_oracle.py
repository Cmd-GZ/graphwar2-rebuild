#!/usr/bin/env python3
"""Wave D Guide B-item machine-code oracle against original Linux libgraphwarrust.so.

Reproducibly proves four groups of open/audited Guide B-items directly against
the pinned Linux x86-64 ELF (`.reference/game/libgraphwarrust.so`, SHA-256
`9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187`) using
Unicorn execution (with genuine `libm.so.6@GLIBC_2.2.5`) and ELF byte checks:

1. `parse_parens` (Guide 02, T131 L402 & L404):
   Executes `MathFunction::new` (`0x4ed670`), traces `PolishNotationConverter::reorder_recursive`
   (`0x4f5450` at `0x4edd1f`), and runs `MathFunction::evaluate_recursive` (`0x4eb9d0`) on
   normal parenthesized and mismatched-parenthesis inputs (`(x+1)*2`, `sin(x+1)`,
   `x^2)))+24`, `((x+1)`, `)(x)`, `sin((x)))`, `()`, `x+2)3`, `x)))+24`, etc.),
   dumping raw infix/prefix token variants from Unicorn memory and confirming direct
   tag 18/19 evaluation panics at `0x4ebbda`.
2. `campaign_unlock` (Guide 03, T131 L237, L238, L392):
   Verifies GOT `0x9ba978 -> 0x8ab200` (`CanvasItem::set_visible`) metadata in ELF and
   executes `load_current_level` (`0x3a3ec5..0x3a3edf`), `save_current_level` (`0x4183b0`),
   and `show_hide_campaign_levels` (`0x418820`) in Unicorn to prove visibility predicate
   `i <= max_visible` and `level_n -> max_visible = n + 1` (unlocks `level_0..=level_{n+1}`).
3. `ai_mode_and_manager` (Guide 04 L343/345/346/376/451 & bot L241/282/283):
   - Verifies `GraphwarModeManager` (`0x5186c0`) RcInner offsets `+0x30` (`time_mode`),
     `+0x31` (`axis_mode`), `+0x32` (`function_mode`) via `set_time_mode` (`0x518530`),
     `send_all_info_events` (`0x5185a0`), and `GraphwarTurnManager::next_turn` (`0x463da0`).
   - Verifies `GraphwarTurnManager::set_turn` (`0x4638f0`) map key=`player_id`, cursor init=0,
     `Vec<soldier_id>` insertion order vs `GraphwarComputerPlayerManager` two-level map
     (`player_id -> BotData -> soldier_id -> SoldierBotData`, no cursor/Vec).
   - Verifies `0x479520 -> 0x438780 -> 0x47a300` Normal (`0x51b440`) vs DiffEq (`0x51d080`)
     dispatch from `GraphwarModeManager + 0x32`.
   - Verifies `0x479520` clones the real 600,000-byte obstacle bitmap from
     `GraphwarObstacleManager` (`0x46ebe0`), `0x51eb90` sets `ShotConfig` flags
     `+0x50..+0x53` (`destroy=0, mode, clip=!through, count=through`), and real wall vs air
     changes `0x51a750` scores.
   - Verifies `0x3f27d0` (`mpsc::Sender::send`) -> `0x4785f0` (`handle_tick`) reads index `[0]`
     without re-sorting, leaves `population=[]` on Turn 1 (Vacant), writes full `population`
     on Turn 2 (Occupied), and feeds it into Turn 3.
   - Verifies initial candidate generation in `0x51b440` and `0x51d080` is bit-for-bit
     identical across different target coordinates (pure random; targets read only in `0x51a750`).
4. `network_ports` (Guide 07, T131 L44 & L282):
   - Scans ELF for `42970` and `https://graphwar.com/graphwar_II_ip.txt`, executes broker
     thread `0x437ce0` + `0x4581d0` to prove no hardcoded fallback broker port.
   - Verifies `game_server_thread` (`0x4500c0`) single-shot bind (`"[::]:0"` at `0x1c14fe`
     for `None`, `"[::]:{port}"` for `Some(port)`) with zero retry/range loop on `EADDRINUSE`.
"""
import ctypes
import hashlib
import math
import struct
import sys
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import (
    UC_X86_REG_RAX,
    UC_X86_REG_RDI,
    UC_X86_REG_RDX,
    UC_X86_REG_RIP,
    UC_X86_REG_RSI,
    UC_X86_REG_RSP,
    UC_X86_REG_XMM0,
)

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import linux_oracle  # noqa: E402
from linux_oracle import LinuxOracle, REPO_ROOT, ROOT, SHA256, emu, fixture_mode, jsonl  # noqa: E402

GAME_SO = REPO_ROOT / '.reference/game/libgraphwarrust.so'
emu.SO = str(GAME_SO)

import campaign_control_oracle  # noqa: E402
campaign_control_oracle.SO = GAME_SO

from broker_address_oracle import Broker  # noqa: E402
from computer_player_oracle import ComputerPlayer, ThreadProbe  # noqa: E402
from eval_oracle import linux_math_symbol  # noqa: E402
from evolution_search_oracle import Search  # noqa: E402
from server_lifetime_oracle import Worker as ServerBindWorker  # noqa: E402
from turn_manager_oracle import Oracle as TurnOracle  # noqa: E402

OUT = ROOT / 'fixtures/waved_guide_b_truth.jsonl'


def load_elf_segments(data: bytes):
    e_phoff = struct.unpack_from('<Q', data, 32)[0]
    e_phentsize, e_phnum = struct.unpack_from('<HH', data, 54)
    segs = []
    for i in range(e_phnum):
        off = e_phoff + i * e_phentsize
        p_type, _, p_offset, p_vaddr, _, p_filesz, _, _ = struct.unpack_from('<IIQQQQQQ', data, off)
        if p_type == 1:
            segs.append((p_vaddr, p_vaddr + p_filesz, p_offset))
    return segs


def vread(data: bytes, segs, va: int, n: int) -> bytes:
    for lo, hi, foff in segs:
        if lo <= va and va + n <= hi:
            return data[foff + (va - lo):foff + (va - lo) + n]
    raise ValueError(f'vaddr {va:#x} out of range')


def patch_glibc_libm():
    libm = ctypes.CDLL('libm.so.6', use_errno=True)
    for name in ('sin', 'cos', 'tan', 'log10', 'log', 'exp', 'sqrt'):
        emu.MATH[name] = linux_math_symbol(libm, name, 1)
    libm_pow = linux_math_symbol(libm, 'pow', 2)
    if not getattr(emu.Emu._do_import, '_waved_glibc_pow', False):
        orig_do_import = emu.Emu._do_import

        def _do_import(self, address):
            if self.imports[address].split('@')[0] == 'pow':
                a, b = self.xmm_get(0), self.xmm_get(1)
                self.xmm_set(0, libm_pow(ctypes.c_double(a), ctypes.c_double(b)))
                uc = self.uc
                sp = uc.reg_read(UC_X86_REG_RSP)
                ret = self.rq(sp)
                uc.reg_write(UC_X86_REG_RSP, sp + 8)
                uc.reg_write(UC_X86_REG_RIP, ret)
                return
            return orig_do_import(self, address)

        _do_import._waved_glibc_pow = True
        emu.Emu._do_import = _do_import


def fmt_token(tag: int, bits: int) -> str:
    assert 0 <= tag <= 20, f'unexpected tag {tag}'
    return f'17:{bits & 0xffffffffffffffff:016x}' if tag == 17 else str(tag)


def f64_bits(v: float) -> str:
    return f'{struct.unpack("<Q", struct.pack("<d", v))[0]:016x}'


# ---------------------------------------------------------------------------
# Suite 1: Guide 02 (T131 lines 402 & 404) — Parentheses & error recovery
# ---------------------------------------------------------------------------
class ParenParseOracle(LinuxOracle):
    def __init__(self):
        patch_glibc_libm()
        super().__init__()
        self.infix = None
        self.reorder_calls = 0
        self.uc.hook_add(UC_HOOK_CODE, self._on_converter_call, begin=0x4edd1f, end=0x4edd1f)
        self.uc.hook_add(UC_HOOK_CODE, self._on_reorder_entry, begin=0x4f5450, end=0x4f5450)

    def _read_vec(self, vec_ptr: int):
        cap, ptr, ln = struct.unpack('<3Q', self.rd(vec_ptr, 24))
        assert ln <= cap < 4096
        toks = []
        for i in range(ln):
            tag, bits = struct.unpack('<QQ', self.rd(ptr + 16 * i, 16))
            toks.append((tag, bits))
        return toks

    def _on_converter_call(self, uc, *_):
        conv_ptr = uc.reg_read(UC_X86_REG_RDI)
        self.infix = self._read_vec(conv_ptr)

    def _on_reorder_entry(self, uc, *_):
        self.reorder_calls += 1

    def parse_and_eval(self, text: str, x: float = 3.0):
        self.heap_ptr = emu.HEAP
        self.sizes.clear()
        self.infix = None
        self.reorder_calls = 0

        raw = text.encode('utf-8')
        buf = self.alloc(max(len(raw), 1))
        if raw:
            self.wr(buf, raw)
        s = self.alloc(24)
        self.wr(s, struct.pack('<3Q', max(len(raw), 1), buf, len(raw)))
        out = self.alloc(24)
        self.wr(out, bytes(24))
        self.invoke(0x4ed670, out, s, max_steps=30_000_000)

        prefix = self._read_vec(out)
        infix = self.infix or []

        # Evaluate prefix at x=3.0, y=0.0, dy=0.0 using original 0x4eb9d0
        idx = self.alloc(8)
        self.wq(idx, 0)
        self.invoke(0x4eb9d0, out, idx, xmm=[x, 0.0, 0.0], max_steps=1_000_000)
        bits = self.uc.reg_read(UC_X86_REG_XMM0) & 0xffffffffffffffff
        val = struct.unpack('<d', struct.pack('<Q', bits))[0]
        end_cursor = self.rq(idx)

        return {
            'suite': 'parse_parens',
            'expr': text,
            'infix_tokens': [fmt_token(t, b) for t, b in infix],
            'infix_has_paren': any(t in (18, 19) for t, _ in infix),
            'prefix_tokens': [fmt_token(t, b) for t, b in prefix],
            'prefix_len': len(prefix),
            'prefix_has_paren': any(t in (18, 19) for t, _ in prefix),
            'reorder_calls': self.reorder_calls,
            'eval_x': x,
            'eval_bits': f'{bits:016x}',
            'eval_val': round(val, 12) if math.isfinite(val) else str(val),
            'eval_cursor': end_cursor,
        }

    def eval_direct_paren_panic(self, tag: int):
        self.heap_ptr = emu.HEAP
        self.sizes.clear()
        data = self.alloc(32)
        self.wr(data, struct.pack('<QdQd', tag, 0.0, 0, 0.0))
        vec = self.alloc(24)
        self.wr(vec, struct.pack('<3Q', 2, data, 2))
        idx = self.alloc(8)
        self.wq(idx, 0)
        panic_pc = 0x4ebbda
        stop = self.uc.hook_add(UC_HOOK_CODE, lambda uc, *_: uc.emu_stop(), begin=panic_pc, end=panic_pc)
        try:
            self.call(0x4eb9d0, (vec, idx), xmm=[3.0, 0.0, 0.0], max_steps=100_000)
            pc = self.uc.reg_read(UC_X86_REG_RIP)
        finally:
            self.uc.hook_del(stop)
        assert pc == panic_pc, f'expected panic at {panic_pc:#x}, got {pc:#x}'
        return {
            'suite': 'parse_parens_direct_eval_panic',
            'injected_tags': [tag, 0],
            'stopped_pc': f'{pc:#x}',
            'panicked': True,
        }


def run_suite_parse_parens(elf_bytes: bytes, segs):
    # Static check on PolishNotationConverter::reorder_recursive (0x4f5450):
    # 0x4f550c: cmp r11, 0x12 (49 83 fb 12) -> '(' increments depth (0x4f5520: ff c0)
    # 0x4f5512: cmp r11d, 0x13 (41 83 fb 13) -> ')' decrements depth (0x4f5518: ff c8)
    # 0x4f5533: cmp eax, r9d (44 39 c8) + jge (7d 0d) -> signed depth comparison
    assert vread(elf_bytes, segs, 0x4f550c, 4) == b'\x49\x83\xfb\x12'
    assert vread(elf_bytes, segs, 0x4f5512, 4) == b'\x41\x83\xfb\x13'
    assert vread(elf_bytes, segs, 0x4f5518, 2) == b'\xff\xc8'
    assert vread(elf_bytes, segs, 0x4f5520, 2) == b'\xff\xc0'
    assert vread(elf_bytes, segs, 0x4f5533, 5) == b'\x44\x39\xc8\x7d\x0d'

    o = ParenParseOracle()
    exprs = [
        '(x+1)*2',
        'sin(x+1)',
        '(x)',
        '(x+1)(x-1)',
        'x^2)))+24',
        '((x+1)',
        ')(x)',
        'sin((x)))',
        '()',
        'x+2)3',
        'x)))+24',
        'x)',
        '((x+1)*2',
    ]
    rows = [o.parse_and_eval(e) for e in exprs]
    assert all(not r['prefix_has_paren'] for r in rows)
    rows.append(o.eval_direct_paren_panic(18))
    rows.append(o.eval_direct_paren_panic(19))
    return rows


# ---------------------------------------------------------------------------
# Suite 2: Guide 03 (T131 lines 237, 238, 392) — Campaign unlock UI
# ---------------------------------------------------------------------------
def run_suite_campaign_unlock(elf_bytes: bytes, segs):
    rows = []
    # Verify GOT 0x9ba978 -> 0x8ab200 and CanvasItem::set_visible strings/hash
    oracle_check = LinuxOracle()
    got_target = oracle_check.rq(0x9ba978)
    assert got_target == 0x8ab200, hex(got_target)
    cls_str = vread(elf_bytes, segs, 0x29ef2d, 10).decode('ascii')
    meth_str = vread(elf_bytes, segs, 0x29ef4c, 11).decode('ascii')
    hash_imm = struct.unpack('<I', vread(elf_bytes, segs, 0x8ab27e, 4))[0]
    assert cls_str == 'CanvasItem'
    assert meth_str == 'set_visible'
    assert hash_imm == 0x9a2976c2
    # Verify 0x418a10: cmp ebp, dword ptr [rsp+0x34] (3b 6c 24 34); setbe sil (40 0f 96 c6)
    assert vread(elf_bytes, segs, 0x418a10, 8) == b'\x3b\x6c\x24\x34\x40\x0f\x96\xc6'
    # Verify 0x3a3ed1: inc edx (ff c2) in load_current_level
    assert vread(elf_bytes, segs, 0x3a3ed1, 2) == b'\xff\xc2'
    # Verify 0x4186d2: inc edx (ff c2) in save_current_level tail
    assert vread(elf_bytes, segs, 0x4186d2, 2) == b'\xff\xc2'

    rows.append({
        'suite': 'campaign_unlock_elf',
        'got_slot': '0x9ba978',
        'target': f'{got_target:#x}',
        'class_name': cls_str,
        'method_name': meth_str,
        'method_hash': f'{hash_imm:#x}',
        'loop_upper_inclusive': 20,
        'predicate': 'i <= max_visible',
        'load_unlock_expr': 'None => 0; Some(n) => n.wrapping_add(1)',
    })

    # Unicorn execution of load_current_level (0x3a3ec5..0x3a3edf) -> 0x418820
    for file_text in (None, 'level_0', 'level_5', 'level_19', 'level_20', 'level_20\n'):
        o = campaign_control_oracle.Oracle(file_text=file_text)
        o.call_load_current_level()
        vis = [name for name, v in o.visibility if v]
        hid = [name for name, v in o.visibility if not v]
        rows.append({
            'suite': 'campaign_unlock_load',
            'file_text': file_text,
            'show_hide_limits': o.show_hide_limits,
            'visible_count': len(vis),
            'visible_range': [vis[0], vis[-1]] if vis else [],
            'hidden_count': len(hid),
            'first_hidden': hid[0] if hid else None,
        })

    # Unicorn execution of save_current_level (0x4183b0) -> monotonic write + 0x418820(n+1)
    for existing, new_text in ((None, 'level_0'), ('level_5', 'level_6'), ('level_5', 'level_3')):
        o = campaign_control_oracle.Oracle(file_text=existing, write_ok=True)
        o.call_save_current_level(new_text)
        vis = [name for name, v in o.visibility if v]
        rows.append({
            'suite': 'campaign_unlock_save',
            'existing': existing,
            'new_text': new_text,
            'writes': o.writes,
            'final_file': o.file_text,
            'show_hide_limits': o.show_hide_limits,
            'visible_count': len(vis),
            'visible_range': [vis[0], vis[-1]] if vis else [],
        })

    return rows


# ---------------------------------------------------------------------------
# Suite 3: Guide 04 & bot-行为说明 (all 7 open B items + line 376)
# ---------------------------------------------------------------------------
def run_suite_ai_mode_and_manager(elf_bytes: bytes, segs):
    rows = []

    # 3a. GraphwarModeManager (+0x30 time_mode, +0x31 axis_mode, +0x32 function_mode)
    #     and GraphwarTurnManager::next_turn reading +0x30 (0x464496) + set_turn cursor/Vec
    assert vread(elf_bytes, segs, 0x51870b, 10) == b'\x66\xc7\x40\x30\x01\x03\xc6\x40\x32\x00'
    assert vread(elf_bytes, segs, 0x464496, 4) == b'\x0f\xb6\x58\x30'
    assert vread(elf_bytes, segs, 0x479af0, 4) == b'\x0f\xb6\x48\x32'

    t = TurnOracle()
    rc_mode = t.m - 24
    init_bytes = list(t.rd(rc_mode + 0x30, 3))
    assert init_bytes == [1, 3, 0], init_bytes

    t.invoke(0x5185a0, t.m)
    init_events = t.flush()
    assert init_events == [[45, 3], [46, 0], [48, 1]], init_events

    # Populate roster via set_turn (0x4638f0) to verify TurnData map key, cursor init, Vec order
    t.invoke(0x4638f0, t.t, 16, 218)
    t.invoke(0x4638f0, t.t, 16, 220)
    t.invoke(0x4638f0, t.t, 16, 223)
    t.flush()
    for sid in (218, 220, 223):
        t.invoke(0x454b40, t.life, sid, 1, 0)
    t.flush()
    roster_after_set = t.roster()
    # Observe cursor & Vec<soldier_id> order for player 16
    p16_entry = [e for e in roster_after_set['entries'] if e[0] == 16][0]
    assert p16_entry[1] == [218, 220, 223]

    # Step through all 6 TimeMode values (0..=5) at tick=100 to verify +0x30 -> deadline delta
    time_mode_deltas = []
    for tm in range(6):
        step = t.advance(100, tm)
        assert t.rd(rc_mode + 0x30, 1)[0] == tm
        has_timer, end_tick = step['timer']
        time_mode_deltas.append({
            'time_mode_byte': tm,
            'has_timer': bool(has_timer),
            'delta_ticks': (end_tick - 100) if has_timer else None,
        })

    rows.append({
        'suite': 'ai_mode_manager_offsets',
        'rc_size': 0x38,
        'self_offset_in_rc': 0x18,
        'init_rc_0x30_0x32': init_bytes,
        'send_all_info_events': init_events,
        'time_mode_deltas_from_tick_100': time_mode_deltas,
        'turn_manager_player16_entry': {
            'map_key_player_id': p16_entry[0],
            'soldier_vec_order': p16_entry[1],
            'cursor_after_3_inserts': p16_entry[2],
        },
    })

    # 3b. Normal (0x51b440) vs DiffEq (0x51d080) dispatch from GraphwarModeManager + 0x32
    for mode in (0, 1):
        tp = ThreadProbe()
        tp.prepare()
        calls = []
        for addr in (0x438780, 0x47a300, 0x51eb90, 0x51b440, 0x51d080, 0x51a750, 0x3f27d0):
            tp.trace(addr, lambda _, pc, c=calls: c.append(pc))
        sent_lens = []
        tp.trace(0x3f27d0, lambda uc, _, s=sent_lens: s.append(tp.rq(uc.reg_read(UC_X86_REG_RDX) + 16)))
        tp.run('add', 7, 1, 10, 5, 5)
        turn_row = tp.run('turn', 7, 101, mode)
        assert turn_row['spawn']['mode'] == mode
        tp.invoke(0x438780, tp.closure, max_steps=100_000_000)
        tick_row = tp.run('tick', 1)
        solver = 0x51b440 if mode == 0 else 0x51d080
        assert calls[:4] == [0x438780, 0x47a300, 0x51eb90, solver]
        assert calls[-1] == 0x3f27d0
        rows.append({
            'suite': 'ai_mode_dispatch',
            'rc_mode_plus_0x32': mode,
            'closure_plus_0x80': turn_row['spawn']['mode'],
            'solver_called': f'{solver:#x}',
            'score_calls': calls.count(0x51a750),
            'sent_population_len': sent_lens[0],
            'posted_events': tick_row['posted'],
        })

    # 3c. GraphwarComputerPlayerManager map key (player -> soldier), unsorted [0] selection,
    #     and Turn 1 (Vacant -> empty population) vs Turn 2 (Occupied -> full population) -> Turn 3 reuse
    cp = ComputerPlayer()
    cp.run('add', 7, 3, 10, 5, 5)
    # Turn 1 for player 7 / soldier 101
    t1_spawn = cp.run('turn', 7, 101, 0)['spawn']
    # Send deliberately unsorted [const 1.0 (score=12.5), x (score=500.0)] via 0x3f27d0
    cp.run('send', 7, 1.0, 1, 0)
    t1_tick = cp.run('tick', 1)
    bot_t1 = t1_tick['bots'][0]
    s101_t1 = bot_t1[4][0]
    # Verify index [0] submitted ("1.00" with score 12.5) despite index [1] having score 500.0
    assert t1_tick['posted'] == [[34, 7, '1.00'], [32, 7]]
    assert s101_t1[0] == 101 and s101_t1[1][2] == 12.5 and len(s101_t1[2]) == 0 and s101_t1[3] is False

    # Turn 2 for SAME soldier 101 (returns same winner text "1.00" -> Occupied branch writes full population & sets through=True)
    t2_spawn = cp.run('turn', 7, 101, 0)['spawn']
    cp.run('send', 7, 1.0, 1, 0)
    t2_tick = cp.run('tick', 2)
    s101_t2 = t2_tick['bots'][0][4][0]
    assert len(s101_t2[2]) == 2 and s101_t2[3] is True

    # Turn 3 for SAME soldier 101 -> spawn takes the 2-element population & through=True; table population cleared
    t3_turn = cp.run('turn', 7, 101, 0)
    t3_spawn = t3_turn['spawn']
    s101_t3_after_spawn = t3_turn['bots'][0][4][0]
    assert len(t3_spawn['population']) == 2 and t3_spawn['through'] is True
    assert len(s101_t3_after_spawn[2]) == 0

    rows.append({
        'suite': 'ai_manager_map_and_writeback',
        'outer_map_key_player_id': bot_t1[0],
        'inner_map_key_soldier_id': s101_t1[0],
        'unsorted_send_scores': [12.5, 500.0],
        'turn1_submitted_events': t1_tick['posted'],
        'turn1_selected_index0_score': s101_t1[1][2],
        'turn1_stored_pop_len': len(s101_t1[2]),
        'turn1_through_flag': s101_t1[3],
        'turn2_spawn_pop_len': len(t2_spawn['population']),
        'turn2_stored_pop_len': len(s101_t2[2]),
        'turn2_through_flag': s101_t2[3],
        'turn3_spawn_pop_len': len(t3_spawn['population']),
        'turn3_spawn_through_flag': t3_spawn['through'],
        'turn3_table_pop_len_after_take': len(s101_t3_after_spawn[2]),
    })

    # 3d. Real obstacles passed from GraphwarObstacleManager into AI worker & ShotConfig flags
    #     in 0x51eb90 (+0x50..+0x53) + live 0x51a750 scoring with air vs wall x through=False/True
    for kind, fill_byte, through in (
        ('air_default', 0xff, False),
        ('wall_default', 0x00, False),
        ('wall_through', 0x00, True),
    ):
        tp = ThreadProbe()
        tp.prepare(initial=[(17, 0.0)])
        mask_bytes = bytes([fill_byte]) * 600000
        obs_arc = tp.arcs['GraphwarObstacleManager']
        tp.wr(obs_arc + 24, tp.vector(len(mask_bytes), mask_bytes))
        src_mask_ptr = tp.rq(obs_arc + 32)
        tp.mask = mask_bytes
        tp.mask_ptr = src_mask_ptr

        shot_cfg_bytes = []
        evo_obj_ptr = [None]
        score_out = []

        def on_evo_new_enter(uc, _):
            evo_obj_ptr[0] = uc.reg_read(UC_X86_REG_RDI)

        def on_evo_new_ret(uc, _):
            shot_cfg_bytes.extend(tp.rd(evo_obj_ptr[0] + 0x50, 4))

        tp.trace(0x51eb90, on_evo_new_enter)
        tp.trace(0x51f5bf, on_evo_new_ret)

        tp.run('add', 7, 1, 1, 1, 5)
        tp.run('turn', 7, 101, 0)
        cloned_mask_ptr = tp.rq(tp.closure + 24)
        assert cloned_mask_ptr != src_mask_ptr
        assert tp.rd(cloned_mask_ptr, 600000) == mask_bytes
        # Set closure+0x81 (through_obstacles) and previous=[const 0.0]
        tp.wr(tp.closure + 129, bytes([int(through)]))
        prev_payload = tp.tokens([(17, 0.0)]) + struct.pack('<ddII', 0.0, 0.0, 0, 0)
        tp.wr(tp.closure + 40, tp.vector(1, prev_payload))

        # Capture first score_function return inside 0x51b440 (at 0x51bc98)
        first_ret_ptr = [None]
        tp.trace(0x51a750, lambda uc, _: first_ret_ptr.__setitem__(0, uc.reg_read(UC_X86_REG_RDI))
                 if first_ret_ptr[0] is None else None)
        tp.trace(0x51bc98, lambda uc, _: score_out.append(
            struct.unpack('<ddiI', tp.rd(first_ret_ptr[0], 24))) if not score_out else None)

        tp.invoke(0x438780, tp.closure, max_steps=100_000_000)
        s_val, d_val, hits, obs_cnt = score_out[0]
        rows.append({
            'suite': 'ai_obstacles_passthrough',
            'case': kind,
            'through_flag': through,
            'cloned_mask_distinct_ptr': cloned_mask_ptr != src_mask_ptr,
            'cloned_mask_len': 600000,
            'shot_config_0x50_0x53': shot_cfg_bytes,
            'first_score': round(s_val, 6),
            'first_dist': round(d_val, 6),
            'first_hits': hits,
            'first_obstacle_count': obs_cnt,
        })

    # 3e. Initial candidate creation independence from target coordinates (04-AI line 376)
    for mode, slots, per, initial in ((0, 3, 5, ()), (1, 10, 5, None)):
        res_a = Search().search(
            f'target_indep_mode{mode}_A', mode=mode, generations=1, slots=slots, per=per,
            limit=10, initial=initial, air=True, target=(1.0, 0.0, 0.45),
        )
        res_b = Search().search(
            f'target_indep_mode{mode}_B', mode=mode, generations=1, slots=slots, per=per,
            limit=10, initial=initial, air=True, target=(12.0, -7.5, 0.45),
        )
        # Coarse candidate calls occur before fine-eval selection:
        # Normal mode (mode=0): first slots*per = 15 calls ('clone'/'child');
        # DiffEq mode (mode=1): first slots = 10 calls ('current'/'other').
        n_coarse = (slots * per) if mode == 0 else slots
        coarse_toks_a = [c[3] for c in res_a['scores'][:n_coarse]]
        coarse_toks_b = [c[3] for c in res_b['scores'][:n_coarse]]
        coarse_evals_a = [c[4] for c in res_a['scores'][:n_coarse]]
        coarse_evals_b = [c[4] for c in res_b['scores'][:n_coarse]]
        assert coarse_toks_a == coarse_toks_b
        assert coarse_evals_a != coarse_evals_b
        rows.append({
            'suite': 'ai_initial_candidates_target_independent',
            'mode': mode,
            'coarse_candidates_checked': n_coarse,
            'tokens_bit_identical': coarse_toks_a == coarse_toks_b,
            'scores_differ_by_target': coarse_evals_a != coarse_evals_b,
            'sample_cand0_tokens': coarse_toks_a[0],
            'sample_cand0_eval_target_A': coarse_evals_a[0],
            'sample_cand0_eval_target_B': coarse_evals_b[0],
        })

    return rows


# ---------------------------------------------------------------------------
# Suite 4: Guide 07 (T131 lines 44 & 282) — Broker port & server bind loop
# ---------------------------------------------------------------------------
def run_suite_network_ports(elf_bytes: bytes, segs):
    rows = []

    # 4a. Scan ELF for '42970' and u32 42970, verify URL string at 0x1c0f59
    str_hits = []
    idx = 0
    while True:
        i = elf_bytes.find(b'42970', idx)
        if i == -1:
            break
        str_hits.append(f'{i:#x}')
        idx = i + 1
    assert str_hits == ['0x1bdcc5'], str_hits

    u32_hits = []
    pat = struct.pack('<I', 42970)
    idx = 0
    while True:
        i = elf_bytes.find(pat, idx)
        if i == -1:
            break
        u32_hits.append(f'{i:#x}')
        idx = i + 1
    assert u32_hits == ['0x2900c4', '0x294854'], u32_hits

    url_str = vread(elf_bytes, segs, 0x1c0f59, 39).decode('ascii')
    assert url_str == 'https://graphwar.com/graphwar_II_ip.txt'
    bind_zero_str = vread(elf_bytes, segs, 0x1c14fe, 6).decode('ascii')
    assert bind_zero_str == '[::]:0'

    # Execute broker thread 0x437ce0 + 0x4581d0 in Unicorn
    b = Broker()
    broker_cases = [
        ('override_direct', b.sample('192.0.2.99:1111', direct=True)),
        ('fetched_valid', b.sample('192.0.2.123:42970\n')),
        ('fetched_missing_port_no_fallback', b.sample('127.0.0.1')),
        ('fetched_get_error_no_fallback', b.sample(error='get')),
    ]
    rows.append({
        'suite': 'network_broker_port',
        'ascii_42970_hits': str_hits,
        'u32_42970_rodata_hits': u32_hits,
        'fetch_url_0x1c0f59': url_str,
        'cases': [
            {
                'case': name,
                'calls': r['calls'],
                'url': r.get('url'),
                'target': r.get('target'),
            }
            for name, r in broker_cases
        ],
    })

    # 4b. Execute game_server_thread 0x438830 -> 0x4500c0 port-binding behavior
    bind_cases = []
    for port, occupied in ((None, False), (0, False), (9876, False), (9876, True)):
        w = ServerBindWorker()
        res = w.run(port, occupied)
        # Single-shot bind: ALWAYS exactly 1 bind call, even on EADDRINUSE!
        assert len(res['binds']) == 1, res
        bind_cases.append({
            'requested_port': port,
            'occupied': occupied,
            'bind_calls': res['binds'],
            'port_readings': res['readings'],
            'errors': res['errors'],
            'exited_cleanly': bool(res['logs']) and not res['errors'],
        })

    rows.append({
        'suite': 'network_server_port_bind',
        'none_port_rodata_0x1c14fe': bind_zero_str,
        'cases': bind_cases,
    })

    return rows


def collect():
    elf_bytes = GAME_SO.read_bytes()
    actual_sha = hashlib.sha256(elf_bytes).hexdigest()
    assert actual_sha == SHA256, f'ELF SHA-256 mismatch: {actual_sha}'
    segs = load_elf_segments(elf_bytes)

    rows = [{
        'suite': 'meta',
        'binary': '.reference/game/libgraphwarrust.so',
        'sha256': actual_sha,
        'positive_got_control': '0x9bac98->0x3c2530',
    }]
    rows.extend(run_suite_parse_parens(elf_bytes, segs))
    rows.extend(run_suite_campaign_unlock(elf_bytes, segs))
    rows.extend(run_suite_ai_mode_and_manager(elf_bytes, segs))
    rows.extend(run_suite_network_ports(elf_bytes, segs))
    return rows


def main():
    write = fixture_mode(__doc__)
    rows = collect()
    jsonl(OUT, rows, write)


if __name__ == '__main__':
    main()

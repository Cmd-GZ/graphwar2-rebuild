#!/usr/bin/env python3
"""Compare replay seek groups and humm lifetimes in the Linux ELFs using only synthetic input."""

import argparse
import ctypes
from hashlib import sha256
import json
from pathlib import Path
from struct import pack, unpack
from unittest.mock import patch

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86_const import X86_OP_MEM, X86_REG_RIP
from unicorn import UC_HOOK_CODE

from audio_control_oracle import Audio, PCM, bits
from audio_humm import executable
from audio_player import AudioMachine, ORIGINAL
from audio_start_oracle import riff
from linux_oracle import REF_DIR, emu
from player_machine import player_elf_machines
from replay_seek_tail import Run, Player, HIGH, DI, DX, SI, tables, BX, SP, IP, R13


if not __debug__:
    raise SystemExit("run without -O, the oracles and this check rely on assert")


class Original(Audio):
    """Use the replay backend from its creation, before its replay client exists."""

    def __init__(self, replay):
        # Both wrappers use the same VM, guest allocator and callback registry.
        self.__dict__ = replay.m.__dict__
        self.owner = replay.backend
        self.table = self.rq(self.owner + 0x1D8)
        self.output = None
        self.actions, self.frames, self.playing = [], [], set()
        self.failed, self.avail, self.next_player = False, 0, 1000
        self.files, self.callbacks, self.visits = [], [], []
        # The same Godot substitutions as Audio.__init__, without creating a
        # separate client or replacing the replay backend's subscription table.
        for addr in (0x4060F0, 0x4068F0, 0x4063B0, 0x405D20, 0x407790, 0x406A50, 0x3EBB80,
                     self.rq(0x9BA8B8), self.rq(0x9BB260), self.rq(0x9BC098), self.rq(0x9BB208)):
            self.hook(addr, lambda _: 0)
        self.hook(self.rq(0x9BAD68), lambda _: 1)
        self.hook(0x420840, self.player)
        self.hook(0x45C630, self.upcast)
        self.hook(0x41D060, self.clone_stream)
        self.hook(0x3EB8B0, self.set_stream)
        self.hook(0x44B580, self.cast)
        self.hook(0x4DD070, self.master)
        for slot, func in [
            (0x9BAD70, self.free), (0x9BC0F0, self.play), (0x9BAD98, self.is_playing),
            (0x9BC0D0, self.set_volume), (0x9BA9A0, self.handle), (0x9BA9A8, self.mute),
            (0x9BC0D8, self.handle), (0x9BC0F8, self.playback), (0x9BC100, lambda _: self.avail),
            (0x9BC0A0, self.push), (0x9BC118, self.flush),
            (0x9BC0E0, lambda uc: self.actions.append(["rate", bits(uc)])),
            (0x9BC0E8, lambda uc: self.actions.append(["seconds", bits(uc)])),
        ]:
            self.hook(self.rq(slot), func)
        self.expf = ctypes.CDLL("libm.so.6").expf
        self.expf.argtypes = [ctypes.c_float]
        self.expf.restype = ctypes.c_float
        target = self.rq(0x9BC108)
        assert self.imports.pop(target) == "expf"
        self.hook(target, self.exp)
        tls = self.hook_funcs.pop(0x94ECD0)
        raw = pack(f"<{len(PCM)}h", *PCM)
        try:
            self.scene = self.build_audio(riff(raw)) + 24
        finally:
            self.hook_funcs[0x94ECD0] = tls
        self.pcm = self.rq(self.scene + 88)
        assert self.rq(self.table + 48) == 4 and self.rq(self.table) == 1
        assert [s[0] for s in self.callbacks] == [
            "effect_info_event", "soldier_info_event", "entity_removed_event", "game_state_info_event"
        ]
        assert self.rq(self.pcm + 32) == len(PCM)
        assert self.rd(self.rq(self.pcm + 24), len(raw)) == raw
        assert self.snapshot()["humm"] == self.snapshot()["queue"] == []


class Joined(Player, AudioMachine):
    """Attach the engine substitutions, not the standalone harness's client or clock."""

    def bind(self, fragment, suffix, fn):
        if fragment == "::get_module::<":
            assert self.one_audio(fragment, suffix) not in self.hooks
            return
        super().bind(fragment, suffix, fn)

    def attach(self, original, backend):
        # Transfer only the empty audio object, synthetic sample data and fake handles.
        # No replay state, function table, clock or PCM output crosses between VMs.
        scene = self.alloc(24 + 216) + 24
        self.wr(scene - 24, original.rd(original.scene - 24, 24 + 216))
        sentinel = self.alloc(16)
        self.wr(sentinel, b"\xff" * 16)
        self.wr(scene + 40, pack("<Q", sentinel))
        capacity = original.rq(original.pcm + 16)
        assert len(PCM) <= capacity < 1024
        pcm, samples = self.alloc(40), self.alloc(2 * capacity)
        self.wr(pcm, original.rd(original.pcm, 40))
        self.wr(samples, original.rd(original.rq(original.pcm + 24), 2 * len(PCM)))
        self.wr(pcm + 24, pack("<Q", samples))
        self.wr(scene + 88, pack("<Q", pcm))
        self.bind_audio()
        with patch("audio_humm.AudioMachine", return_value=self):
            b = executable(original, self.binary_file)
        b.owner, b.scene, b.pcm = backend, scene, pcm
        b.loader = self.alloc(32)
        self.wr(scene + 32, pack("<Q", b.loader))
        self.bind("::AudioServer as ", ">::singleton", b.handle)
        self.bind("::AudioServer>", "::get_bus_index::<&str>", b.master)
        self.bind("::AudioServer>", "::set_bus_mute", b.mute)
        assert b.snapshot()["humm"] == b.snapshot()["queue"] == []
        return b


CHECKPOINTS = [1, 10, 80, 147, 310, 380, 452, 500]


def chain(switch):
    rows = [(0, "Setup"), (1, "ExecutingResults"), (2, {"TurnModeInfo": {"turn_mode": "SimultaneousTurns"}})]
    for i, team in enumerate(("Team1", "Team2")):
        rows += [
            (2, {"PlayerInfo": dict(player_id=101 + i, connection_id=15 + i)}),
            (2, {"TeamInfo": dict(entity_id=101 + i, team=team)}),
            (2, {"SoldierInfo": dict(soldier_id=107 + i, player_id=101 + i)}),
            (2, {"TeamInfo": dict(entity_id=107 + i, team=team)}),
        ]
    # The short shot provides a checkpoint while 107 is still revealing.
    for x, long, end in [(0, "0", 138), (300, "x/3", 443)]:
        for i in range(2):
            rows.append((x + 2, {"TurnInfo": dict(player_id=101 + i, soldier_id=107 + i)}))
        rows.append((x + 2, "WaitingForFunctions"))
        shooter = 108 if switch and x else 107
        for sid in (107, 108):
            text = long if sid == shooter else "0"
            rows += [
                (x + 4, {"FunctionInfo": dict(owner_id=sid, function=text, corrected_function=text)}),
                (x + 4, {"FunctionFire": dict(soldier_id=sid)}),
            ]
        rows.append((x + 4, "CalculatingResults"))
        for sid, sign in ((107, 1), (108, -1)):
            stop = sign * (20. if sid == shooter else 1.15)
            rows.append((x + 4, {"FunctionPoints": dict(owner_id=sid, start_x=0., start_y=0., end_x=stop)}))
        rows.append((x + 4, "SynchronizingResults"))
        for sid in (107, 108):
            rows.append((x + 10, {"FunctionActive": dict(owner_id=sid, active_tick=x + 67)}))
        rows.append((x + 10, "ExecutingResults"))
        for t in (x + 71, end):
            rows.append((x + 10, {"EffectInfo": dict(
                effect_id=t + 200, effect_type="ExplosionEffect", start_tick=t, pos_x=1., pos_y=0.,
            )}))
    rows.append((500, "EndingGame"))
    for idx, (t, ev) in enumerate(rows):
        if isinstance(ev, str):
            ev = {"GameStateInfo": dict(game_state=ev)}
        rows[idx] = (t, json.dumps(ev, separators=(",", ":")).encode())
    return rows


class Replay(Run):
    """Run both real button dispatchers with our own events instead of a recorded file."""

    def record(self, u, pc, *args):
        if args[-1] == "I":
            at = u.reg_read(DX) & 0xFFFFFFFF
            assert at in CHECKPOINTS and u.reg_read(DI) == self.backend
            self.commands.append("I")
            self.ranges.append((u.reg_read(SI), at))
        else:
            super().record(u, pc, *args)

    def open(self, switch):
        m, rows = self.m, chain(switch)
        n = len(rows)
        incoming, buf = m.alloc(24), m.alloc(n * 80)
        m.wr(incoming, pack("<3Q", n, buf, n))
        for i, (t, ev) in enumerate(rows):
            p = m.alloc(len(ev))
            m.wr(p, ev)
            self.call(self.decode, buf + 80 * i, p, len(ev))
            assert HIGH <= m.rq(buf + 80 * i) < HIGH + 74
            m.wr(buf + 80 * i + 72, pack("<II", t, 0))
        self.call(self.start, self.backend, incoming)
        assert tables(m, self.backend)["checkpoints"] == CHECKPOINTS
        self.queue = m.rq(self.client)
        m.modules = self.client + 64
        assert m.rq(m.rq(m.modules) + 48) == 22
        if self.rebuilt:
            m.handler = self.client + 8
            self.tick, self.gsm, fm = [
                m.manager(k) for k in ("tick_handler", "game_state_manager", "function_manager")
            ]
            self.getters = [
                m.one_audio("::get_module::<", k + ">")
                for k in ("::GraphwarFunctionManager", "::GraphwarTickHandler")
            ]
        else:
            self.tick, self.gsm, fm = [m.registry[i][-1] + 24 for i in (0, 6, 7)]
            self.getters = [0x46BB90, 0x46AA50]
        self.fm = fm
        self.lookups = []
        for i, pc in enumerate(self.getters):
            m.uc.hook_add(UC_HOOK_CODE, lambda _, *args, k=i: self.lookups.append(k), begin=pc, end=pc)
        m.uc.ctl_flush_tb()
        self.snapshot("open")

    def points(self):
        m = self.m
        table = m.rq(self.fm + 24) + 24
        slots = list(Audio.buckets(m, table, 120))
        assert m.rq(table + 24) == len(slots)
        if not slots:
            return {}
        assert sorted(m.u32(s) for s in slots) == [107, 108]
        result = {}
        for slot in slots:
            p = slot + 8
            n, tag = m.rq(p + 88), m.u32(p + 104)
            assert 0 < n <= 2500 and tag in (0, 1)
            result[m.u32(slot)] = (m.u32(p + 108) if tag else None, m.rd(m.rq(p + 80), n * 16))
        return result

    def connect(self, a):
        """Bracket the continuous backend-through-audio slice of the actual root process."""
        m = self.m
        self.handles = {}
        self.audio = a
        m.wr(self.root + self.slot + 0x88, pack("<Q", a.scene - 24))
        if self.rebuilt:
            assert self.frame_end is None  # This slice requires a standalone backend.
            [start] = {pc for pc, name in m.symbols if "::GraphwarRootNode as " in name
                       and name.endswith("::INode>::process")}
            end = min(pc for pc, _ in m.symbols if pc > start)
            cs = Cs(CS_ARCH_X86, CS_MODE_64)
            cs.detail = True
            code = list(cs.disasm(m.rd(start, end - start), start))

            def call_to(target):
                [k] = [i for i, instr in enumerate(code)
                       if instr.mnemonic == "call" and instr.operands[0].type == X86_OP_MEM
                       and instr.operands[0].mem.base == X86_REG_RIP
                       and m.relative_slots.get(instr.address + instr.size + instr.operands[0].mem.disp)
                       == target]
                return k

            j, k = call_to(self.frame), call_to(a.pc)
            assert 5 <= j < k and 13 <= k < len(code) - 3
            op = code[j-5]
            reg = op.reg_name(op.operands[1].mem.base)
            assert op.op_str == f"r14, qword ptr [{reg} + {self.slot:#x}]"
            assert code[k-13].op_str == f"r12, qword ptr [{reg} + {self.slot+0x88:#x}]"
            assert [i.mnemonic for i in code[k+1:k+3]] == ["dec", "inc"]
            self.begin, self.end = op.address, code[k+3].address
            self.reg = {"r13": R13, "rbx": BX}[reg]
            pc = a.pc
        else:
            self.begin, self.end = 0x3A6A30, 0x3A6B74
            self.reg = BX
            m.hook(self.end, lambda _: 0)
            pc = 0x4BFE10

        def enter(u, *_):
            assert self.commands == ["P", "C"]
            assert (u.reg_read(DI), u.reg_read(SI)) == (a.scene, self.backend)
            assert m.rq(a.scene - 8) == (1 << 64) - 1 and m.rq(self.backend - 8) == 1
            assert self.effects is None
            p, n = m.rq(a.scene + 8), m.rq(a.scene + 16)
            assert n <= m.rq(a.scene)
            self.effects = {m.rq(p + 24*i) for i in range(n)}
            assert len(self.effects) == n and not self.effects.intersection(self.handles)
            if self.rebuilt:
                assert not self.effects
            self.lookups.clear()
            self.active.clear()
            self.capacity.clear()
            a.actions.clear()

        self.active, self.capacity = [], []
        active = (m.pick("::GraphwarFunctionManager>::get_active_functions_on_tick_no_fade")
                  if self.rebuilt else 0x456F80)
        capacity = (m.one_audio("::AudioStreamGeneratorPlayback>", "::get_frames_available")
                    if self.rebuilt else m.rq(0x9BC100))

        def query(u, *_):
            self.active.append((u.reg_read(SI), u.reg_read(DX) & 0xFFFFFFFF))

        m.uc.hook_add(UC_HOOK_CODE, query, begin=active, end=active)
        m.uc.hook_add(UC_HOOK_CODE, lambda *_: self.capacity.append(a.avail), begin=capacity, end=capacity)
        m.uc.hook_add(UC_HOOK_CODE, enter, begin=pc, end=pc)
        m.uc.ctl_flush_tb()

    def pump(self, delta):
        m, a = self.m, self.audio
        m.timer += delta
        self.effects = None
        a.avail = 32
        m.uc.reg_write(self.reg, self.root)
        if self.rebuilt:
            m.uc.reg_write(SP, m.STACK_BASE + m.STACK_SIZE - 0x2010)
            m.uc.emu_start(self.begin, self.end, timeout=30_000_000)
            assert m.uc.reg_read(IP) == self.end
        else:
            stack = (emu.STACK + emu.STACK_SZ - 0x1000) & -16
            m.wq(stack + 0xA8, self.root)
            m.invoke_sparse(self.begin, stack=stack)
        self.snapshot("frame")
        effects = self.effects
        assert effects is not None and m.rq(self.backend - 8) == 0
        assert self.lookups == [0, 1, 0, 1, 1], self.lookups
        assert self.active == [(self.fm, m.u32(self.tick + 64))], self.active
        assert m.rq(self.fm - 8) == m.rq(self.tick - 8) == 0
        snapshot = a.snapshot()
        assert len(snapshot["humm"]) <= 1 and not a.frames
        calls = []
        for kind, arg in snapshot["calls"]:
            if kind in ("play", "playing", "free") and arg in effects:
                continue
            if kind == "new":
                assert arg not in effects and arg not in self.handles
                self.handles[arg] = len(self.handles) + 1
            if kind in ("new", "pump", "play", "free"):
                arg = self.handles[arg]
            calls.append((kind, arg))
        tracks = [(sid, self.handles[handle], phase, base, offset)
                  for sid, handle, phase, base, offset in snapshot["humm"]]
        assert self.capacity == [32 for k, _ in calls if k == "pump"], self.capacity
        return tracks, calls


# Values from the supplied Linux process. A missing buffer differs from an empty one.
A, B, BACK = 0x42000000, 0x4204125D, 0x4282092E
D1, D2 = 0x3DF5C288, 0x3E75C284
PLAN = [
    # Commands before one root slice, clock, active tick, player generation, base, phase, offset, writes, hidden.
    ("",     1,   None, 0,   0, 0,    0,  None, 0),
    ("N",   10,     67, 0,   0, 0,    0,  None, 0),
    ("N",   80,     67, 1,  80, 0,    0,  None, 0),
    ("T",   80,     67, 1,  80, A,   D1,    32, 0),
    ("T",   80,     67, 1,  80, A,   D1,  None, 1),
    ("NNN",380,    367, 1,  80, A,   D1,  None, 1),
    ("T",  380,    367, 1,  80, A,   D2,     0, 0),
    ("P",  310,    367, 0,   0, 0,    0,  None, 0),
    ("PP",  80,     67, 2,  80, 0,    0,  None, 0),
    ("T",   80,     67, 2,  80, A,   D1,    32, 0),
    ("T",   80,     67, 2,  80, A,   D1,  None, 1),
    ("N",  147,     67, 0,   0, 0,    0,  None, 1),
    ("NN", 380,    367, 3, 380, 0,    0,  None, 1),
    ("T",  380,    367, 3, 380, B,   D1,    32, 0),
    ("PPP", 80,     67, 3, 380, B,   D1,  None, 0),
    ("T",   80,     67, 3, 380, BACK,D2,    32, 0),
    ("N",  147,     67, 0,   0, 0,    0,  None, 0),
    ("NN", 380,    367, 4, 380, 0,    0,  None, 0),
    ("T",  380,    367, 4, 380, B,   D1,    32, 0),
    ("P",  310,    367, 0,   0, 0,    0,  None, 0),
    ("PP",  80,     67, 5,  80, 0,    0,  None, 0),
    ("T",   80,     67, 5,  80, A,   D1,    32, 0),
    ("+5s",380,     67, 0,   0, 0,    0,  None, 0),
    ("",   380,    367, 6, 380, B,   D1,    32, 0),
]


# Change the second long shot to the other team, keeping the same checkpoints.
SWITCH = PLAN[:5] + [
    ("NNN", 380, 367, 2, 380,          0,  0, None, 1),
    ("T",   380, 367, 2, 380, 0x41FFA144, D1,   32, 0),
]


def f32(v):
    return unpack("<I", pack("<f", v))[0]


def trial(path, switch):
    plan = SWITCH if switch else PLAN
    ref = Replay(None)
    source = Original(ref)
    with patch("replay_seek_tail.Player", Joined):
        player = Replay(path)
    target = player.m.attach(source, player.backend)
    for s, a in ((ref, source), (player, target)):
        s.open(switch)
        s.connect(a)
    print("root", *(f"{s.begin:#x}..{s.end:#x}" for s in (ref, player)))
    print("commands clock replay active player base phase    offset   frames hidden")

    def equal():
        row = ref.logs[-1]
        assert row == player.logs[-1], (row, player.logs[-1])
        pts = ref.points()
        assert pts == player.points(), ("active ticks or trajectory bytes", row["op"])
        if pts:
            sizes = tuple(len(pts[i][1]) // 16 for i in (107, 108))
            assert sizes in ((2134, 123), (123, 2286) if switch else (2286, 123)), sizes
        return row, pts

    equal()
    previous, buttons = 0, 0
    for ops, clock, active, gen, base, phase, offset, written, hidden in plan:
        delayed = ops == "+5s"
        for key in ("" if delayed else ops):
            buttons += 1
            for s in (ref, player):
                a = s.audio
                before = a.snapshot()
                a.actions.clear()
                s.step({"T": "toggle", "P": "previous", "N": "next"}[key])
                after = a.snapshot()
                assert before["humm"] == after["humm"]
                muted = int(s.logs[-1]["frozen"] is not None)
                assert [item for item in a.actions if item[0] == "mute"] == (
                    [["mute", muted]] if key == "T" else []
                )
                assert after["mute"] == ([0, muted] if key == "T" else before["mute"])
                assert not any(call[0] in ("pump", "buffer") for call in a.actions)
            equal()
        left, right = [s.pump(5_000_000_000 if delayed else 0) for s in (ref, player)]
        assert left == right, ("humm or synthetic frame bits", ops, clock)
        tracks, calls = left
        row, pts = equal()
        assert row["clock"] == clock and row["tick"] == (80 if delayed else clock)
        assert (row["frozen"] is None) == (written is not None or delayed)
        shooter = 108 if switch and active == 367 else 107
        if active is None:
            assert not pts
        else:
            assert pts[107][0] == pts[108][0] == active
            assert len(pts[shooter][1]) == (2134 if active == 67 else 2286) * 16
        assert source.snapshot()["mute"] == target.snapshot()["mute"] == [0, hidden]
        expect = [(shooter, gen, phase, f32(base), offset)] if gen else []
        assert tracks == expect, (tracks, expect)
        compact = [(k, len(v) if k == "buffer" else v) for k, v in calls]
        events = []
        if previous != gen:
            if gen:
                events += [("new", gen), ("rate", f32(16000)), ("seconds", f32(.1)), ("play", gen)]
            if previous:
                events.append(("free", previous))
        if written is not None:
            events += [("pump", gen), ("buffer", written)]
        assert compact == events, (compact, events)
        if previous and gen and previous != gen:
            assert switch and shooter == 108 and ops == "NNN"
            print("107 -> 108", compact)
        print(f"{ops or '-':>8} {clock:5} {row['tick']:6} {active or '-':>6} {gen:6} "
              f"{base:4} {phase:08x} {offset:08x} {str(written):>6} {hidden:6}")
        previous = gen
    print(f"OK {len(chain(switch))} synthetic events, {buttons} commands, {len(plan)} root slices, "
          f"{len(ref.handles)} humm players, {sum(r[-2] or 0 for r in plan)} synthetic stereo frames")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, required=True, action="append")
    args = parser.parse_args()
    reference = sha256((REF_DIR / "game/libgraphwarrust.so").read_bytes()).hexdigest()
    assert reference == ORIGINAL
    print("Linux reference", reference)
    if set(player_elf_machines(args.player).values()) != {62}:
        raise SystemExit("expected x86-64 Linux players")
    for path in args.player:
        trial(path, False)
        trial(path, True)


if __name__ == "__main__":
    main()

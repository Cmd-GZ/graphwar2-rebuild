"""Use the two Linux command dispatchers and offline replay sessions at the last checkpoint."""

import argparse
import gc
import gzip
from hashlib import sha256
import json
from pathlib import Path
from struct import pack, unpack
import struct

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86_const import X86_OP_MEM, X86_REG_R12, X86_REG_RBP, X86_REG_RBX, X86_REG_RIP, X86_REG_RSP
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ
from unicorn.x86_const import UC_X86_REG_R12 as R12, UC_X86_REG_R13 as R13, UC_X86_REG_RBP as BP
from unicorn.x86_const import UC_X86_REG_RBX as BX, UC_X86_REG_RSP as SP
import replay_injection_scope as injection
from event_codec_oracle import replay
from game_client_oracle import ClientRuntime, PROFILE, START, HIGH
from history_recording_pair import arm_owner
from legacy_room import called
from room_recorder_pair import RecorderSymbols
from linux_oracle import REF_DIR, SHA256, emu
from player_client_machine import PlayerRoom
from player_machine import Machine, DI, SI, DX, IP, backend_process_entry, client_process_entry, client_process_receiver, rustc_196
from replay_player_oracle import tables
from replay_reader_oracle import SNAPSHOT
from screenshot_lifetime import player_shift

FILE = SNAPSHOT / "1793897386"
SAMPLE_HASH = "0eb70f0886716dc5c64a1f00cb2d5cbd64fe57b1bce9beff0acea48320eab6ef"
T = 16_666_666
COMMANDS = {"toggle": b"play_pause", "next": "\u23ed".encode(), "previous": "\u23ee\ufe0e".encode()}


class Player(RecorderSymbols, PlayerRoom):
    def __init__(self, library):
        Machine.__init__(self, library)
        self.timer, self.seed = START, 12345
        self.profile = self.new(200, 8)
        self.wr(self.profile, pack("<QQQ", 8, 1, 0) + b"".join(self.string(x) for x in PROFILE) + bytes(8))

    def client_entry(self, frame, replay):
        if not self.legacy:
            return client_process_entry(self)
        assert frame is not None
        client = self.pick("::GraphwarGameClient>::process")
        for pc, owner in ((replay, "GraphwarReplayPlayer"), (client, "GraphwarGameClient")):
            assert pc == called(self, frame, arm_owner(owner) + "::process", 1)
        return client, client_process_receiver(self, client)

    def host(self, u, name):
        if name == "clock_gettime":
            self.wr(u.reg_read(SI), pack("<QQ", *divmod(self.timer, 10**9)))
            return 0
        return super().host(u, name)


def inline_frame(m, watch, slot):
    """Bracket the inlined backend using the two frame calls and the root borrow."""
    [start] = {
        pc for pc, name in m.symbols
        if "::GraphwarRootNode as " in name and name.endswith("::INode>::process")
    }
    end = min(pc for pc, _ in m.symbols if pc > start)
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True
    code = list(cs.disasm(m.rd(start, end - start), start))

    def target(i):
        if i.mnemonic == "call":
            [op] = i.operands
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                return m.relative_slots.get(i.address + i.size + op.mem.disp)

    [k] = [k for k, i in enumerate(code) if target(i) == watch["P"]]
    assert 16 <= k < len(code) - 2
    assert target(code[k + 2]) == watch["C"]
    ops = [(i.mnemonic, i.op_str) for i in code]
    # The video build may keep the backend in rbp while r13 holds a mask.
    [(j, reg, backend)] = [
        (j, root, held)
        for j in range(k - 16, k)
        for root, held in (("rbx", "r13"), ("r12", "r13"), ("rbp", "r13"),
                           ("rbx", "rbp"), ("r13", "rbp"))
        if ops[j] == ("mov", f"{held}, qword ptr [{root} + {slot:#x}]")
    ]
    # The video build can reload the root before jumping past replay input.
    if reg == "rbx":
        assert ("mov", "rbx, rdi") in ops[:10]
    elif reg == "r13":
        assert slot == 0x1668 and backend == "rbp"
        entry = ops[:10].index(("mov", "r13, rdi"))
        spill = "qword ptr [rsp + 8]"
        [save] = [n for n in range(j) if ops[n] == ("mov", f"{spill}, r13")]
        assert entry < save
        for i in code[entry + 1:save]:
            assert not {i.reg_name(r) for r in i.regs_access()[1]} & {"r13", "r13d", "r13w", "r13b"}
        [restore] = [n for n in range(save + 1, j) if ops[n:n + 2] == [
            ("mov", f"r13, {spill}"), ("je", f"{code[j].address:#x}")
        ]]
        assert ops[restore - 1] == ("cmp", "dword ptr [r14], -1")
        assert ops[j - 1] == ("jmp", f"{code[restore - 1].address:#x}")
        for i in code[save + 1:restore]:
            if i.mnemonic != "call":
                assert X86_REG_RSP not in i.regs_access()[1]
            for op in i.operands:
                if op.type == X86_OP_MEM and op.mem.base == X86_REG_RSP:
                    if op.mem.disp < 16 and op.mem.disp + op.size > 8:
                        assert (i.mnemonic, i.op_str) == ("mov", f"r13, {spill}")
    else:
        assert ("mov", "r12, rdi") in ops[:10]
        reload_at = j - 1
        if reg == "rbp":
            assert ops[j - 2] == ("cmp", "dword ptr [rbp + 0xa0], 3") and code[j - 1].mnemonic == "jne"
            reload_at = j - 3
        spill = "qword ptr [rsp + 0x28]" if reg == "rbp" else "qword ptr [rsp + 0x30]"
        assert ops[reload_at] == ("mov", f"{reg}, {spill}")
        [save] = [i for i in range(reload_at) if ops[i] == ("mov", f"{spill}, r12")]
        entry = ops.index(("mov", "r12, rdi"))
        assert entry < save and not any(X86_REG_R12 in i.regs_access()[1] for i in code[entry + 1 : save])
    assert ops[j + 1] == ("cmp", f"qword ptr [{backend} + 0x10], 0") and code[j + 2].mnemonic == "jne"
    assert ("mov", f"qword ptr [{backend} + 0x10], 0xffffffffffffffff") in ops[j + 3 : k]

    # A different root arm may release a different borrow before the backend does.
    broker = m.pick("::GraphwarServerBrokerHandler>::process")
    [tail] = [n for n in range(k + 3, len(code)) if target(code[n]) == broker]
    stop = code[tail + 1]
    assert ops[tail - 3 : tail] == [
        ("cmp", f"qword ptr [{backend} + 0x240], 0"),
        ("je", f"{stop.address:#x}"),
        ("lea", f"rdi, [{backend} + 0x240]"),
    ]
    assert ops[tail + 1] == ("inc", f"qword ptr [{backend} + 0x10]")

    if backend == "rbp":
        if reg == "rbx":
            entry = ops.index(("mov", "rbx, rdi"))
            assert not any(X86_REG_RBX in i.regs_access()[1] for i in code[entry + 1 : j])
        assert not any(X86_REG_RBP in i.regs_access()[1] for i in code[j + 1 : tail + 1])
        empty_reads = [
            ("lea", "r12, [rbp + 0x128]"),
            ("mov", "rax, qword ptr [rbp + 0x128]"),
        ]
        [empty] = [
            n for n in range(k + 3, tail - 4)
            if ops[n : n + 2] == empty_reads
            and ops[n + 4] == ("jmp", f"{code[tail - 3].address:#x}")
        ]
        assert ops[j + 3 : j + 8] == [
            ("movabs", "r13, 0x7fffffffffffffff"),
            ("mov", "qword ptr [rbp + 0x10], 0xffffffffffffffff"),
            ("lea", "r15, [rbp + 0x18]"),
            ("cmp", "qword ptr [rbp + 0x1f8], 0"),
            ("je", f"{code[empty].address:#x}"),
        ]
        assert ops[k - 5] == ("lea", "r14, [rbp + 0x1f8]")
        assert ops[k - 2 : k] == [("mov", "rdi, r15"), ("mov", "rsi, r14")]
        assert ops[k + 1] == ("mov", "rdi, r14")
    return code[j].address, stop.address + stop.size, {"rbx": BX, "r12": R12, "rbp": BP, "r13": R13}[reg]


class Run:

    def __init__(self, rebuilt):
        self.rebuilt = rebuilt
        self.ns_none = 1_000_000_000 if not rebuilt or rustc_196(rebuilt) else 0xFFFFFFFF
        self.m = m = Player(rebuilt) if rebuilt else ClientRuntime(12345, None, True)
        self.commands = []
        self.injected = []
        self.ranges = []
        self.logs = []
        self.call = m.invoke if rebuilt else m.invoke_sparse
        self.client_receiver = DI
        self.frame_end = None
        if rebuilt:
            backend_new = m.pick("::GraphwarBackend>::new")
            self.start = m.pick("::GraphwarBackend>::start_client_to_replay")
            self.decode = m.pick("::GraphwarEvent>::deserialize")
            self.command = m.pick("::GraphwarRootNode>::process_button_pressed")
            receive = m.pick("::GraphwarRemoteEventHandler>::handle_server_remote_event")
            watch = {
                name: m.pick("::GraphwarReplayPlayer>::" + method)
                for name, method in (
                    ("next", "go_to_next_checkpoint"),
                    ("previous", "go_to_previous_checkpoint"),
                    ("toggle", "toggle_pause"),
                    ("P", "process"),
                    ("I", "inject_events"),
                )
            }
            self.frame = backend_process_entry(m)
            watch["C"], self.client_receiver = m.client_entry(self.frame, watch["P"])
            # Check the permissions callback store and the video writer symbol.
            shift = player_shift(m, m.pick("::GraphwarRootNode>::request_permissions_result"))
            mode, slot = 0x204 + shift, 0x168 + shift
            if self.frame is None:
                self.frame, self.frame_end, self.frame_root = inline_frame(m, watch, slot)
        else:
            # Let the original RandomState accessors share one ELF TLS block.
            for pc in (0x3E6260, 0x47B5B0, 0x45E360):
                del m.hook_funcs[pc]
            tls = m.alloc(65536)

            def resolve(u):
                off = m.rq(u.reg_read(DI) + 8)
                assert off < 65536
                return tls + off

            m.hook(0x94ECD0, resolve)
            assert m.rq(0x9BC468) == 0x518400
            backend_new = 0x515B30
            self.start, self.decode, self.command, self.frame = 0x514F20, 0x5041B0, 0x3B0830, 0x515DC0
            receive = 0x3E2830
            watch = dict(
                next=0x3D68B0, previous=0x3D6BB0, toggle=0x3D6080, P=0x3D7380, I=0x3D61A0, C=0x518400
            )
            mode, slot = 0x1704, 0x1668
        # Only the mode and backend are live. Optional Godot/audio/plane handles stay absent.
        self.mode, self.slot = mode, slot
        self.root = m.alloc(0x1800)
        m.wr(self.root, bytes(0x1800))
        m.wr(self.root + mode, b"\x04")
        self.backend = b = m.alloc(632) + 24
        m.wr(b - 24, pack("<3Q", 2, 1, 0) + bytes(608))
        m.wr(self.root + slot, pack("<Q", b - 24))
        self.call(backend_new, b, m.profile)
        assert m.rq(b + 0x1D0) == m.profile and m.rq(b) == 2
        self.client = b + 0x1E0
        # Only the old root closure captures a mutable ticks_stepped counter.
        self.frame_args = (b, m.alloc(4)) if self.client_receiver == SI else (b,)
        for name, pc in dict(**watch, E=receive).items():
            m.uc.hook_add(UC_HOOK_CODE, self.record, begin=pc, end=pc, user_data=name)
        m.uc.ctl_flush_tb()

    def record(self, u, pc, *args):
        label = args[-1]
        m, b = self.m, self.backend
        if self.frame_end is not None and label in ("P", "C"):
            assert m.rq(b - 8) == injection.MASK
        if label == "E":
            assert u.reg_read(SI) == self.client
            self.injected.append((m.rq(b + 8), m.rq(u.reg_read(DI)) - HIGH, m.u32(b + 88)))
        else:
            if self.rebuilt and label == "toggle" and u.reg_read(DI) == self.root:
                # toggle_pause can omit its unused &self. Verify the held backend and client.
                assert u.reg_read(BX) == m.rq(self.root + self.slot) == b - 24
                assert m.rq(b - 8) == injection.MASK and u.reg_read(SI) == self.client
            else:
                receiver = self.client_receiver if label == "C" else DI
                assert u.reg_read(receiver) == (self.client if label == "C" else b)
            self.commands.append(label)
            if label == "I":
                assert u.reg_read(DX) & 0xFFFFFFFF in (126, 263, 314)
                self.ranges.append((u.reg_read(SI), u.reg_read(DX) & 0xFFFFFFFF))

    def open(self):
        m, b = self.m, self.backend
        ts = [json.loads(line)["tick"] for line in gzip.decompress(FILE.read_bytes()).splitlines()]
        n = len(ts)
        assert n == 77
        incoming, buf = m.alloc(24), m.alloc(n * 80)
        m.wr(incoming, pack("<3Q", n, buf, n))
        for i, (t, payload) in enumerate(zip(ts, replay(FILE), strict=True)):
            a = m.alloc(len(payload))
            m.wr(a, payload)
            self.call(self.decode, buf + 80 * i, a, len(payload))
            assert HIGH <= m.rq(buf + 80 * i) < HIGH + 74, i
            m.wr(buf + 80 * i + 72, pack("<II", t, 0))
        self.call(self.start, b, incoming)
        assert m.rq(b + 24) == buf and m.rq(b + 32) == n
        assert tables(m, b) == dict(checkpoints=[126, 263, 314], clips=[6, 314])
        self.queue = m.rq(self.client)
        m.modules = self.client + 64
        assert m.rq(m.rq(m.modules) + 48) == 22
        if self.rebuilt:
            m.handler = self.client + 8
            assert m.rq(m.handler) == self.queue
            assert m.u32(m.pick("::GraphwarIdMaker>::get_unique_id::CURRENT_ID")) == 70
            self.tick, self.gsm = m.manager("tick_handler"), m.manager("game_state_manager")
        else:
            assert len(m.registry) == 22 and len(m.subscriptions) == 69
            self.tick, self.gsm = m.registry[0][-1] + 24, m.registry[6][-1] + 24
        self.snapshot("open")

    def step(self, op, dt=0):
        m = self.m
        m.timer += dt
        if op == "frame":
            if self.frame_end is None:
                self.call(self.frame, *self.frame_args)
            else:
                m.uc.reg_write(self.frame_root, self.root)
                m.uc.reg_write(SP, m.STACK_BASE + m.STACK_SIZE - 0x2010)
                m.uc.emu_start(self.frame, self.frame_end, timeout=30_000_000)
                assert m.uc.reg_read(IP) == self.frame_end and m.rq(self.backend - 8) == 0
            assert self.commands == ["P", "C"], self.commands
        else:
            cmd = COMMANDS[op]
            p = m.alloc(len(cmd))
            m.wr(p, cmd)
            self.call(self.command, self.root, p, len(cmd))
            assert self.commands in ([op], [op, "I"]), self.commands
        self.snapshot(op)

    def cursor(self):
        assert self.m.rq(self.backend) == 1
        return self.m.rq(self.backend + 8)

    def snapshot(self, op):
        m, b, c = self.m, self.backend, self.tick

        def time_at(addr):
            sec, ns = unpack("<QI", m.rd(addr, 12))
            if ns == self.ns_none:
                return None
            assert ns < 1_000_000_000, (hex(addr), ns)
            return 10**9 * sec + ns

        lock = time_at(c + 32)
        assert m.rq(b - 8) == m.rq(c - 8) == m.rq(self.queue + 16) == 0
        assert m.rd(self.root + self.mode, 1) == b"\x04"
        row = dict(
            op=op,
            ns=m.timer - START,
            tick=m.u32(b + 88),
            clock=m.u32(c + 64),
            cursor=self.cursor(),
            state=m.rd(self.gsm + 288, 1)[0],
            frozen=None if lock is None else lock - START,
            base=time_at(c) - START,
            elapsed=time_at(c + 16),
            queues=[m.rq(self.queue + 48), m.rq(self.queue + 72)],
            calls=self.commands,
            ranges=self.ranges,
            events=self.injected,
        )
        self.logs.append(row)
        self.commands, self.ranges, self.injected = [], [], []
        return row


CASES = {
    # The same pause command and the same wall-clock time on each side of the optional frame.
    "deadline": (0, "toggle", True),
    "overdue-paired": (1, "toggle", False),
    "overdue-split": (1, "toggle", True),
    # Next at EOF has no target, but still freezes the clock.
    "overdue-next-paired": (1, "next", False),
    "overdue-next-split": (1, "next", True),
}


def trial(rebuilt, name):
    extra, freeze, split = CASES[name]
    game = Run(rebuilt)
    try:
        game.open()
        game.step("frame")
        game.step("next")
        game.step("frame")
        game.step("next")
        game.step("frame")
        game.step("toggle", 1_300_000_000)
        game.step("frame", T + extra)
        game.step(freeze)
        if split:
            game.step("frame")
        game.step("previous")
        game.step("frame")
        game.step("frame", 1_000_000_000)
        game.step("previous")
        game.step("frame")
    except Exception:
        print("failed", name, hex(game.m.uc.reg_read(IP)))
        raise
    return game.logs


def check(rows, name):
    extra, freeze, split = CASES[name]

    def state(i):
        x = rows[i]
        return x["tick"], x["clock"], x["cursor"], x["state"]

    assert state(0) == (126, 126, 69, 4)
    assert state(1) == (126, 126, 73, 5)
    assert state(3) == (263, 263, 74, 5)
    assert state(4) == (314, 314, 74, 5)
    assert state(5) == (314, 314, 76, 6)
    assert [e[0] for r in rows[:6] for e in r["events"]] == list(range(77))
    assert rows[5]["frozen"] == 0 and rows[6]["frozen"] is None
    assert state(7) == state(8) == (314, 314 + extra, 76, 6)
    assert rows[7]["elapsed"] - rows[6]["elapsed"] == extra * T
    assert rows[7]["frozen"] is None and rows[8]["frozen"] == 1_300_000_000 + T + extra
    assert rows[8]["calls"] == [freeze] and rows[8]["ranges"] == []
    i = 9 + int(split)
    before = state(i - 1)
    assert before == (314 + extra * split, 314 + extra, 76, 6)
    dest = 314 if extra and split else 263
    assert rows[i]["ranges"] == [(0, dest)]
    assert [e[0] for e in rows[i]["events"]] == list(range(75))
    assert state(i) == (dest, dest, 74, 5)
    assert [e[0] for e in rows[i + 1]["events"]] == ([75, 76] if dest == 314 else [])
    assert state(i + 1) == state(i + 2) == (state(5) if dest == 314 else state(3))
    assert rows[i + 2]["frozen"] == rows[8]["frozen"]
    assert rows[i + 2]["ns"] - rows[i + 1]["ns"] == 1_000_000_000
    assert state(i + 4) == (state(3) if dest == 314 else state(1))
    return before[:2], dest, state(i + 1)[-1], state(i + 4)[0]


ROWS = ((1, 5), (2, 5), (2, 5), (3, 5))


def lookup(path, mode, duplicate):
    case = injection.Case("two", "", rows=ROWS, op=mode, clock=2, index=3)
    trial = injection.Run(path, case)
    m = trial.m
    p = trial.obj
    addr = m.rq(p + 48)
    assert m.rq(p + 56) == 3
    assert m.rd(addr, 12) == struct.pack("<3I", 1, 2, 3)
    if duplicate:
        addr = m.alloc(16)
        m.wr(addr, struct.pack("<4I", 1, 2, 2, 3))
        m.wr(p + 40, injection.pack(4, addr, 4))
    acc = []

    def read(uc, kind, loc, width, value, _):
        assert width == 4
        acc.append((loc - addr) // 4)

    m.uc.hook_add(UC_HOOK_MEM_READ, read, begin=addr, end=addr + 4 * m.rq(p + 56) - 1)
    out = trial.run()
    assert out["panic"] is None
    assert m.rq(trial.h) == 1
    return {
        "read_indices": acc,
        "injection": [i[:2] for i in out["injections"]],
        "cursor_player_clock": out["result"][:3],
        "frozen": out["result"][4],
    }


def check_search(path):
    # Only the patched table can contain duplicates. Both constructors de-duplicate.
    for mode in ("previous", "next"):
        for duplicate in (False, True):
            ref = lookup(None, mode, duplicate)
            obs = lookup(path, mode, duplicate)
            assert ref["frozen"]
            assert ref["injection"] == ([(0, 2 if duplicate else 1)] if mode == "previous" else [(3, 3)])
            assert obs == ref, (mode, duplicate, ref, obs)
            print(mode, "forced duplicate" if duplicate else "deduplicated", ref)
            gc.collect()


def check_mode(path):
    """With the same backend installed, only replay mode may read it for next."""
    run = Run(path)
    run.open()
    run.step("frame")
    m, root, reads = run.m, run.root, []

    def observe(u, kind, address, width, *_):
        reads.append((address - root, width, int.from_bytes(m.rd(address, width), "little")))

    m.uc.hook_add(UC_HOOK_MEM_READ, observe, begin=root, end=root + 0x17ff)
    m.uc.ctl_flush_tb()
    cmd = COMMANDS["next"]
    p = m.alloc(len(cmd))
    m.wr(p, cmd)
    m.wr(root + run.mode, b"\0")
    run.call(run.command, root, p, len(cmd))
    assert reads == [(run.mode, 1, 0)] and not run.commands and not run.injected
    assert (m.u32(run.backend + 88), m.rq(run.backend + 8)) == (126, 73)
    reads.clear()
    m.wr(root + run.mode, b"\x04")
    run.step("next")
    assert reads == [(run.mode, 1, 4), (run.slot, 8, run.backend - 24)]
    assert run.logs[-1]["calls"] == ["next", "I"]
    assert (m.u32(run.backend + 88), m.rq(run.backend + 8)) == (263, 74)
    print(f"next reads mode {run.mode:#x} and backend {run.slot:#x}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--trace", action="store_true", help="Include full validated reference observations."
    )
    parser.add_argument("--player", type=Path, required=True, help="Unstripped Linux player with or without video")
    args = parser.parse_args()
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    if not __debug__:
        parser.error("Assertions required")
    assert sha256(Path(emu.SO).read_bytes()).hexdigest() == SHA256
    assert sha256(FILE.read_bytes()).hexdigest() == SAMPLE_HASH
    print("Linux reference", SHA256)
    print("Frozen replay", FILE.name, SAMPLE_HASH)
    check_search(args.player)
    for path in (None, args.player):
        check_mode(path)
        gc.collect()
    logs = {}
    for name in CASES:
        ref = trial(None, name)
        gc.collect()
        candidate = trial(args.player, name)
        gc.collect()
        for i, (a, b) in enumerate(zip(ref, candidate, strict=True)):
            assert a == b, (name, i, {k: (a[k], b[k]) for k in a if a[k] != b[k]})
        clocks, target, st, again = check(ref, name)
        logs[name] = ref
        print(
            name,
            len(ref),
            "boundaries matched, previous from player/clock",
            clocks,
            "->",
            target,
            "state after frame",
            st,
            "previous again ->",
            again,
        )
        if args.trace:
            print(json.dumps({name: ref}, ensure_ascii=False, separators=(",", ":")))
    # The paired/split contrast must arise after the same prefix. At identical elapsed
    # time, substituting the clock for the player's tick would incorrectly select 314.
    for prefix in ("overdue-", "overdue-next-"):
        a, b = logs[prefix + "paired"], logs[prefix + "split"]
        assert a[:9] == b[:9] and a[9]["ns"] == b[10]["ns"]
        assert a[9]["tick"] != b[10]["tick"]
    for suffix in ("paired", "split"):
        a, b = logs["overdue-" + suffix], logs["overdue-next-" + suffix]
        assert a[:8] == b[:8] and a[9:] == b[9:]
    print("PASS", sum(map(len, logs.values())), "paired boundaries in", len(logs), "traces")


if __name__ == "__main__":
    main()

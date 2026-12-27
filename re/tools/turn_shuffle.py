#!/usr/bin/env python3
"""Check the native shuffle, handle lifetimes and offset selection at start_game."""
import argparse
from pathlib import Path
import random

if not __debug__:
    raise SystemExit("turn_shuffle needs assertions. Run without -O or -OO.")

from unicorn.x86_const import UC_X86_REG_RAX as AX, UC_X86_REG_RIP as IP, UC_X86_REG_RSP as SP

from linux_oracle import ROOT, jsonl
from turn_manager_oracle import Oracle, DI, SI, DX

SIZES = (0, 1, 2, 3, 4, 5, 7, 9, 12, 20)
HANDLES = (0x46fa68, 0x46fa7e, 0x46fa98, 0x46fd8e, 0x46fda3, 0x46fdbb)
SHUFFLE = '<[u32] as rand::seq::SliceRandom>::shuffle::<rand::rngs::thread::ThreadRng>'


def observe_shuffle(m, original, callback):
    """Read the player slice and the ThreadRng Rc before any shuffle draw."""
    from unicorn import UC_HOOK_CODE

    def hook(pc, observe):
        m.uc.hook_add(UC_HOOK_CODE, observe, begin=pc, end=pc)

    if original or any(name == SHUFFLE for _, name in m.symbols):
        def entry(u, *_):
            callback(u.reg_read(DI), u.reg_read(SI), m.rq(u.reg_read(DX)))

        hook(0x483290 if original else m.one(SHUFFLE), entry)
        return

    # The video build can inline the shuffle. Follow the Vec out-pointer
    # through collection and read the first thread_rng return in this method.
    from capstone import Cs, CS_ARCH_X86, CS_MODE_64

    method = '::GraphwarTurnManager>::initialize_players_turns'
    start = m.pick(method)
    end = min(pc for pc, _ in m.symbols if pc > start)
    collect = m.pick(method + '::{closure#0}>>>::from_iter')
    rng = m.one('rand::rngs::thread::thread_rng')
    outputs = []

    def collecting(u, *_):
        assert not outputs
        outputs.append(u.reg_read(DI))

    def ready(u, *_):
        (vec,) = outputs
        outputs.clear()
        assert m.rq(vec) >= m.rq(vec + 16) > 0
        callback(m.rq(vec + 8), m.rq(vec + 16), u.reg_read(AX))

    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    draws, collectors = [], []
    for pc, size, op, arg in cs.disasm_lite(m.rd(start, end - start), start):
        if op == 'call' and arg == hex(collect):
            collectors.append(pc)
        if op == 'call' and m.rd(pc, 2) == b'\xff\x15':
            slot = pc + size + int.from_bytes(m.rd(pc + 2, 4), 'little', signed=True)
            if m.rq(slot) == rng:
                draws.append(pc + size)
    assert len(draws) == 2, draws
    # Three Map<Keys> collectors may share a single body.
    (site,) = collectors
    assert site < draws[0]
    hook(site, collecting)
    hook(draws[0], ready)


class Shuffle(Oracle):
    def __init__(self):
        super().__init__()
        assert self.rq(0x9bb290) == 0x750180
        assert self.rd(0x19f578, 8) == bytes.fromhex('000000000000a03c')  # 2^-53
        self.samples, self.bound, self.rotations = [], [], []
        for pc in (*HANDLES, 0x483321, 0x46fe82, 0x46fe62, 0x46fe9a):
            self.trace(pc, self.record)

    def record(self, uc, pc):
        if pc == 0x483321:  # Current Fisher-Yates bound, including retried draws.
            from unicorn.x86_const import UC_X86_REG_RBP
            self.bound.append(uc.reg_read(UC_X86_REG_RBP))
            return
        held = self.u32(self.a + 16)
        order = self.vec(self.a + 24)
        assert held == int(pc >= 0x46fd8e) and not self.rq(self.p - 8)
        if pc in HANDLES:
            self.samples.append((pc, self.rq(self.rng), self.rq(self.rng + 0x110)))
            if pc == 0x46fa7e:
                assert self.rq(uc.reg_read(DX)) == self.rng
                assert uc.reg_read(SI) == len(self.players)
            if pc == 0x46fda3:
                assert uc.reg_read(DI) == self.rng + 16
                self.rotations.append(order)
        elif pc == 0x46fe82:
            assert self.rotations[-1] == order
            assert uc.reg_read(DI) == self.rq(self.a + 32)
            assert uc.reg_read(SI) == uc.reg_read(DI) + 4
            assert uc.reg_read(DX) == 4 * (len(order) - 1)
        elif pc == 0x46fe62:
            previous = self.rotations[-1]
            assert order == previous[1:] + previous[:1]
            self.rotations.append(order)
        else:
            assert order == self.rotations[-1]

    def run_case(self, n, words):
        teams = [(i + 1, i % 2) for i in range(n)]
        case = self.start_game(teams, [], words)
        step, = case['steps']
        draws = len(step['words']) - 2
        assert len(self.bound) == draws
        assert list(dict.fromkeys(self.bound)) == list(range(n, 1, -1))
        refs = self.samples[0][1]
        assert self.samples == list(zip(HANDLES, [refs, refs+1, refs] * 2,
                                        [0, 0, draws, draws, draws, draws+2], strict=True))
        shift = int((self.rotation >> 11) * 2.0**-53 * n)
        assert len(self.rotations) == shift + 1 and self.rotations[-1] == step['before']['order']
        return dict(bounds=self.bound, interleaved=self.rotations[0], shift=shift, **case)


class MissingTeam(Oracle):
    """Keep a player in the input map but skip its team registration."""
    def invoke(self, addr, *args, **kwargs):
        if addr == 0x3c17d0 and args[1] == 1:
            return 0
        return super().invoke(addr, *args, **kwargs)


def missing_team():
    vm = MissingTeam()
    states = []

    def visit(uc, pc):
        n = uc.reg_read(AX)
        p = vm.rq(uc.reg_read(SP) + 0x50)
        assert n <= 2
        states.append(([vm.u32(p + 4*i) for i in range(n)], vm.u32(vm.a + 16), vm.vec(vm.a + 24)))
        if len(states) == 5:
            uc.emu_stop()

    vm.trace(0x46fb2d, visit)
    try:
        vm.start_game([(1, 0), (2, 1)], [], [0] * 64)
    except AssertionError:
        if vm.uc.reg_read(IP) != 0x46fb2d:
            raise
    assert states == [([1, 2], 1, [])] + [([1], 1, [2])] * 4


def check_names(library):
    from function_collectors import symbols
    from macos_closures import direct_calls
    from macos_symbols import images
    from turn_initialization_oracle import GSM, TURN

    owner = '<' + TURN + 'GraphwarTurnManager>::'
    methods = (owner + 'initialize_players_turns', owner + 'initialize_soldiers_turns',
               GSM + 'remove_all_players')
    rebuilt = set(symbols(library).values()) if library else set()
    for arch, image in images().items():
        aliases = set()
        for method in methods:
            name, = [s for s in image.names if 'Map<std::collections::hash::map::Keys<u32, u32>' in s
                     and method + '::{closure#0}' in s and s.endswith('>>::from_iter')]
            aliases.add(image.one(name))
            if library:
                assert name.replace('graphwarrust::', 'gw2_rebuild::') in rebuilt, name
        collect, = aliases
        shuffle = image.one(SHUFFLE)
        seq = [(pc, dst) for pc, dst in direct_calls(image, image.one(GSM + 'start_game'))
               if dst in (collect, shuffle)]
        assert [dst for pc, dst in seq] == [collect, shuffle, collect]
        assert seq[1] == {'x86_64': (0x1803d0, 0xddfb0), 'arm64': (0x86e70, 0x145d94)}[arch]
    if library:
        dev = SHUFFLE.replace('rand::rngs::thread::ThreadRng', 'gw2_rebuild::_scaffold::server_scope::RoomStream')
        assert len({SHUFFLE, dev} & rebuilt) == 1
        print(f'{library}: three Map<Keys> collectors, ' + (SHUFFLE if SHUFFLE in rebuilt else dev))


def cases():
    for n in SIZES:
        rng = random.Random(n + 127)
        yield Shuffle().run_case(n, [rng.getrandbits(32) for _ in range(64)])
    # The same four-player shuffle followed by offsets just below, at, and above 1/2.
    for bits in (2**63 - 1, 2**63, 2**63 + 2048, 2**64 - 1):
        yield Shuffle().run_case(4, [0] * 3 + [bits & 0xffffffff, bits >> 32] + [0] * 59)


def check_handles(rlib):
    """Count real thread_rng calls in our own non-PIE, x86_64 Linux debug harness."""
    import os
    import re
    import subprocess
    import tempfile
    from function_collectors import symbols

    with tempfile.TemporaryDirectory() as tmp:
        harness = Path(tmp) / 'turn_rng'
        subprocess.run(['rustc', '--edition=2021', '-C', 'relocation-model=static', '-g',
                        '--extern', f'gw2_rebuild={rlib}', '-L', f'dependency={rlib.parent / "deps"}',
                        Path(__file__).with_name('turn_rng_trace.rs'), '-o', harness], check=True)
        table = symbols(harness)

        def one(name):
            pc, = (addr for addr, symbol in table.items() if symbol == name)
            return pc

        commands = harness.with_suffix('.gdb')
        commands.write_text(f"""set pagination off
set disable-randomization off
set $calls=0
break *{one('start_sample'):#x}
commands
silent
set $calls=0
continue
end
break *{one('rand::rngs::thread::thread_rng'):#x}
commands
silent
set $calls=$calls+1
continue
end
break *{one('end_sample'):#x}
commands
silent
printf "size=%u calls=%u\\n", $rdi,$calls
continue
end
run
""")
        log = subprocess.check_output(['gdb', '-q', '-nx', '-batch', '-iex', 'set auto-load off',
                                       '-iex', 'set debuginfod enabled off', '-x', commands, harness],
                                      env=dict(os.environ, DEBUGINFOD_URLS='', LC_ALL='C'),
                                      text=True, stderr=subprocess.STDOUT, timeout=90)
        samples = re.findall(r'^size=(\d+) calls=(\d+)$', log, re.M)
        if samples != [(str(n), '2') for n in SIZES] or 'exited normally' not in log:
            raise ValueError(log)
        print(f'{rlib}: thread_rng x 2 at all {len(samples)} sizes')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--check', action='store_true')
    parser.add_argument('--library', type=Path, help='optional debug library with unmerged symbols')
    parser.add_argument('--rlib', type=Path, help='trace a debug rlib with rustc and GDB on Linux x86_64')
    args = parser.parse_args()
    check_names(args.library)
    if args.rlib:
        check_handles(args.rlib)
    missing_team()
    rows = list(cases())
    assert [row['shift'] for row in rows[-4:]] == [1, 2, 2, 3]
    jsonl(ROOT / 'fixtures/turn_shuffle_truth.jsonl', rows, args.write)
    print('draws, rotations:', [(len(r['bounds']), r['shift']) for r in rows])


if __name__ == '__main__':
    main()

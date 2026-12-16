#!/usr/bin/env python3
"""Trace 2.0.60 Linux registrations and the first typed dispatch of each wrapper.

Method metadata comes from the original executable, not the rebuilt Rust
signatures. Compare names, parameters and properties against Godot ClassDB.
The virtual-call wrappers include compiler defaults and duplicate ready paths.
"""
from collections import Counter
import json
from pathlib import Path
import struct

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'fixtures/classdb_bindings.tsv'
REGISTRARS = {
    0x3b7150: 'GraphwarRootNode',
    0x4d9830: 'EntityDrawer',
    0x4d98d0: 'GraphwarSetupControl',
    0x4d9b00: 'GraphwarPlane',
    0x4e4ac0: 'GraphwarButton',  # two properties and their four accessors
    0x5005b0: 'PlayerShowcase',  # keep the historical location row, C-23
    0x500810: 'GraphwarFunctionInput',
    0x5009f0: 'GraphwarButton',
    0x500b60: 'GraphwarAdSwitch',
}


def api_table():
    rows = [json.loads(line) for line in (OUT.parent / 'classdb_truth.jsonl').read_text().splitlines()]
    return {row['name']: row for row in rows if 'name' in row}


def target(ctx, pc, size, offset):
    return pc + size + struct.unpack('<i', ctx.read(pc + offset, 4))[0]


def literal(ctx, pc):
    # lea rax,[rip+disp32]; mov [rsp+k],rax; mov qword [rsp+k+8],len
    code = ctx.read(pc, 21)
    if (code[:3] != b'\x48\x8d\x05' or code[7:11] != b'\x48\x89\x44\x24'
            or code[12:16] != b'\x48\xc7\x44\x24' or code[11]+8 != code[16]):
        return None
    n = struct.unpack_from('<I', code, 17)[0]
    if 0 < n <= 120:
        return ctx.read(target(ctx, pc, 7, 3), n).decode()


def sites(ctx):
    api = api_table()
    roles = Counter()
    for start, n in ctx.fde_ranges:
        if n == 0x5a:
            path = literal(ctx, start+14)
            if not path or not path.startswith('graphwarrust::'):
                continue
            _, module, owner = path.split('::')
            assert owner in api
            assert ctx.read(start+0x48, 3) == b'\x48\x8d\x3d'
            message = target(ctx, start+0x48, 7, 3)
            assert b'called on a placeholder instance' in ctx.read(message, 56)
            assert ctx.read(start+0x54, 2) == b'\xff\x15'
            assert target(ctx, start+0x54, 6, 2) == 0x9ba698
            roles['placeholder'] += 1
            yield start, owner, 'placeholder', module, message, None
            continue
        if n == 0xb6:
            kind, off, call = 'ptrcall', 0x22, 0x77
        elif n == 0xf0:
            kind, off, call = 'varcall', 0x2f, 0x98
        else:
            continue
        owner = literal(ctx, start+off)
        if owner not in api:
            continue
        name = literal(ctx, start+off+21)
        assert name and ctx.read(start+call, 1) == b'\xe8'
        dispatch = target(ctx, start+call, 5, 1)
        assert ctx.fde_extent(dispatch)[0] == dispatch
        registrar = None
        if name in api[owner]['methods']:
            if owner == 'GraphwarButton':
                registrar = 0x4e4ac0 if name.startswith(('get_', 'set_')) else 0x5009f0
            else:
                registrar, = (a for a, k in REGISTRARS.items() if k == owner)
        else:
            assert kind == 'ptrcall' and name in ('ready', 'draw', 'process', 'gui_input')
            kind = 'virtual'
        roles[kind] += 1
        yield start, owner, kind, name, dispatch, registrar
    assert roles == {'placeholder': 11, 'ptrcall': 25, 'varcall': 25, 'virtual': 42}, roles


def render(rows):
    lines = ['addr\tclass\trole\tmethod_or_module\tdispatch_or_message\tregistrar']
    lines += [f'{a:#x}\t{k}\t{kind}\t{name}\t{d:#x}\t{hex(r) if r else "-"}'
              for a, k, kind, name, d, r in rows]
    return '\n'.join(lines) + '\n'


def registration_machine(rows):
    """Run the original registration code up to the Godot method/property sinks."""
    # Import the private emulator only for direct execution, not for triage.
    from linux_oracle import LinuxOracle
    from unicorn.x86_const import UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI
    from unicorn.x86_const import UC_X86_REG_RDX as DX, UC_X86_REG_RCX as CX
    from unicorn.x86_const import UC_X86_REG_R8 as R8, UC_X86_REG_R9 as R9

    class Register(LinuxOracle):
        def __init__(self):
            super().__init__()
            self.hook(self.rq(0x9bab28), self.intern)
            self.hook(self.rq(0x9bae08), self.metadata)
            self.hook(self.rq(0x9bab30), self.register)
            self.hook(0x4de210, self.property)
            for pc in (0x501b30, 0x502230, 0x4dae60, 0x3b9f60):
                self.hook(pc, lambda _: 0)
            for pc in {d for _, _, kind, _, d, _ in rows if kind != 'placeholder'}:
                self.hook(pc, self.dispatch)
            self.methods = {}
            self.props = {}
            self.reached = []

        def string(self, uc, reg, length):
            return self.rd(uc.reg_read(reg), uc.reg_read(length)).decode()

        def intern(self, uc):
            self.name = self.string(uc, DI, SI)
            self.args = []
            return 0x123456

        def metadata(self, uc):
            if uc.reg_read(CX):
                self.args.append(self.string(uc, DX, CX))
            self.wr(uc.reg_read(DI), bytes(48))

        def property(self, uc):
            name, get, set_ = (self.string(uc, x, y) for x, y in ((DI, SI), (DX, CX), (R8, R9)))
            assert (get, set_) == ('get_' + name, 'set_' + name)
            assert (self.owner, name) not in self.props
            self.props[self.owner, name] = self.pc

        def register(self, uc):
            p = uc.reg_read(DI)
            assert self.rq(p+0x70) == 0x123456 and self.rq(p+0x50) == len(self.args)
            assert self.args == [a['name'] for a in api[self.owner]['methods'][self.name]['args']]
            for role, offset in [('varcall', 0x78), ('ptrcall', 0x80)]:
                a = self.rq(p+offset)
                assert a not in self.methods
                self.methods[a] = self.owner, role, self.name, self.pc

        def dispatch(self, uc):
            p = uc.reg_read(DI)
            self.reached.append(tuple(self.rd(self.rq(p+i), self.rq(p+i+8)).decode() for i in (8, 24)))

    api = api_table()
    return Register()


def execute(rows):
    api = api_table()
    v = registration_machine(rows)
    for v.pc, v.owner in REGISTRARS.items():
        v.invoke_sparse(v.pc)
    assert v.props == {(k, p): 0x4e4ac0 for k in api for p in api[k]['properties']}
    assert v.methods == {a: (k, role, name, r) for a, k, role, name, _, r in rows if r}
    assert {(k, m) for k, _, m, _ in v.methods.values()} == {(k, m) for k in api for m in api[k]['methods']}
    for a, k, role, name, _, _ in rows:
        if role != 'placeholder':
            v.reached.clear()
            v.invoke_sparse(a, 0, 0, 0, 0, 0, 0)
            assert v.reached == [(k, name)], (hex(a), v.reached)
    print(f'{len(REGISTRARS)} registrars, {len(v.props)} properties, {Counter(r[2] for r in rows)}')


if __name__ == '__main__':
    import addr_probe
    from linux_oracle import fixture_mode
    write = fixture_mode(__doc__)
    rows = list(sites(addr_probe.Ctx(addr_probe.SO_DEFAULT)))
    execute(rows)
    result = render(rows)
    if write:
        OUT.write_text(result)
    elif OUT.read_text() != result:
        raise SystemExit(f'stale {OUT.name}')

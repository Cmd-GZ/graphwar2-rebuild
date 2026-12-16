"""Linux serde dispatch boundaries. No emulator or non-Linux image required.

Use the pinned wire-name tables and actual call graph, never the current
triage labels. The matching execution transcript is made by enum_codec_oracle.
"""
from bisect import bisect_right
import json
from pathlib import Path

from capstone.x86 import X86_OP_IMM
import addr_probe as ap
import wire_enums

DIR = Path(__file__).resolve().parents[1] / 'fixtures'
OUT = DIR / 'enum_codecs.jsonl'
MODULES = {
    'GraphwarTeam': 'graphwar_team_manager',
    'TurnMode': 'graphwar_turn_manager',
    'GraphwarGameState': 'graphwar_game_state_manager',
    'GraphwarEvent': 'graphwar_event',
    'FunctionMode': 'graphwar_mode_manager',
    'AxisMode': 'graphwar_mode_manager',
    'TimeMode': 'graphwar_mode_manager',
    'EffectType': 'graphwar_effect_manager',
}
UNKNOWN_VARIANT = 0x3e7310
ENCODE = 0x504640
DECODE = 0x504a80


def require(ok, context):
    if not ok:
        raise ValueError(f'bad serde dispatch: {context}')


def enum_sites(ctx):
    calls, refs, _ = ctx.index()
    require(ctx.rel.get(0x9bac98) == 0x3c2530 and 0x3c262f in calls[0x4eb9d0],
            'lost positive controls')
    errors = set(calls[UNKNOWN_VARIANT])
    tables = wire_enums.collect(ctx.so)['arrays']
    require(len(tables) == 8 and {t['enum'] for t in tables} == set(MODULES), 'variant tables')
    for table in tables:
        name, lea = table['enum'], table['site']
        require(lea in refs[table['addr']] and table['refs'] == 1, name)
        worker, hi = ctx.fde_extent(lea)
        site, = [pc for pc in errors if lea < pc < hi]
        errors.remove(site)
        # Small enums fold the string comparison into DeserializeSeed.
        # Larger ones have an independent visitor called by the seed.
        visitor = None
        if len(calls[worker]) == 1:
            visitor = worker
            worker = ctx.fde_extent(calls[worker][0])[0]
        outer, = {ctx.fde_extent(pc)[0] for pc in calls[worker]}
        require(len(calls[worker]) == 2, name)
        roles = dict(deserialize=hex(outer), seed=hex(worker))
        if visitor is not None:
            roles['visit_str'] = hex(visitor)
        if name == 'GraphwarEvent':
            require(outer == DECODE and calls[ENCODE] == [0x504554], name)
            roles['serialize'] = hex(ENCODE)
        yield dict(kind='enum', name=name, module=MODULES[name], variants=table['names'],
                   table=hex(table['addr']), error_call=hex(site), linux=roles)
    require(not errors, 'unmatched name error')


def dispatch(ctx, variants):
    """Find both sets of payload targets. Pair the readers by executing the dispatcher."""
    calls = ctx.index()[0]
    lo, hi = ctx.fde_extent(DECODE)
    reads = {pc: sites[0] for pc, sites in calls.items()
             if len(sites) == 1 and lo <= sites[0] < hi}
    jumps = {i.operands[0].imm: i.address
             for i in ap.dis_list(ctx, *ctx.fde_extent(ENCODE))
             if i.mnemonic == 'jmp' and i.operands[0].type == X86_OP_IMM}
    rows = [line.split('\t') for line in
            (DIR / 'protocol_field_recount.tsv').read_text().splitlines()[1:]]
    rows.sort(key=lambda r: int(r[1]))
    require(len(reads) == len(jumps) == len(rows) == len(variants) == 74, 'payload counts')
    require([int(r[1]) for r in rows] == list(range(74))
            and [r[0] for r in rows] == variants, 'payload order')
    writes = [int(row[-1], 16) for row in rows]
    require(set(writes) == jumps.keys(), 'payload writer jump targets')
    return reads, jumps, writes


def payload(tag, name, reader, reads, jumps, writes):
    writer = writes[tag]
    return dict(kind='payload', tag=tag, name=name, call=hex(reads[reader]),
                jump=hex(jumps[writer]), linux=dict(read=hex(reader), write=hex(writer)))


def fragments(ctx, bodies):
    """Recover the containing instruction before consulting the dynamic trace."""
    starts = ap.ghidra_starts()
    calls, refs, immediates = ctx.index()
    slots = set(ctx.rel.values())
    require(len(bodies) == 170 and starts and set(bodies) <= set(starts), 'body starts')
    for parent in sorted(bodies):
        lo, hi = ctx.fde_extent(parent)
        require(lo == parent, hex(parent))
        inner = starts[bisect_right(starts, lo):bisect_right(starts, hi - 1)]
        if not inner:
            continue
        code = list(ap.dis_list(ctx, lo, hi))
        pcs = [i.address for i in code]
        for addr in inner:
            require(addr not in calls and addr not in refs and addr not in immediates
                    and addr not in slots, f'possible independent reference to {addr:#x}')
            index = bisect_right(pcs, addr) - 1
            ins = code[index]
            require(ins.address <= addr < ins.address + ins.size, hex(addr))
            row = dict(kind='fragment', addr=hex(addr), parent=hex(parent), pc=hex(ins.address),
                       size=ins.size, op=ins.mnemonic)
            if ins.address == addr:
                # FunctionUpdateRequest: append the closing brace, update Vec::len,
                # return Ok. Verify fall-through as well as the preceding increment.
                prev = code[index - 1]
                require((parent, addr, prev.address) == (0x513ec0, 0x513fd2, 0x513fcf)
                        and prev.mnemonic == 'inc' and prev.op_str == 'rsi'
                        and ins.op_str == 'qword ptr [rbx + 0x10], rsi'
                        and code[index + 1].mnemonic == 'xor', hex(addr))
                row['from'] = hex(prev.address)
            yield row


def entries(ctx):
    """Require an exact match between static boundaries and the emulated records."""
    rows = iter(json.loads(line) for line in OUT.read_text().splitlines())
    out = {}

    def checked(expected):
        row = next(rows)
        require(all(row[k] == v for k, v in expected.items()), expected['kind'])
        return row

    def add(pc, module, method, evidence, sub='derive:serde'):
        require(pc not in out, hex(pc))
        out[pc] = (sub, module, method, evidence)

    for enum in enum_sites(ctx):
        row = checked(enum)
        name = row['name']
        if name == 'GraphwarEvent':
            variants = row['variants']
        for role, pc in row['linux'].items():
            label = {
                'deserialize': f'<{name} as Deserialize>::deserialize',
                'seed': f'<PhantomData<{name}::__Field> as DeserializeSeed>::deserialize',
                'visit_str': f'{name}::__FieldVisitor::visit_str',
                'serialize': f'<{name} as Serialize>::serialize',
            }[role]
            note = (f"{len(row['variants'])} 个变体，名称表 {row['table']}，"
                    f"未知名分支 {row['error_call']}，双架构 Mach-O 同角色")
            add(int(pc, 16), row['module'], label, note)

    reads, jumps, writes = dispatch(ctx, variants)
    for tag, name in enumerate(variants):
        row = next(rows)
        pc = int(row['linux']['read'], 16)
        expected = payload(tag, name, pc, reads, jumps, writes)
        require(all(row[k] == v for k, v in expected.items()), name)
        del reads[pc]
        note = f"tag {tag}，原版解码 call {row['call']}，编码 jmp {row['jump']}"
        add(pc, 'graphwar_event', f'deserialize_struct<{name}Event::__Visitor>', note,
            'spec:serde-json')
        add(writes[tag], 'graphwar_event', f'serialize_newtype_variant<{name}Event>', note,
            'spec:serde-json')
    require(not reads, 'unpaired readers')
    for frag in fragments(ctx, out):
        row = checked(frag)
        tags = row['tags']
        require(tags and set(tags) <= set(range(74)), row['addr'])
        pc, parent = int(row['addr'], 16), int(row['parent'], 16)
        _, module, name, _ = out[parent]
        where = (f"从 {row['from']} 顺序进入 Vec 长度回写及收尾" if 'from' in row
                 else f"位于 {row['pc']} 的 {row['size']} 字节 {row['op']} 指令内部")
        add(pc, module, f'{name}+{pc-parent:#x}', f"tag {tags[0]} 实跑，{where}，共用 {parent:#x} FDE",
            'dup:ghidra-split')
    require(len(out) == 215 and next(rows, None) is None, 'unaccounted codec records')
    return out

"""Static identity checks for five insert specializations and their shared code."""

MOD = {'EffectType': 'graphwar_effect_manager', 'EffectState': 'graphwar_effect_manager',
       'PosDef': 'graphwar_plane_pos_manager', 'GraphwarTeam': 'graphwar_team_manager',
       'bool': None}
ELF = {'EffectType': (0x441e30, 0x466f14), 'EffectState': (0x441fd0, 0x461da8),
       'PosDef': (0x4435b0, 0x4641d0), 'GraphwarTeam': (0x43f9b0, 0x465250),
       'bool': (0x440d40, 0x467338)}
# One caller present in all ten builds, Android BL to insert and to reserve_rehash.
CALLERS = {
    'EffectType': ('GraphwarGameStateManager>::handle_graphics_info', 0x4aa464, 0x467094),
    'EffectState': ('GraphwarGameStateManager>::handle_entity_removed_event', 0x4acfa8, 0x461f70),
    'PosDef': ('GraphwarPlanePosManager>::set_position', 0x3b81d8, 0x464388),
    'GraphwarTeam': ('GraphwarTeamManager>::add_to_team', 0x498ffc, 0x4653d0),
    'bool': ('GraphwarLifeManager>::set_alive', 0x497c30, 0x4674b8),
}
# Multiple value types can have the same expansion routine.
REHASH = {
    0x48c410: (0x3c916c, ('GraphwarTeam', 'bool', 'EffectType')),
    0x48f5c0: (0x3d1820, ('EffectState',)),
    0x493b90: (0x3cabc4, ('PosDef',)),
}
COLLECT = 0x3be330
# All Linux direct calls and GOT callers (site, parent FDE).
SITES = {
    COLLECT: {0x453cf1: 0x453c60},
    0x43f9b0: {0x3c1832: 0x3c17d0},
    0x440d40: {0x454bb0: 0x454b40},
    0x441e30: {0x3e2e44: 0x3e2830, 0x46f4f3: 0x46f310, 0x474328: 0x4741a0,
               0x475089: 0x474a10, 0x475143: 0x474a10, 0x47522f: 0x474a10},
    0x441fd0: {0x3e3bba: 0x3e2830, 0x472977: 0x472470, 0x472de7: 0x472470, 0x476cd1: 0x476a20},
    0x4435b0: {0x3c6536: 0x3c64c0},
    0x48c410: {0x43fb20: 0x43f9b0, 0x440eb0: 0x440d40, 0x441fa0: 0x441e30},
    0x48f5c0: {0x442176: 0x441fd0},
    0x493b90: {0x44375d: 0x4435b0},
}


def ty(kind):
    return f'graphwarrust::{MOD[kind]}::{kind}' if MOD[kind] else kind


def signature(kind):
    return f'<hashbrown::map::HashMap<u32, {ty(kind)}, std::hash::random::RandomState>>::insert'


def validate(ctx):
    names = {a: signature(k) for k, (a, _) in ELF.items()}
    names[COLLECT] = 'Vec<u32>::from_iter(Map<Keys<u32, bool>, GraphwarLifeManager::get_all_entities::{closure#0}>)'
    for a, (_, aliases) in REHASH.items():
        names[a] = ' / '.join(f'RawTable<(u32, {k})>::reserve_rehash' for k in aliases)
    check_sites(ctx, SITES, REHASH)
    return names


def check_sites(ctx, sites, indirect):
    direct, rips, _ = ctx.index()
    if ctx.rel.get(0x9bac98) != 0x3c2530 or 0x3c30c1 not in rips[0x9bac98]:
        raise ValueError('value tables: RIP positive control')
    for a, expected in sites.items():
        actual = list(direct.get(a, ()))
        slots = [slot for slot, target in ctx.rel.items() if target == a]
        if ctx.fde_extent(a)[0] != a or len(slots) != (len(expected) if a in indirect else 0):
            raise ValueError(f'{a:#x}: FDE / slot count')
        for slot in slots:
            pc, = rips[slot]
            if ctx.elf.read(pc, 2) != b'\xff\x15':
                raise ValueError(f'{pc:#x}: not a GOT call')
            actual.append(pc)
        if sorted(actual) != sorted(expected) or any(ctx.fde_extent(pc)[0] != expected[pc] for pc in actual):
            raise ValueError(f'{a:#x}: call sites or parents')


def check_android(vm):
    def branch(pc, target):
        word = int.from_bytes(vm.rd(pc, 4), 'little')
        if word != 0x94000000 | (((target-pc) >> 2) & 0x3ffffff):
            raise ValueError(f'{pc:#x}: expected BL {target:#x}')

    branch(0x496da0, 0x3b381c)
    for grow, aliases in REHASH.values():
        for k in aliases:
            _, call, reserve = CALLERS[k]
            branch(call, ELF[k][1])
            branch(reserve, grow)


def check_mac(image):
    from macos_closures import direct_calls

    def unique_call(fn, target):
        pc, = [pc for pc, t in direct_calls(image, fn) if t == target]
        return pc

    for _, aliases in REHASH.values():
        shared = set()
        for k in aliases:
            insert = image.one(signature(k))
            caller, = [image.one(n) for n in image.names if n.endswith('::'+CALLERS[k][0])]
            unique_call(caller, insert)
            name, = [n for n in image.names if n.startswith(
                f'<hashbrown::raw::RawTable<(u32, {ty(k)})>>::reserve_rehash::<')]
            target = image.one(name)
            unique_call(insert, target)
            shared.add(target)
        if len(shared) != 1:
            raise ValueError(f'{aliases}: expected a single shared rehash')
    for kind, iterator, owner, method in [
        ('bool', 'Keys', 'Life', 'get_all_entities'),
        ('PosDef', 'Iter', 'PlanePos', 'get_all_positions'),
    ]:
        suffix = f'::Graphwar{owner}Manager>::{method}'
        caller, = [image.one(n) for n in image.names if n.endswith(suffix)]
        target, = [image.one(n) for n in image.names if suffix + '::{closure#0}' in n
                   and f'::map::{iterator}<u32, {ty(kind)}>' in n and n.endswith('>>::from_iter')]
        unique_call(caller, target)

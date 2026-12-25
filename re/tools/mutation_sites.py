"""Check the two specializations that consume a FunctionToken splice."""
from hashlib import sha256

COLLECT, DROP = 0x3be7d0, 0x3c7630
DIGESTS = {
    COLLECT: 'cf3a91870385e3aaaba83a7f9d9374e9f2fe4f403388b06092a33fca0b04cfb5',
    DROP: '965b4be1957740b2ecc48916992ed9749074c8085fc8cea919b3c66f509c85ce',
}
CALLS = {
    COLLECT: (0x3bea3e, 0x4ee3a0, [0x4ee5c9]),
    DROP: (0x3c7ae8, COLLECT, [0x3be85f, 0x3be9b1, 0x3be9f4, 0x3bea2b]),
}
NAMES = {
    COLLECT: 'Vec<FunctionToken>::from_iter(Splice<IntoIter<FunctionToken>>)',
    DROP: 'core::ptr::drop_in_place<Splice<IntoIter<FunctionToken>>>',
}


def validate(ctx):
    calls, refs, _ = ctx.index()
    for slot, pc, sites in [(0x9bac98, 0x3c2530, [0x3c30c1]),
                            (0x9bc288, 0x4ee3a0, [0x51be93, 0x51e029, 0x51e083]),
                            (0x9ba5a0, 0x528070, [0x4ee491, 0x4ee5ec])]:
        if ctx.rel.get(slot) != pc or not set(sites) <= set(refs.get(slot, ())):
            raise ValueError(f'bad mutation slot {slot:#x}')
    for pc, (end, parent, sites) in CALLS.items():
        if (ctx.fde_extent(pc) != (pc, end) or sorted(calls.get(pc, ())) != sites
                or any(ctx.fde_extent(site)[0] != parent for site in sites)
                or sha256(ctx.read(pc, end - pc)).hexdigest() != DIGESTS[pc]):
            raise ValueError(f'mutation boundary or specialization changed at {pc:#x}')
    return NAMES


def names(crate):
    token = crate + '::function_token::FunctionToken'
    inner = f'alloc::vec::splice::Splice<alloc::vec::into_iter::IntoIter<{token}>>'
    return (f'<alloc::vec::Vec<{token}> as alloc::vec::spec_from_iter_nested::'
            f'SpecFromIterNested<{token}, {inner}>>::from_iter', f'core::ptr::drop_glue::<{inner}>')


def _require(cond, msg=''):
    if not cond:
        raise AssertionError(msg)


def check_types(android, mac, library):
    from crossarch_emu import SO_ANDROID
    from function_collectors import symbols
    from macos_closures import direct_calls

    collect, drop = names('graphwarrust')
    table = symbols(SO_ANDROID)
    _require(table[0x4475fc] == 'graphwarrust::math_function::FunctionRandomizer::mutate_function')
    _require(table[0x3b3d04] == ('<alloc::vec::Vec<T> as alloc::vec::spec_from_iter_nested::'
                                 'SpecFromIterNested<T,I>>::from_iter'))
    _require(table[0x3b9270] == drop.replace('drop_glue::', 'drop_in_place'))
    for pc, to in [(0x447788, 0x3b3d04), *[(p, 0x3b9270) for p in (0x3b3ea0, 0x3b3ef0, 0x3b3f20)]]:
        _require(int.from_bytes(android.rd(pc, 4), 'little') == 0x94000000 | (((to - pc) // 4) & 0x3ffffff))
    for arch, (caller, site, callee, glue, calls) in {
            'x86_64': (0x9b900, 0x9bb28, 0xe2d80, 0xdb3c0, 4),
            'arm64': (0xc33d4, 0xc354c, 0xa2454, 0x9ab64, 3)}.items():
        image = mac[arch]
        _require(image.one('<graphwarrust::math_function::FunctionRandomizer>::mutate_function') == caller)
        _require((image.one(collect), image.one(drop)) == (callee, glue))
        _require((site, callee) in direct_calls(image, caller))
        _require(sum(to == glue for _, to in direct_calls(image, callee)) == calls)
    if library:
        debug = set(symbols(library).values())
        for name in names('gw2_rebuild'):
            if name not in debug:
                raise ValueError(f'{library} lacks {name}')
        if any('Splice<core::array::iter::IntoIter<gw2_rebuild::function_token::FunctionToken, 2>>'
               in name for name in debug):
            raise ValueError(f'{library} still splices a token pair')

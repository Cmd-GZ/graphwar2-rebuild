"""Typed Mac symbols and the Linux helper graph for the target-scan Vec.

Imported by global_triage for the pure static checks. The original-code
driver contact_order_oracle.py additionally measures visits for every input.
"""
from collections import Counter
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / 'fixtures/contact_sites.tsv'
SORT = {
    0x41acb0: 'shared::smallsort::sort4_stable',
    0x41b660: 'shared::smallsort::insertion_sort_shift_left',
    0x41c360: 'shared::smallsort::small_sort_general_with_scratch',
    0x4601e0: 'shared::pivot::median3_rec',
    0x460720: 'stable::driftsort_main',
    0x480a70: 'stable::drift::sort',
    0x481fa0: 'stable::quicksort::quicksort',
}
INSERT, HASH, GROW = 0x43e390, 0x47dec0, 0x489780
STATE = 'std::hash::random::RandomState'
SYMBOLS = {
    **{addr: f'core::slice::sort::{kind}' for addr, kind in SORT.items()},
    INSERT: f'<hashbrown::map::HashMap<u32, (), {STATE}>>::insert',
    HASH: f'<{STATE} as core::hash::BuildHasher>::hash_one::<&u32>',
    GROW: '<hashbrown::raw::RawTable<(u32, ())>>::reserve_rehash::'
          '<hashbrown::map::make_hasher<u32, (), std::hash::random::RandomState>::{closure#0}>',
}
# Caller FDEs, with multiplicity. hash_one is shared by many other key lookups.
PARENT = 0x3c2bc0
CALLERS = {
    0x41acb0: [0x41c360] * 2,
    0x41b660: [PARENT],
    0x41c360: [0x481fa0],
    0x4601e0: [0x4601e0] * 3 + [0x481fa0],
    0x460720: [PARENT],
    0x480a70: [0x460720, 0x481fa0],
    0x481fa0: [0x480a70] * 4 + [0x481fa0],
    INSERT: [PARENT, PARENT, 0x3e2830, 0x46f310],
    GROW: [INSERT],
    HASH: [PARENT, PARENT, INSERT, GROW, GROW],
}
SLOTS = {0x460720: 0x9bace0, 0x481fa0: 0x9bbf30, GROW: 0x9bba78}
FIELDS = 'linux end symbol slot sites all_sites contact_visits mac_slices'.split()


def rows(ctx, counts):
    direct, rips, _ = ctx.index()
    if ctx.rel.get(0x9bac98) != 0x3c2530 or 0x3c30c1 not in rips[0x9bac98]:
        raise ValueError('contact helpers: RIP positive control')
    for addr, name in sorted(SYMBOLS.items()):
        lo, hi = ctx.fde_extent(addr)
        slots = [k for k, v in ctx.rel.items() if v == addr]
        if lo != addr or slots != ([SLOTS[addr]] if addr in SLOTS else []):
            raise ValueError(f'{addr:#x}: FDE or GOT slot')
        calls = list(direct.get(addr, ()))
        for slot in slots:
            for site in rips[slot]:
                if ctx.elf.read(site, 2) != b'\xff\x15':
                    raise ValueError(f'{site:#x}: expected call through GOT')
                calls.append(site)
        relevant = sorted(calls)
        if addr == HASH:
            # Other u32 lookups even in calculate_shot_results are outside the probe.
            relevant = [s for s in relevant if 0x3c4876 <= s < 0x3c4bdb
                        or ctx.fde_extent(s)[0] in (INSERT, GROW)]
        if (len(calls) != len(set(calls)) or counts.get(addr, 0) <= 0 or
                [ctx.fde_extent(site)[0] for site in relevant] != CALLERS[addr]):
            raise ValueError(f'{addr:#x}: contact helper visits or caller graph')
        yield dict(zip(FIELDS, (hex(addr), hex(hi), name, hex(slots[0]) if slots else '-',
                                ','.join(map(hex, relevant)), str(len(calls)),
                                str(counts[addr]), '8'), strict=True))


def validate(ctx, entries):
    counts = {int(r['linux'], 16): int(r['contact_visits']) for r in entries}
    if list(rows(ctx, counts)) != entries:
        raise ValueError('contact_sites.tsv: names, sites, FDEs, or visit counts')


def mac_addresses(machine):
    image = machine.image
    path = '<graphwarrust::graphwar_shot_calculator::GraphwarShotCalculator>::remove_duplicate_hits'
    result = {}
    for addr, symbol in SYMBOLS.items():
        if addr in SORT:
            symbol, = [n for n in image.names if n.startswith(symbol + '::<') and
                       '>::sort_by<' + path + '::{closure#0}>' in n]
        result[addr] = image.one(symbol)
    return result


def watch(linux, mac):
    from unicorn import UC_HOOK_CODE
    visits = Counter()
    for addr in SYMBOLS:
        linux.trace(addr, lambda uc, pc: visits.update([pc]))
    peers = []
    for machine in mac:
        counts = Counter()
        peers.append(counts)
        for addr, target in mac_addresses(machine).items():
            def entered(uc, pc, size, tag, c=counts):
                c[tag] += 1
            machine.uc.hook_add(UC_HOOK_CODE, entered, addr, begin=target, end=target)
    return visits, peers


def other_inserts():
    """Additional callers; do not mix these visits into the contact counts."""
    import id_maker_oracle as ids
    import remote_dispatch_oracle as remote
    from unicorn.x86_const import UC_X86_REG_RSP

    observed = Counter()
    for vm in (remote.RemoteDispatchOracle(), ids.StateOracle()):
        def entered(uc, pc):
            observed[vm.rq(uc.reg_read(UC_X86_REG_RSP)) - 5] += 1
        vm.trace(INSERT, entered)
        if isinstance(vm, ids.StateOracle):
            vm.step()
            for team in (0, 1):
                vm.invoke(0x46f310, vm.gsm, team)
        else:
            remote.build_cases(vm)
    assert observed == {0x3e31cf: 1, 0x46f398: 2}


def verify_hash(linux, android, mac):
    import struct
    machines = [(linux, HASH), (android, 0x3ec7f0)]
    machines.extend((m, m.image.one(SYMBOLS[HASH])) for m in mac)
    for seed in ((7, 19), (0, 0), (2**64 - 1, 0x8040201008040201)):
        for word in (0, 1, 7, 0x01234567, 0x7fffffff, 0x80000000, 0xffffffff):
            result = set()
            for m, entry in machines:
                key = m.alloc(24)
                m.wr(key, struct.pack('<QQII', *seed, word, 0x76543210))
                result.add(m.invoke(entry, key, key + 16))
            assert len(result) == 1, (seed, word, result)


def emit(visits, write):
    import addr_probe
    ctx = addr_probe.Ctx(addr_probe.SO_DEFAULT)
    entries = list(rows(ctx, visits))
    lines = ['\t'.join(FIELDS)] + ['\t'.join(row.values()) for row in entries]
    raw = ('\n'.join(lines) + '\n').encode()
    if write:
        OUT.write_bytes(raw)
    elif OUT.read_bytes() != raw:
        raise SystemExit(f'{OUT.name} differs')
    print(f'{OUT.name}: {len(entries)} helpers, {sum(visits.values())} Linux visits')

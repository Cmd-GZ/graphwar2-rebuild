"""Linux caller graph for the player-key collector and TurnHolder table."""
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / 'fixtures/turn_sites.tsv'
COLLECT, INSERT, GROW = 0x3bea40, 0x4433a0, 0x490970
NAMES = {COLLECT: 'Vec<u32>::from_iter(Map<Keys<u32, u32>, _>)',
         INSERT: 'HashMap<u32, TurnHolder>::insert',
         GROW: 'RawTable<(u32, TurnHolder)>::reserve_rehash'}
# Caller, Linux site, Android BL and target, role, direct calls verified on Mac.
CALLS = {
    COLLECT: [(0x46f690, 0x46fa55, 0x4a5e40, 0x3b3650, 'initialize_players_turns', 8),
              (0x46f690, 0x46ff8f, 0x4a62f0, 0x3b3650, 'initialize_soldiers_turns', 8),
              (0x4737a0, 0x473832, 0x4a970c, 0x3b3650, 'remove_all_players', 8)],
    INSERT: [(0x46f690, 0x470157, 0x4a6400, 0x4636e0, 'initialize_soldiers_turns', 8)],
    GROW: [(INSERT, 0x443564, 0x4638a8, 0x3c963c, 'insert', 8),
           (0x4638f0, 0x463d38, 0x49b2e4, 0x3c963c, 'set_turn', 4)],
}
HEADER = 'linux end caller site android_bl android role linux_visits mac_direct'.split()


def rows(ctx, visits):
    calls, rips, _ = ctx.index()
    if ctx.rel.get(0x9bac98) != 0x3c2530 or 0x3c30c1 not in rips[0x9bac98]:
        raise ValueError('turn table: RIP positive control')
    for addr, group in CALLS.items():
        lo, end = ctx.fde_extent(addr)
        slots = [k for k, v in ctx.rel.items() if v == addr]
        if lo != addr or slots != ([0x9bba60] if addr == GROW else []):
            raise ValueError(f'{addr:#x}: turn table FDE or slot')
        actual = list(calls.get(addr, ()))
        for slot in slots:
            for pc in rips[slot]:
                if ctx.elf.read(pc, 2) != b'\xff\x15':
                    raise ValueError(f'{pc:#x}: turn table indirect call')
                actual.append(pc)
        if sorted(actual) != [g[1] for g in group]:
            raise ValueError(f'{addr:#x}: turn table sites')
        for owner, site, bl, target, role, links in group:
            if ctx.fde_extent(site)[0] != owner or visits.get(site, 0) < 1:
                raise ValueError(f'{site:#x}: turn table caller or visits')
            cells = [hex(i) for i in (addr, end, owner, site, bl, target)]
            yield dict(zip(HEADER, cells + [role, str(visits[site]), str(links)], strict=True))


def validate(ctx, entries):
    visits = {int(row['site'], 16): int(row['linux_visits']) for row in entries}
    if list(rows(ctx, visits)) != entries:
        raise ValueError('turn_sites.tsv: roles, sites or links')

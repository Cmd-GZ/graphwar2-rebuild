"""Match Linux player init entries to Rust scopes without loading an image."""

INIT = '::_::__init::__inner_init'


def player_initializers(names, entries):
    symbols = {pc for name, pcs in names.items() if name.startswith('gw2_rebuild::')
               and name.endswith(INIT) for pc in pcs}
    pcs = [pc for pc in entries if pc in symbols]
    if len(pcs) != 48 or len(symbols) != 48 or set(pcs) != symbols:
        raise ValueError(f'expected 48 player initializers, found {len(pcs)} entries, '
                         f'{len(set(pcs))} distinct and {len(symbols)} symbols')
    return pcs


def player_binding(symbols, module, cls, struct):
    """The derive and the two impl blocks can live in different Rust scopes."""
    root = 'gw2_rebuild::' + module
    paths = (root, root + '::node_class')
    groups = [symbols.get(p + INIT, set()) for p in paths]
    assert groups[0].isdisjoint(groups[1]), (cls, groups)
    owners = [f'{p}::{cls}' for p, pcs in zip(paths, groups) if struct in pcs]
    assert len(owners) == 1 and sum(map(len, groups)) == 4, (cls, struct, groups)
    return owners[0], groups[0] | groups[1]

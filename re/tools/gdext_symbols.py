"""Match Linux player init and subscription entries to Rust scopes without loading an image."""

INIT = '::_::__init::__inner_init'

# Base<Control> with a single scalar. All three Linux 2.0.60 free thunks
# call the same storage destructor. Check its effects in gdext_registration.
SCALAR_CONTROLS = ('AxisDrawer', 'GraphwarAdSwitch', 'PlayerShowcase')


def _require(ok, detail):
    if not ok:
        raise AssertionError(detail)


def player_free_symbols(symbols, owners, rows):
    """Allow a missing free symbol only for an observed, still-named shared entry."""
    names = {cls: symbols.get(f'godot_core::registry::callbacks::free::<{owner}>', set())
             for cls, owner in owners.items()}
    for cls, pcs in names.items():
        pc = rows[cls]['free']
        if pcs:
            _require(pc in pcs, (cls, 'free', hex(pc), pcs))
            continue
        shared = {c for c, row in rows.items() if row['free'] == pc}
        _require(shared <= set(SCALAR_CONTROLS), (cls, 'unexpected free alias', shared))
        _require(any(pc in names[c] for c in shared), (cls, 'unnamed free', hex(pc)))


def player_initializers(names, entries):
    symbols = {pc for name, pcs in names.items() if name.startswith('gw2_rebuild::')
               and name.endswith(INIT) for pc in pcs}
    pcs = [pc for pc in entries if pc in symbols]
    if len(pcs) != 48 or len(symbols) != 48 or set(pcs) != symbols:
        raise ValueError(f'expected 48 player initializers, found {len(pcs)} entries, '
                         f'{len(set(pcs))} distinct and {len(symbols)} symbols')
    return pcs


def player_binding(symbols, module, cls, struct, *, allow_nested=False):
    """Check all four initializers. Only historical builds used a nested scope."""
    root = 'gw2_rebuild::' + module
    if not allow_nested:
        # Count scopes as well as PCs. A folded entry can have more than one name.
        scopes = {s for s, pcs in symbols.items()
                  if pcs and s.startswith(root + '::') and s.endswith(INIT)}
        _require(scopes == {root + INIT}, (cls, 'initializer scopes', scopes))
    paths = (root, root + '::node_class')
    groups = [symbols.get(p + INIT, set()) for p in paths]
    _require(groups[0].isdisjoint(groups[1]), (cls, groups))
    owners = [f'{p}::{cls}' for p, pcs in zip(paths, groups) if struct in pcs]
    _require(len(owners) == 1 and sum(map(len, groups)) == 4, (cls, struct, groups))
    return owners[0], groups[0] | groups[1]


BACKEND_SUBSCRIBE = '<gw2_rebuild::graphwar_backend::GraphwarBackend>::subscribe_to_event'


def nm_functions(rows):
    """Read (PC, demangled name) pairs from nm -C without sizes."""
    for row in rows:
        parts = row.split(None, 2)
        if len(parts) == 3 and parts[1].lower() == 't':
            yield int(parts[0], 16), parts[2]


def backend_subscriptions(symbols, owner, count):
    """Return hook PCs and whether the fourth argument points to a boxed capture."""
    boxed, generic = set(), set()
    for pc, name in symbols:
        if name == BACKEND_SUBSCRIBE:
            boxed.add(pc)
        elif name.startswith(BACKEND_SUBSCRIBE + '::<') and owner in name:
            generic.add(pc)
    _require((len(boxed), len(generic)) in ((1, 0), (0, count)),
             ('backend subscriptions', owner, boxed, generic))
    return sorted(boxed or generic), bool(boxed)

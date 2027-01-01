"""Exact demangled transport names in player builds, before and after specialization."""

HANDLER = "gw2_rebuild::graphwar_client_connection_handler::GraphwarClientConnectionHandler"
TCP = "std::net::tcp::TcpStream"
TCP_HANDLER = f"{HANDLER}<{TCP}>"
BUFFER = "gw2_rebuild::graphwar_stream_buffer::GraphwarStreamBuffer"
SERVER = "gw2_rebuild::graphwar_game_server::GameServerData"

SERVER_HANDLER = "gw2_rebuild::graphwar_server_connection_handler::GraphwarServerConnectionHandler"
LEGACY_LISTENERS = (SERVER_HANDLER, f"{SERVER_HANDLER}<L>")


def legacy_listener_constructor(name):
    return any(name == f"{owner}::new" for owner in LEGACY_LISTENERS)


def legacy_listener(symbols):
    """Confirm both legacy methods name the same impl, even without <L>."""
    owners = (*LEGACY_LISTENERS, f"<{SERVER_HANDLER}>")
    methods = ("new", "tick")
    forms = {m: {f"{o}::{m}" for o in owners} for m in methods}
    selected = [(pc, n) for pc, n in symbols if n in forms["new"] or n in forms["tick"]]
    if not any(n.startswith(SERVER_HANDLER) for _, n in selected):
        return None
    ctor, tick = (unique_symbol(selected, forms[m]) for m in methods)
    owner = ctor[1].removesuffix("::new")
    if owner not in LEGACY_LISTENERS or tick[1] != owner + "::tick" or ctor[0] == tick[0]:
        raise AssertionError(("inconsistent legacy listener", ctor, tick))
    return owner


# Legacy names use the impl parameter, but the registry names its concrete type.
IMPL_TYPES = {
    f"<{TCP_HANDLER}>": TCP_HANDLER,
    f"<{HANDLER}>": HANDLER,
    f"{HANDLER}<S>": TCP_HANDLER,
    HANDLER: HANDLER,
}
ROOM_CALLBACKS = {
    f"<{SERVER}>::subscribe_to_room_info_updates::<std::net::tcp::TcpListener>::{{closure#0}}",
    f"<{SERVER}>::subscribe_to_room_info_updates::{{closure#0}}",
    f"{SERVER}::subscribe_to_room_info_updates::{{{{closure}}}}",
}


def unique_symbol(symbols, forms):
    """Reject competing spellings even if LLVM folded them to one address."""
    hits = {(pc, name) for pc, name in symbols if name in forms}
    if len(hits) != 1:
        raise AssertionError(("missing or mixed transport symbols", forms, hits))
    return hits.pop()


def client_impl(symbols, *, legacy=None):
    """Anchor the client impl independently of its registry and destructor names."""
    _, tick = unique_symbol(symbols, {f"{owner}::tick" for owner in IMPL_TYPES})
    if legacy is not None and legacy == tick.startswith("<"):
        raise AssertionError(("unexpected client mangling", tick))
    return tick.removesuffix("::tick")


def client_type(symbols, *, legacy=None):
    return IMPL_TYPES[client_impl(symbols, legacy=legacy)]


def debug_container_getter(symbols):
    """Debug builds retain both the GameClient wrapper and the registry getter."""
    owner = "<gw2_rebuild::graphwar_module_container::GraphwarModuleContainer>"
    forms = {f"{owner}::get_module::<{ty}>" for ty in (HANDLER, TCP_HANDLER)}
    return unique_symbol(symbols, forms)[0]


def v0_names(suffix):
    """Keep the existing logical keys for callers. Resolve only these v0 paths."""
    for method in ("read_event", "write_event"):
        if suffix == f"::GraphwarStreamBuffer>::{method}::<{TCP}>":
            stem = f"<{BUFFER}>::{method}"
            return (f"{stem}::<{TCP}>", stem)
    for method in ("tick", "forward_event"):
        if suffix == f"::GraphwarClientConnectionHandler<{TCP}>>::{method}":
            return tuple(f"<{owner}>::{method}" for owner in (TCP_HANDLER, HANDLER))
    return ()

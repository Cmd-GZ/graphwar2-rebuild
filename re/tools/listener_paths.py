"""Identify listener address arguments independently of legacy symbol order."""

from linux_oracle import _require as check

BIND = "std::sys::net::connection::each_addr"
LISTEN = "<std::sys::net::connection::socket::TcpListener>::bind::inner"


def each_addr(ty):
    return f"{BIND}::<{ty}, {LISTEN}, std::sys::net::connection::socket::TcpListener>"


BORROWED = each_addr("&str")
OWNED = each_addr("alloc::string::String")


def listener_paths(connection, matches):
    """Return the default and optional owned entry. Require two direct sites."""
    targets = matches(connection, BIND)
    check(len(targets) == 2, ("listener sites", targets))
    inner = [matches(t, LISTEN) for t in set(targets)]
    check(all(len(a) == 1 for a in inner), ("bind inner", inner))
    if targets[0] == targets[1]:
        return targets[0], None

    def access(ty):
        name = f"<{ty} as std::net::socket_addr::ToSocketAddrs>::to_socket_addrs"
        hits = [matches(target, name) for target in targets]
        check(sorted(map(len, hits)) == [0, 1], (ty, hits))
        return targets[0] if hits[0] else targets[1]

    default, explicit = access("str"), access("alloc::string::String")
    check(default != explicit and inner[0] == inner[1], "address overloads")
    return default, explicit


def linux_legacy_paths(m, new):
    # Avoid importing the x86 disassembler for Android-only tests.
    from campaign_dispatch import calls

    def matches(caller, name):
        targets = set(m.sites(name))
        return [t for _, _, t in calls(m, caller) if t in targets]

    return listener_paths(new, matches)

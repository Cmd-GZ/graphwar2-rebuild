"""Resolve Linux server calls and registry lookups in Rust 1.96 legacy builds."""

import argparse
from functools import cached_property
from pathlib import Path
from struct import pack

from campaign_dispatch import calls
from history_recording_pair import RoomSymbols, arm_owner
from linux_oracle import _require as check
from listener_paths import BORROWED, OWNED, linux_legacy_paths
from player_machine import player_elf_machines, rustc_196
from player_transport_names import legacy_listener, v0_names
from remote_server_lifetime import Room, TCP

IDENT = "::GraphwarIdMaker>::get_unique_id::CURRENT_ID"
SUBSCRIBE = "::GameServerData>::subscribe_room_info_for::<std::net::tcp::TcpListener>"
PORT_SEND = (
    "<std::sync::mpmc::Sender<core::result::Result<u16, alloc::string::String>>>::send"
)
TICK = "::GraphwarServerConnectionHandler>::tick"
HANDLER = f"::GraphwarRemoteEventHandler>::handle_client_remote_event::<{TCP}>"
WRITE = f"::GraphwarStreamBuffer>::write_event::<{TCP}>"
THREAD = "gw2_rebuild::graphwar_game_server::game_server_thread"
CONNECTION = arm_owner("GraphwarServerConnectionHandler")
CONTAINER = arm_owner("GraphwarModuleContainer")


def comparison_images(description):
    """Require complete upstream and downstream runs for each player."""
    parser = argparse.ArgumentParser(description=description, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--previous", type=Path, action="append", default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    machines = player_elf_machines(args.previous, args.player)
    if not machines or any(arch != 62 for arch in machines.values()):
        parser.error("supply Linux x86-64 ELF files with --player or --previous")
    return {path: path in args.previous for path in machines}


def called(m, caller, name, count):
    """Legacy generics lack type arguments. Follow only calls from the known owner."""
    targets = set(m.sites(name))
    hits = [(pc, target) for pc, _, target in calls(m, caller) if target in targets]
    check(len(hits) == count and len({t for _, t in hits}) == 1, (name, hits))
    return hits[0][1]


def legacy_sites(m):
    ids = [s for _, s in m.symbols if s.endswith((IDENT.replace(">::", "::"), IDENT))]
    check(len(ids) == 1, ("id maker", ids))
    if ids[0].endswith(IDENT):
        return {}
    check(rustc_196(m.binary_file), "unverified legacy compiler")
    sites = {}
    for key in (
        IDENT,
        "::GraphwarEventQueue>::add_event",
        "::GraphwarEventHandler>::process_events",
        "::GraphwarEvent>::serialize",
    ):
        owner, method = key[2:].split(">::", 1)
        sites[key] = m.one(arm_owner(owner) + "::" + method)
    thread = m.one(THREAD)
    owner = legacy_listener(m.symbols)
    check(owner is not None, "legacy listener")
    new = called(m, thread, owner + "::new", 1)
    sites[BORROWED], explicit = linux_legacy_paths(m, new)
    if explicit is not None:
        sites[OWNED] = explicit
    sites[PORT_SEND] = called(m, thread, "std::sync::mpmc::Sender<T>::send", 2)
    old = "gw2_rebuild::graphwar_game_server::GameServerData::subscribe_room_info_for"
    if any(name == old for _, name in m.symbols):
        sites[SUBSCRIBE] = called(m, thread, old, 1)
    else:
        sites["::GraphwarEventHandler>::subscribe_to_event"] = m.one(
            arm_owner("GraphwarEventHandler") + "::subscribe_to_event"
        )
    sites[TICK] = m.one(owner + "::tick")
    sites[HANDLER] = called(
        m,
        sites[TICK],
        arm_owner("GraphwarRemoteEventHandler") + "::handle_client_remote_event",
        2,
    )
    sites[WRITE] = called(
        m, sites[HANDLER], arm_owner("GraphwarStreamBuffer") + "::write_event", 1
    )
    # Legacy serde also emits a trait impl ending in GraphwarEvent>::serialize.
    typed = tuple(sites.keys() - {BORROWED, OWNED}) + v0_names(WRITE)
    check(
        not any(
            n.startswith("<gw2_rebuild::") and n.endswith(typed) for _, n in m.symbols
        ),
        "mixed server symbols",
    )
    return sites


class RequestRoom(Room):
    """Keep the existing port ABI, listener, queue and call-stack checks intact."""

    _legacy = None

    def one(self, key):
        if self._legacy and key in self._legacy:
            return self._legacy[key]
        return super().one(key)

    def pick(self, key):
        if self._legacy is None:
            self._legacy = legacy_sites(self)
        if key in self._legacy:
            return self._legacy[key]
        return super().pick(key)

    def bind_name(self):
        if self._legacy:
            return OWNED if OWNED in self._legacy else BORROWED
        return super().bind_name()

    @cached_property
    def _registry(self):
        # Classify the actual returned Rc by the installed vtable and callbacks,
        # independently of hash order, then release just the lookup's clone.
        self.names = self.symbols
        types = RoomSymbols.legacy_module_types(self, count=20)
        registry = self.rq(self.modules)
        for method, arg, absent in (
            (
                "get_module",
                registry + 24,
                {"GraphwarBanList", "GraphwarEntityEffectManager"},
            ),
            ("get_module_wk", self.modules, {"GraphwarServerConnectionHandler"}),
        ):
            names = set()
            for pc in self.sites(CONTAINER + "::" + method):
                rc = self.invoke(pc, arg)
                check(self.rq(registry + 16) == 0, "registry borrow leaked")
                if not rc:
                    continue
                check(
                    rc in types and self.rq(rc) == 2,
                    ("registry lookup", hex(pc), hex(rc)),
                )
                owner = types[rc]
                check(owner not in names, ("ambiguous registry lookup", owner))
                names.add(owner)
                self.wr(rc, pack("<Q", 1))
            check(
                names == set(types.values()) - absent,
                ("registry results", method, names),
            )
        return {owner: rc + 24 for rc, owner in types.items()}

    def manager(self, slug):
        if not self._legacy:
            return super().manager(slug)
        return self._registry["Graphwar" + "".join(w.title() for w in slug.split("_"))]

    def registered_module(self, module, client=None):
        if not self._legacy:
            return super().registered_module(module, client)
        check(module == CONNECTION and client is None, module)
        return self._registry["GraphwarServerConnectionHandler"]

"""Offline controls for demangled player names. No binary inputs needed."""

from unittest import TestCase

from player_transport_names import (
    SERVER_HANDLER, legacy_listener, legacy_listener_constructor,
    ROOM_CALLBACKS, client_impl, client_type, debug_container_getter, unique_symbol, v0_names,
)


CLIENT = "gw2_rebuild::graphwar_client_connection_handler::GraphwarClientConnectionHandler"
TCP = "std::net::tcp::TcpStream"
TYPED = f"{CLIENT}<{TCP}>"


class PlayerNames(TestCase):
    def test_listener_legacy_pair(self):
        plain, generic = SERVER_HANDLER, SERVER_HANDLER + "<L>"
        v0 = f"<{plain}>"

        def pair(owner):
            return [(11, owner + "::new"), (21, owner + "::tick")]

        for owner in (plain, generic):
            self.assertTrue(legacy_listener_constructor(owner + "::new"))
            self.assertEqual(legacy_listener(reversed(pair(owner))), owner)
        self.assertIsNone(legacy_listener(pair(v0)))
        for wrong in (v0, generic + "::Extra", plain + "<Other>", "other::" + plain):
            self.assertFalse(legacy_listener_constructor(wrong + "::new"))
        for rows in (
            pair(generic)[:1],
            pair(plain)[1:],
            [pair(generic)[0], pair(plain)[1]],
            pair(plain) + [pair(v0)[0]],
            pair(plain) + [(31, plain + "::tick")],
            [pair(plain)[0], (11, plain + "::tick")],
        ):
            with self.subTest(rows=rows), self.assertRaises(AssertionError):
                legacy_listener(rows)

    def test_client_owner_is_independent_of_registry(self):
        for impl, ty, legacy in (
            (CLIENT + "<S>", TYPED, True),
            (CLIENT, CLIENT, True),
            (f"<{TYPED}>", TYPED, False),
            (f"<{CLIENT}>", CLIENT, False),
        ):
            symbols = [(10, impl + "::tick"), (11, CLIENT + "::tick_event")]
            self.assertEqual(client_impl(symbols, legacy=legacy), impl)
            self.assertEqual(client_type(reversed(symbols)), ty)
            with self.assertRaises(AssertionError):
                client_impl(symbols, legacy=not legacy)

    def test_reject_ambiguous_or_unrelated_tick(self):
        tick = f"<{CLIENT}>::tick"
        for rows in (
            [],
            [(1, tick), (2, tick)],
            [(1, tick), (1, f"<{TYPED}>::tick")],
            [(1, tick), (1, CLIENT + "::tick")],
            [(1, f"<{CLIENT}<String>>::tick")],
            [(1, tick.replace("gw2_rebuild", "other"))],
            [(1, tick.replace("graphwar_client_connection_handler", "other"))],
        ):
            with self.subTest(rows=rows), self.assertRaises(AssertionError):
                client_impl(rows)

    def test_v0_keys_only_expand_known_methods(self):
        buffer = "<gw2_rebuild::graphwar_stream_buffer::GraphwarStreamBuffer>"
        for method in ("read_event", "write_event"):
            key = f"::GraphwarStreamBuffer>::{method}::<{TCP}>"
            plain = f"{buffer}::{method}"
            self.assertEqual(v0_names(key), (f"{plain}::<{TCP}>", plain))
            self.assertFalse(v0_names(key.replace(TCP, "String")))
        for method in ("tick", "forward_event"):
            key = f"::GraphwarClientConnectionHandler<{TCP}>>::{method}"
            self.assertEqual(v0_names(key), (f"<{TYPED}>::{method}", f"<{CLIENT}>::{method}"))
        self.assertFalse(v0_names("::Other>::write_event::<std::net::tcp::TcpStream>"))
        self.assertFalse(v0_names(("::Other>::tick",)))

    def test_debug_container_and_client_are_distinct(self):
        registry = "<gw2_rebuild::graphwar_module_container::GraphwarModuleContainer>"
        wrapper = "<gw2_rebuild::graphwar_game_client::GraphwarGameClient>"
        names = [f"{registry}::get_module::<{ty}>" for ty in (CLIENT, TYPED)]
        for name in names:
            pair = [(1, name.replace(registry, wrapper)), (2, name)]
            self.assertEqual(debug_container_getter(pair), 2)
            with self.assertRaises(AssertionError):
                debug_container_getter(pair[:1])
        with self.assertRaises(AssertionError):
            debug_container_getter([(1, n) for n in names])

    def test_room_closure_is_exact(self):
        owner = "gw2_rebuild::graphwar_game_server::GameServerData"
        method = "subscribe_to_room_info_updates"
        v0 = f"<{owner}>::{method}"
        typed = v0 + "::<std::net::tcp::TcpListener>::{closure#0}"
        plain = v0 + "::{closure#0}"
        for name in (typed, plain, owner + "::" + method + "::{{closure}}"):
            self.assertEqual(unique_symbol([(1, name)], ROOM_CALLBACKS), (1, name))
        for names in (
            [typed, plain],
            [typed.replace("TcpListener", "String")],
            [plain.replace("closure#0", "closure#1")],
            [plain.replace("gw2_rebuild", "other")],
        ):
            with self.subTest(names=names), self.assertRaises(AssertionError):
                unique_symbol([(1, n) for n in names], ROOM_CALLBACKS)

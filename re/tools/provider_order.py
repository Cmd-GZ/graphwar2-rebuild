"""Trace the Linux 1.99.1 x86_64 debug windows_broker_truth provider fixture.

Use GDB with -nx --batch -iex 'set auto-load off' -x <this script> --args <binary>.
Only set GW2_PROVIDER_PREVIOUS=1 for the pre-change control. This observes
the Rust fixture with in-memory streams. The Windows DLL is checked separately
by windows_providers_oracle.py and windows_provider_lifetime.py.
"""

import ipaddress
import json
import os
import re
import subprocess

import gdb

TEST = "providers_expire_after_sixty_seconds_and_drop_only_their_own_rooms"
previous = os.environ.get("GW2_PROVIDER_PREVIOUS") == "1"
path = os.path.realpath(gdb.current_progspace().filename)
symbols = subprocess.check_output(["nm", "-C", "--defined-only", path], text=True)
labels = re.findall(r"^([0-9a-f]+) [tT] (.*)$", symbols, re.M)
sites = {}
groups = []
active = None
faults = []


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def add(name, kind):
    found = {int(h, 16) for h, label in labels if label == name}
    require(found and not found.intersection(sites), name)
    sites.update(dict.fromkeys(found, kind))


stream = "windows_broker_truth::server_io::Stream"
listener = "windows_broker_truth::server_io::Listener"
root = "gw2_rebuild::_scaffold::server_broker_"
event = "gw2_rebuild::graphwar_event::GraphwarEvent"
table = f"<std::collections::hash::map::HashMap<core::net::socket_addr::SocketAddr, {event}>>"
conn = f"<{root}provider_connection::ServerBrokerProviderConnectionServer<{stream}>>"
handler = f"<{root}room_provider_handler::ServerBrokerRoomProviderHandler<{listener}>>"
add(f"{handler}::accept_connections", "accept")
add(
    f"{conn}::process_with_clock::<windows_broker_truth::{TEST}::{{closure#0}}>",
    "process",
)
add(f"{conn}::new", "new")
add(
    f"<{stream} as gw2_rebuild::graphwar_server_connection_handler::ServerStream>::set_nonblocking",
    "nonblock",
)
add(f"{table}::new", "map")
add("<std::time::Instant>::now", "instant")
add("<core::net::ip_addr::IpAddr as core::str::traits::FromStr>::from_str", "parse")
add("<chrono::offset::utc::Utc>::now", "utc")
add("alloc::fmt::format::format_inner", "format")
add("std::io::stdio::_print", "print")
add("<gw2_rebuild::graphwar_id_maker::GraphwarIdMaker>::get_unique_id", "id")
add(
    f"<gw2_rebuild::graphwar_stream_buffer::GraphwarStreamBuffer>::read_event::<{stream}>",
    "read",
)
add("<gw2_rebuild::graphwar_game_info::GameInfo as core::clone::Clone>::clone", "clone")
add(f"{table}::insert", "table")
add(f"{table}::remove::<core::net::socket_addr::SocketAddr>", "remove")
add(f"<alloc::vec::Vec<{event}>>::push", "push")
add("core::ptr::drop_glue::<gw2_rebuild::graphwar_game_info::GameInfo>", "destroy")
add("core::ptr::drop_glue::<gw2_rebuild::graphwar_event::VersionInfoEvent>", "version")
add("core::ptr::drop_glue::<alloc::string::String>", "drop")


def reg(name):
    return int(gdb.selected_frame().read_register(name)) & ((1 << 64) - 1)


def read(addr, count):
    return bytes(gdb.selected_inferior().read_memory(addr, count))


def word(addr, count=8):
    return int.from_bytes(read(addr, count), "little")


def string(addr):
    ptr, n = word(addr + 8), word(addr + 16)
    require(0 < n <= 100 and n <= word(addr) and ptr, "string length")
    return ptr, read(ptr, n).decode()


def socket(addr):
    # Consult only typed fields. IPv4 leaves most of the 32-byte enum unused.
    variant = word(addr, 2)
    require(variant in (0, 1), "socket variant")
    start, n, port = (4, 16, 28) if variant else (2, 4, 6)
    return str(ipaddress.ip_address(read(addr + start, n))), word(addr + port, 2)


def observe(kind):
    a, b = reg("rdi"), reg("rsi")
    if kind == "drop":
        return kind, string(a)
    if kind == "version":
        return kind, string(a), string(a + 24)
    if kind == "parse":
        require(reg("rdx") == 3 and read(b, 3) == b"::1", "local address")
    if kind == "print":
        before = b"] src/server_broker_room_provider_handler.rs:51 - "
        if active[0] == "process":
            before = b"] src/graphwar_event.rs:1149 - "
        borrowed = previous and active[0] == "accept"
        if borrowed:
            before += b"New connection from "
        template = b"\x01[\xc0" + bytes([len(before)]) + before
        template += b"\xc0\x02.\n\0" if borrowed else b"\xc0\x01\n\0"
        require(read(a, len(template)) == template, "print template")
        arg = word(b + 16)
        return kind, socket(arg) if borrowed else string(arg)
    if kind in ("push", "clone", "table", "destroy"):
        p = {"push": b, "clone": b, "table": reg("rcx"), "destroy": a}[kind]
        if kind == "push" and word(p) == (1 << 63) + 64:
            return "removed", socket(p + 8)
        address = socket(p + 24)
        if kind == "table":
            require(socket(reg("rdx")) == address, "map key mismatch")
        return kind, string(p), address
    if kind == "remove":
        return kind, socket(reg("rdx"))
    return (kind,)


class Return(gdb.FinishBreakpoint):
    def __init__(self, kind):
        super().__init__(gdb.newest_frame(), internal=True)
        self.kind = kind
        self.slot = reg("rdi")

    def stop(self):
        global active
        try:
            if self.kind in ("accept", "process"):
                groups.append(active)
                active = None
            else:
                p = self.slot
                tag = word(p)
                if self.kind == "clone":
                    row = ("copy", string(p), socket(p + 24))
                elif tag < 1 << 63:
                    row = ("incoming", string(p), socket(p + 24))
                elif tag == (1 << 63) + 65:
                    row = ("incoming_version", string(p + 8), string(p + 32))
                elif tag == (1 << 63) + 64:
                    row = ("incoming_remove", socket(p + 8))
                else:
                    row = ("tag", tag - (1 << 63))
                active[-1].append(row)
        except Exception as exc:
            faults.append((self.kind, str(exc)))
            return True
        return False

    def out_of_scope(self):
        faults.append("abandoned stack frame")


class Entry(gdb.Breakpoint):
    def __init__(self, offset, kind):
        super().__init__(f"*{base + offset:#x}", internal=True)
        self.kind = kind

    def stop(self):
        global active
        try:
            kind = self.kind
            if kind in ("accept", "process"):
                require(active is None, "nested provider call")
                peer = socket(reg("rsi") + 16) if kind == "process" else None
                active = (kind, gdb.selected_thread().global_num, peer, [])
                Return(kind)
            elif active and gdb.selected_thread().global_num == active[1]:
                active[-1].append(observe(kind))
                if kind in ("read", "clone"):
                    Return(kind)
        except Exception as exc:
            faults.append((self.kind, str(exc)))
            return True
        return False


gdb.execute("set disable-randomization off")
gdb.execute("set startup-with-shell off")
gdb.execute("set print thread-events off")
gdb.execute(f"starti --exact {TEST} --test-threads=1 --nocapture")
with open(f"/proc/{gdb.selected_inferior().pid}/maps") as maps:
    [base] = [
        int(f[0].split("-")[0], 16)
        for row in maps
        if len(f := row.split(maxsplit=5)) == 6
        and int(f[2], 16) == 0
        and f[-1].strip() == path
    ]
bps = [Entry(addr, kind) for addr, kind in sites.items()]
gdb.execute("continue")
require(not faults, faults)
require(
    active is None and int(gdb.parse_and_eval("$_exitcode")) == 0, "incomplete trace"
)


# The fixed inputs and the *previous* connection set give each step's peers.
# Keep cross-peer hash order free, but check the entire stream within one poll.
with open("re/fixtures/windows_broker_providers.jsonl", encoding="utf-8") as source:
    rows = [json.loads(line) for line in source]


def address(text):
    ip, port = text.rsplit(":", 1)
    return str(ipaddress.ip_address(ip.strip("[]"))), int(port)


class Trace:
    def __init__(self, values):
        self.values = iter(values)

    def take(self, name):
        row = next(self.values, None)
        require(
            row and row[0] == name, f"expected {name}, got {row[0] if row else 'end'}"
        )
        return row[1:]

    def expect(self, name, *args):
        require(self.take(name) == args, f"{name} value or ownership")

    def finish(self):
        require(next(self.values, None) is None, "trailing activity")

    def log(self, text):
        self.expect("format")
        [msg] = self.take("print")
        require(msg[1] == text, "log content")
        self.expect("drop", msg)

    def discard(self, item):
        self.expect("destroy", *item)
        self.expect("drop", item[0])

    def accept(self, peers):
        for fd, raw in peers.items():
            ip = str(ipaddress.ip_address(raw))
            port = 1000 + int(fd)
            self.expect("utc")
            if previous:
                self.expect("print", (ip, port))
            else:
                host = f"[{ip}]" if ":" in ip else ip
                self.log(f"New connection from {host}:{port}.")
            for name in ("id", "new", "nonblock", "map", "instant"):
                self.expect(name)
            if not previous:
                self.expect("parse")
        self.finish()

    def info(self, peer, info, rooms, outgoing):
        wire, origin = self.take("incoming")
        name = info["room_name"]
        require(wire[1] == name and origin == address(info["address"]), "wire payload")
        dest = (peer, origin[1]) if origin[0] == "::1" else origin
        if previous:
            send = wire
        else:
            self.expect("clone", wire, origin)
            send, first = self.take("copy")
            require(send[1] == name and first == origin, "wire copy")
        self.expect("clone", send, dest)
        saved, second = self.take("copy")
        require(saved[1] == name and second == dest, "stored copy")
        # Allocation identities are meaningful only for simultaneously live names.
        alive = [item[0][0] for item in [*rooms.values(), *outgoing]]
        alive.extend([wire[0], saved[0]])
        if not previous:
            alive.append(send[0])
        require(len(alive) == len(set(alive)), "alias among live room names")
        self.expect("table", saved, dest)
        if dest in rooms:
            self.discard(rooms[dest])
        rooms[dest] = saved, dest
        self.expect("push", send, dest)
        outgoing.append((send, dest))
        if not previous:
            self.discard((wire, origin))

    def poll(self, peer, data, rooms, removed):
        outgoing = []
        while True:
            self.expect("read")
            if not data:
                self.expect("tag", (1 << 63) - 2)  # Err
                break
            length = 2 + int.from_bytes(data[:2], "big")
            if len(data) < 2 or len(data) < length:
                self.expect("tag", (1 << 63) - 1)  # Ok(None)
                break
            payload, data = data[2:length], data[length:]
            if payload == b"x":
                self.expect("utc")
                self.log("Failed to deserialize x.")
                self.expect("tag", (1 << 63) - 1)
                break
            [(kind, obj)] = json.loads(payload).items()
            if kind == "GameInfo":
                self.info(peer, obj["game_info"], rooms, outgoing)
            elif kind == "GameRemoved":
                origin = address(obj["game_address"])
                self.expect("incoming_remove", origin)
                dest = (peer, origin[1]) if origin[0] == "::1" else origin
                self.expect("remove", dest)
                if dest in rooms:
                    self.discard(rooms.pop(dest))
                self.expect("removed", dest)
            elif kind == "VersionInfo":
                version, system = self.take("incoming_version")
                require(version[0] != system[0], "version alias")
                require(
                    (version[1], system[1]) == (obj["version"], obj["system"]),
                    "version fields",
                )
                self.expect("version", version, system)
                self.expect("drop", version)
                self.expect("drop", system)
            else:
                require(kind == "GameHeartbeat", "unexpected frame")
                self.expect("tag", 63)
        if removed:
            for item in outgoing:
                self.discard(item)
        self.finish()
        return data


def verify(groups):
    calls = iter(groups)
    live, pending, rooms = {}, {}, {}
    require(len(rows) == 16 and len(groups) == 41, "fixture or call count changed")
    for row in rows:
        after = {str(fd): address(peer) for fd, peer, _ in row["connections"].values()}
        if row["accept"] is not None:
            kind, _, _, trace = next(calls)
            require(kind == "accept", "expected accept")
            Trace(trace).accept(row["accept"])
        else:
            todo = {addr: fd for fd, addr in live.items()}
            require(len(todo) == len(live), "ambiguous peer")
            for _ in range(len(todo)):
                kind, _, peer, trace = next(calls)
                require(kind == "process" and peer in todo, "unexpected connection")
                fd = todo.pop(peer)
                data = pending.get(fd, b"") + bytes.fromhex(row["feed"].get(fd, ""))
                pending[fd] = Trace(trace).poll(
                    peer[0], data, rooms.setdefault(fd, {}), fd not in after
                )
        require(
            {fd: len(data) for fd, data in pending.items() if data} == row["unread"],
            "unread",
        )
        live = after
    require(next(calls, None) is None and not live, "incomplete fixture")
    labels = [event[0] for _, _, _, trace in groups for event in trace]
    for kind, count in dict(
        new=8, incoming=20, removed=5, version=1, clone=20 if previous else 40
    ).items():
        require(labels.count(kind) == count, f"fixture coverage: {kind}")


verify(groups)
print(
    "FINISHED",
    "previous" if previous else "current",
    "8 accepts, 38 polls, 20 rooms, 5 removals, 1 version",
)

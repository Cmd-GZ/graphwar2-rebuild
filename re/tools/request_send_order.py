"""Check sends and drops in the Linux 1.99.1 debug windows_broker_truth fixture.

Run inside GDB with -nx --batch -iex 'set auto-load off' -x <this script>
--args <test binary>. Only set GW2_REQUEST_PREVIOUS=1 for the negative control.
The test uses in-memory streams. Evidence about the original Windows library
comes separately from windows_request_write.py.
"""

import os
import re
import subprocess

import gdb

TEST = "original_request_list_updates_system_counts_one_event_per_client_per_pass"
path = os.path.realpath(gdb.current_progspace().filename)
raw = subprocess.check_output(["nm", "-C", "--defined-only", path], text=True)
sites = {}


def add(name, kind):
    addresses = {
        int(h, 16) for h, label in re.findall(r"^([0-9a-f]+) [tT] (.*)$", raw, re.M) if label == name
    }
    if not addresses:
        raise ValueError(name)
    for addr in addresses:
        if addr in sites:
            raise ValueError((addr, name))
        sites[addr] = kind


prefix = "gw2_rebuild::_scaffold::server_broker_room_request_handler::"
stream = "windows_broker_truth::server_io::Stream"
connection = f"gw2_rebuild::server_broker_request_connection::ServerBrokerRequestConnectionServer<{stream}>"
handler = f"<{prefix}ServerBrokerRoomRequestHandler<windows_broker_truth::server_io::Listener>>"
old = bool(re.search(r" [tT] " + re.escape(prefix + "log") + r"$", raw, re.M))
check_previous = os.environ.get("GW2_REQUEST_PREVIOUS") == "1"
if old != check_previous:
    raise ValueError("unexpected send logger in the test executable")
if old:
    add(f"{prefix}log", "line")
else:
    add("std::io::stdio::_print", "log")
    add("<chrono::offset::utc::Utc>::now", "utc")
    add("alloc::fmt::format::format_inner", "fmt")
    add("core::ptr::drop_glue::<alloc::string::String>", "string")
add(f"{handler}::send_event", "broadcast")
add(f"{handler}::send_event_to_connection", "unicast")
add(f"<{connection}>::send_event", "write")
for name, kind in (
    (stream, "stream"),
    (connection, "connection"),
    ("core::io::error::Error", "error"),
    ("core::result::Result<(), core::io::error::Error>", "result"),
    ("gw2_rebuild::graphwar_event::VersionInfoEvent", "version"),
):
    add(f"core::ptr::drop_glue::<{name}>", kind)


def reg(name):
    return int(gdb.selected_frame().read_register(name)) & ((1 << 64) - 1)


def qword(addr):
    return int.from_bytes(gdb.selected_inferior().read_memory(addr, 8), "little")


events = []


def record(*args):
    events.append(args)


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


class Return(gdb.FinishBreakpoint):
    def __init__(self, what):
        super().__init__(gdb.newest_frame(), internal=True)
        self.what = what

    def stop(self):
        global phase
        if self.what == "write":
            record("reply", hex(reg("rax")))
        else:
            record("end", self.what)
            phase = False
        return False


phase = False


class Entry(gdb.Breakpoint):
    def __init__(self, offset, what):
        super().__init__(f"*{base + offset:#x}", internal=True)
        self.what = what

    def stop(self):
        global phase
        what = self.what
        if what in ("broadcast", "unicast"):
            if phase:
                raise ValueError("nested send")
            phase = True
            record("begin", what)
            Return(what)
        elif phase:
            arg = reg("rdi")
            if what == "write":
                record("write")
                Return(what)
            elif what in ("result", "error"):
                record(what, hex(qword(arg)))
            elif what == "line":
                record("log", arg)
            elif what == "log":
                template = bytes(gdb.selected_inferior().read_memory(arg, 58))
                second = qword(reg("rsi") + 16)
                cap, buf, n = (qword(second + offset) for offset in (0, 8, 16))
                data = bytes(gdb.selected_inferior().read_memory(buf, min(n, 64)))
                record("print", template, cap, n, hex(buf), data)
            elif what == "string":
                record(what, hex(qword(arg + 8)))
            else:
                record(what)
        return False


gdb.execute("set disable-randomization off")
gdb.execute("set startup-with-shell off")
gdb.execute("set print thread-events off")
gdb.execute(f"starti --exact {TEST} --test-threads=1 --nocapture")
with open(f"/proc/{gdb.selected_inferior().pid}/maps") as maps:
    [base] = [
        int(f[0].split("-")[0], 16)
        for row in maps
        if len(f := row.split(maxsplit=5)) == 6 and int(f[2], 16) == 0 and f[-1].strip() == path
    ]
bps = [Entry(addr, kind) for addr, kind in sites.items()]
gdb.execute("continue")
if phase or int(gdb.parse_and_eval("$_exitcode")) != 0:
    raise RuntimeError("trace incomplete")


def check_path(route, pointer, trace):
    if pointer == "0x0":
        check(trace == [("result", pointer)], trace)
        return "sent"
    # The Error returned by the stream is distinct from the error
    # returned by the framing layer. Compare the latter by identity.
    line = 125 if route == "unicast" else 109
    drop = [("result", pointer), ("error", pointer)]
    version = [("version",)] if ("version",) in trace else []
    conn = [("connection",), ("stream",)]
    if old:
        start = drop + [("log", line)]
        want = start + (conn + version if line == 125 else version + conn)
    else:
        [(kind, template, cap, n, buf, text)] = [row for row in trace if row[0] == "print"]
        fmt = f"] src/server_broker_room_request_handler.rs:{line} - ".encode()
        check(template.startswith(b"\x01[\xc0" + bytes([len(fmt)]) + fmt + b"\xc0\x01\n\0"), "outer log")
        check(
            cap == 50
            and n == len(text) == 35
            and re.fullmatch(rb"Connection from \[::1\]:107[359] removed\.", text),
            "inner log",
        )
        expected_port = 3 if line == 125 else 5 if version else 9
        check(f":107{expected_port} ".encode() in text, ("peer", text))
        start = [("utc",), ("fmt",), ("print", template, cap, n, buf, text), ("string", buf)]
        if version:
            # Both strings in the version record are destroyed before returning.
            strings = [row for row in trace if row[0] == "string" and row[1] != buf]
            check(len(strings) == len(set(strings)) == 2, "version strings")
            version += strings
        want = start + (conn + version + drop if line == 125 else version + drop + conn)
    check(trace == want, (route, trace, want))
    print("verified", route, line, "with version" if version else "without version")
    return (route, bool(version))


def verify():
    active = None
    writes = 0
    paths = []
    groups = []
    for i, (key, *args) in enumerate(events):
        if key == "begin":
            check(active is None, "nested send")
            active = args[0]
            check(events[i + 1][0] in ("write", "end"), "activity before first write")
        elif key == "end":
            check(active == args[0], "mismatched return")
            groups.append(active)
            active = None
        elif key == "write":
            check(active is not None and writes == len(paths), "overlapping write")
            writes += 1
            start = i + 1
        elif key == "reply":
            check(active is not None and len(paths) < writes, "missing write")
            inside = events[start:i]
            expected = 1 if args[0] == "0x0" else 2
            check(len(inside) == expected and inside[0] == ("result", "0x0"), inside)
            if expected == 2:
                check(inside[1][0] == "error" and inside[1][1] not in (args[0], "0x0"), inside)
            stop = next(j for j in range(i + 1, len(events)) if events[j][0] in ("write", "end"))
            paths.append(check_path(active, args[0], events[i + 1 : stop]))
    check(groups.count("unicast") == groups.count("broadcast") == 3 and active is None, groups)
    check(writes == len(paths) == 12 and paths.count("sent") == 9, paths)
    check(set(paths) == {"sent", ("unicast", True), ("broadcast", True), ("broadcast", False)}, paths)


verify()
print("FINISHED", "previous" if old else "current", "12 sends, 3 failures")

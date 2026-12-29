"""Windows directory host fixtures, log decoding, and optional 2.0.50 comparison.

Keep the primary 2.0.60 PE check intact. Legacy RVAs, allocator spelling
and socket ABI are valid only for the pinned historical DLL.
"""

import struct
from types import SimpleNamespace

from linux_oracle import _require as check
from stream_buffer_oracle import BUFFER, EVENT, STAMP
from unicorn import x86_const as x
from windows_broker_oracle import FD, NOW, PORT, REQUEST, B, Broker
from windows_machine import WindowsMachine
from windows_pe_check import DEFAULT_DLL, load_dll

# Historical alias and depot identification: see depot_history.py, WIN50.
HISTORY_SHA = "05c1830b2449e92b48c036bcbab5213e393c7ec90c817ea44dc3f9cd743a0540"


class Historical(WindowsMachine):
    @staticmethod
    def specimen():
        dll = load_dll(DEFAULT_DLL.with_name("graphwarrust-early2026.dll"), expect_sha=False)
        check(dll.sha256 == HISTORY_SHA and dll.image_base == B, "expected Windows 2.0.50")
        return dll

    def allocator_site(self, symbol):
        [pc] = [pc for pc, names in self.text.items() if "__rust_" + symbol in names]
        expected = 0x1ABFF0 + 16 * ("alloc", "dealloc", "realloc", "alloc_zeroed").index(symbol)
        check(pc == B + expected, ("2.0.50 allocator", symbol))
        return pc


class RequestBroker(Broker):
    def __init__(self, old):
        self.old = old
        if not old:
            super().__init__()
            return
        self.vm = vm = Historical()
        self.platform = SimpleNamespace(allocations=vm.memory_imports(), outputs=[])
        self.next_fd, self.next_port, self.time = FD, PORT, NOW
        self.settings, self.peers, self.accepts = [], {}, []
        self.seed = vm.alloc(16)
        self.bind_error = False
        self.other = 39

        def now(out, *_):
            vm.wr(out, STAMP)
            return out

        for pc, fn in (
            (0x13F9470, lambda *_: self.seed),
            (0x13DA080, lambda *_: self.time),
            (0x13F2190, lambda _, p, *__: self.bind(p)),
            (0x13D3090, self.nonblocking),
            (0x13D2D30, self.accept),
            (0x1439224, self.close),
            (0x461F50, now),
            (0x13CFD10, lambda p, *_: self.platform.outputs.append(p)),
        ):
            vm.hook(B + pc, fn)
        for pc, op in ((0x13D26D0, "peek"), (0x13D37B0, "read"), (0x13D3760, "write")):
            vm.hook(B + pc, lambda fd, buf, want, _, op=op: self.operation(op, fd, buf, want))
        self.read_server = vm.method((REQUEST[0], REQUEST[1] + "Server"), "read_event", 0xDA2A0)
        self.decode = vm.method(EVENT, "deserialize", 0xA4730)
        self.write = vm.method(BUFFER, "write_event", 0xD7DE0)
        self.out = vm.alloc(128)

    def error_blocks(self, value, text):
        """Follow all three allocations of the owned io::Error in these two DLLs."""
        check(self.error(value) == "Other: " + text, "unexpected error")
        box = value - 1
        string = self.vm.rq(box)
        payload = self.vm.rq(string + 8)
        blocks = (box, string, payload)
        live = self.platform.allocations
        check(len(set(blocks)) == 3, "aliased error")
        check([live[p] for p in blocks] == [(24, 8), (24, 8), (len(text.encode()), 1)], "error layout")
        return blocks

    def deserialize(self, event):
        if not self.old:
            return super().deserialize(event)
        vm = self.vm
        data = event.encode()
        ptr = vm.alloc(len(data))
        vm.wr(ptr, data)
        vm.invoke(self.decode, self.out, ptr, len(data))
        check(vm.rq(self.out) != (1 << 63) + 72, "2.0.50 event decoding")
        return self.out


class HostMessages(list):
    """Inspect live 2.0.60 _print arguments as Platform.capture saves its copy, before ret()."""

    # Return RVA, String::Display RVA, expected capacity.
    SITES = {
        47: (0x1AB5D7, 0x1A67D0, 54),
        90: (0xF979D, 0xE5B70, 50),
        109: (0xF9209, 0xE5B70, 50),
        125: (0x1ABE15, 0x1A67D0, 50),
    }

    def __init__(self, broker, fd, *lines):
        super().__init__(broker.platform.outputs)
        self.vm, self.heap = broker.vm, broker.platform.allocations
        self.fd, self.lines, self.pending = fd, list(lines), None
        broker.platform.outputs = self

    def append(self, snapshot):
        if self.lines is not None:
            assert self.lines and self.pending is None, "unexpected print"
            line = self.lines.pop(0)
            ret, formatter, capacity = self.SITES[line]
            vm, u, base = self.vm, self.vm.uc, self.vm.pe.image_base
            assert u.reg_read(x.UC_X86_REG_RIP) == base + 0x1313150
            assert vm.rq(u.reg_read(x.UC_X86_REG_RSP)) == base + ret
            fmt, args = (u.reg_read(r) for r in vm.ARGS[:2])
            module = "request_connection" if line == 47 else "room_request_handler"
            label = f"] src/server_broker_{module}.rs:{line} - ".encode()
            template = b"\x01[\xc0" + bytes([len(label)]) + label + b"\xc0\x01\n\0"
            assert vm.rd(fmt, len(template)) == template, "host log template"
            clock, utc, slot, display = struct.unpack("<4Q", vm.rd(args, 32))
            assert vm.rd(clock, 12) == STAMP and utc == base + 0x128EB0
            assert any("DateTime" in n and "Display" in n for n in vm.text[utc])
            assert display == base + formatter
            assert any("6String" in n and "7Display3fmt" in n for n in vm.text[display])
            text = (
                b"Failed to read tcp_stream. Connection Lost"
                if line == 47
                else f"Connection from [::1]:{1000 + self.fd} removed.".encode()
            )
            cap, ptr, size = struct.unpack("<3Q", vm.rd(slot, 24))
            assert cap == capacity and self.heap[ptr] == (cap, 1)
            assert size == len(text) and vm.rd(ptr, size) == text, "host log text"
            self.pending = line, ptr
        super().append(snapshot)

    def released(self, line):
        assert self.pending and self.pending[0] == line, "missing print"
        assert self.pending[1] not in self.heap, "log allocation retained"
        self.pending = None

    def finish(self):
        assert self.lines == [] and self.pending is None
        self.lines = None  # Further prints belong to the fixture teardown.

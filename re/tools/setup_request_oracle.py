#!/usr/bin/env python3
"""Observe original setup button closures and LineEdit requests in the real queue.

Only the engine boundary is simulated. Native registration, both callback
vtable entries, request constructors, client replacement and serialization
are from the pinned Linux ELF. No socket is opened or message transmitted.
"""
import struct

from game_client_oracle import DI, SI, HIGH
from linux_oracle import ROOT, fixture_mode, jsonl
from setup_control_oracle import Setup

OUT = ROOT / "fixtures/setup_requests.jsonl"


class MissingButton(Exception):
    pass


def required_row_nodes():
    nodes = ("GraphwarRootNode", "ChangeTeamButton", "RemovePlayerButton",
             "AddSoldierButton", "RemoveSoldierButton")
    for index, node in enumerate(nodes):
        q = Setup([node])
        q.wr(q.scene + 0x1f5, b"\x01")
        if index == 0:
            q.hook(0x3ab590, lambda uc: q.wq(uc.reg_read(DI), 0))
        q.hook(0x3ad570, q.lookup)

        def unwrap(uc):
            loc = uc.reg_read(DI)
            file = q.rd(q.rq(loc), q.rq(loc + 8)).decode()
            assert file == "src/graphwar_setup_control.rs", file
            raise MissingButton(q.u32(loc + 16), q.u32(loc + 20))

        q.hook(q.rq(0x9ba870), unwrap)
        try:
            q.invoke_sparse(0x4c4c20, q.scene, 5, q.alloc(128), 2)
        except MissingButton as failure:
            wired = [key for p, key in q.nodes.items() if q.rq(p + 72)]
            assert tuple(wired) == nodes[1:index]
            assert q.rd(q.scene + 0x1f5, 1) == b"\x01"
            yield node, failure.args
        else:
            raise AssertionError(f"missing {node} did not enter the unwrap branch")


class Requests(Setup):
    def __init__(self, pid, missing):
        super().__init__(missing)
        self.hook(0x3ad570, self.lookup)
        self.wq(self.rq(0x9ba6b0) + 0x11e0, 0x4066c0)  # GString drop
        self.hook(self.rq(0x9ba8e8), self.display)
        self.hook(self.rq(0x9bc130), self.clear_input)
        self.changes = []
        self.text = ""
        self.ready_setup()
        self.invoke_sparse(0x4c4c20, self.scene, pid, self.alloc(128), 2)
        self.buttons = []
        for p, name in self.nodes.items():
            if not self.rq(p + 72) or name.startswith("Chat"):
                continue
            entry = self.rq(p + 64)
            box, vtable = self.rq(entry), self.rq(entry + 8)
            size = self.rq(vtable + 8)
            assert self.rq(p + 72) == 1 and size in (8, 16) and self.rq(box) == self.backend - 24
            if size == 16:
                assert self.u32(box + 8) == pid
            self.buttons.append((name, box, vtable))
        assert all(x not in self.hook_funcs for x in (
            0x4cf670, 0x4c4c20, 0x4c27f0, 0x4c44b0, 0x5175b0, 0x5172d0, 0x517490,
            self.rq(0x9bac80), 0x504500, 0x5041b0, 0x3e2830, 0x3d3630, 0x477fa0))

    def display(self, uc):
        assert self.rq(self.backend - 8) == (1 << 64) - 1
        assert self.rq(uc.reg_read(DI)) == 0x31416
        raw = self.text.encode()
        ptr = self.alloc(len(raw) + 1)
        if raw:
            self.wr(ptr, raw)
        self.wr(self.rq(uc.reg_read(SI)), struct.pack("<3Q", len(raw), ptr, len(raw)))
        self.changes.append("display")
        return 0

    def clear_input(self, uc):
        assert self.rq(self.backend - 8) == (1 << 64) - 1
        assert uc.reg_read(DI) == self.scene + 0x130
        self.changes.append("clear")

    def wires(self):
        if not self.rq(self.client):
            return []
        vec = self.alloc(24)
        cap, ptr, head, count = struct.unpack("<4Q", self.rd(self.queue + 24, 32))
        result = []
        for i in range(count):
            p = ptr + ((head + i) % cap) * 72
            tag = self.rq(p) - HIGH
            if tag == 30:  # Initial game state enqueued before the button inputs.
                continue
            self.invoke_sparse(0x504500, vec, p)
            result.append([tag, self.rd(self.rq(vec + 8), self.rq(vec + 16)).decode()])
        return result

    def press(self, text, lock, connection, once=False):
        self.text = text
        self.changes.clear()
        present = bool(self.rq(self.client))
        if present:
            self.remote_event("LockInfo", lock=lock)
            if connection is not None:
                self.remote_event("NewConnection", connection_id=connection)
            handler = self.registry[-21][-1]  # slot 2
            assert self.u32(handler + 24) == int(connection is not None)
            assert connection is None or self.u32(handler + 28) == connection
        before = self.wires()
        assert not before
        refs = self.rq(self.backend - 24)
        for _, box, vt in self.buttons:
            pc = self.rq(vt + (24 if once else 32))
            assert pc not in self.hook_funcs
            self.invoke_sparse(pc, box, 1, 0)
        assert self.rq(self.backend - 24) == refs - len(self.buttons) * int(once)
        self.invoke_sparse(0x4c27f0, self.scene, 0x31416)
        assert self.rq(self.backend - 8) == 0
        p = self.backend + 0xf8
        room = self.rd(self.rq(p + 8), self.rq(p + 16)).decode()
        self.invoke_sparse(0x4c44b0, self.scene, 0x31416)
        assert self.rq(self.backend - 8) == 0
        assert self.rq(self.backend - 8) == 0
        if present:
            assert self.rq(self.queue + 16) == 0 and self.rd(self.gsm + 0x11e, 1) == bytes([lock])
        after = self.wires()
        assert after[:len(before)] == before
        return dict(text=text, lock=lock, connection=connection, once=once, room=room,
                    client=present, changes=list(self.changes), appended=after[len(before):])


def cases():
    for pid, missing in [(0xfedcba98, []), (0, ["LockButton", "ChatLineEdit"]),
                         (0xffffffff, ["FunctionModeButton", "TurnModeButton"])]:
        q = Requests(pid, missing)
        steps = [q.press("before", False, None)]
        q.run("open")
        steps.append(q.press("  你好 🌙  ", False, None))
        steps.append(q.press("  [b]a[/b]\n\t", True, 0))
        steps.append(q.press("", False, 0xffffffff))
        steps.append(q.press("   ", True, 37))
        q.run("stop")
        steps.append(q.press("between", False, None))
        q.run("open")
        steps.append(q.press("after", True, 71))
        steps.append(q.press("after", True, 71, once=True))
        assert steps[-2]["appended"] == steps[-1]["appended"]
        yield dict(pid=pid, missing=missing, buttons=[name for name, _, _ in q.buttons], steps=steps)


if __name__ == "__main__":
    write = fixture_mode(__doc__)
    required = dict(required_row_nodes())
    assert required == {
        "GraphwarRootNode": (257, 133),
        "ChangeTeamButton": (260, 145), "RemovePlayerButton": (267, 149),
        "AddSoldierButton": (274, 145), "RemoveSoldierButton": (281, 151),
    }, required
    print("missing row nodes enter unwrap at", required)
    jsonl(OUT, list(cases()), write)

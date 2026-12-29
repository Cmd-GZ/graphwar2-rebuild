#!/usr/bin/env python3
"""Compare Linux LAN error ownership, log order and broadcast clocks offline.

Run real malformed JSON through the receiver. Also force ONE serializer return
using a copy of a pointer-free error created by that same image. This substitution
tests lifetime only. A valid room is not known to make serialization fail.
--previous targets the early drops on both paths after the bind fixes.
"""

import gc
import json
from struct import pack, unpack

from lan_lifetime_oracle import NS
from lan_retention import Guest, NOW
from lan_tick_return import LAN, LIFETIME, method
from legacy_room import comparison_images
from linux_oracle import _require as check
from player_machine import DI, SI, DX
from room_lookup_oracle import socket

PREFIX = b"[1970-01-01 00:01:"
FILE = b" UTC] src/graphwar_lan_broadcaster_v6.rs:"
EXAMPLES = (
    (b"{", None),
    (b"null", b"invalid type: null, expected struct GameInfo"),
    (b'{"room_name": "A"}', b"missing field `game_state`"),
)
SERIALIZE = {
    "<gw2_rebuild::graphwar_game_info::GameInfo as serde::ser::Serialize>::serialize::<&mut serde_json::ser::Serializer<&mut alloc::vec::Vec<u8>>>",
    "gw2_rebuild::graphwar_game_info::_::<impl serde::ser::Serialize for gw2_rebuild::graphwar_game_info::GameInfo>::serialize",
}


class Scope(Guest):
    def __init__(self, path, previous):
        super().__init__(path, False)
        self.early = previous
        self.start("")
        self.code, self.name, self.sent, self.injected = None, None, None, None
        if path:
            (self.serializer,) = {pc for pc, n in self.symbols if n in SERIALIZE}
            setter = method(self, LAN, "set_room_info")
            sender = self.pick("::socket::UdpSocket>::send_to")
        else:
            self.serializer, setter, sender = 0x5060D0, 0x4572C0, 0x9026A0
        self.setter = setter
        self.stub(sender, self.capture)
        free = self.one("__rustc::__rust_dealloc")
        release = self.hooks[free]

        def record(u):
            p, size, align = [u.reg_read(i) for i in (DI, SI, DX)]
            if (size, align) == (40, 8):
                self.code = self.rd(p, size)
                self.steps.append("error")
                if self.injected is not None:
                    check(p == self.injected, "wrong serializer error")
                    self.at_drop = self.stamp()
            elif p == self.sent:
                check(self.rd(p, len(self.packet)) == self.packet)
                self.steps.append("payload")
            elif self.name and self.rd(p, size) == self.name:
                self.steps.append("detail")
            return release(u)

        self.hooks[free] = record

    def stamp(self):
        sec, nano = unpack("<QI", self.rd(self.slot + 72, 12))
        return sec * NS + nano

    def capture(self, u):
        self.sent = u.reg_read(SI)
        return self.send(u)

    def receive_cases(self):
        src = socket("fe80::1", 42968, 17, 7)
        self.tick((src, b"\xff"))
        check(self.steps == ["now", "recv", "now"])
        for raw, self.name in EXAMPLES:
            self.tick((src, raw))
            message = (
                PREFIX + b"40" + FILE + b"97 - Failed to deserialize " + raw + b".\n"
            )
            # One temporary error goes away in serde. Track the remaining
            # error separately, including its String allocation when present.
            log, release = (
                ["now", message],
                ["detail", "error"] if self.name else ["error"],
            )
            body = release + log if self.early else log + release
            check(self.steps == ["now", "recv", "error", *body, "now"], self.steps)
            tag, _, _, line, column = unpack("<5Q", self.code)
            check((tag, line, column) == (0 if self.name else 3, 1, len(raw)))
            if not self.name:
                self.error = self.code
            check(self.rq(self.table + 24) == 0 and self.stamp() == NOW)
        self.name = None

    def successful_sends(self):
        row = next(
            s
            for line in LIFETIME.read_text().splitlines()
            for s in json.loads(line)["steps"]
            if s[0] == "send"
        )
        self.packet, self.target = row[-1].encode(), row[2]
        name, text = self.alloc(24), self.new(3, 1)
        self.wr(text, b"LAN")
        self.wr(name, pack("<3Q", 3, text, 3))
        self.wr(self.STACK_BASE + self.STACK_SIZE - 0x2000, pack("<4Q", 0, 1, 2, 1))
        self.invoke(self.setter, self.slot, name, 1, 2, 35245, 1)
        self.now = NOW + NS
        self.tick()
        check(self.steps == ["now", "recv", "now", "now"] and self.stamp() == NOW)
        for self.fail in (False, True):
            due = self.stamp() + NS + 1
            self.clock = [due, due, due + 7, due + 10]
            self.tick()
            check(
                self.steps == ["now", "recv", "now", "send", "payload", "now", "now"],
                self.steps,
            )
            check(self.stamp() == due + 7)

    def force_error(self):
        def fail(u):
            check(u.reg_read(DI) == self.slot and self.injected is None)
            self.steps.append("serialize")
            self.injected = self.new(40, 8)
            self.wr(self.injected, self.error)
            return self.injected

        self.stub(self.serializer, fail)
        self.uc.ctl_flush_tb()
        previous = self.stamp()
        due = NOW + 4 * NS
        self.clock = [due, due, due, due + 13, due + 17]
        self.tick()
        message = PREFIX + b"44" + FILE + b"126 - Failed to serialize game info.\n"
        tail = ["error", "now"] if self.early else ["now", "error"]
        check(
            self.steps
            == ["now", "recv", "now", "serialize", "now", message, *tail, "now"],
            self.steps,
        )
        check(
            self.stamp() == due + 13
            and self.at_drop == (previous if self.early else due + 13)
        )
        check(self.u32(self.slot + 184) == 37 and self.injected in self.frees)
        return self.at_drop - NOW


def run(path=None, previous=False):
    m = Scope(path, previous)
    m.receive_cases()
    m.successful_sends()
    print(
        "early" if previous else "late",
        "stamp at serializer error drop (ns)",
        m.force_error(),
    )


if __name__ == "__main__":
    roles = comparison_images(__doc__)
    run()
    for library, previous in roles.items():
        gc.collect()
        run(library, previous)
    print(
        "PASS 8 Linux frames per library, original,",
        len(roles) - sum(roles.values()),
        "players,",
        sum(roles.values()),
        "early-drop controls",
    )

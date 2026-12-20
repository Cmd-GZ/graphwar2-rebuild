#!/usr/bin/env python3
"""Compare live worker startup, per-command releases and snapshot access, Linux 2.0.60."""
import argparse
import json
import subprocess

from unicorn import UC_HOOK_MEM_WRITE
from unicorn.x86_const import UC_X86_REG_RIP as PC

from rust_test_trace import build, trace_test
from server_lifetime_oracle import DI, EMPTY, SP, Server, Worker

COMMANDS = ["unknown", "name_最初", "reset_modes", "level_0", "stop", "name_after", "tail"]
TARGET = "server_worker_truth"
TEST = "worker_consumes_one_batch_and_reports_one_port"


class Order(Worker):
    def run_batch(self, occupied):
        self.occupied = occupied
        self.life = room = Server(self)
        room.start(9876 if occupied else None)
        room.check_capture()
        for command in COMMANDS:
            room.setup(command)
        assert self.rq(0x9bac98) == 0x3c2530
        assert self.rq(0x9ba5a0) == 0x528070
        events, live = [], {}

        def receive(uc, _):
            value = uc.reg_read(SP) + 0xe8
            if self.rq(value) == EMPTY:
                events.append("empty")
                return
            ptr = self.rq(value + 8)
            assert self.rq(value) and ptr not in live
            live[ptr] = room.string(value)
            events.append("get " + live[ptr])

        def release(uc, _):
            ptr = uc.reg_read(DI)
            if ptr in live:
                assert self.rq(uc.reg_read(SP)) == 0x45246a
                events.append("drop " + live.pop(ptr))

        def lock(uc, kind, value, size, word, _):
            pc = uc.reg_read(PC)
            assert pc in (0x44eba6, 0x44ece9), hex(pc)
            if pc == 0x44eba6:
                events.append("lock")

        self.trace(0x451c9a, receive)
        for site, name in self.imports.items():
            if name == "free":
                self.trace(site, release)
        mutex = self.rq(room.slot + 72) + 16
        self.uc.hook_add(UC_HOOK_MEM_WRITE, lock, begin=mutex, end=mutex + 3)
        for addr, tag in [(0x46be70, "state"), (0x46aa50, "tick"), (0x3d3630, "pump")]:
            self.trace(addr, lambda uc, pc, name=tag: events.append(name))
        self.invoke_sparse(0x438830, room.captured[0], timeout_us=5_000_000)
        assert not live
        assert room.port() == (None if occupied else 9876)
        after = room.snapshot()
        assert after["dirty"] == (not occupied)
        assert after["info"]["room_name"] == ("" if occupied else "after")
        room.stop()
        return events


def symbols(binary):
    wanted = {
        "worker": "gw2_rebuild::graphwar_game_server::game_server_thread",
        "recv": "<std::sync::mpsc::Receiver<gw2_rebuild::graphwar_game_server::RxTxData>>::try_recv",
        "lock": "<std::sync::poison::mutex::Mutex<gw2_rebuild::graphwar_game_info::GameInfo>>::lock",
        "pump": "<gw2_rebuild::graphwar_event_handler::GraphwarEventHandler>::process_events",
    }
    for key, part in [("tick", "tick_handler::GraphwarTickHandler"),
                      ("state", "game_state_manager::GraphwarGameStateManager")]:
        wanted[key] = ("<gw2_rebuild::graphwar_module_container::GraphwarModuleContainer>"
                       "::get_module::<gw2_rebuild::graphwar_" + part + ">")
    source = subprocess.check_output(["nm", "-C", binary], text=True).splitlines()
    table = {}
    for key, name in wanted.items():
        hits = [line.split()[0] for line in source if line.endswith(" " + name)]
        assert len(hits) == 1, (name, hits)
        table[key] = int(hits[0], 16)
    return table


TRACE = r"""
let active = null, events, live;
const hook = (key, f) => Interceptor.attach(Process.mainModule.base.add(sites[key]), f);
hook("worker", {
    onEnter() {
        active = this.threadId;
        events = [];
        live = new Map();
    },
    onLeave() {
        active = null;
        send([events, live.size]);
    }
});
for (const name of ["tick", "state", "pump", "lock"]) {
    hook(name, { onEnter() { if (active === this.threadId) events.push(name); } });
}
hook("recv", {
    onEnter(args) { if (active === this.threadId) this.dst = args[0]; },
    onLeave() {
        if (!this.dst) return;
        // A String capacity fits in isize. Do not inspect the other fields on Err.
        if (this.dst.readS64().compare(0) < 0) {
            events.push("empty");
        } else {
            const len = this.dst.add(16).readU64().toNumber();
            if (len < 1 || len > 96) throw new Error("unexpected command length " + len);
            const addr = this.dst.add(8).readPointer();
            const name = addr.readUtf8String(len);
            live.set(addr.toString(), name);
            events.push("get " + name);
        }
    }
});
Interceptor.attach(Module.getGlobalExportByName("free"), {
    onEnter(args) {
        if (active !== this.threadId) return;
        const id = args[0].toString();
        if (live.has(id)) {
            events.push("drop " + live.get(id));
            live.delete(id);
        }
    }
});
"""


def observations(binary):
    source = "const sites = " + json.dumps(symbols(binary)) + ";\n" + TRACE
    return trace_test(binary, TEST, source)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--baseline", metavar="BINARY", help="test linked to the pre-fix worker")
    parser.add_argument("--binary", help="override the debug test executable")
    args = parser.parse_args()
    if args.binary and args.baseline:
        parser.error("Specify one binary")
    failed, successful = [Order().run_batch(busy) for busy in (True, False)]
    assert not failed
    assert successful[0] == "tick" and successful.count("pump") == 1
    assert successful.count("lock") == 10
    assert [x for x in successful if " " in x] == [
        kind + command for command in COMMANDS for kind in ("get ", "drop ")
    ]
    actual = observations(args.baseline or args.binary or build(TARGET))
    if args.baseline:
        old = [v for v in successful if not v.startswith("drop ")]
        expected = [[["lock"], 0], [["state", *old, "lock"], len(COMMANDS)]]
    else:
        expected = [[failed, 0], [successful, 0]]
    assert actual == expected, (actual, expected)
    for case, (sequence, kept) in zip(("occupied", "success"), actual):
        print(case, len(sequence), "events,", sequence.count("lock"), "room locks,",
              sum(v.startswith("drop ") for v in sequence), "released,", kept, "held on return")


if __name__ == "__main__":
    main()

"""Small synthetic witnesses for the bot handoff diagnostic."""

import contextlib
import copy
import io
import json
import shutil
import subprocess
import unittest

import hashmap_handoff as h
import hashmap_echo_stack as calls
import hashmap_order_scene as scene
from hashmap_order_runner import build_agent_js


def witness(side, stack=False):
    marks = ("m1_play_active", "m1_before_exit", "m1_exited_to_lobby")
    life = [dict(kind="phase_mark", role="main", tag=tag, seq=n) for n, tag in zip((1, 10, 20), marks)]

    def frame(seq, direction, raw):
        return dict(seq=seq, dir=direction, role="main", tid=5, fd=8, fd_epoch=0, raw=raw)

    wire = [frame(3, "tx", h.RESET), frame(17, "tx", '{"ConnectionRemoved":{}}')]
    events = []
    if side != "unread":
        at, phase = (5, marks[0]) if side == "before" else (11, marks[1])
        wire.insert(1, dict(frame(at, "rx", h.ECHO), phase=phase))
        for i, site in enumerate(("0x783dc6", "0x778605", "0x778605")):
            events.append(dict(seq=at+1+i, role="main", ordinal=8+i, delta=1, label="",
                               site=site, phase=phase, polling_rx=False, resub=False))
    d = dict(target="original", lifecycle=life, wire_frames=wire, ledgers={"main": dict(tid=5, events=events)})
    if stack:
        path = list(zip(list(calls.ORIG.values())[1:], calls.RET))
        d["echo_paths"] = ((calls.ORIG, [[r] for r in calls.RET]),
                           [dict(seq=e["seq"], tid=5, echo_path=path.copy()) for e in events])
    return d


class Handoff(unittest.TestCase):
    def reject(self, obj):
        with self.assertRaises(ValueError), contextlib.redirect_stdout(io.StringIO()):
            h.observe_exit(obj)

    def test_observation_both_sides_of_marker(self):
        for side in ("unread", "before", "after"):
            for stack in (False, True):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(h.observe_exit(witness(side, stack)), side)

    def test_keep_non_polling_constructors_and_real_caller(self):
        doc = witness("after", True)
        for key, value in (("resub", True), ("polling_rx", True), ("seq", 11), ("delta", 2),
                           ("phase", "m1_play_active"), ("site", "0x778605")):
            d = copy.deepcopy(doc)
            d["ledgers"]["main"]["events"][0][key] = value
            self.reject(d)
        for key, value in (("raw", h.ECHO.replace("231", "232")), ("fd", 3), ("seq", 18), ("tid", 4)):
            d = copy.deepcopy(doc)
            d["wire_frames"][1][key] = value
            self.reject(d)
        for index in range(3):
            d = copy.deepcopy(doc)
            for e in d["echo_paths"][1]:
                entry, ret = e["echo_path"][index]
                e["echo_path"][index] = (entry, ret + 1)
            self.reject(d)
        doc["echo_paths"][1].pop()
        self.reject(doc)

    def test_fd_reused_between_reset_and_echo(self):
        for stack in (False, True):
            d = witness("after", stack)
            for frame in d["wire_frames"][1:]:
                frame["fd_epoch"] = 1
            self.reject(d)
            d = witness("after", stack)
            del d["wire_frames"][0]["fd_epoch"]
            self.reject(d)

    def test_peek_does_not_replace_a_read(self):
        tx = ["first", h.ECHO]
        rx = tx[:1]
        probe = dict(n=75, errno=0, bytes=list(b"\x00I"+h.ECHO.encode()))
        h.check_cut(tx, rx, [probe], "peek")
        self.assertEqual(rx, ["first"])
        for key, value in (("n", 74), ("errno", 11), ("bytes", [0,72] + probe["bytes"][2:]),
                           ("bytes", probe["bytes"][:-1]+[0])):
            with self.assertRaises(ValueError):
                h.check_cut(tx, rx, [dict(probe, **{key: value})], "peek")
        with self.assertRaises(ValueError):
            h.check_cut(tx, rx, [probe], "delay")
        with self.assertRaises(ValueError):
            h.check_cut(tx, tx, [probe], "peek")

    def test_delayed_exit_needs_a_valid_peek(self):
        all_read = [h.ECHO]
        empty = dict(n=-1, errno=11, bytes=[])
        h.check_cut(all_read, all_read, [empty], "delay")
        tick = b'\x00\x22{"TickReply":{"current_tick":543}}'
        clock = dict(n=len(tick), errno=0, bytes=list(tick))
        h.check_cut(all_read, all_read, [clock], "delay")
        for probe in (dict(empty, errno=9), dict(empty, bytes=[0]), dict(clock, n=35),
                      dict(n=35, bytes=list(tick[:-1]), errno=0),
                      dict(n=75, errno=0, bytes=list(b"\x00I" + h.ECHO.encode()))):
            with self.assertRaises(ValueError):
                h.check_cut(all_read, all_read, [probe], "delay")

    def test_match_quit_to_live_owner(self):
        def players(conn):
            return [json.dumps({"NewConnection": {"connection_id": conn}})] + [
                json.dumps({"PlayerInfo": {"player_id": p, "connection_id": conn}}) for p in (229, 232)
            ]

        quit_ = '{"ConnectionRemoved":{"connection_id":219,"reason":null}}'
        h.check_owner(players(219), quit_)
        h.check_owner(players(228), quit_.replace("219", "228"))
        for rows in (players(228), players(219)[:-1], players(219) + players(228)[1:],
                     players(219) + players(219), players(True)):
            with self.assertRaises(ValueError):
                h.check_owner(rows, quit_)

    def test_diagnostic_cannot_write_or_use_another_case(self):
        for opt in (["--handoff-stack"], ["--case1-handoff", "passive", "--write"],
                    ["--check", "--case1-handoff", "peek", "--only", "p1_mid"],
                    ["--check", "--case1-handoff", "delay", "--only", "p3_bot_case1", "--truth", "other"]):
            with self.assertRaises(SystemExit) as ctx, contextlib.redirect_stderr(io.StringIO()):
                scene.main(opt)
            self.assertEqual(ctx.exception.code, 2)

    @unittest.skipUnless(shutil.which("node"), "Node.js required for generated hook checks")
    def test_stack_capture_only_between_read_and_quit(self):
        plain = build_agent_js({"target": "original"})
        self.assertNotIn("echoSites()", plain)
        src = build_agent_js({"target": "original", "echo_sites": [1,2,3]})
        self.assertEqual(src.count("echo_path:"), 3)
        self.assertEqual(src.count("echoSites();"), 1)
        self.assertEqual(src.count("echoWindow(roleOf(tid)"), 1)
        subprocess.run(["node", "--check"], input=src, text=True, timeout=10, check=True)
        js = """
        const CFG={echo_reset:"A",echo_rx:"B",echo_sites:[1,2,3]};
        let currentPhase='m1_play_active', modBase={add:x=>x},modEnd=20;
        const Process={getCurrentThreadId:()=>1}; const roleOf=()=> 'main';
        const hooks={};const Interceptor={attach:(k,v)=>hooks[k]=v};
        const ctx=i=>({returnAddress:{compare:r=>r===modBase?1:-1,sub:()=>({toUInt32:()=>i})}});
        const assert = require("node:assert/strict");
        """ + calls.SCOPE + """
        echoSites();
        const cs=[ctx(4),ctx(5),ctx(6)];
        const entry=()=>cs.forEach((c,i)=>hooks[i+1].onEnter.call(c));
        const exit=()=>[2,1,0].forEach(i=>hooks[i+1].onLeave.call(cs[i]));
        entry(); assert.equal(echoStack.length,0); exit();
        echoWindow('main','tx','A');echoWindow('server#1','rx','B');
        entry(); assert.equal(echoStack.length,0); exit();
        echoWindow('main','rx','B');entry();const saved=echoStack.slice(); exit();
        assert.deepEqual(saved,[[1,4],[2,5],[3,6]]);assert.equal(echoStack.length,0);
        echoWindow('main','tx','{"ConnectionRemoved":{}}');
        assert.equal(echoGate,0);
        """
        subprocess.run(["node", "-"], input=js, text=True, timeout=10, check=True)


if __name__ == "__main__":
    unittest.main()

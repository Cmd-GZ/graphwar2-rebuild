"""Negative controls for multi-worker turn and clock observations."""
import copy
import json
import shutil
import subprocess
import unittest

from id_lifetime_evidence import validate_capture
from id_lifetime_templates import make_frida_source
from paired_turn_scene import CASES, OUT, inputs, messages, relative, timing


def grouped():
    lifecycle = []

    def add(kind, tid=1, role="main", **kw):
        lifecycle.append(dict(seq=len(lifecycle), tid=tid, role=role, kind=kind, **kw))

    add("phase_mark", tag="boot_ready")
    for index, value in enumerate(inputs(1)[:4]):
        tid = index + 2
        add("search_enter", tid, "search")
        add("search_input", tid, "search", index=index, test_input=value)
        add("search_leave", tid, "search")
    add("phase_mark", tag="scenario_done")
    return dict(stdout="PHASE_MARK boot_ready\nPHASE_MARK scenario_done\n", instrumented=True,
                saw_done=True, script_errors=[], detach_reason=["process-terminated:None"],
                trace=dict(lifecycle=lifecycle, allocs=[], wire_frames=[]))


class PairedTurn(unittest.TestCase):
    def test_one_draw_per_worker_with_a_global_input_order(self):
        plan = inputs(1)[:4]
        validate_capture(grouped(), search_inputs=plan, draws_per_worker=1)
        for size in (None, 0, 2, 3, 4):
            with self.assertRaises(ValueError):
                validate_capture(grouped(), search_inputs=plan, draws_per_worker=size)
        for edit in (dict(role="main"), dict(tid=2), dict(index=0), dict(test_input=plan[0])):
            r = grouped()
            r["trace"]["lifecycle"][5].update(edit)
            with self.assertRaises(ValueError):
                validate_capture(r, search_inputs=plan, draws_per_worker=1)

    def test_cross_check_both_directions_and_room(self):
        frames = [dict(phase="m1_play_active", role=role, dir=d, raw=json.dumps({name: {}}),
                       fd=7 if role == "main" else 8, fd_epoch=0)
                  for name, sender, recipient in (("Request", "main", "server#1"), ("Reply", "server#1", "main"))
                  for role, d in ((sender, "tx"), (recipient, "rx"))]
        for out, name in ((True, "Reply"), (False, "Request")):
            self.assertEqual(messages(dict(wire_frames=frames), 1, outgoing=out)[0][0], name)
            for edit in (dict(raw='{"Other":{}}'), dict(phase="m2_play_active"), dict(fd=9),
                         dict(fd_epoch=1), dict(fd_epoch=False), dict(fd_epoch=None)):
                changed = copy.deepcopy(frames)
                changed[3 if out else 0].update(edit)
                with self.assertRaises(ValueError):
                    messages(dict(wire_frames=changed), 1, outgoing=out)

    @unittest.skipUnless(shutil.which("node"), "Node.js required to execute generated Frida callbacks")
    def test_closed_endpoint_does_not_reenter_the_wire_trace(self):
        source = make_frida_source("paired", {"trace_ticks": True}, "", "")
        env = """
const assert = require('node:assert/strict');
const CFG = {trace_ticks: true}, fdsTx = {}, fdsRx = {}, wireFrames = [], handlers = {};
const Process = {getCurrentThreadId: () => 2}, roleOf = () => 'main', nowNs = () => 0;
const Interceptor = {attach(name, ops) {handlers[name] = ops;}};
const libc = {findExportByName: name => name};
const lastTicks = {2: 9}, tickCalls = {2: 10};
let seq = 0, currentPhase = 'm1_play_active';
"""
        hooks = source[source.index("const wireEpochs ="):source.index("rpc.exports")]
        run = """
const num = n => ({toInt32: () => n, toUInt32: () => n >>> 0});
const raw = '{"FunctionFireRequest":{}}';
const data = Buffer.concat([Buffer.from([0, raw.length]), Buffer.from(raw)]);
function begin(name, bytes=data, flags=0) {
    const ctx = {}, p = {readByteArray: n => bytes.subarray(0, n)};
    handlers[name].onEnter.call(ctx, [num(7), p, num(bytes.length), num(flags)]);
    return n => handlers[name].onLeave.call(ctx, num(n));
}
begin('recv',data,2|64)(data.length);
begin('send')(-1);
begin('write')(0);
assert.equal(wireFrames.length, 0);
begin('send')(1);
begin('send',data.subarray(1))(data.length - 1);
const oldTx = begin('send'), oldRx = begin('recv');
handlers.close.onEnter([num(7)]);
currentPhase = 'm2_play_active';
begin('recv')(1);
oldTx(data.length);
oldRx(data.length);
begin('recv',data.subarray(1))(data.length - 1);
begin('write')(data.length);
assert.deepEqual(wireFrames.map(row => [row.dir, row.fd_epoch]), [['tx',0],['rx',1],['tx',1]]);
assert(wireFrames.every((row,i) => row.seq === i && row.raw === raw && row.tick_call === 10));
"""
        subprocess.run(["node"], input=env + hooks + run, text=True, timeout=10, check=True)

    def test_check_clocks_before_subtracting_the_common_epoch(self):
        deadlines = [(3659, 59), (3929, 329)]
        self.assertEqual(timing(155, 95, 95, deadlines), 174)
        self.assertEqual(timing(156, 96, 96, [(3659, 59), (3930, 330)]), 174)
        for bad in ((155, 94, 95), (155, 95, 94), (156, 95, 95)):
            with self.assertRaises(ValueError):
                timing(*bad, deadlines)
        with self.assertRaises(ValueError):
            timing(155, 95, 95, [(3658, 59), deadlines[1]])

        def timeline(tick):
            return [["FunctionActive", dict(active_tick=tick)], ["FunctionActive", dict(active_tick=tick)],
                    ["EffectInfo", dict(start_tick=tick + 54)], ["QueueDestroyObstacle", dict(tick=tick + 54)]]

        ref = relative(timeline(155), 155)
        self.assertEqual(ref, relative(timeline(156), 156))
        for i, key in enumerate(("active_tick", "active_tick", "start_tick", "tick")):
            changed = timeline(156)
            changed[i][1][key] += 1
            self.assertNotEqual(ref, relative(changed, 156))

    def test_second_roster_follows_exit_effects(self):
        rows = [json.loads(s) for s in OUT.read_text().splitlines()]
        self.assertEqual(tuple(r["case"] for r in rows), CASES)
        for r in rows:
            first, second = r["rooms"]
            a, b = r["allocations"]["exits"]
            self.assertEqual((a["first"], b["first"]), ("gsm", "soldier_mgr"))
            self.assertEqual((len(a["removed"]), len(b["removed"])), (4, 0))
            self.assertEqual(second["soldiers"][0], first["soldiers"][0] + 216 +
                             len(first["effects"]) + len(a["removed"]))
            self.assertEqual(r["allocations"]["final"], second["effects"][-1][0] + 1)
            for room in (first, second):
                self.assertEqual(len(room["functions"]), 2)
                self.assertEqual(len(set(room["fired"])), 3)

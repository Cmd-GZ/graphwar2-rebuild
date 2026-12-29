"""Exercise the generated wire hooks in isolation, without sockets or a game."""

import shutil
import subprocess
import unittest

from hashmap_order_runner import build_agent_js


PRELUDE = r"""
'use strict';
const assert = require('node:assert/strict');
const CFG = {};
const wireFrames = [], txBufs = {}, rxBufs = {}, handlers = {};
let seq = 1, currentPhase = 'first';
const libc = {findExportByName: name => name};
const Interceptor = {attach: (name, handler) => handlers[name] = handler};
const Process = {getCurrentThreadId: () => 5};
const roleOf = tid => tid === 5 ? 'main' : 'unknown';
const gameCaller = fromGame => fromGame;
"""

CASES = r"""
const num = n => ({toInt32: () => n, toUInt32: () => n >>> 0});
const frame = text => Buffer.concat([Buffer.from([0,text.length]), Buffer.from(text)]);
const first = '{"VersionInfo":{}}', second = '{"NewConnection":{}}';
const a = frame(first), b = frame(second);
const raw = () => wireFrames.map(f => [f.fd, f.dir, f.raw, f.phase]);
const end = fd => handlers.close.onEnter([num(fd)]);
function start(op, fd, data, flags=0, game=true) {
  const ctx = {returnAddress: game};
  const buf = {readByteArray(n) { assert(n <= data.length); return data.subarray(0,n); }};
  handlers[op].onEnter.call(ctx, [num(fd), buf, num(data.length), num(flags)]);
  return n => handlers[op].onLeave.call(ctx, num(n));
}
function io(op, fd, data, n=data.length) { start(op,fd,data)(n); }
io('send', 7, a, -1);
io('write', 7, a, 0);
start('sendto', 7, a, 0, false)(a.length);
start('recv', 7, a, 2|64)(a.length);
const finish = start('sendto', 7, a);
assert.deepEqual(raw(), []);
finish(1);
io('recv', 7, b, 2);
io('write', 7, a.subarray(1));
io('read', 7, b.subarray(2));
assert.deepEqual(raw(), [[7,'tx',first,'first'],[7,'rx',second,'first']]);

// A partial frame and a poisoned stream must not survive descriptor reuse.
io('send', 7, a, 3);
for (let i=0; i<4; ++i) io('read', 7, Buffer.from([0,0]));
const late = start('recv', 7, b);
io('send', 9, b, 1);
end(7);
currentPhase = 'second';
io('recv', 7, a, 1);
late(b.length);
io('recv', 7, a.subarray(1));
io('send', 7, Buffer.concat([b, a]));
io('send', 9, b.subarray(1));
assert.deepEqual(raw().slice(2), [[7,'rx',first,'second'],[7,'tx',second,'second'],
                                [7,'tx',first,'second'],[9,'tx',second,'second']]);
assert(wireFrames.every((r,i) => r.seq === i+1 && r.role === 'main'));
if (CFG.handoff_probe) assert.deepEqual(wireFrames.map(f => f.fd_epoch), [0,0,1,1,1,0]);
else assert(wireFrames.every(f => f.fd_epoch === undefined));
"""


class WireTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node.js required to execute generated Frida callbacks")
    def test_completed_io_and_close(self):
        self.run_cases(False)
        self.run_cases(True)

    def run_cases(self, probe):
        src = build_agent_js({"target": "original", "handoff_probe": probe})
        hooks = src[src.index("function feedWire("):src.index("rpc.exports")]
        prelude = PRELUDE.replace("const CFG = {};", f"const CFG = {{handoff_probe: {int(probe)}}};")
        subprocess.run(["node", "-"], input=prelude + hooks + CASES,
                       text=True, timeout=10, check=True)


if __name__ == "__main__":
    unittest.main()

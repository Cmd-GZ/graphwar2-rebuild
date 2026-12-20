"""Local debug test helper for manager-order comparisons."""
import json
import os
from pathlib import Path
import re
import subprocess
import threading

import frida

ROOT = Path(__file__).resolve().parents[1]


def build(target):
    cmd = ["cargo", "test", "--offline", "--no-run", "--message-format=json",
           "--test", target]
    data = subprocess.check_output(cmd, text=True, cwd=ROOT.parent)
    binary, = [item["executable"] for item in map(json.loads, data.splitlines())
               if item.get("executable") and item["target"]["name"] == target]
    return binary


def functions(binary):
    for line in subprocess.check_output(["nm", "-C", "-S", binary], text=True).splitlines():
        m = re.fullmatch(r"(\w+) (\w+) [tT] <gw2_rebuild::\w+::Graphwar(\w+)>::(\w+)(.*)", line)
        if not m:
            continue
        addr, size, owner, method, suffix = m.groups()
        yield int(addr, 16), int(size, 16), owner, method, suffix


def trace_test(binary, test, code, *, extra_env=None, include_data=False):
    env = os.environ.copy()
    env.pop("GW2_RESULT_SCOPE_CLOCK", None)
    env.update(extra_env or {})
    device = frida.get_local_device()
    stop = threading.Event()
    exited = threading.Event()
    messages, output = [], bytearray()

    def receive(child, fd, data):
        if child == pid:
            output.extend(data)
            if b"test result: ok. 1 passed" in output or b"test result: FAILED" in output:
                stop.set()

    pid = device.spawn([binary, "--exact", test, "--test-threads=1"], envp=env, stdio="pipe")
    device.on("output", receive)
    try:
        session = device.attach(pid)
        session.on("detached", lambda *args: exited.set())
        script = session.create_script(code)
        script.on("message", lambda msg, data: messages.append((msg, data)))
        script.load()
        device.resume(pid)
        if not stop.wait(30) or b"test result: ok. 1 passed" not in output:
            raise RuntimeError(output[-1800:])
    finally:
        device.off("output", receive)
        if not exited.wait(2):
            try:
                device.kill(pid)
            except frida.ProcessNotFoundError:
                pass
    errors = [m for m, _ in messages if m["type"] != "send"]
    assert not errors, errors
    if include_data:
        return [(m["payload"], data) for m, data in messages]
    return [m["payload"] for m, _ in messages]

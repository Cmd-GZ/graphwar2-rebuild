"""SHA-pinned Windows original provider TCP acceptance probe; no patches or official publishing.

Terminal 1 (prints an ephemeral local provider endpoint):
  python -I tools/windows_provider_probe.py gw2/graphwarrust.dll .agent-work/provider.json --seconds 30
Terminal 2, using the printed port or this machine's IPv6 address with that port:
  GODOT --headless --path client --script res://tools/lan_host_check.gd -- --provider-only --provider=[::1]:PORT

The receiver/parser/serializer below are the original DLL's own functions. This
isolated child deliberately exits after the probe: no complete standalone handler
destructor symbol was found, so the OS reclaims its final hash table allocation.
"""
import argparse
import ctypes as C
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time

p = argparse.ArgumentParser(description=__doc__)
p.add_argument("dll", type=Path)
p.add_argument("report", type=Path)
p.add_argument("--seconds", type=float, default=20)
p.add_argument("--godot", type=Path, help="Optionally run the real GDScript sender automatically")
p.add_argument("--client", type=Path, help="Client project path, required with --godot")
a = p.parse_args()
if a.godot and not a.client:
    p.error("--client is required with --godot")
if os.name != "nt" or C.sizeof(C.c_void_p) != 8:
    raise SystemExit("This original-DLL probe requires 64-bit Windows Python")
expected = "ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8"
if hashlib.sha256(a.dll.read_bytes()).hexdigest() != expected:
    raise SystemExit("Wrong original DLL: refusing unpinned native RVAs")
search_dir = os.add_dll_directory(str(a.dll.resolve().parent))
dll = C.WinDLL(str(a.dll.resolve()))
base = dll._handle
PTR = C.c_void_p
U64 = C.c_uint64


def native(rva, restype, *args):
    return C.WINFUNCTYPE(restype, *args)(base + rva)


# COFF names, Windows x64 ABI; these are RVAs relative to the actual loaded base.
new = native(0x1AC640, PTR, PTR, C.c_uint16)
accept = native(0x1AC130, None, PTR)
process = native(0x1AC790, PTR, PTR, PTR)
serialize = native(0x1A7C10, PTR, PTR, PTR)
drop_vec = native(0x1AF4A0, None, PTR)
dealloc = native(0x1E3160, None, PTR, U64, U64)
ws = C.WinDLL("ws2_32")
ws.getsockname.argtypes = [U64, PTR, C.POINTER(C.c_int)]
ws.getsockname.restype = C.c_int
ws.closesocket.argtypes = [U64]
ws.closesocket.restype = C.c_int


def u64(ptr):
    return U64.from_address(ptr).value


handler = C.create_string_buffer(64)
hp = C.addressof(handler)
new(hp, 0)
listener = u64(hp)
if listener == (1 << 64) - 1:
    raise SystemExit("Original provider listener bind failed")
addr = C.create_string_buffer(128)
length = C.c_int(128)
if ws.getsockname(listener, addr, C.byref(length)) != 0:
    raise SystemExit("getsockname failed")
port = int.from_bytes(addr.raw[2:4], "big")
report = {
    "dll_sha256": expected,
    "provider": f"[::1]:{port}",
    "evidence": "Observed: original Windows receiver, event parser and serializer through real local TCP",
    "rvas": {"handler_new": "0x1ac640", "handler_accept": "0x1ac130", "handler_process": "0x1ac790",
             "event_serialize": "0x1a7c10", "event_vec_drop": "0x1af4a0", "rust_dealloc": "0x1e3160"},
    "events": [], "heartbeat_updates": 0, "provider_counts": [], "room_counts": [], "passed": False,
}
print(json.dumps({"ready": report["provider"]}), flush=True)
a.report.parent.mkdir(parents=True, exist_ok=True)
a.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
clocks = {}
sender = None
if a.godot:
    # Start only the explicitly supplied source client, with a loopback provider.
    # stdout goes to a file so the native receiver can keep polling without pipes.
    sender_log = a.report.with_suffix(".godot.log")
    sender_output = sender_log.open("w", encoding="utf-8")
    sender = subprocess.Popen([
        str(a.godot.resolve()), "--headless", "--path", str(a.client.resolve()),
        "--script", "res://tools/lan_host_check.gd", "--", "--provider-only",
        "--provider=" + report["provider"],
    ], stdout=sender_output, stderr=subprocess.STDOUT)
    report["sender_command"] = sender.args


def sample_providers():
    count = u64(hp + 0x20)
    if not report["provider_counts"] or count != report["provider_counts"][-1]:
        report["provider_counts"].append(count)
    if not count:
        return
    ctrl, mask = u64(hp + 8), u64(hp + 0x10)
    if count > 8 or mask > 127:
        raise RuntimeError("Unexpected native fixture map size")
    for i in range(mask + 1):
        if C.c_ubyte.from_address(ctrl + i).value >= 128:
            continue
        provider = ctrl - (i + 1) * 0x88 + 8
        current = C.string_at(provider, 12)
        previous = clocks.get(provider)
        if previous is not None and previous != current:
            report["heartbeat_updates"] += 1
        clocks[provider] = current
        rooms = u64(provider + 0x50)
        if not report["room_counts"] or rooms != report["room_counts"][-1]:
            report["room_counts"].append(rooms)


try:
    end = time.monotonic() + a.seconds
    while time.monotonic() < end:
        accept(hp)
        sample_providers()
        vec = (U64 * 3)()
        vp = C.addressof(vec)
        process(vp, hp)
        if vec[2] > 32:
            raise RuntimeError("Unexpected original event count")
        for i in range(vec[2]):
            event = vec[1] + i * 72
            text = (U64 * 3)()
            serialize(C.addressof(text), event)
            if text[0] == 1 << 63 or text[2] > 65535:
                raise RuntimeError("Original event serialization failed")
            raw = C.string_at(text[1], text[2]).decode("utf-8")
            if text[0]:
                dealloc(text[1], text[0], 1)
            report["events"].append(json.loads(raw))
            print("ORIGINAL " + raw, flush=True)
        drop_vec(vp)
        sample_providers()
        kinds = [next(iter(e)) for e in report["events"]]
        if kinds.count("GameInfo") >= 2 and "GameRemoved" in kinds and report["heartbeat_updates"] >= 1 and u64(hp + 0x20) == 0:
            report["passed"] = True
            break
        time.sleep(0.005)
finally:
    ws.closesocket(listener)
    if sender is not None:
        try:
            report["sender_exit"] = sender.wait(timeout=5)
        except subprocess.TimeoutExpired:
            sender.terminate()
            report["sender_exit"] = sender.wait(timeout=5)
        sender_output.close()
        report["passed"] = report["passed"] and report["sender_exit"] == 0
    a.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report), flush=True)
raise SystemExit(0 if report["passed"] else 1)

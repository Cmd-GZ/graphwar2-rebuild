#!/usr/bin/env python3
"""Run Linux setup's address refresh through the original Godot process wrapper."""
import argparse
import ipaddress
import struct

from setup_control_oracle import DI, SI, DX, CX, R8
from setup_messages_oracle import Messages


class Address(Messages):
    def __init__(self):
        super().__init__()
        self.handler, = [rc for _, add, _, rc in self.registry
                         if self.types[add][0] == 'GraphwarClientConnectionHandler']
        self.ptr = self.scene + 0x1f4
        self.hook_funcs[0x3ab290] = self.find
        self.hook_funcs[0x3ec130] = self.write
        self.hook(0x3eacf0, self.open)
        self.hook(0x4076e0, lambda _: 0)
        self.hook(self.rq(0x9bb6d0), self.read)
        self.hook(self.rq(0x9ba8e8), self.convert)
        self.hook(0x3ea720, self.store)
        self.hook(self.rq(0x9baf20), self.close)
        assert self.rq(0x9bc178) == 0x818ee0
        self.hook(0x818ee0, self.probe)
        self.trace(0x46b180, self.manager)
        self.trace(0x4d626d, self.reset)
        table = self.rq(0x9ba6b0)
        self.wq(table + 0x11e0, 0x4066c0)

    def note(self, name, *values):
        self.log.append([name, self.rq(self.backend - 8), self.rq(self.modules + 16),
                         self.rq(self.handler + 16), *values])

    def manager(self, uc, _):
        self.note('get')

    def reset(self, uc, _):
        self.note('reset')

    def find(self, uc):
        key = self.rd(uc.reg_read(CX), uc.reg_read(R8)).decode()
        self.note("find", key)
        self.lookup(uc)

    def write(self, uc):
        node, s = self.rq(uc.reg_read(DI)), uc.reg_read(SI)
        assert self.nodes[node] == 'GameIpLabel'
        text = self.rd(self.rq(s + 8), self.rq(s + 16)).decode()
        self.note("label", text)

    def open(self, uc):
        assert self.rd(uc.reg_read(SI), uc.reg_read(DX)) == b'user://local_ip.config'
        mode = uc.reg_read(CX)
        assert mode in (1, 2)
        ok = self.text is not None if mode == 1 else self.writable.pop(0)
        self.note("open", mode, ok)
        self.wr(uc.reg_read(DI), struct.pack("<3Q", int(ok), 1, 2))

    def read(self, uc):
        self.note('read')
        return 1

    def convert(self, uc):
        assert self.rq(uc.reg_read(DI)) == 1
        txt = self.text.encode()
        p = self.alloc(max(1, len(txt)))
        if txt:
            self.wr(p, txt)
        self.wr(self.rq(uc.reg_read(SI)), struct.pack('<3Q', len(txt), p, len(txt)))
        return 0

    def store(self, uc):
        self.text = self.rd(uc.reg_read(SI), uc.reg_read(DX)).decode()
        self.note('store', self.text)
        return 1

    def close(self, uc):
        self.note("close")

    def probe(self, uc):
        self.note('probe', self.result)
        out = uc.reg_read(DI)
        if self.result is None:
            self.wr(out, bytes(32))
        else:
            ip = ipaddress.ip_address(self.result)
            # 3 and 0 were seen on the routed and loopback-only Linux hosts.
            # Also supply a synthetic IPv6 success to exercise the generic branch.
            self.wr(out, struct.pack('<QB', 3, int(ip.version == 6)) + ip.packed)
        return out

    def check(self, name, *, host=False, text=None, writable=(True, True), result=None,
              port=0, scope=0, ip="192.0.2.3", missing=False, connected=True, visible=False):
        self.text = text
        self.log = []
        self.writable = list(writable)
        self.result = result
        self.missing = ['GameIpLabel'] if missing else []
        # Only process reads this tag. Do not run the server with a synthetic state.
        self.wq(self.backend + 0x60, 0 if host else 4)
        addr = ipaddress.ip_address(ip)
        if addr.version == 6:
            raw = struct.pack('<H2x16sIIH2x', 1, addr.packed, 0, scope, port)
        else:
            raw = struct.pack('<H4sH24x', 0, addr.packed, port)
        self.wr(self.handler + 32, raw)
        self.emit('GameStateInfo', game_state='Setup')
        assert self.rd(self.ptr, 1) == b'\1'
        store = self.rq(self.client)
        if not connected:
            self.wq(self.client, 0)
        self.frame(name, visible=visible)
        self.wq(self.client, store)

        assert self.rd(self.ptr, 1) == b'\0'
        assert self.rd(self.handler + 32, 32) == raw
        assert self.rq(self.handler + 16) == 0
        assert self.log.pop(0) == ['find', 1, 0, 0, 'GameIpLabel']
        assert self.log.pop() == ['reset', 1, 0, 0]
        if not missing and connected:
            assert self.log.pop(0) == ['get', 1, 1, 0]
        for op in self.log:
            assert op[1:4] == [1, 0, 1], (name, op)
        calls = [tuple([op[0], *op[4:]]) for op in self.log]
        self.log = []
        self.frame(name, visible=visible)
        assert not self.log, (name, self.log)
        return calls, self.text


def check_platforms():
    """Require a named direct call in the other four 2.0.60 images."""
    from hashlib import sha256
    import subprocess

    from macos_closures import direct_calls
    from macos_retain import CTRL
    from macos_symbols import Mach, slices
    from method_boundaries import DROID, LINUX, decode, transfers
    from module_container_oracle import AndroidOracle, ANDROID
    from linux_oracle import SHA256
    from windows_machine import DEFAULT_DLL, WindowsMachine, win_names

    linux = LINUX.read_bytes()
    assert sha256(linux).hexdigest() == SHA256 and b'/neli-0.6.4/src/' in linux
    assert sha256(DROID.read_bytes()).hexdigest() == ANDROID
    win, arm = WindowsMachine(), AndroidOracle()
    assert b'/local-ip-address-0.6.1/src/windows.rs' in win.pe.data
    # Both ELF and COFF use legacy Rust symbol mangling here.
    def select(symbols):
        (caller, size), = [(pc, n) for pc, n, s in symbols if 'GraphwarSetupControl' in s
                           and 'IControl$GT$7process17h' in s]
        target, = [pc for pc, _, s in symbols if s.startswith('_ZN16local_ip_address8local_ip17h')]
        return caller, size, target

    elf = []
    for row in subprocess.check_output(['readelf', '-sW', DROID], text=True).splitlines():
        fields = row.split()
        if len(fields) == 8 and fields[3] == 'FUNC' and fields[6] != 'UND':
            elf.append((int(fields[1], 16), int(fields[2]), fields[7]))
    base = win.pe.image_base
    ends = dict(win_names.PE(DEFAULT_DLL).pdata_funcs())
    coff = [(pc, ends.get(pc - base, 0) + base - pc, s)
            for pc, names in win.text.items() for s in names]
    for a64, symbols, image, offset, expected in (
            (True, elf, arm, 0, (0x4d00a8, 0x4d270c, 0x76653c)),
            (False, coff, win, base, (0xde640, 0xe1496, 0x5ad950))):
        entry, size, dest = select(symbols)
        assert 0 < size < 0x10000
        body = decode(a64, image.rd(entry, size), entry)
        call, = [pc for pc, op, target, _ in transfers(a64, body, {})
                 if op in ('call', 'bl') and target == dest]
        assert (entry - offset, call - offset, dest - offset) == expected

    mac = {'x86_64': (0x155750, 0x158448, 0x491960), 'arm64': (0x130e80, 0x1334e8, 0x3ed150)}
    for arch, buf in slices().items():
        image = Mach(arch, buf, extra_crates=(b'local_ip_address',))
        entry = image.one(f'<graphwarrust::graphwar_setup_control::GraphwarSetupControl{CTRL}>::process')
        dest = image.one("local_ip_address::local_ip")
        call, = [pc for pc, t in direct_calls(image, entry) if t == dest]
        assert (entry, call, dest) == mac[arch]
    print("Direct setup calls to local_ip on Windows, Android and both Mac slices")


def main():
    if not __debug__:
        raise SystemExit("Enable assertion checks")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--platforms", action="store_true", help="also check named calls in PE, ELF and Mach-O")
    if parser.parse_args().platforms:
        check_platforms()
    test = Address()
    assert test.check('no client', connected=False, host=True) == ([], None)
    assert test.check('no label', missing=True, host=True) == ([], None)
    assert test.check('remote zero') == ([('label', '192.0.2.3:0')], None)
    assert test.check('remote v6', ip='2001:db8::3', port=1234, text='1') == (
        [('label', '[2001:db8::3]:1234')], '1')
    read = [('open', 1, True), ('read',)]
    old = '[fe80::7%31]:4567'
    assert test.check('skip', host=True, text='0', ip='fe80::7', scope=31, port=4567) == (
        read + [('label', old)], '0')
    for value, visible in ((None, True), ('', False), ('1', True), ('0\n', False), ('00', True)):
        for first, last in ((False, False), (False, True), (True, False), (True, True)):
            for new, label in ((None, old), ('198.51.100.3', '198.51.100.3:4567'),
                               ('2001:db8::5', '[2001:db8::5]:4567')):
                got = test.check('local', host=True, text=value, visible=visible, result=new,
                                 port=4567, scope=31, ip='fe80::7', writable=(first, last))
                log = read.copy() if value is not None else [('open', 1, False)]
                log.append(('open', 2, first))
                if first:
                    log.extend([('store', '0'), ('close',)])
                log.extend([('probe', new), ('open', 2, last)])
                if last:
                    log.extend([('store', '1'), ('close',)])
                log.append(('label', label))
                assert got == (log, '1' if last else '0' if first else value), (value, first, last, got)
    print("65 address cases plus clean frames, including 60 probe and file combinations")


if __name__ == '__main__':
    main()

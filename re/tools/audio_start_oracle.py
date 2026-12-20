#!/usr/bin/env python3
"""Run the installed Linux sound constructor with synthetic RIFF data and Godot handles."""
import struct

from unicorn.x86_const import UC_X86_REG_RSP as SP

from audio_control_oracle import Audio, CX, DI, DX, R8, SI
from linux_oracle import ROOT, fixture_mode, jsonl

OUT = ROOT / 'fixtures/audio_start_truth.jsonl'


def riff(data, *, bits=16, channels=1, fmt=1, missing=0, prefix=b''):
    width = channels * (bits // 8)
    size = len(data) + missing
    header = struct.pack('<4sI8sIHHIIHH', b'RIFF', 36 + size + len(prefix), b'WAVEfmt ', 16,
                         fmt, channels, 16000, 16000 * width, width, bits)
    return header + prefix + struct.pack('<4sI', b'data', size) + data


def samples():
    raw = struct.pack('<4h', 0, -1, 32767, -32768)
    yield 'mono', riff(raw)
    yield 'stereo', riff(raw, channels=2)
    yield 'unsigned8', riff(bytes([0, 127, 128, 255]), bits=8)
    yield 'empty-data', riff(b'')
    yield 'even-chunk', riff(raw, prefix=struct.pack('<4sI2s', b'JUNK', 2, b'AB'))
    yield 'padded-chunk', riff(raw, prefix=struct.pack('<4sI2s', b'JUNK', 1, b'A\0'))
    yield 'empty-file', b''
    yield 'bad-header', b'nope'
    yield 'no-data-tag', riff(raw)[:36]
    yield 'truncated', riff(raw, missing=2)
    yield 'signed24', riff(bytes([1, 2, 3]) * 2, bits=24)
    yield 'float32', riff(struct.pack('<2f', 0.25, -1.0), bits=32, fmt=3)
    yield 'missing-button', riff(raw)


class Panic(Exception):
    """Caught at the original unwrap endpoint, before unwinding."""


class Startup(Audio):
    def __init__(self, case, wav):
        self.case = case
        self.wav = wav
        self.debug = []
        self.weak = []
        self.panic_at = None
        self.samples = None
        self.seen_button = False
        super().__init__()

    def panic(self, loc):
        assert self.rd(self.rq(loc), self.rq(loc + 8)) == b'src/graphwar_audio_control.rs'
        raise Panic(self.u32(loc + 16), self.u32(loc + 20))

    def constructor(self):
        self.hook(self.rq(0x9ba678), lambda uc: self.panic(uc.reg_read(R8)))
        self.hook(self.rq(0x9ba870), lambda uc: self.panic(uc.reg_read(DI)))
        self.hook(self.rq(0x9bb888), lambda uc: self.debug.append(uc.reg_read(DI)))
        try:
            a = self.build_audio(self.wav)
        except Panic as exc:
            self.panic_at = list(exc.args)
            return None
        pcm = self.rq(a + 0x70)
        n = self.rq(pcm + 32)
        assert n <= 4 and self.rq(a + 16) == 0
        self.samples = list(struct.unpack(f'<{n}h', self.rd(self.rq(pcm + 24), 2 * n))) if n else []
        return a + 24

    def mute_button(self, uc):
        assert self.rq(uc.reg_read(SP)) == 0x523a2b
        assert (uc.reg_read(SI), uc.reg_read(DX)) == (222, 333)
        assert len(self.files) == 6 and not self.callbacks and not self.seen_button
        self.seen_button = True
        super().mute_button(uc)
        if self.case == 'missing-button':
            self.wq(uc.reg_read(DI), 0)

    def registration(self, uc, pc):
        assert self.seen_button
        rc = self.rq(uc.reg_read(CX))
        assert self.rq(rc) == 1 and self.rq(rc + 0x30) == rc
        self.weak.append(self.rq(rc + 8))
        super().registration(uc, pc)


def stream_type(vm):
    # Follow the concrete owned cast to its actual ClassId registration closure.
    def call(site):
        assert vm.rd(site, 1) == b'\xe8'
        return site + 5 + struct.unpack('<i', vm.rd(site + 1, 4))[0]

    assert [call(p) for p in (0x4bf58b, 0x4bf5b2, 0x4bf5e3, 0x4bf624, 0x4bf655)] == [0x4b1da0] * 5
    assert call(0x4b1dd9) == 0x40b8b0 and call(0x40b9fb) == 0x448540
    assert vm.rd(0x44857d, 2) == b'\xff\x15'
    slot = 0x448583 + struct.unpack('<i', vm.rd(0x44857f, 4))[0]
    assert slot == 0x9bb3b8 and vm.rq(slot) == 0x8b0c00

    def register(uc):
        assert vm.rd(uc.reg_read(DI), uc.reg_read(SI)) == b'AudioStreamMP3'
        assert vm.rq(uc.reg_read(SP)) == 0x88a945
        return 91

    vm.hook(vm.rq(0x9bc380), register)
    assert vm.invoke(vm.rq(slot)) == 91


def rows():
    for name, wav in samples():
        vm = Startup(name, wav)
        if name == 'mono':
            stream_type(vm)
        assert len(vm.files) == 6
        if vm.panic_at == [245, 41]:
            assert vm.debug == [0x1c2ca0, 0x1c2cd9]
        else:
            assert not vm.debug
        if vm.panic_at:
            assert vm.panic_at in ([245, 41], [247, 71], [255, 90])
            assert not vm.weak and not vm.callbacks and vm.seen_button == (name == 'missing-button')
        else:
            assert vm.weak == [3, 4, 5, 6] and len(vm.callbacks) == 4
        yield dict(case=name, wav=list(wav), pcm=vm.samples, panic=vm.panic_at, weak=vm.weak)


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(OUT, list(rows()), write)

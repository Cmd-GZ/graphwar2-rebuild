#!/usr/bin/env python3
"""Test whether the client frame callers depend on return registers in two original builds."""

import argparse
import contextlib
import gc
from hashlib import sha256
import io
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import client_frame_android as android
import client_wait_oracle as wait
from linux_oracle import REF_DIR, SHA256, emu
from player_machine import client_process_entry, DI, AX, DX
import replay_seek_tail as tail


def perturb_linux(m, address, records):
    assert m.rq(0x9BAC98) == 0x3C2530 and m.rq(0x9BC468) == 0x518400
    client = SimpleNamespace(
        rd=m.rd, symbols=[(0x518400, "::GraphwarGameClient>::process")]
    )
    assert client_process_entry(client) == (0x518400, DI)

    def after(uc, _):
        records.append((uc.reg_read(AX), uc.reg_read(DX)))
        uc.reg_write(AX, 0xDEAD0000A0010000 + len(records))
        uc.reg_write(DX, 0xBAAD0000C0020000 + len(records))

    m.trace(address, after)


def wait_cases():
    total = 0
    cases = 0
    for line in wait.OUT.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if "chunks" not in row:
            continue
        records = []
        chunks = {i: bytes.fromhex(x) for i, x in row["chunks"]}
        modified = wait.network(
            row["name"],
            chunks,
            row["start_ns"],
            observe=lambda m: perturb_linux(m, 0x51718B, records),
        )
        assert modified == row
        assert len(records) == len(row["rounds"])
        print(
            "wait",
            row["name"],
            "returns",
            len(records),
            "last",
            records[-1],
            "final tick",
            row["rounds"][-1][0],
        )
        total += len(records)
        cases += 1
        gc.collect()
    assert (cases, total) == (5, 140)
    print(
        "Linux wait", cases, "cases,", total, "client returns compared to frozen rows"
    )


def backend_cases():
    records = []

    class Changed(tail.Run):
        def __init__(self, rebuilt):
            assert not rebuilt
            super().__init__(rebuilt)
            perturb_linux(self.m, 0x515DFE, records)

    total = 0
    for name in tail.CASES:
        baseline = tail.trial(None, name)
        gc.collect()
        n = len(records)
        with patch.object(tail, "Run", Changed):
            modified = tail.trial(None, name)
        assert modified == baseline
        assert len(records) - n == sum("C" in row["calls"] for row in baseline)
        tail.check(modified, name)
        print("backend", name, "returns", len(records) - n, "boundaries", len(baseline))
        total += len(baseline)
        gc.collect()
    assert (len(tail.CASES), len(records), total) == (5, 38, 73)
    print(
        "Linux backend", len(records), "client returns,", total, "paired observations"
    )


def android_cases():
    counts = {pc: 0 for pc in (0x40AC00, 0x407F3C, 0x39D854)}

    class Changed(android.VM):
        def __init__(self, *args):
            super().__init__(*args)
            for pc in counts:
                self.watch(pc, self.perturb)
            self.uc.ctl_flush_tb()

        def perturb(self, pc):
            counts[pc] += 1
            if pc == 0x40AC00:
                assert (
                    self.x(0) == self.client
                    and self.uc.reg_read(android.LR) == 0x407F3C
                )
                self.uc.reg_write(android.reg.UC_ARM64_REG_X8, 0xBAD00000BAD00000)
            else:
                for r in (0, 1):
                    self.uc.reg_write(
                        android.reg.UC_ARM64_REG_X0 + r, 0xBAAD0000D0000000 + pc + r
                    )

    def run(vm, mode, timing):
        output = io.StringIO()
        with patch.object(android, "VM", vm), contextlib.redirect_stdout(output):
            android.root_case(mode, timing)
        gc.collect()
        return output.getvalue()

    for mode in (1, 2):
        for timing in ("absent", "prior", "same"):
            n = counts[0x40AC00]
            assert run(android.VM, mode, timing) == run(Changed, mode, timing)
            assert len(set(counts.values())) == 1 and counts[0x40AC00] > n
            print("Android", mode, timing, counts[0x40AC00] - n, "frames")
    assert set(counts.values()) == {27}
    print("Android", android.SHA, {hex(k): v for k, v in counts.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    if not __debug__:
        parser.error("Assertions required")
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    assert sha256(Path(emu.SO).read_bytes()).hexdigest() == SHA256
    assert sha256(tail.FILE.read_bytes()).hexdigest() == tail.SAMPLE_HASH
    print("Linux", SHA256)
    wait_cases()
    backend_cases()
    android_cases()


if __name__ == "__main__":
    main()

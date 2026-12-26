"""Identify repeated standard-library methods by full function equality.

These are compiler/linker controls. No hash values need to be computed.
"""
from pathlib import Path
import subprocess
import tempfile

from v2_task_d12_calls import check

PENDING = {0x6785a0, 0x67fa00}
REGIONAL = {0x543460, 0x5e7320, 0x7a3710}
ANCHORS = {0x47f520, 0x8a9f50, 0x8dc250}
SIZE = 471
ROLE = "core::hash::Hasher::write [DefaultHasher / Sip13Rounds]"
SAMPLE = """
use std::hash::{DefaultHasher, Hasher};
#[unsafe(no_mangle)]
pub fn put_slice(out: &mut DefaultHasher, bytes: &[u8]) { out.write(bytes); }
#[unsafe(no_mangle)]
pub fn writer() -> fn(&mut DefaultHasher, &[u8]) { Hasher::write }
"""


def match(elf, candidate):
    # Equality includes all displacements. Keep both same-size negative examples.
    return {a for a, end in elf.fde_map.items()
            if end - a == SIZE and elf.rd(a, SIZE) == candidate}


def verify(elf, rustc=None):
    """The Intel Mac witness and its six callers are checked in the Godot catalog."""
    sample = elf.rd(0x8a9f50, SIZE)
    members = ANCHORS | PENDING | REGIONAL
    check(match(elf, sample) == members, "full Linux body matches")
    for a in (0x4b8210, 0x514b40):
        check(elf.fde_map[a] - a == SIZE and match(elf, elf.rd(a, SIZE)) == {a},
              f"same-size control {a:#x}")
    if rustc:
        compare_compile(rustc, sample)
    return {
        a: ("na:std-mono", "spec-hash", ROLE, 0x51cbd0,
            "471/471 bytes match Linux 0x47f520, 0x8a9f50 and 0x8dc250. "
            "The Mac address denotes one instance. Receiver spelling remains open.")
        for a in sorted(PENDING | REGIONAL)
    }


def compare_compile(rustc, sample):
    """Reproduce the entire function from the matching toolchain's standard API."""
    from campaign_params import Elf

    compiler = Path(rustc).absolute()
    version = subprocess.check_output([compiler, "-vV"], text=True).splitlines()
    check("commit-hash: ac68faa20c58cbccd01ee7208bf3b6e93a7d7f96" in version and
          "host: x86_64-unknown-linux-gnu" in version, "expected x86_64 Linux rustc 1.96.0")
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "sample.rs").write_text(SAMPLE, encoding="utf-8")
        subprocess.run([compiler, "--crate-type=lib", "--emit=obj", "-Copt-level=3",
                        "-Csymbol-mangling-version=v0", "sample.rs"], check=True, cwd=tmp)
        subprocess.run(["ld", "-shared", "-o", "sample.so", "sample.o"], check=True, cwd=tmp)
        obj = Elf((work / "sample.so").read_bytes())
        lines = subprocess.check_output(
            ["nm", "-S", "-C", "--defined-only", "sample.so"], text=True, cwd=tmp)
        symbols = [s.split(None, 3) for s in lines.splitlines()
                   if s.endswith(" as core::hash::Hasher>::write")]
        bodies = [obj.va2off(int(a, 16)) for a, n, t, _ in symbols
                  if int(n, 16) == SIZE and t in ("t", "T")]
        check(len(bodies) == 1 and bodies[0] is not None, "standard library witness")
        offset = bodies[0]
        check(obj.d[offset:offset+SIZE] == sample, "standard library body differs")

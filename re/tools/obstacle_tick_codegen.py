#!/usr/bin/env python3
"""How many codegen units are needed to distinguish the two keys in this example?"""

import argparse
from pathlib import Path
import subprocess
import tempfile

SOURCE = r"""#![crate_type = "lib"]
use std::collections::HashMap;
pub struct TickEvent {
    pub current_tick: u32,
}
pub enum GraphwarEvent {
    Tick(TickEvent),
    Other(String, [u64; 6]),
}
#[repr(C)]
pub struct GraphwarObstacleManager {
    header: [usize; 4],
    pending_destroy: HashMap<u32, Vec<([f64; 2], f64)>>,
}
impl GraphwarObstacleManager {
    #[inline(never)]
    fn destroy_obstacle(&self, position: [f64; 2], radius: f64) {
        std::hint::black_box((self, position, radius));
    }
    #[unsafe(no_mangle)]
    pub fn borrowed(&mut self, event: &GraphwarEvent) {
        let GraphwarEvent::Tick(TickEvent { current_tick }) = event else {
            panic!()
        };
        if let Some(circles) = self.pending_destroy.remove(current_tick) {
            for (p, r) in circles {
                self.destroy_obstacle(p, r);
            }
        }
    }
    #[unsafe(no_mangle)]
    pub fn copied(&mut self, event: &GraphwarEvent) {
        let GraphwarEvent::Tick(TickEvent { current_tick }) = *event else {
            panic!()
        };
        if let Some(circles) = self.pending_destroy.remove(&current_tick) {
            for (p, r) in circles {
                self.destroy_obstacle(p, r);
            }
        }
    }
}
const _: () =
    assert!(size_of::<GraphwarEvent>() == 72 && size_of::<GraphwarObstacleManager>() == 80);
"""


def check(c, ver):
    version = subprocess.check_output([c, "-vV"], text=True).splitlines()
    assert version[0].startswith("rustc " + ver + " (")
    assert "host: x86_64-unknown-linux-gnu" in version
    for units in (1, 16):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "key.rs").write_text(SOURCE, encoding="utf-8")
            subprocess.run(
                [
                    c,
                    "-O",
                    "--edition=2021",
                    root / "key.rs",
                    "--emit=asm",
                    "-C",
                    f"codegen-units={units}",
                    "-C",
                    "lto=off",
                    "--out-dir",
                    tmp,
                ],
                check=True,
            )
            data = "".join(f.read_text() for f in Path(tmp).glob("*.s"))
            for name in ("borrowed", "copied"):
                assert data.count("\n" + name + ":") == 1
                s = data.split("\n" + name + ":")[1].split("callq", 1)
                assert "remove" in s[1].splitlines()[0]
                asm = " ".join(s[0].split())
                if units == 1:
                    assert "movl 8(%rsi), %edx" in asm, asm
                    key = "u32 value"
                elif name == "borrowed":
                    assert "movq %rsi, %rdx" in asm and "addq $8, %rdx" in asm
                    key = "event+8"
                else:
                    assert all(
                        op in asm
                        for op in (
                            "movl 8(%rsi), %eax",
                            "movl %eax, 4(%rsp)",
                            "leaq 4(%rsp), %rdx",
                        )
                    )
                    key = "stack+4"
                print(ver, units, name, key)


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--rustc96", type=Path, required=True)
    p.add_argument("--rustc99", type=Path, required=True)
    opt = p.parse_args()
    if not __debug__:
        p.error("requires assertions")
    check(opt.rustc96, "1.96.0")
    check(opt.rustc99, "1.99.1")


if __name__ == "__main__":
    main()

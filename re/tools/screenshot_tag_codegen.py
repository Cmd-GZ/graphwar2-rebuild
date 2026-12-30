#!/usr/bin/env python3
"""Check a synthetic PNG countdown with Linux x86-64 rustc.

Only emit assembly and LLVM IR. The byte offsets match the video root, but
neither the surrounding frame nor the code generation units are reproduced.
"""

import argparse
from pathlib import Path
import re
import subprocess
import tempfile


SOURCE = """
#![crate_type="lib"]
#[repr(C)]
pub struct Host {
    pad: [u8; 0x15c8],
    delay: Option<u32>,
    other: [u8; 0x1702 - 0x15d0],
    summary: bool,
    waiting: bool,
}

fn due(delay: Option<&mut u32>) -> bool {
    let Some(delay) = delay else { return false };
    if *delay != 0 {
        *delay -= 1;
        return false;
    }
    true
}

#[unsafe(no_mangle)]
pub fn borrowed(h: &mut Host, save: fn(&mut Host)) {
    if !h.summary && due(h.delay.as_mut()) && !h.waiting {
        save(h);
        h.delay = None;
    }
}

#[unsafe(no_mangle)]
pub fn direct(h: &mut Host, save: fn(&mut Host)) {
    if !h.summary {
        if let Some(x) = &mut h.delay {
            if *x != 0 {
                *x -= 1;
            } else if !h.waiting {
                save(h);
                h.delay = None;
            }
        }
    }
}

#[unsafe(no_mangle)]
pub fn replace(h: &mut Host, save: fn(&mut Host)) {
    if !h.summary {
        if let Some(x) = h.delay {
            if x != 0 {
                h.delay = Some(x - 1);
            } else if !h.waiting {
                save(h);
                h.delay = None;
            }
        }
    }
}
"""


def classify(assembly, ir, name):
    alias = re.search(rf"^{name} = (\w+)$", assembly, re.M)
    symbol = alias[1] if alias else name
    assert symbol in (name, "borrowed")
    body = assembly.split(f"\n{symbol}:\n", 1)[1].split(".Lfunc_end", 1)[0]
    llvm = re.search(rf"^define void @{symbol}\(.*?^}}", ir, re.M | re.S)[0]
    [tag] = re.findall(r"(%\w+) = getelementptr .*?, ptr %h, i64 5576\n", llvm)
    assert len(re.findall(rf"load i32, ptr {tag}, align 4, !range", llvm)) == 1
    refs = [line.split() for line in body.splitlines() if "5576(" in line]
    width = {("cmpb", "$0,"): 1, ("cmpl", "$1,"): 4}[tuple(refs[0][:2])]
    stores = [op[:2] for op in refs[1:]]
    assert stores == [["movl", "$1,"]] * int(name == "replace") + [["movl", "$0,"]]
    assert body.count("5580(") == 2 and body.count("callq") == 1
    return width


def check(compiler, version):
    compiler = compiler.absolute()
    info = subprocess.check_output([compiler, "-vV"], text=True)
    assert (
        f"release: {version}\n" in info and "host: x86_64-unknown-linux-gnu\n" in info
    ), info
    with tempfile.TemporaryDirectory() as d:
        source = Path(d) / "tags.rs"
        source.write_text(SOURCE)
        asm = source.with_suffix(".s")
        ir = source.with_suffix(".ll")
        for level in (1, 3):
            subprocess.run(
                [
                    compiler,
                    "--edition=2024",
                    f"-Copt-level={level}",
                    f"--emit=asm={asm},llvm-ir={ir}",
                    source,
                ],
                check=True,
            )
            widths = [
                classify(asm.read_text(), ir.read_text(), name)
                for name in ("borrowed", "direct", "replace")
            ]
            print(
                version,
                level,
                "tag read bytes",
                widths,
                "extra tag store only for replace",
            )
            expected = (
                [4, 4, 4] if version == "1.101.0" else [4 if level == 1 else 1, 1, 1]
            )
            assert widths == expected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--rustc96", type=Path, required=True)
    parser.add_argument("--rustc99", type=Path, required=True)
    parser.add_argument("--rustc101", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("requires assertions")
    check(args.rustc96, "1.96.0")
    check(args.rustc99, "1.99.1")
    if args.rustc101:
        check(args.rustc101, "1.101.0")


if __name__ == "__main__":
    main()

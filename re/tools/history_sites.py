"""Cross-check 2.0.60 symbol-bearing originals. Static observations only."""

import re
from hashlib import sha256
from subprocess import check_output

from linux_oracle import REF_DIR, _require as check
from macos_symbols import slices
from module_container_oracle import ANDROID
from windows_math_probe import ORIGINAL_SHA256


def verify(label, binary, digest, pcs):
    check(sha256(binary.read_bytes()).hexdigest() == digest, label)
    entry, owner, wk, borrow, clone, grow, n, release = pcs
    names = check_output(["llvm-nm", "--demangle", binary], text=True).splitlines()
    names = [
        line.replace("..", "::")
        for line in names
        if "function_history_recorder" in line
    ]
    check(
        any(
            int(line.split()[0], 16) == entry and "::handle_function_fire_event" in line
            for line in names
        ),
        "handler symbol",
    )
    check(
        any(
            "FunctionHistoryRecorder" in line
            and "::new" in line
            and "closure" not in line
            for line in names
        ),
        "new symbol control",
    )
    check(any("::FunctionData" in line for line in names), "data symbol control")
    check(
        not any(re.search(r"::FunctionData>?::new\b", line) for line in names),
        "inspect new symbol",
    )
    text = check_output(
        [
            "llvm-objdump",
            "-d",
            "--demangle",
            "--no-show-raw-insn",
            f"--start-address={entry:#x}",
            f"--stop-address={release + 4:#x}",
            binary,
        ],
        text=True,
    )
    ins = {
        int(pc, 16): " ".join(line.split())
        for pc, line in re.findall(r"^\s*([a-f0-9]+):\s+(.+)$", text, re.M)
    }
    if label.endswith("arm64"):
        check("ldr x8, [x21, #0x20]!" in ins.values(), "corrected_function")
        check(ins[owner] == "ldr w23, [x21, #0x18]", "owner")
        check(ins[borrow] == "str x8, [x19, #0x10]", "borrow")
        check(
            ins[n].endswith(", [x20, #0x10]")
            and ins[release] == "str x22, [x19, #0x10]",
            "release",
        )
    else:
        check(ins[owner].startswith("movl 0x38(%r"), "owner")
        check(
            ins[borrow].endswith(("0x10(%rbx)", "0x10(%rsi)"))
            and ins[borrow].split(", ")[1] == ins[release].split(", ")[1],
            "borrow",
        )
        check(ins[n].endswith(("0x10(%r14)", "0x10(%rdi)")), "len")
    for pc, label2 in [
        (wk, "::get_module_wk"),
        (clone, "<alloc::string::String as core::clone::Clone>::clone"),
        (grow, "::grow_one"),
    ]:
        check(ins[pc].startswith(("bl ", "callq ")) and label2 in ins[pc], ins[pc])
    print(
        label,
        " ".join(hex(i) for i in pcs),
        "handler, owner, lookup, borrow, clone, grow, len, release",
    )


def main():
    verify(
        "Android arm64",
        REF_DIR / "steam/android-2.0.60/libgraphwarrust.so",
        ANDROID,
        (
            0x49D71C,
            0x49D764,
            0x49D76C,
            0x49D798,
            0x49D87C,
            0x49D89C,
            0x49D8B8,
            0x49D8C8,
        ),
    )
    verify(
        "Windows x86_64",
        REF_DIR / "windows/graphwarrust-2.0.60.dll",
        ORIGINAL_SHA256,
        (
            0x180102230,
            0x18010226B,
            0x180102272,
            0x180102299,
            0x180102383,
            0x1801023A3,
            0x1801023CD,
            0x1801023DD,
        ),
    )
    mac = slices()
    for arch, pcs in [
        (
            "x86_64",
            (
                0x17F530,
                0x17F569,
                0x17F574,
                0x17F59B,
                0x17F679,
                0x17F69A,
                0x17F6CD,
                0x17F6DC,
            ),
        ),
        (
            "arm64",
            (0x86154, 0x86198, 0x861A0, 0x861C4, 0x862B0, 0x862D0, 0x862EC, 0x862FC),
        ),
    ]:
        verify(
            f"macOS {arch}",
            REF_DIR / f"macos/libgraphwarrust-{arch}.dylib",
            sha256(mac[arch]).hexdigest(),
            pcs,
        )


if __name__ == "__main__":
    main()

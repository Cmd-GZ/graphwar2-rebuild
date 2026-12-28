#!/usr/bin/env python3
"""Check the Android video imports and the OpenH264 stdio call site, statically.

--plain, --modern and --video use API 29 at link time. --plain24 is a
non-video API 24 control. --modern expects a standalone stderr reference,
--video the older C++ header expansion found in the reference.
"""

import argparse
from collections import Counter
from hashlib import sha256
import os
from pathlib import Path
import struct
import subprocess

from naming_android import AND_SO_REL, REPO_ROOT, Side


REFERENCE = "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
ADDITIONAL = set(
    """_ZSt9terminatev _ZdlPv _Znwm __assert2 __cxa_begin_catch
__cxa_guard_abort __cxa_guard_acquire __cxa_guard_release __sched_cpucount
__stack_chk_fail gettimeofday logf memchr pthread_mutex_destroy pthread_mutex_init
pthread_self pthread_setname_np sched_getaffinity sem_destroy sem_init sem_post
sem_wait strncpy usleep vsnprintf""".split()
)
LIBS = ["libc++_shared.so", "libdl.so", "libm.so", "libc.so"]


def require(ok, why):
    if not ok:
        raise ValueError(why)


def rows(v, name, fmt):
    sec = v.elf.by[name]
    return struct.iter_unpack(fmt, v.elf.read(sec["addr"], sec["size"]))


def imports(v):
    """Keep versions and weak bindings. Do not count the null dynamic symbol."""
    syms = subprocess.check_output(
        ["readelf", "--dyn-syms", "-W", v.elf.path],
        text=True,
        env=dict(os.environ, LC_ALL="C"),
    )
    result = {}
    for s in syms.splitlines():
        fields = s.split()
        if len(fields) >= 8 and fields[6] == "UND":
            name, _, ver = fields[7].partition("@")
            require(name and name not in result, "duplicate import")
            result[name] = (*fields[3:6], ver)
    require(
        set(result)
        == {s["name"] for s in v.elf.symtab(".dynsym")[1:] if not s["shndx"]},
        "incomplete imports",
    )
    return result


def native(v):
    """Use STT_FILE groups, retaining aliases and excluding the unwinder."""
    group = ""
    result = {}
    for s in v.elf.symtab():
        if s["type"] == 4:
            group = s["name"]
        if s["type"] != 2 or not s["size"]:
            continue
        if group == "minimp4.c" or (
            group.endswith(".cpp") and group != "libunwind.cpp"
        ):
            key = (group, s["name"], s["size"])
            require(key not in result, "duplicate native function key")
            result[key] = s["value"]
    return result


def page(pc, word, reg):
    require(word & 0x9F00001F == 0x90000000 + reg, "unexpected ADRP")
    imm = ((word >> 5 & 0x7FFFF) << 2) | (word >> 29 & 3)
    return (pc & ~4095) + (((imm ^ 0x100000) - 0x100000) << 12)


def target(pc, word):
    if word & 0x7C000000 == 0x14000000:
        return pc + 4 * (((word & 0x3FFFFFF) ^ 0x2000000) - 0x2000000)
    return None


def trace(v, pc, modern, words):
    """Resolve the FILE* operand, format string and destination independently."""
    a, b, r, n, f = (4, 6, 10, 8, 13) if modern else (10, 13, 8, 14, 11)
    require(words[b] & 0xFFC003FF == 0xF9400000 + 33 * r, "stdio slot load")
    got = page(pc + 4 * a, words[a], r) + 8 * (words[b] >> 10 & 4095)
    name = "stderr" if modern else "__sF"
    require(v.gotmap.get(got) == name and v.rel[got][0] == 1025, "stdio GOT target")
    require(
        words[n] == (0xF9400140 if modern else 0x9104C100),
        "stdio dereference or offset",
    )
    require(words[f + 1] & 0xFFC003FF == 0x91000021, "format ADD")
    fmt = page(pc + 4 * f, words[f], 1) + (words[f + 1] >> 10 & 4095)
    require(v.elf.cstr(fmt) == "%s\n", "fprintf format")
    require(
        words[17] >> 26 == 5 and v.pltmap.get(target(pc + 68, words[17])) == "fprintf",
        "stdio tail call",
    )
    return hex(pc), hex(got), name


def calls(v, functions):
    hits = {}
    for (group, _, size), start in functions.items():
        for i, (word,) in enumerate(struct.iter_unpack("<I", v.elf.read(start, size))):
            pc = start + 4 * i
            name = v.pltmap.get(target(pc, word))
            if name in ADDITIONAL:
                require(
                    (name == "memchr") == (group == "minimp4.c"), "MP4 call attribution"
                )
                hits[pc] = name
    # Independently sweep all aligned .text words, not only named functions.
    actual = {}
    for i, (word,) in enumerate(rows(v, ".text", "<I")):
        pc = v.text["addr"] + 4 * i
        name = v.pltmap.get(target(pc, word))
        if name in ADDITIONAL:
            actual[pc] = name
    require(
        hits == actual and len(hits) == 982 and set(hits.values()) == ADDITIONAL,
        "native PLT sites",
    )
    return Counter(hits.values())


def verify(path, mode, ref, negative):
    v = Side(path, "arm")
    digest = sha256(v.elf.data).hexdigest()
    require(
        v.elf.em == 183 and (digest == REFERENCE) == (mode == "original"),
        "architecture or role",
    )
    plain = mode in ("plain", "plain24")
    modern = mode == "modern"
    base = v.elf.by[".dynstr"]["addr"]
    needed = [
        v.elf.cstr(base + val) for tag, val in rows(v, ".dynamic", "<QQ") if tag == 1
    ]
    require(needed == LIBS[int(plain) :], "DT_NEEDED")
    deps = imports(v)
    reloc = Counter(
        (info & 0xFFFFFFFF, v.dyn[info >> 32], add)
        for sec in (".rela.dyn", ".rela.plt")
        for _, info, add in rows(v, sec, "<QQq")
        if info >> 32
    )
    require(set(deps) == {n for _, n, _ in reloc}, "relocation coverage")
    functions = native(v)
    rows_count = Counter(t for t, _, _ in reloc.elements())
    require(
        rows_count == {1026: 95, 1025: 3}
        if plain
        else rows_count == {1026: 120, 1025: 3 + modern, 257: 51},
        "relocation totals",
    )
    require(len(v.pltmap) == rows_count[1026], "PLT map")
    detail = ()
    if not plain:
        require(
            len(functions) == 855 and len(set(functions.values())) == 814,
            "native symbol shape",
        )
        loc = functions["welsCodecTrace.cpp", "_ZL15welsStderrTracePviPKc", 76]
        words = struct.unpack("<19I", v.elf.read(loc, 76))
        detail = trace(v, loc, modern, words)
        counts = calls(v, functions)
        if negative:
            for i in (4, 6, 8, 13, 14, 17) if modern else (10, 13, 14, 11, 12, 17):
                broken = list(words)
                broken[i] = 0xD503201F
                try:
                    trace(v, loc, modern, broken)
                except ValueError:
                    continue
                raise ValueError("accepted broken trace")
    else:
        require(
            not functions and not ADDITIONAL.intersection(v.pltmap.values()),
            "unexpected video functions",
        )
    if ref is None:
        require(
            len(deps) == 126 and counts["memchr"] == 2 and loc == 0x65A83C,
            "original shape",
        )
    else:
        expect, entries, expected_functions, baseline = ref
        expect = expect.copy()
        entries = entries.copy()
        if plain:
            missing = ADDITIONAL | {n for t, n, _ in entries if t == 257}
            require(len(missing) == 30, "unexpected import delta")
            for n in missing:
                del expect[n]
            entries = Counter({k: v for k, v in entries.items() if k[1] not in missing})
            if mode == "plain24":
                expect["getrandom"] = ("NOTYPE", "WEAK", "DEFAULT", "")
        else:
            require(
                functions.keys() == expected_functions.keys() and counts == baseline,
                "native symbols or PLT calls",
            )
        if modern:
            expect["stderr"] = ("OBJECT", "GLOBAL", "DEFAULT", "LIBC")
            entries[1025, "stderr", 0] += 1
        require(
            deps == expect and reloc == entries, "dynamic import or relocation mismatch"
        )
    require(path.read_bytes() == v.elf.data, "file changed")
    print(mode, digest[:16], len(deps), dict(rows_count), len(functions), *detail)
    if ref is None:
        return deps, reloc, functions, counts


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--check", required=True, action="store_true")
    cli.add_argument("--negative", action="store_true")
    for key in ("plain24", "plain", "modern", "video"):
        cli.add_argument("--" + key, type=Path, action="append", default=[])
    args = cli.parse_args()
    ref = verify(Path(REPO_ROOT) / AND_SO_REL, "original", None, args.negative)
    seen = set()
    for mode in ("plain24", "plain", "modern", "video"):
        for path in getattr(args, mode):
            path = path.resolve(strict=True)
            identity = (path.stat().st_dev, path.stat().st_ino)
            require(identity not in seen, "repeated input")
            seen.add(identity)
            verify(path, mode, ref, args.negative)


if __name__ == "__main__":
    main()

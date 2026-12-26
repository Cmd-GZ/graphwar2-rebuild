"""Exercise the M6 mutex, storage and Godot helpers with local ELF fixtures.

All pointer arguments below refer to emulator memory. Only external boundaries
(allocator, panic state, system wakeup, thread local storage and Godot) or the
specified immediate callees are stubbed. A role need not fix the generic type.
"""
import struct

from v2_task_d12_calls import MiniEmu, check, x86c as reg

REGS = (reg.UC_X86_REG_RDI, reg.UC_X86_REG_RSI, reg.UC_X86_REG_RDX, reg.UC_X86_REG_RCX)
FREE = 0x528070
NICHE = 1 << 63
STD, OTHER, GD = "na:std-mono", "na:other", "na:gdext-glue"


class Probe(MiniEmu):
    def __init__(self, elf):
        super().__init__(elf)
        self.elf = elf
        self.frees = []
        self.hooks[FREE] = lambda u: self.frees.append(tuple(u.reg_read(r) for r in REGS[:3]))
        self.entries = {}

    def mark(self, a, cls, sub, role, evidence):
        check(a not in self.entries and a in self.elf.fde_map, f"duplicate or missing {a:#x}")
        self.entries[a] = (cls, sub, role, evidence)

    def store(self, p, *values):
        self.uc.mem_write(p, struct.pack("<%dQ" % len(values), *values))

    def get(self, p, n=1):
        return struct.unpack("<%dQ" % n, self.uc.mem_read(p, 8*n))

    def freed(self, a, args, want):
        self.frees.clear()
        self.call(a, args)
        check(self.frees == want, f"{a:#x} dealloc: {self.frees} != {want}")

    def mutex(self):
        # Equal-size by-value and by-reference drops have different arguments.
        lock, holder = self.alloc(16), self.alloc(16)
        woke, queries = [], []
        self.hooks[0x8f5db0] = lambda u: woke.append(u.reg_read(REGS[0]))
        for indirect, group in (
            (False, (0x3b81f0, 0x3b87e0, 0x45eec0, 0x4da1e0, 0x4da330,
                     0x501080, 0x501150, 0x6d5440, 0x8c1b00, 0x8c1b50)),
            (True, (0x3b8a20, 0x4da440, 0x501230, 0x6d5490, 0x6dda10, 0x8c1d20)),
        ):
            for a in group:
                check(self.elf.callees_of(a) == {0x8f5db0, 0x907300}, f"mutex targets {a:#x}")
                for state, before, active, clear in ((1, 0, 0, 0), (2, 0, 1, 0), (2, 1, 1, 0), (1, 0, 1, 1)):
                    woke.clear()
                    queries.clear()
                    self.store(lock, state)
                    self.store(holder, lock, before)
                    self.store(0x9c3988, active)
                    self.hooks[0x907300] = lambda u: queries.append(True) or clear
                    self.call(a, (holder,) if indirect else (lock, before))
                    test = active and not before
                    check(len(queries) == int(test) and woke == ([lock] if state == 2 else [])
                          and self.get(lock) == (int(test and not clear) << 32,), f"unlock {a:#x}")
                abi = "by-ref" if indirect else "by-value"
                self.mark(a, STD, "mutex-guard-drop", f"MutexGuard drop [{abi}]",
                          "unlock 1/2; wake only on 2; old and new panic-state controls")
        self.store(0x9c3988, 0)

    def storage(self):
        p, q, v, vt = self.alloc(96), self.alloc(96), self.alloc(256), self.alloc(24)
        for a in (0x4da8c0, 0x501e60):
            for n in (0, NICHE, 11):
                self.freed(a, (n, p), [(p, 11, 1)] if n == 11 else [])
            self.mark(a, OTHER, "drop-glue", "byte buffer drop [capacity niche, by-value]",
                      "0 and high-bit sentinel skip; 11 x 1 deallocated")
        for flag, cap in ((0, NICHE), (0, 0), (0, 11), (1, 11)):
            self.store(v, flag, cap, p)
            self.freed(0x59b0c0, (v,), [(p, 11, 1)] if not flag and cap == 11 else [])
        self.mark(0x59b0c0, OTHER, "drop-glue", "tagged byte buffer drop",
                  "outer tag, capacity niche and zero controls; alignment 1")
        self.store(v, p, vt)
        drop = self.alloc(16)
        calls = []
        self.hooks[drop] = lambda u: calls.append(u.reg_read(REGS[0]))
        for a, args, outer, role in ((0x52a7c0, (v,), [], "by-ref"), (0x59bc40, (p, vt), [], "by-value"),
                                     (0x53bc20, (v,), [(v, 24, 8)], "nullable 24 B owner")):
            for size, method in ((32, drop), (0, drop), (16, 0)):
                calls.clear()
                self.store(vt, method, size, 8)
                self.freed(a, args, ([(p, size, 8)] if size else []) + outer)
                check(calls == ([p] if method else []), hex(a))
            self.mark(a, OTHER, "drop-glue", f"dynamic payload drop [{role}]",
                      "vtable destructor and size/alignment; zero-size and null drop controls")
        self.freed(0x53bc20, (0,), [])
        self.store(v, 0, 0)
        self.freed(0x53bc20, (v,), [(v, 24, 8)])
        self.store(v, p)
        for count in (2, 1):
            self.store(p, 0, count)
            self.freed(0x5991c0, (v,), [(p, 232, 8)] if count == 1 else [])
            check(self.get(p + 8) == (count - 1,), "weak count")
        self.store(v, (1<<64)-1)
        self.freed(0x5991c0, (v,), [])
        self.mark(0x5991c0, STD, "spec-drop", "alloc::sync::Weak drop [232 B allocation]",
                  "weak count at +8; free only at zero; -1 sentinel")
        for a in (0x509340, 0x5908b0, 0x6ddcf0):
            self.store(vt, 0, 32, 8)
            self.store(q, p, vt, 1)
            for tag in range(4):
                self.store(v, q + tag)
                self.freed(a, (v,), [(p, 32, 8), (q, 24, 8)] if tag == 1 else [])
            self.mark(a, OTHER, "drop-glue", "core::ptr::drop_in_place::<std::io::Error> [by-ref]",
                      "four low tags; tag 1 frees payload then owner; compare 0x43c3c0")
        for a, step, width in ((0x84ffc0, 24, 1), (0x850170, 24, 1), (0x861f10, 24, 1),
                               (0x87b040, 24, 1), (0x87b0d0, 24, 1), (0x87c0f0, 40, 8)):
            head = self.alloc(24)
            self.store(head, 5, v, 3)
            self.store(v, 3, p)
            self.store(v+step, NICHE if a == 0x87b0d0 else 0, 1)
            self.store(v+step*2, 4, q)
            self.freed(a, (head,), [(p, 3*width, width), (q, 4*width, width), (v, 5*step, 8)])
            self.mark(a, OTHER, "drop-glue", f"Vec element drop [stride {step}, inner unit {width}]",
                      "two owned and one absent allocation; outer length 3, capacity 5")

    def collections(self):
        head, data, obj = self.alloc(32), self.alloc(256), self.alloc(256)
        seen = []
        self.hooks[0x8623f0] = lambda u: seen.append(u.reg_read(REGS[0]))
        self.store(head, 3, data, 2)
        self.store(data, obj)
        self.store(data + 32, obj + 32)
        self.store(obj, 2)
        self.store(obj + 32, 1)
        self.freed(0x83f410, (head,), [(data, 96, 8)])
        check(seen == [data + 32] and self.get(obj) == (1,) and self.get(obj+32) == (0,), "Arc drop")
        self.mark(0x83f410, OTHER, "drop-glue", "Vec element drop [stride 32, Arc at +0]",
                  "2 and 1 strong references; only last calls 0x8623f0; capacity 3")
        seen.clear()
        self.hooks[0x530ae0] = lambda u: seen.append((u.reg_read(REGS[0]), u.reg_read(REGS[1])))
        self.store(head, 8, data, 6, 5)
        self.call(0x534ac0, (head,))
        check(seen == [(data+48, 2), (data, 3)], "deque slices")
        self.mark(0x534ac0, STD, "spec-drop", "VecDeque drop [8 B elements]",
                  "head 6, length 5, capacity 8; two slices 2+3 at 0x530ae0")
        block = self.alloc(32*32 + 32 + 16)
        ctrl = block + 32*32
        self.store(head, ctrl, 31, 0, 2)
        self.store(data, 0, 16, 8)
        tags = bytearray([255]*32)
        tags[0] = tags[18] = 1
        self.uc.mem_write(ctrl, bytes(tags))
        for i in (0, 18):
            self.store(ctrl - i*32 - 16, obj + i*8, data)
        self.freed(0x67bb90, (head,), [(obj, 16, 8), (obj+144, 16, 8), (block, 32*33+16, 16)])
        self.mark(0x67bb90, STD, "hashbrown", "hashbrown::raw::RawTable drop [stride 32]",
                  "two 16-byte groups, buckets 0 and 18; dynamic fields then table")

    def allocate(self):
        head, data, other = self.alloc(32), self.alloc(256), self.alloc(256)
        calls = []

        def allocate(u, name):
            size, align = (u.reg_read(r) for r in REGS[:2])
            calls.append((name, size, align))
            return self.alloc(size, align)

        def grow(u):
            old, size, align, new = (u.reg_read(r) for r in REGS)
            calls.append(("realloc", size, align, new))
            ptr = self.alloc(new, align)
            self.uc.mem_write(ptr, bytes(self.uc.mem_read(old, min(size, new))))
            return ptr

        self.hooks.update({
            0x528060: lambda u: allocate(u, "alloc"), 0x528080: grow,
            0x528090: lambda u: allocate(u, "zero"), 0x5280a0: lambda u: 0,
        })
        self.call(0x67f7e0, (head, 0, 8, 3, 8, 16))
        check(self.get(head)[0] == 0 and calls == [("alloc", 48, 8)], "finish_grow fresh")
        self.call(0x67f7e0, (head, 3, data, 6, 8, 16))
        check(calls[-1] == ("realloc", 48, 8, 96), "finish_grow resize")
        self.call(0x67f7e0, (head, 0, 8, NICHE, 8, 16))
        check(self.get(head)[0] == 1 and len(calls) == 2, "finish_grow capacity error")
        self.mark(0x67f7e0, STD, "spec-vec", "RawVecInner::finish_grow",
                  "allocate 48 then reallocate 48 to 96; reject overflow")
        for a in (0x816230, 0x8589a0):
            calls.clear()
            for zero in (0, 1):
                self.call(a, (head, 3, zero, 8, 16))
                check(self.get(head, 2) == (0, 3), hex(a))
            check(calls == [("alloc", 48, 8), ("zero", 48, 8)], f"{a:#x} allocation mode")
            self.mark(a, STD, "spec-vec", "RawVecInner::try_allocate_in",
                      "3 x 16; plain and zeroed allocations")
        for a in (0x67f890, 0x6a7f90, 0x8162e0, 0x830010, 0x858a50, 0x8c5400):
            for size, floor in ((1, 8), (16, 4), (1032, 1)):
                calls.clear()
                self.store(head, 0, 8)
                align = min(size, 8)
                self.call(a, (head, 0, 1, align, size))
                check(self.get(head) == (floor,) and calls == [("alloc", size*floor, align)], hex(a))
            self.store(head, 6, data)
            self.call(a, (head, 6, 2, 8, 16))
            check(self.get(head) == (12,) and calls[-1] == ("realloc", 96, 8, 192), hex(a))
            self.mark(a, STD, "spec-vec", "RawVecInner::reserve::do_reserve_and_handle",
                      "minimum 8/4/1 at element size 1/16/1032; double capacity 6 to 12")

        for a, step in ((0x67d750, 0x67d540), (0x6a7a20, 0x6a7c70)):
            check(step in self.elf.callees_of(a) and
                  any(f.endswith("/core/src/str/pattern.rs") and n == 461
                      for f, n, _ in self.elf.fn_locations(step)), f"{a:#x}: string pattern")
            seq = [(data+16*k, k) for k in range(5)]
            items = iter([*seq, (0, 0)])

            def next_pair(u):
                ptr, length = next(items)
                u.reg_write(REGS[2], length)
                return ptr

            self.hooks[step] = next_pair
            self.call(a, (head, other))
            cap, p, n = self.get(head, 3)
            check((cap, n) == (8, 5) and [self.get(p+16*i, 2) for i in range(n)] == seq, hex(a))
            self.mark(a, STD, "spec-vec", "Vec collection [str pattern iterator]",
                      f"next {step:#x} (pattern.rs:461) stub; five slices; capacity 4 to 8")
        memcpy = self.alloc(16)
        self.store(0x9ba638, memcpy)

        def copy(u):
            dst, src, n = (u.reg_read(r) for r in REGS[:3])
            self.uc.mem_write(dst, bytes(self.uc.mem_read(src, n)))
            return dst

        self.hooks[memcpy] = copy
        self.store(head, 4, data, 3)
        self.uc.mem_write(data, b"abc")
        self.uc.mem_write(other, b"def")
        self.call(0x875800, (head, other, 3))
        cap, p, length = self.get(head, 3)
        check((cap, length) == (8, 6) and self.uc.mem_read(p, 6) == b"abcdef", "extend")
        self.mark(0x875800, STD, "spec-vec", "Vec<u8>::extend_from_slice",
                  "abc + def; reserve via 0x858a50; memcpy; length 6")

    def godot(self):
        base, obj, call = 0x9c18f0, self.alloc(96), self.alloc(16)
        self.uc.mem_write(base + 0x14f0, b"\x01")
        self.hooks[0x8cf3e0] = lambda u: 0
        self.hooks[0x405d20] = lambda u: 0
        log = []
        self.hooks[call] = lambda u: log.append(u.reg_read(REGS[0]))
        self.store(base + 0xc10, call)
        self.call(0x3b8970, (obj,))
        check(log == [obj+16], "array drop")
        self.mark(0x3b8970, GD, "godot-core", "Godot Array field drop", "iface+0xc10 on self+16")
        self.store(base + 0xc10, 0)
        self.store(base + 0x418, call)
        ref = self.alloc(32)
        for a in (0x418cb0, 0x419560):
            for last, valid in ((1, True), (0, True), (1, False)):
                self.store(obj, 0, ref, int(valid))
                log.clear()
                self.hooks[0x88d750] = lambda u: last
                self.call(a, (obj,) if a == 0x419560 else (ref, int(valid)))
                check(log == ([ref] if valid and last else []), f"{a:#x} refcount")
            mode = "fields +8/+16" if a == 0x419560 else "argument pair"
            self.mark(a, GD, "godot-core", f"Godot RefCounted drop [{mode}]",
                      "upcast and unreference; iface+0x418 on last reference; null control")
        self.store(base + 0x418, 0)
        self.store(base + 0x11e0, call)
        for x, y in ((0, 0), (1, 1), (0, 1), (1, 0)):
            log.clear()
            self.store(obj, x, 0, y, 0)
            self.call(0x419ef0, (obj,))
            check(log == [obj+d for d, tag in ((8, x), (24, y)) if not tag], "string tags")
        self.mark(0x419ef0, GD, "godot-core", "two tagged Godot String field drops",
                  "four tag combinations; iface+0x11e0 on self+8 and/or self+24")
        check(self.elf.decode_class_id_name(0x407b20) == "ProjectSettings", "class id")
        check(all(0x407b20 in self.elf.callees_of(a) for a in (0x4b8bd0, 0x4c5fa0)),
              "ProjectSettings users")
        check({0x8901e0, 0x8bc210, 0x8a3bf0} <= self.elf.callees_of(0x407b20), "class path")
        self.mark(0x407b20, GD, "godot-core", "RawGd<ProjectSettings> call guard",
                  "ClassId 0x8901e0; 0x8bc210 and 0x8a3bf0; shared by panic hook and reporter")

    def tls(self):
        slot = self.alloc(32)
        calls = []
        self.hooks[0x94ecd0] = lambda u: slot
        self.hooks[0x8dbd20] = lambda u: calls.append((u.reg_read(REGS[0]), u.reg_read(REGS[1])))
        for state in (1, 0):
            self.store(slot+16, state)
            check(self.call(0x8d6e70, (100,))[0] == slot and len(calls) == 1-state, "TLS init")
        check(calls == [(slot, 100)], "TLS args")
        self.mark(0x8d6e70, STD, "spec-tls", "thread_local lazy access [16 B data]",
                  "0x94ecd0 TLS; flag +16; 0x8dbd20 only on first use")


def verify(elf):
    p = Probe(elf)
    p.mutex()
    p.storage()
    p.collections()
    p.allocate()
    p.godot()
    p.tls()
    check(len(p.entries) == 53, "storage and adapter cohort")
    return p.entries

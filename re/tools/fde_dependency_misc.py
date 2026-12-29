"""Check the 16 medium-risk general or tiny bodies. Only the two sorts execute here."""

from struct import pack, unpack

from acceptance import need
from unicorn.x86_const import UC_X86_REG_RSI as SI
from fde_dependency_x64 import MD, OBJ, Probe


# Linux interval start -> named macOS x86_64 example (and a use site when present).
EXAMPLES = {
    0x547D70: (0x1C52C0,),
    0x595640: (0x1DE6E0,),
    0x595D10: (0x1AF450,),
    0x5C3750: (0x219210,),
    0x5C52B0: (0x2671F0, 0x266F52),
    0x5C5BA0: (0x267CC0, 0x268541),
    0x5C64D0: (0x25ECA0,),
    0x5C64F0: (0x25ECC0,),
    0x5DB8D0: (0x264800,),
    0x5DBA00: (0x264950,),
    0x614000: (0x1A2930,),
    0x671160: (0x2DD880,),
    0x672DB0: (0xC74B0, 0x5940B0),
    0x685590: (0x2EE3A0,),
    0x68FFA0: (0x2DD880,),
    0x6C9500: (0x339760,),
}


AUXILIARY = {
    0x547D70: ("movups 0x19d7c0", "slot 0x549c90", "slot 0x549c90", "lea 0x963f70"),
    0x595640: ("lea 0x969168", "jne 0x5946d0"),
    0x595D10: ("jmp 0x6ba390", "slot 0x6ba390"),
    0x5C3750: ("lea 0x1e0468", "call 0x5fa6b0", "call 0x5fa6b0", "lea 0x96ca70"),
    0x5C52B0: ("lea 0x96ace8", "lea 0x96acd0"),
    0x5C5BA0: ("lea 0x96adb0", "lea 0x96ad98"),
    0x5C64D0: ("lea 0x96ae80", "lea 0x96ae80"),
    0x5C64F0: ("call 0x60a070", "lea 0x96ae80"),
    0x5DB8D0: ("entry 0x60de60",),
    0x5DBA00: ("entry 0x60da70",),
    0x614000: ("call 0x618910", "mov rbx, rax", "call 0x618910"),
    0x671160: ("jne 0x670ff0", "entry 0x670ff0"),
    0x672DB0: ("call 0x672b20", "jne 0x672d00", "call 0x905c80"),
    0x685590: ("jmp 0x6ba390", "slot 0x6ba390"),
    0x68FFA0: ("jne 0x68fef0", "entry 0x68fef0"),
    0x6C9500: ("jne 0x6c9510", "entry 0x6c9510"),
}


def http(q):
    edge, symbol, vt, ins, pad = q.edge, q.named, q.vtable, q.sequence, q.pad
    vt(0x963F50, 0x549C90, 24, 8, 0x547D70)
    vt(0x963F70, 0x549C90, 24, 8, 0x547D70, 0x548520, 0x548500, 0x5484F0, 0x548510)
    vt(0x777550, 0x1BF770, 24, 8, 0x1C52C0, mac=True)
    vt(
        0x777570,
        0x1BF770,
        24,
        8,
        0x1C52C0,
        0x1C57C0,
        0x1C57A0,
        0x1C5790,
        0x1C57B0,
        mac=True,
    )
    for i, method in enumerate(("as_any_mut", "as_any", "into_any")):
        a, b = 0x5484F0 + 16 * i, 0x1C5790 + 16 * i
        edge(a, a + 3, 0x963F50, "lea")
        edge(b, b + 7, 0x777550, "lea", mac=True)
        symbol(b, "reqwest::tls::TlsInfo", "http::extensions::AnyClone>::" + method)
    edge(0x548520, 0x5485BA, 0x963F70, "lea")
    edge(0x1C57C0, 0x1C5853, 0x777570, "lea", mac=True)
    symbol(0x1C57C0, "reqwest::tls::TlsInfo", "AnyClone>::clone_box")
    symbol(0x1C52C0, "reqwest::tls::TlsInfo as core::any::Any>::type_id")
    edge(0x547D70, 0x547D73, 0x19D7C0, "movups")
    ins(0x547D70, "mov rax, rdi", "movups xmmword ptr [rdi], xmm0", "ret")
    imm = [
        int(s.split(", ")[1], 16)
        for _, _, k, s in MD.disasm_lite(q.mac.span(0x1C52C0), 0x1C52C0)
        if k == "movabs"
    ]
    ins(0x1C52C0, "mov qword ptr [rdi + 8], rcx", "mov qword ptr [rdi], rcx", mac=True)
    need(q.read(0x19D7C0, 16) != pack("<QQ", *imm[::-1]), "distinct TypeId")

    for i, (pc, table) in enumerate(((0x58692D, 0x969A10), (0x5866C4, 0x969A70))):
        p, poll = 0x59ACF0 + i * 16, 0x1E58B0 + i * 16
        edge(0x583490, pc, table, "lea")
        vt(table, 0x595640, 112, 8, p)
        vt(0x778460 + i * 32, 0x1DE6E0, 112, 8, poll, mac=True)
        edge(p, p, 0x5715A0, "jmp")
        edge(poll, poll + 5, 0x1CDC60, "jmp", mac=True)
        suffix = "try_send_request::{closure#0}::{closure#%d}" % (3 + 2 * i)
        symbol(poll, "hyper_util::client", suffix, "Future>::poll")
        symbol(
            0x1DE6E0, "drop_glue", "futures_util::future", "hyper_util::client", suffix
        )
    q.location(
        0x583490,
        0x583640,
        "hyper-util-0.1.6/src/client/legacy/client.rs",
        236,
        57,
        at=0x969168,
    )
    q.location(
        0x583490, 0x586B99, "hyper-1.4.1/src/client/conn/http1.rs", 230, 31, at=0x969348
    )
    edge(0x595640, 0x595644, 0x5946D0, "jne")
    ins(0x595640, "cmp byte ptr [rdi + 0x68], 2", "jne 0x5946d0", "ret")
    ins(
        0x1DE6E0,
        "cmp byte ptr [rdi + 0x68], 2",
        "jne 0x1de6ec",
        "ret",
        "jmp 0x1deb50",
        mac=True,
    )
    symbol(0x1DEB50, "drop_glue", "hyper_util::client::legacy::pool::Pooled")

    pad(0x595950, 0x595972, 0x595AE5)
    edge(0x595950, 0x595AFB, 0x595D10)
    edge(0x595D10, 0x595D2F, 0x6BA390, "jmp", 0x9BC500)
    edge(0x1AF200, 0x1AF3C0, 0x1AF450, mac=True)
    edge(0x1AF450, 0x1AF474, 0x32B110, "jmp", mac=True)
    for mac, caller, a in ((False, 0x595950, 0x595D10), (True, 0x1AF200, 0x1AF450)):
        ins(
            caller,
            "lea rdi, [rbx + 0x108]",
            "lea rdi, [rbx + 0x80]",
            f"call {a:#x}",
            mac=mac,
        )
        ins(
            a,
            "cmp rax, 1",
            "cmp eax, 2",
            "cmp dword ptr [rdi + 8], 1",
            "cmp qword ptr [rdi + 0x38], 0",
            "add rdi, 0x38",
            mac=mac,
        )
    symbol(0x1AF200, "drop_glue::<hyper::proto::h1::conn::State>")
    symbol(0x1AF450, "drop_glue::<hyper::proto::h1::conn::Reading>")
    symbol(0x32B110, "bytes::bytes_mut::BytesMut as core::ops::drop::Drop>::drop")

    vt(0x972760, 0x685590, 32, 8, 0x686270)
    edge(0x686310, 0x68638B, 0x972760, "lea")
    edge(0x686310, 0x6863DA, 0x215FDE, "lea")
    edge(0x686310, 0x686412, 0x215F84, "lea")
    need(
        q.read(0x215FDE, 7) == b"Chunked" and b"trailers_buf" in q.read(0x215F84, 64),
        "decoder labels",
    )
    ins(0x685590, "cmp qword ptr [rdi], 0", "je 0x68559c", "ret")
    edge(0x685590, 0x685596, 0x6BA390, "jmp", 0x9BC500)
    vt(0x785658, 0x2EE3A0, 32, 8, 0x2F00B0, mac=True)
    edge(0x2F0390, 0x2F0407, 0x785658, "lea", mac=True)
    edge(0x2EE3A0, 0x2EE3AB, 0x32B110, "jmp", mac=True)
    symbol(0x2EE3A0, "drop_glue::<core::option::Option<bytes::bytes_mut::BytesMut>>")
    symbol(0x2F00B0, "Option<bytes::bytes_mut::BytesMut>", "Debug>::fmt")
    symbol(0x2F0390, "hyper::proto::h1::decode::Decoder", "Debug>::fmt")


def tags(read, table):
    answer = []
    for disp in unpack("<11i", read(table, 44)):
        p = table + disp
        _, width, k, s = next(MD.disasm_lite(read(p, 8), p))
        if k == "movzx":
            need(s.endswith("byte ptr [r12 + r13 + 1]"), "tag payload")
            answer.append(None)
        else:
            reg, val = s.split(", ")
            need(k == "mov" and reg in ("bpl", "r14b") and width == 3, "tag immediate")
            byte = read(p + width - 1, 1)[0]
            need(byte == int(val, 0), "tag byte")
            answer.append(byte)
    return answer


def dependency(q):
    edge, symbol, vt, ins, pad = q.edge, q.named, q.vtable, q.sequence, q.pad
    edge(0x5B1000, 0x5B14D7, 0x5C3750)
    edge(0x5C3750, 0x5C37E1, 0x1E0468, "lea")
    edge(0x219210, 0x2192A2, 0x219398, "lea", mac=True)
    ins(0x5C3750, "mov byte ptr [rax + r15], 0xff", "add r13, 2")
    ins(0x219210, "mov byte ptr [rax + r15], 0xff", "add r13, 2", mac=True)
    need(
        tags(q.read, 0x1E0468)
        == tags(lambda p, n: q.mac.data[p : p + n], 0x219398)
        == [1, 2, 3, 4, 5, 6, 20, 64, 65, 66, None],
        "codec mapping",
    )
    pad(0x5C3750, 0x5C3873, 0x5C38C0)
    for p in (0x5C3881, 0x5C38C6):
        edge(0x5C3750, p, 0x5FA6B0, "call", 0x9BD2B0)
    for p in (0x219341, 0x219386):
        edge(0x219210, p, 0x2510E0, mac=True)
    q.location(
        0x5FA6B0, 0x5FA73B, "rustls-0.23.12/src/msgs/codec.rs", 370, 55, at=0x96CA70
    )
    symbol(
        0x219210,
        "Vec<rustls::msgs::enums::ClientCertificateType>",
        "codec::Codec>::encode",
    )
    symbol(0x2510E0, "rustls::msgs::codec::LengthPrefixedBuffer", "Drop>::drop")

    # Metadata and type boundaries only. Do not execute dependency or transport code.
    for a, pc, vtaddr, pl, locaddr, line, col, b, pm, vtmac, pm2, locmac, ctor in (
        (
            0x5C4A60,
            0x5C4B8B,
            0x96ACE8,
            0x5C4BBF,
            0x96ACD0,
            135,
            22,
            0x266E20,
            0x266F52,
            0x77F5B0,
            0x266F98,
            0x77F598,
            "decrypter",
        ),
        (
            0x5C50D0,
            0x5C520A,
            0x96ADB0,
            0x5C5275,
            0x96AD98,
            193,
            79,
            0x268400,
            0x268541,
            0x77F6F0,
            0x2685AB,
            0x77F6D8,
            "encrypter",
        ),
    ):
        edge(a, pc, vtaddr, "lea")
        edge(b, pm, vtmac, "lea", mac=True)
        symbol(b, "rustls::crypto::ring::tls12", "Tls12AeadAlgorithm>::" + ctor)
        path = "rustls-0.23.12/src/crypto/"
        q.location(a, pl, path + "ring/tls12.rs", line, col, at=locaddr)
        q.location(b, pm2, path + "ring/tls12.rs", line, col, at=locmac, mac=True)
        q.location(a, pc + 24, path + "cipher.rs", 309, 18, at=0x96D348)
        q.location(b, pm + 26, path + "cipher.rs", 309, 18, at=0x77FC58, mac=True)
    vt(0x96ACE8, 0, 560, 16, 0x5C52B0)
    vt(0x77F5B0, 0, 560, 16, 0x2671F0, mac=True)
    symbol(
        0x2671F0,
        "rustls::crypto::ring::tls12::GcmMessageDecrypter",
        "MessageDecrypter>::decrypt",
    )

    vt(0x96ADB0, 0, 560, 16, 0x5C5BB0, 0x5C5BA0)
    vt(0x77F6F0, 0, 560, 16, 0x267CD0, 0x267CC0, mac=True)
    for a in (0x267CD0, 0x267CC0):
        symbol(
            a,
            "rustls::crypto::ring::tls12::ChaCha20Poly1305MessageEncrypter",
            "MessageEncrypter>::",
        )
    symbol(0x267CC0, "encrypted_payload_len")
    ins(0x5C5BA0, "lea rax, [rsi + 0x10]", "ret")
    ins(0x267CC0, "lea rax, [rsi + 0x10]", "ret", mac=True)

    vt(
        0x96AE80,
        0x5CC860,
        120,
        8,
        0x5C6530,
        0x5C64F0,
        0x5C64E0,
        0x5CE020,
        0x5CE000,
        0x5C64D0,
    )
    vt(
        0x77F188,
        0x254B20,
        120,
        8,
        0x25ED00,
        0x25ECC0,
        0x25ECB0,
        0x25EF20,
        0x25EF10,
        0x25ECA0,
        mac=True,
    )
    for a, suffix in (
        (0x25ED00, "handle"),
        (0x25ECC0, "export_keying_material"),
        (0x25ECA0, "into_owned"),
    ):
        symbol(
            a,
            "rustls::client::tls12::ExpectTraffic",
            "rustls::common_state::State",
            ">::" + suffix,
        )
    for owner, pc in ((0x5C64D0, 0x5C64D3), (0x5C6530, 0x5C656D)):
        edge(owner, pc, 0x96AE80, "lea")
    for owner, pc in ((0x25ECA0, 0x25ECA7), (0x25ED00, 0x25ED41)):
        edge(owner, pc, 0x77F188, "lea", mac=True)
    ins(0x5C64D0, "mov rax, rdi", "ret")
    need(
        sum(i[2] == "call" for i in q.body(0x5C64F0).values()) == 1, "state call count"
    )
    edge(0x5C64F0, 0x5C6518, 0x60A070)
    edge(0x25ECC0, 0x25ECE7, 0x598840, mac=True)
    symbol(0x598840, "rustls::tls12::ConnectionSecrets", "export_keying_material")


def heap_case(q, a, width, *, mac=False, noop=False):
    need(
        a in ((0x264800, 0x264950) if mac else (0x5DB8D0, 0x5DBA00))
        and len(q.raw(a, mac)) < 4096,
        "heap scope",
    )
    pairs = [
        (1, 9),
        (0x80000000, 0),
        (1, 0xFFFFFFFF),
        (0xFFFFFFFF, 1),
        (0, 0),
        (1, 9),
        (1, 0),
        (0, 0x80000000),
        (2, 1),
    ]
    if width == 16:
        pairs += [(1, 0x8000000000000000), (1, 0xFFFFFFFFFFFFFFFF), (0, 0x100000000)]

    def encode(items):
        return b"".join(
            pack("<I4xQ" if width == 16 else "<II", *item) for item in items
        )

    for batch in [[], pairs[:1], pairs, pairs[::-1]]:
        probe = Probe(q, a, mac=mac)
        if noop:
            probe.u.mem_write(a, b"\xc3")
        sentinel = b"\x5a" * 16
        probe.u.mem_write(OBJ, sentinel + encode(batch) + sentinel)
        probe.u.reg_write(SI, len(batch))
        probe.run([], obj=OBJ + 16, limit=50000)
        expected = sentinel + encode(sorted(batch)) + sentinel
        need(probe.u.mem_read(OBJ, len(expected)) == expected, f"sort {a:#x}")


def sorters(q):
    edge, symbol, ins = q.edge, q.named, q.sequence
    for a, p, call, slot, b, width, field, cmp1, cmp2 in (
        (
            0x5DB8D0,
            0x60DE60,
            0x60E2E9,
            0x9BD4C8,
            0x264800,
            16,
            "usize",
            "r9, qword ptr [rdi + r10 + 8]",
            "r11d, dword ptr [rdi + r10]",
        ),
        (
            0x5DBA00,
            0x60DA70,
            0x60DE55,
            0x9BD4D0,
            0x264950,
            8,
            "u32",
            "r11d, dword ptr [rdi + r10*8 + 0x14]",
            "r9d, dword ptr [rdi + r10*8 + 0x10]",
        ),
    ):
        edge(p, call, a, "jmp", slot)
        pair = f"(u32, {field})"
        symbol(
            b,
            "core::slice::sort::unstable::heapsort::heapsort::<" + pair,
            "PartialOrd>::lt",
        )
        for fn, mac in ((a, False), (b, True)):
            ins(
                fn,
                "mov rax, rsi",
                "shr rax, 1",
                "add rax, rsi",
                "cmp " + cmp1,
                "setb bl",
                "cmp " + cmp2,
                "setb r9b" if width == 16 else "setb r11b",
                "cmove r9d, ebx" if width == 16 else "cmove r11d, ebx",
                mac=mac,
            )
            heap_case(q, fn, width, mac=mac)


def cleanup(q):
    edge, symbol, ins, pad = q.edge, q.named, q.sequence, q.pad
    pad(0x613050, 0x613144, 0x61322C)
    ins(
        0x613050,
        "lea rdi, [rbx + 0x88]",
        "call 0x614000",
        "add rbx, 0x138",
        "call 0x614000",
    )
    for pc in (0x613236, 0x613245):
        edge(0x613050, pc, 0x614000)
    pad(0x614000, 0x61401C, 0x614036)
    for op, p, use in (
        ("call", 0x61401C, 0x1A294C),
        ("jmp", 0x614030, 0x1A295C),
        ("call", 0x614040, 0x1A296B),
    ):
        edge(0x614000, p, 0x618910, op, 0x9BC780)
        edge(0x1A2930, use, 0x267BB0, op, mac=True)
    for a, mac in ((0x614000, False), (0x1A2930, True)):
        ins(
            a,
            "cmp byte ptr [rdi + 0xa9], 2",
            "ret",
            "add rdi, 0x10",
            "add rdi, 0x58",
            "add rdi, 0x58",
            mac=mac,
        )
    symbol(0x1A2930, "drop_glue::<core::option::Option<rustls::quic::Secrets>>")
    symbol(0x267BB0, "rustls::crypto::tls13::OkmBlock", "Drop>::drop")


def norm_error(q, a):
    for off in (0x52, 0x70, 0x8B, 0x9E):
        q.edge(a, a + off, 0x528070, "jmp" if off == 0x70 else "call", 0x9BA5A0)
    q.edge(a, a + 0xA7, 0x94B340)
    need(len(q.raw(a)) == 172, f"I/O cleanup {a:#x}")
    # Compare original bytes outside the exact five displacement fields.
    mask = {
        pos for off in (0x54, 0x72, 0x8D, 0xA0, 0xA8) for pos in range(off, off + 4)
    }
    raw = bytes(v for i, v in enumerate(q.raw(a)) if i not in mask)
    need(len(raw) == 152, "I/O byte comparison")
    return raw


def stdio(q):
    edge, symbol, vt, ins = q.edge, q.named, q.vtable, q.sequence
    baseline = norm_error(q, 0x672D00)
    for a, value, groups, mac, mtable, mmethods in (
        (
            0x671160,
            0x670FF0,
            [(0x66FC70, 0x9711E8, 0x971218, (0x671250, 0x670D60, 0x670F20))],
            0x2DD880,
            0x784008,
            (0x2DE960, 0x2DF070, 0x2DF180),
        ),
        (
            0x68FFA0,
            0x68FEF0,
            [(0x68FD40, 0x972FF8, 0x973028, (0x690850, 0x68FDD0, 0x68FE90))],
            0x2DD880,
            0x784008,
            (0x2DE960, 0x2DF070, 0x2DF180),
        ),
        (
            0x6C9500,
            0x6C9510,
            [
                (0x6CF870, 0x975348, 0x975378, (0x6C95C0, 0x6C9310, 0x6C94C0)),
                (0x6CF900, 0x975390, 0x975378, (0x6C96F0, 0x6C9150, 0x6C94E0)),
            ],
            0x339760,
            0x788900,
            (0x339CC0, 0x339DA0, 0x339EB0),
        ),
    ):
        need(norm_error(q, value) == baseline, "std::io::Error body")
        for owner, table, location, methods in groups:
            edge(owner, owner + 0x18, table, "lea")
            edge(methods[2], methods[2] + 6, table, "lea")
            vt(table, a, 16, 8, *methods)
            edge(owner, owner + 0x22, 0x924DA0, "call", 0x9BADC0)
            edge(owner, owner + 0x46, value)
            edge(owner, owner + 0x7B, value)
            q.location(
                owner, owner + 0x5A, "library/std/src/io/mod.rs", 630, 17, at=location
            )
        ins(
            a, "mov rdi, qword ptr [rdi + 8]", "test rdi, rdi", f"jne {value:#x}", "ret"
        )
        edge(a, a + 7, value, "jne")
        symbol(mac, "drop_glue::<std::io::default_write_fmt::Adapter")
        vt(mtable, mac, 16, 8, *mmethods, mac=True)
        symbol(mmethods[0], "std::io::default_write_fmt::Adapter", "Write>::write_str")
        if a == 0x6C9500:
            vt(0x788948, mac, 16, 8, 0x339D30, 0x339ED0, 0x339FE0, mac=True)
            for s in ("Stderr", "tiny_http"):
                symbol(mac, "drop_glue::<std::io::default_write_fmt::Adapter", s)

    edge(0x672AF0, 0x672AF6, 0x672B20)
    edge(0x672AF0, 0x672AFE, 0x672DB0)
    edge(0x672AF0, 0x672B03, 0x905C80, "call", 0x9BB2E8)
    edge(0x672B20, 0x672B34, 0x214F1C, "lea")
    q.location(0x672B20, 0x672C0A, "library/std/src/io/mod.rs", 1863, 36, at=0x9714E8)
    ins(0x672AF0, "call 0x672b20", "mov rdi, rax", "call 0x672db0")
    ins(0x672DB0, "test rdi, rdi", "jne 0x672d00", "ret")
    edge(0x672DB0, 0x672DB3, 0x672D00, "jne")
    edge(0x594090, 0x594098, 0x5FFB17, "lea", mac=True)
    msg = b"fatal runtime error: thread local panicked on drop, aborting\n"
    need(
        q.read(0x214F1C, len(msg)) == msg == q.mac.data[0x5FFB17 : 0x5FFB17 + len(msg)],
        "dtor message",
    )
    symbol(0x594090, "std::sys::thread_local::abort_on_dtor_unwind::DtorUnwindGuard")
    for p, target, label in (
        (0x5940A8, 0x110E30, "Stderr as std::io::Write>::write_fmt"),
        (0x5940B0, 0xC74B0, "Option<core::io::error::Error>"),
        (0x5940B5, 0x5B0D10, "std::process::abort"),
    ):
        edge(0x594090, p, target, mac=True)
        symbol(target, label)


def misc(q):
    need(
        all(q.examples[x] == expected for x, expected in EXAMPLES.items()),
        "general/tiny examples",
    )
    need(EXAMPLES.keys() == AUXILIARY.keys(), "general/tiny witness coverage")
    for x, expected in AUXILIARY.items():
        q.witnesses(x, expected)
    q.reject("witness", lambda: q.witnesses(0x5C52B0, AUXILIARY[0x5C5BA0]))
    for check in (http, dependency, sorters, cleanup, stdio):
        check(q)
    q.reject("edge", lambda: q.edge(0x60DE60, 0x60E2E9, 0x5DBA00, "jmp", 0x9BD4C8))
    q.reject("vtable relocation", lambda: q.vtable(0x972760, 0x595640, 32, 8, 0x686270))
    q.reject(
        "vtable",
        lambda: q.vtable(0x77F188, 0x254B20, 120, 8, 0x25ED00, 0x25ECA0, mac=True),
    )
    q.reject(
        "Location",
        lambda: q.location(0x5C4A60, 0x5C4BBF, "tls12.rs", 193, 79, at=0x96ACD0),
    )
    q.reject("symbol", lambda: q.named(0x264800, "heapsort::<(u32, u32)"))
    q.reject("LSDA", lambda: q.pad(0x614000, 0x61401C, 0x61404E))
    q.reject("sort", lambda: heap_case(q, 0x5DB8D0, 16, noop=True))
    print(
        "16 general/tiny bodies. 8 isolated heapsort cases per image with output and guard checks."
    )
    return EXAMPLES

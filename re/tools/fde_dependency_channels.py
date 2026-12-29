"""Named HTTP, async, and signing-object contexts. Probe only lifecycle code."""

from acceptance import need
from unicorn.x86_const import UC_X86_REG_RSI as SI, UC_X86_REG_RDX as DX
from fde_dependency_x64 import COPY, DETAIL, OBJ, STACK, Probe, direct, slot


# Linux address -> (Linux parent and use, named Mac parent, parent and child markers).
# A use is a direct transfer unless it installs a table listed below.
PARENTS = {
    0x529060: (
        0x52AA00,
        0x52AB15,
        0x1D6B70,
        "hyper::body::incoming::Sender",
        "futures_channel::oneshot::Sender<http::header::map::HeaderMap",
    ),
    0x529740: (
        0x529BC0,
        0x529D0E,
        0x1D7200,
        "reqwest::async_impl::request::Request",
        "tokio::sync::oneshot::Sender<core::result::Result<reqwest::async_impl::response::Response",
    ),
    0x52A060: (
        0x529A80,
        0x529B9A,
        0x1D5EA0,
        "hyper::client::dispatch::Receiver",
        "tokio::sync::mpsc::unbounded::UnboundedReceiver<hyper::client::dispatch::Envelope",
    ),
    0x52A480: (
        0x529A80,
        0x529BA2,
        0x1D5EA0,
        "hyper::client::dispatch::Receiver",
        "want::Taker",
    ),
    0x5307C0: (
        0x5317D0,
        0x531923,
        0x2DA870,
        "hyper::body::incoming::Incoming",
        "futures_channel::mpsc::Receiver<core::result::Result<bytes::bytes::Bytes",
    ),
    0x531160: (
        0x530C10,
        0x530D04,
        0x1DE700,
        "hyper::client::dispatch::Callback",
        "hyper::client::dispatch::TrySendError",
    ),
    0x5317D0: (
        0x5324C0,
        0x5324FD,
        0x1DD3E0,
        "http::response::Response<hyper::body::incoming::Incoming>",
        "hyper::body::incoming::Incoming",
    ),
    0x53BD00: (
        0x53B7F0,
        0x53BA0D,
        0x1E0A10,
        "hyper::proto::h1::conn::State",
        "hyper::upgrade::Pending",
    ),
    0x5492A0: (
        0x5456E0,
        0x5457A5,
        0x1EB8D0,
        "::call",
        "HttpConnector<reqwest::dns::resolve::DynResolver>",
    ),
    0x550190: (
        0x54F970,
        0x54F9E2,
        0x20EE10,
        "hyper_util::client::legacy::client::PoolTx",
        "tokio::sync::mpsc::unbounded::UnboundedSender<hyper::client::dispatch::Envelope",
    ),
    0x550540: (
        0x54E050,
        0x54E0C4,
        0x1B56B0,
        "::new::<hyper_util::common::exec::Exec",
        "hyper_util::common::exec::Exec",
    ),
    0x550570: (
        0x54E050,
        0x54E126,
        0x1B56B0,
        "::new::<hyper_util::common::exec::Exec",
        "hyper_util::common::timer::Timer",
    ),
    0x555360: (
        0x555D00,
        0x555D89,
        0x1D1130,
        "::insert::<hyper::upgrade::OnUpgrade>",
        "hyper::upgrade::OnUpgrade",
    ),
    0x55B760: (
        0x55DE70,
        0x56003D,
        0x1F1630,
        "reqwest::async_impl::client::ClientBuilder",
        "hyper_util::client::legacy::client::Builder",
    ),
    0x55B8B0: (
        0x55DE70,
        0x55E20F,
        0x1F1630,
        "reqwest::async_impl::client::ClientBuilder",
        "reqwest::dns::resolve::DnsResolverWithOverrides",
    ),
    0x55C070: (
        0x55DE70,
        0x56008F,
        0x1F1630,
        "reqwest::async_impl::client::ClientBuilder",
        "alloc::sync::ArcInner<reqwest::dns::resolve::DnsResolverWithOverrides",
    ),
    0x572220: (
        0x574D30,
        0x574E4F,
        0x1DC9E0,
        "hyper::body::incoming::Sender",
        "futures_channel::oneshot::Sender<http::header::map::HeaderMap",
    ),
    0x5739D0: (
        0x5731B0,
        0x573222,
        0x20EE10,
        "hyper_util::client::legacy::client::PoolTx",
        "tokio::sync::mpsc::unbounded::UnboundedSender<hyper::client::dispatch::Envelope",
    ),
    0x573AE0: (
        0x573260,
        0x573354,
        0x1DE700,
        "hyper::client::dispatch::Callback",
        "hyper::client::dispatch::TrySendError",
    ),
    0x574B00: (
        0x574BF0,
        0x574C54,
        0x202170,
        "tokio::runtime::context::runtime::EnterRuntimeGuard",
        "tokio::runtime::context::current::SetCurrentGuard",
    ),
    0x57B770: (
        0x5805D0,
        0x580B23,
        0x203630,
        "reqwest::blocking::wait::timeout",
        "tokio::sync::oneshot::Receiver<core::result::Result<(), reqwest::error::Error",
    ),
    0x57D630: (
        0x57D540,
        0x57D618,
        0x2021E0,
        "tokio::runtime::blocking::pool::BlockingPool",
        "tokio::runtime::blocking::shutdown::Receiver",
    ),
    0x587B50: (
        0x58A330,
        0x58A483,
        0x2DA870,
        "hyper::body::incoming::Incoming",
        "futures_channel::mpsc::Receiver<core::result::Result<bytes::bytes::Bytes",
    ),
    0x588750: (
        0x588FF0,
        0x589168,
        0x197A30,
        "Checkout",
        "futures_channel::oneshot::Receiver<hyper_util::client::legacy::client::PoolClient",
    ),
    0x589640: (
        0x58AE00,
        0x58AE72,
        0x20EE10,
        "hyper_util::client::legacy::client::PoolTx",
        "tokio::sync::mpsc::unbounded::UnboundedSender<hyper::client::dispatch::Envelope",
    ),
    0x5896C0: (
        0x583490,
        0x586EA4,
        0x19A490,
        "::send_request::{closure#0}",
        "hyper::client::dispatch::TrySendError",
    ),
}
# Linux and Mac vtables, sizes and methods following drop, size and alignment.
TABLES = {
    0x5492A0: (
        0x963EE8,
        0x778968,
        0xCE8,
        [(0x5457C0, 0x1E88C0, "::call::{closure#0}")],
    ),
    0x550540: (0x964BA8, 0x776D90, 16, [(0x599500, 0x1E4A80, "::execute")]),
    0x550570: (
        0x964BC8,
        0x776DB0,
        16,
        [
            (0x66A4B0, 0x2DFD80, "::sleep"),
            (0x66A490, 0x2DFD50, "::sleep_until"),
            (0x5988C0, 0x1BCF90, "::reset"),
        ],
    ),
    0x555360: (
        0x9651E8,
        0x777D80,
        8,
        [
            (0x5542B0, 0x1D2BA0, "::type_id"),
            (0x528D50, 0x1DAB60, "::clone_box"),
            (0x554BC0, 0x1D2C50, "::as_any"),
            (0x554BB0, 0x1D2C40, "::as_any_mut"),
        ],
    ),
    0x55B8B0: (0x9658E8, 0x778C78, 24, [(0x559B10, 0x1A62C0, "::resolve")]),
}
# Every non-runtime named external call/jump in these bodies, in order of first appearance.
# An ELF target may have multiple aliases. These pairs belong to call contexts.
CALLEES = {
    0x67FFC0: (0x2F45E0,),
    0x697380: (0x301940,),
    0x598790: (0x1E3B20,),
    0x52F720: (0x1DBB30,),
    0x5984E0: (0x1E3C80,),
    0x687230: (0x2F6080,),
    0x597C00: (0x1E41E0,),
    0x5516E0: (0x2E0090, 0x1BC750),
    0x67FE60: (0x2F4490,),
    0x598250: (0x1E39B0,),
    0x681160: (0x2F5E70,),
    0x6711D0: (0x2DFCE0,),
    0x5307C0: (0x1DD000,),
    0x532720: (0x1DD110,),
    0x680370: (0x2F46B0,),
    0x5AC730: (0x215BD0,),
    0x5978B0: (0x1E3540,),
    0x5496F0: (0x1E73B0,),
    0x548DB0: (0x1E6970,),
    0x548830: (0x1E6C50,),
    0x548A50: (0x1E6910,),
    0x575F30: (0x1CD0F0,),
    0x699940: (0x2FAE10,),
    0x680230: (0x2F4750,),
    0x598300: (0x1E3FB0,),
    0x68A810: (0x30A770,),
    0x695D80: (0x304120,),
    0x52A6F0: (0x1D6840,),
    0x598120: (0x1E3BC0,),
    0x6962A0: (0x303AB0,),
    0x598610: (0x1E3850,),
    0x529F10: (0x1D4E20,),
}

# Linux endpoint -> (Linux slow, Darwin slow, role, state offset, Darwin type markers).
# FS/FR and TS/TR are futures and Tokio senders/receivers. US/UR are unbounded,
# M is a bounded MPSC receiver, W is a want taker and V is a table-head adapter.
ENDPOINTS = {
    0x58AC10: (
        0x67FFC0,
        0x2F45E0,
        "FR",
        0x0,
        "futures_channel::oneshot::Receiver",
        "HeaderMap",
    ),
    0x593170: (
        0x67FFC0,
        0x2F45E0,
        "FS",
        0x0,
        "Option<futures_channel::oneshot::Sender",
        "HeaderMap",
    ),
    0x593260: (
        0x598120,
        0x1E3BC0,
        "TS",
        0x40,
        "tokio::sync::oneshot::Sender",
        "Result<(),",
        "reqwest::error",
    ),
    0x5932D0: (
        0x598120,
        0x1E3BC0,
        "TR",
        0x40,
        "tokio::sync::oneshot::Receiver",
        "Result<(),",
        "reqwest::error",
    ),
    0x5935C0: (
        0x67FE60,
        0x1E36E0,
        "M",
        0x0,
        "StreamBody",
        "futures_channel::mpsc::Receiver",
        "reqwest::blocking::body::Abort",
    ),
    0x593F70: (
        0x5986D0,
        0x1E3A60,
        "TS",
        0xC0,
        "Option<tokio::sync::oneshot::Sender",
        "Incoming",
        "hyper::error::Error",
    ),
    0x594BF0: (
        0x5984E0,
        0x1E3C80,
        "US",
        0x1C8,
        "UnboundedSender",
        "hyper::client::dispatch::Envelope",
    ),
    0x594C60: (
        0x5984E0,
        0x1E3C80,
        "UR",
        0x0,
        "UnboundedReceiver",
        "hyper::client::dispatch::Envelope",
    ),
    0x594D20: (
        0x597940,
        0x1E3E10,
        "UR",
        0x0,
        "UnboundedReceiver",
        "reqwest::async_impl::request::Request",
    ),
    0x594D70: (
        0x598250,
        0x1E39B0,
        "TS",
        0x30,
        "tokio::sync::oneshot::Sender",
        "TrySendError",
    ),
    0x594DE0: (
        0x598250,
        0x1E39B0,
        "TR",
        0x30,
        "tokio::sync::oneshot::Receiver",
        "TrySendError",
    ),
    0x594EB0: (
        0x597940,
        0x1E3E10,
        "US",
        0x1C8,
        "Option<tokio::sync::mpsc::unbounded::UnboundedSender",
        "reqwest::async_impl::request::Request",
    ),
    0x594F20: (
        0x598250,
        0x1E39B0,
        "TS",
        0x30,
        "Option<tokio::sync::oneshot::Sender",
        "TrySendError",
    ),
    0x595020: (0x597C00, 0x1E41E0, "W", 0x10, "want::Taker"),
    0x5952A0: (0x680370, 0x2F46B0, "TS", 0x30, "hyper::upgrade::Pending"),
    0x596A70: (0x680370, 0x2F46B0, "TS", 0x30, "Option<hyper::upgrade::Pending"),
    0x5FB540: (0x60B660, 0x23FA70, "V", 0x0, "rustls::crypto::ring::sign::RsaSigner"),
    0x5FB550: (0x60BA50, 0x2400C0, "V", 0x0, "rustls::crypto::ring::sign::EcdsaSigner"),
    0x5FB560: (
        0x60BB40,
        0x240090,
        "V",
        0x0,
        "rustls::crypto::ring::sign::Ed25519Signer",
    ),
    0x5FB570: (
        0x60B660,
        0x23FA70,
        "V",
        0x0,
        "rustls::crypto::ring::sign::RsaSigningKey",
    ),
    0x60AE60: (
        0x60B8C0,
        0x23FEA0,
        "V",
        0x0,
        "rustls::client::handy::AlwaysResolvesClientCert",
    ),
    0x60B090: (
        0x60B5D0,
        0x23F740,
        "V",
        0x0,
        "Arc<dyn",
        "rustls::crypto::signer::SigningKey",
    ),
    0x67E4E0: (
        0x680370,
        0x2F46B0,
        "TS",
        0x30,
        "tokio::sync::oneshot::Sender",
        "hyper::upgrade::Upgraded",
    ),
    0x681000: (
        0x67FFC0,
        0x2F45E0,
        "FS",
        0x0,
        "futures_channel::oneshot::Sender",
        "HeaderMap",
    ),
    0x6833A0: (
        0x680370,
        0x2F46B0,
        "TR",
        0x30,
        "ArcInner",
        "Mutex<tokio::sync::oneshot::Receiver",
        "hyper::upgrade::Upgraded",
    ),
    0x683490: (0x680370, 0x2F46B0, "TS", 0x30, "hyper::upgrade::Pending"),
}
USES = {
    0x58AC10: (0x58A330, 0x58A48F, 0x2DA870, "hyper::body::incoming::Incoming"),
    0x593170: (0x596CC0, 0x596DDF, 0x1DC9E0, "hyper::body::incoming::Sender"),
    0x593260: (
        0x5995A0,
        0x599A12,
        0x1E2E00,
        "reqwest::blocking::client::ClientBuilder",
    ),
    0x5932D0: (
        0x5995A0,
        0x599A03,
        0x1E2E00,
        "reqwest::blocking::client::ClientBuilder",
    ),
    0x5935C0: (0x595B90, 0x595CE3, 0x20B010, "reqwest::blocking::request::Request"),
    0x593F70: (0x593B40, 0x593C3B, 0x1DE700, "hyper::client::dispatch::Callback"),
    0x594BF0: (0x5769D0, 0x5775B3, 0x1CA690, "hyper::client::dispatch::Sender"),
    0x594C60: (0x5769D0, 0x5775A9, 0x1CA890, "hyper::client::dispatch::Receiver"),
    0x594D20: (0x5995A0, 0x599A55, 0x200590, "reqwest::blocking::client::ClientHandle"),
    0x594D70: (0x59A940, 0x59AA27, 0x1E5360, "hyper::client::dispatch::Callback"),
    0x594DE0: (0x598950, 0x598E23, 0x1E0E20, "hyper::client::dispatch::Sender"),
    0x594EB0: (
        0x596560,
        0x5965F7,
        0x1E0820,
        "reqwest::blocking::client::InnerClientHandle",
    ),
    0x594F20: (0x593B40, 0x593C34, 0x1DE700, "hyper::client::dispatch::Callback"),
    0x595020: (0x593CC0, 0x593DEF, 0x1DE8A0, "hyper::client::dispatch::Receiver"),
    0x5952A0: (0x592CB0, 0x592E60, 0x1D8C40, "http1::upgrades::UpgradeableConnection"),
    0x596A70: (0x595950, 0x595B6D, 0x1E0A10, "hyper::proto::h1::conn::State"),
    0x67E4E0: (0x67F0D0, 0x67F2F5, 0x2F2CB0, "tokio::sync::oneshot::Sender"),
    0x681000: (0x680640, 0x6806A4, 0x2F42D0, "futures_channel::oneshot::Sender"),
    0x6833A0: (0x683690, 0x6837A8, 0x2EE110, "hyper::upgrade::pending"),
    0x683490: (0x683690, 0x6837B2, 0x2EE110, "hyper::upgrade::pending"),
}
SIGNING_TABLES = {
    0x5FB540: [(0x5FDC80, 0x5FDE02, 0x96CDA0, 32, 0x5FCFA0, 0x5FCFAA, "RsaSigner")],
    0x5FB550: [
        (0x5FC3D0, 0x5FC520, 0x96CC30, 16, 0x5FD220, 0x5FD228, "EcdsaSigningKey"),
        (0x5FDEE0, 0x5FDF89, 0x96CF28, 16, 0x5FD0F0, 0x5FD0FA, "EcdsaSigner"),
    ],
    0x5FB560: [
        (0x5FAAF0, 0x5FAB99, 0x96CB40, 16, 0x5FD150, 0x5FD15A, "Ed25519Signer"),
        (0x5FC5B0, 0x5FC6FE, 0x96CC68, 16, 0x5FD600, 0x5FD608, "Ed25519SigningKey"),
    ],
    0x5FB570: [(0x5FC9E0, 0x5FCA51, 0x96CD08, 8, 0x5FD1B0, 0x5FD1B5, "RsaSigningKey")],
    0x60AE60: [
        (
            0x60C6E0,
            0x60C7F0,
            0x96D3C8,
            8,
            0x60D0E0,
            0x60D0E8,
            "AlwaysResolvesClientCert",
        )
    ],
    # Here the name is on the outer Debug formatter which takes this vtable.
    0x60B090: [(0x60AAD0, 0x60AB0E, 0x96D460, 16, 0x60C330, 0x60AB23, "CertifiedKey")],
}
# Allocation layouts of slow branches. Dynamic object layout is computed at runtime.
SIZE = {
    0x67FFC0: 176,
    0x598120: 72,
    0x67FE60: 96,
    0x5986D0: 200,
    0x5984E0: 512,
    0x597940: 512,
    0x598250: 320,
    0x597C00: 48,
    0x680370: 112,
    0x60B660: 256,
    0x60BA50: 256,
    0x60BB40: 112,
    0x60B8C0: 80,
}


def projection(data, a):
    return [
        (i.mnemonic, i.disp)
        for i in DETAIL.disasm(data, a)
        if i.mnemonic.startswith("lock ")
        or (
            i.mnemonic in ("xchg", "call")
            and "[" in i.op_str
            and "rip " not in i.op_str
        )
    ]


def compare(q):
    observed = set()
    for a, (_, _, _, _, child) in PARENTS.items():
        m, _ = q.examples[a]
        if a in (0x529060, 0x531160, 0x53BD00, 0x572220, 0x573AE0, 0x588750):
            q.named(m, "core::ptr::drop_glue::<core::option::Option<", child)
        else:
            q.named(m, "core::ptr::drop_glue::<", child)
        need(
            q.pins[a] == [next(i[0] for i in q.body(a).values() if i[2] == "lock dec")],
            f"first DEC {a:#x}",
        )
        linux = projection(q.raw(a), a)
        darwin = projection(q.raw(m, True), m)
        if a in (0x550190, 0x5739D0, 0x589640):
            need(
                linux.pop(0) == ("lock dec", 0x1C8)
                and darwin.pop(0) == ("lock dec", 0x1D0),
                "TX layout",
            )
        need(
            linux == darwin and ("lock dec", 0) in linux,
            f"atomic and callback displacements {a:#x}",
        )
        calls = {}
        for i in q.body(a).values():
            dest = q.target(i)
            if (
                dest
                and not a <= dest < q.fdes[a][1]
                and dest not in (0x9254AB, 0x94B340)
            ):
                calls[dest] = None
        other = dict.fromkeys(
            direct(i)
            for i in q.body(m, True).values()
            if i[2] in ("call", "jmp")
            and direct(i) in q.names
            and direct(i) != 0x5B1CAD
        )
        need(
            len(calls) == len(other)
            and all(y in CALLEES[x] for x, y in zip(calls, other)),
            f"callees {a:#x}",
        )
        need(
            any(name.endswith("::drop_slow") for y in other for name in q.names[y]),
            f"Arc {m:#x}",
        )
        need(
            not any("graphwarrust::" in name for y in other for name in q.names[y]),
            "Mac project alias",
        )
        observed.update(zip(calls, other))
    need(
        observed == {(x, y) for x, ys in CALLEES.items() for y in ys},
        "contextual calls",
    )
    for a, b in (
        (0x529060, 0x572220),
        (0x5307C0, 0x587B50),
        (0x531160, 0x573AE0),
        (0x550190, 0x589640),
        (0x550540, 0x550570),
        (0x529060, 0x593170),
        (0x531160, 0x594F20),
        (0x53BD00, 0x596A70),
    ):
        need(q.normalized(a) == q.normalized(b), f"normalized pair {a:#x}")
    need(
        q.normalized(0x5952A0) == q.normalized(0x67E4E0) == q.normalized(0x683490),
        "upgrade senders",
    )
    q.named(0x1E39B0, "TrySendError")
    q.named(0x197360, "oneshot::Receiver", "TrySendError")
    q.named(0x1DC5C0, "oneshot::Sender", "TrySendError")
    q.named(0x1EB8D0, "HttpConnector", ">::call")
    q.named(0x1B56B0, "legacy::pool::Pool", "exec::Exec", "timer::Timer")
    q.named(0x1BCCC0, "mpsc::Receiver", "Drop>::drop")
    for x, label in (
        (0x1F1630, ">::build"),
        (0x1E2E00, ">::build"),
        (0x2F42D0, ">::send"),
        (0x2F2CB0, ">::send"),
        (0x200590, ">::new::{closure"),
    ):
        q.named(x, label)
    q.sequence(
        0x5739D0,
        "mov r15, qword ptr [rdi]",
        "lock dec qword ptr [r15 + 0x1c8]",
        "call 0x575f30",
        "lock dec qword ptr [r15]",
    )
    for x in (0x550190, 0x589640):
        q.sequence(
            x, "call 0x575f30", "mov rax, qword ptr [rbx]", "lock dec qword ptr [rax]"
        )
    q.named(0x1DC640, "hyper::error::Error")
    q.edge(0x1DE700, 0x1DE807, 0x1DC640, mac=True)
    q.sequence(0x5317D0, "lea rdi, [rbx + 0x18]", "call 0x5307c0")
    q.sequence(0x529740, "and eax, 5", "cmp eax, 1", "call qword ptr [rax + 0x10]")


def references(q):
    need(ENDPOINTS.keys() == USES.keys() | SIGNING_TABLES.keys(), "endpoints")
    for a, (f, pc, g, label, *_) in (PARENTS | USES).items():
        m, use = q.examples[a]
        q.named(g, label)
        if a in TABLES and a != 0x5492A0:
            q.edge(f, pc, TABLES[a][0], "lea")
            q.edge(g, use, TABLES[a][1], "lea", mac=True)
        else:
            q.edge(f, pc, a, "jmp" if a == 0x5317D0 else "call")
            i = q.body(g, True)[use]
            need(i[2] in ("call", "jmp") and direct(i) == m, f"Mac parent {g:#x}")
    for a, (v, w, size, methods) in TABLES.items():
        q.vtable(v, a, size, 8, *(x for x, _, _ in methods))
        q.vtable(w, q.examples[a][0], size, 8, *(y for _, y, _ in methods), mac=True)
        for x, y, suffix in methods:
            need(
                x in q.fdes and any(n.endswith(suffix) for n in q.names[y]),
                f"table method {x:#x}",
            )
    q.vtable(0x965168, 0x555360, 8, 8, 0x5542B0)
    q.vtable(0x777E58, 0x1D1930, 8, 8, 0x1D2BA0, mac=True)
    for x, y in ((0x554BC0, 0x1D2C50), (0x554BB0, 0x1D2C40)):
        for f, dest, mac in ((x, 0x965168, False), (y, 0x777E58, True)):
            need(
                any(slot(i) == dest for i in q.body(f, mac).values()), f"as_any {f:#x}"
            )
    for a, tables in SIGNING_TABLES.items():
        for f, pc, v, size, fmt, lea, label in tables:
            q.edge(f, pc, v, "lea")
            q.vtable(v, a, size, 8, fmt)
            if a == 0x60B090:
                fmt = f
                for use, text in (
                    (0x60AB15, "key"),
                    (0x60AB07, "ocsp"),
                    (0x60AB2A, "cert"),
                ):
                    need(
                        q.read(slot(q.body(f)[use]), len(text)) == text.encode(),
                        "Debug field",
                    )
            need(
                q.read(slot(q.body(fmt)[lea]), len(label)) == label.encode(),
                f"Debug label {v:#x}",
            )
    for loc in (
        (0x561DF0, 0x5626C1, "reqwest-0.12.5/src/async_impl/client.rs", 2658, 29),
        (0x5516E0, 0x551A5F, "futures-channel-0.3.30/src/mpsc/mod.rs", 984, 29),
        (0x5769D0, 0x57741B, "hyper-1.4.1/src/client/conn/http1.rs", 524, 9),
        (0x598950, 0x598D53, "hyper-1.4.1/src/client/dispatch.rs", 115, 45),
        (0x687230, 0x687260, "want-0.3.1/src/lib.rs", 164, 18),
        (0x592CB0, 0x592E0A, "hyper-1.4.1/src/client/conn/http1.rs", 598, 60),
        (0x5FDC80, 0x5FDD8A, "rustls-0.23.12/src/crypto/ring/sign.rs", 161, 18),
        (0x67F0D0, 0x67F23C, "tokio-1.39.2/src/sync/oneshot.rs", 596, 39),
        (0x680640, 0x680788, "futures-channel-0.3.30/src/oneshot.rs", 130, 13),
    ):
        q.location(*loc)
    need(q.target(q.body(0x561DF0)[0x563FF3]) == 0x58A330, "reqwest parent")


def endpoints(q):
    for a, (slow, ms, kind, offset, *markers) in ENDPOINTS.items():
        m = q.examples[a][0]
        q.named(m, "core::ptr::drop_glue::<", *markers)
        q.named(ms, "<alloc::sync::Arc<", ">::drop_slow")
        body = q.body(a).values()
        tail = next((i[0] for i in body if i[2] == "jmp" and q.target(i) == slow), None)
        labels = [v[5] for v in SIGNING_TABLES.get(a, [])]
        need(tail and q.pins[a] == labels + [tail, slow], f"slow tail {a:#x}")
        if kind != "V":
            need(
                any(i[2] == "call" and q.target(i) == slow for i in body)
                and any(q.target(i) == 0x94B340 for i in body),
                f"unwind {a:#x}",
            )
        ins = list(q.body(slow).values())
        release = [j for j, i in enumerate(ins) if q.target(i) == 0x528070]
        need(
            release and any(i[2] == "lock dec" and " + 8]" in i[3] for i in ins),
            f"weak {slow:#x}",
        )
        if slow in SIZE:
            size = SIZE[slow]
            args = {f"esi, {size:#x}", "edx, 0x80" if size == 512 else "edx, 8"}
            need(
                any(
                    args <= {i[3] for i in ins[max(0, j - 16) : j] if i[2] == "mov"}
                    for j in release
                ),
                f"layout {slow:#x}",
            )
        mac = q.body(m, True).values()
        calls = [direct(i) for i in mac if i[2] in ("call", "jmp")]
        need(ms in calls and any(i[2] == "lock dec" for i in mac), f"Mac slow {m:#x}")
        if kind in ("TS", "TR"):
            op = "lea" if kind == "TS" else "lock cmpxchg"
            need(
                any(i[2] == op and f"+ {offset:#x}]" in i[3] for i in mac), "Mac state"
            )
            if kind == "TS":
                need(0x301940 in calls, "set_complete")
                q.named(0x301940, "oneshot::State>::set_complete")
        if kind in ("FR", "FS"):
            order = [i[3] for i in mac if i[2] == "call" and "ptr [r" in i[3]]
            need(
                order[:2]
                == ["qword ptr [rax + 8]", "qword ptr [rax + 0x18]"][
                    :: 1 if kind == "FS" else -1
                ],
                f"Mac waker order {m:#x}",
            )
        if kind == "US":
            need(
                any(i[2] == "lock dec" and "+ 0x1d0]" in i[3] for i in mac)
                and calls[:2] == [0x1CD0F0, 0x2FAE10],
                "Mac senders",
            )
        if kind in ("UR", "M"):
            need(
                {0x594C60: 0x1DBB30, 0x594D20: 0x1DBC00, 0x5935C0: 0x1BCCC0}[a]
                in calls,
                "Mac receiver",
            )
        if kind == "W":
            need(any(i[2] == "xchg" and "+ 0x10]" in i[3] for i in mac), "Mac want")
    q.named(0x23FEA0, "CertifiedKey")
    need(len(q.names[0x23F740]) > 1, "shared signing-key slow path")


# Offsets and roles below describe synthetic inputs, not Rust source layouts.
MODELS = {
    **{a: (slow, kind, off) for a, (slow, _, kind, off, *_) in ENDPOINTS.items()},
    **dict.fromkeys((0x529060, 0x572220), (0x67FFC0, "FS", 0)),
    0x588750: (0x598610, "FR", 0),
    0x529740: (0x598790, "TS", 48),
    **dict.fromkeys((0x531160, 0x573AE0), (0x598250, "TS", 48)),
    0x53BD00: (0x680370, "TS", 48),
    0x57B770: (0x598120, "TR", 64),
    0x57D630: (0x6962A0, "TR", 48),
    0x5896C0: (0x598250, "TR", 48),
    0x52A480: (0x597C00, "W", 16),
    **dict.fromkeys((0x5307C0, 0x587B50), (0x67FE60, "M", 0)),
    0x52A060: (0x5984E0, "UR", 0),
    **dict.fromkeys((0x550190, 0x5739D0, 0x589640), (0x5984E0, "US", 456)),
    0x550540: (0x5978B0, "V", 0),
    0x550570: (0x5978B0, "V", 0),
    0x555360: (0x680230, "V", 0),
    0x574B00: (0x695D80, "guard", 0),
    0x55B760: (0x5978B0, "pair", 0x58),
    0x55B8B0: (0x598300, "pair", 0),
    0x55C070: (0x598300, "pair", 16),
    0x5317D0: (0x67FFC0, "body", 0),
    0x5492A0: (0x5AC730, "connector", 0),
}
TAGGED = {0x531160, 0x573AE0, 0x53BD00, 0x593F70, 0x594F20, 0x596A70}
A, B, C = OBJ + 0x2000, OBJ + 0x4000, OBJ + 0x6000


def trial(q, a, count, mode, mutate=False):
    slow, kind, offset = MODELS[a]
    vm = Probe(q, a, 0x697380, 0x687230)
    put = vm.put
    if mutate:
        pc = next(i[0] for i in q.body(a).values() if i[2] == "lock dec")
        modrm = pc + q.read(pc, 4).index(0xFF) + 1
        need(vm.get(modrm, 1) & 0x38 == 8, "DEC encoding")
        put(modrm, vm.get(modrm, 1) ^ 8, 1)
    calls, after = [], {}
    wake = mode == "wake"
    field = 8 if a in TAGGED else 24 if a == 0x6833A0 else 0

    def arc(off, ptr, target):
        put(OBJ + off, ptr)
        put(ptr, count)
        put(ptr + 8, 1)
        after[ptr] = count - 1
        after[ptr + 8] = 1
        if count == 1:
            calls.append((target, OBJ + off))

    def callback(ptr, off, method, clear=False):
        if not wake:
            return
        table = OBJ + 0x8000 + off * 32
        token = OBJ + 0xC000 + off
        put(table + method, 0xA00200 + method)
        put(ptr + off, table)
        put(ptr + off + 8, token)
        if clear:
            after[ptr + off] = 0
        calls.append((0xA00200 + method, token))

    def futures(ptr, base, sender):
        callback(ptr, base, 8 if sender else 24, True)
        callback(ptr, base + 24, 24 if sender else 8, True)
        after[ptr + base + 48] = 1
        for relative in (0, 16, 24, 40):
            after[ptr + base + relative] = 0

    if a in TAGGED:
        put(OBJ, int(mode != "zero"))
    if kind in ("UR", "M", "guard"):
        target = {0x594D20: 0x52F800, 0x574B00: 0x68A810}.get(
            a, 0x5516E0 if kind == "M" else 0x52F720
        )
        calls.append((target, OBJ))
    if mode in ("empty", "zero"):
        if mode == "zero":
            put(OBJ + field, A)
            put(A, count)
            after[A] = count
    elif kind == "body":
        calls.append((0x681160, OBJ))
        arc(0, A, 0x6711D0)
        calls.append((0x5516E0, OBJ + 24))
        arc(24, B, 0x67FE60)
        futures(C, 120, False)
        arc(8, C, slow)
    elif kind == "pair":
        arc(offset, A, 0x5978B0)
        if mode != "optional":
            arc(offset + 16, B, slow)
    elif kind == "connector":
        outer, inner = (0, 0) if mode == "plain" else map(int, mode.split("/"))
        put(OBJ + 0xCE0, outer)
        put(OBJ + 0x132, inner)
        if outer == 3:
            if inner in (3, 4):
                calls.append(
                    (0x548DB0, OBJ + 0x158) if inner == 3 else (0x548830, OBJ + 0x138)
                )
                calls.append((0x5496F0, OBJ + 0xD0))
            elif inner == 0:
                calls.append((0x5496F0, OBJ + 0x70))
        if outer in (0, 3):
            arc(0x58, A, slow)
            arc(0x60, B, 0x5978B0)
        if not outer:
            calls.append((0x5496F0, OBJ))
    else:
        if kind in ("FS", "FR"):
            futures(A, 72 if a == 0x588750 else 120, kind == "FS")
            if mode == "busy":
                # If the second slot was busy, the sender reaches a different DEC.
                put(A + 160, 1)
                after[A + 160] = 1
        elif kind in ("TS", "TR"):
            sender = kind == "TS"
            old = 2 if mode == "payload" else (1 if sender else 8) if wake else 0
            put(A + offset, old)
            after[A + offset] = old | (2 if sender else 4)
            callback(A, offset - (16 if sender else 32), 16)
            if mode == "payload":
                payload(vm, a, calls, after)
        elif kind == "W":
            put(A + offset, 2 if wake else 0)
            after[A + offset] = 3
            callback(A, 24, 8, True)
        elif kind == "US":
            senders = 1 if wake else 2
            put(A + offset, senders)
            after[A + offset] = senders - 1
            if senders == 1:
                calls.extend(((0x575F30, A + 128), (0x699940, A + 256)))
        arc(field, A, slow)
    vm.run(calls)
    need(all(vm.get(p) == n for p, n in after.items()), f"state {a:#x} {mode}")


def payload(vm, a, calls, after):
    if a == 0x57B770:
        vm.put(A + 16, 1)
        vm.put(A + 24, B)
        after[A + 16] = 0
        calls.append((0x52A6F0, B))
    elif a == 0x57D630:
        vm.put(A + 56, 1)
        after[A + 56] = 0
    elif a == 0x5896C0:
        vm.put(A + 56, 1)
        after[A + 56] = 5
        calls.extend(((COPY, STACK - 0x120), (0x529F10, STACK - 0x120)))

        def copy(out):
            need(
                vm.u.reg_read(SI) == A + 56 and vm.u.reg_read(DX) == 0x108,
                "move source",
            )
            vm.u.mem_write(out, bytes(vm.u.mem_read(A + 56, 0x108)))
            return out

        def drop(arg):
            need(vm.get(arg) == 1 and vm.get(A + 56) == 5, "move before drop")
            return 0

        vm.returns.update({COPY: copy, 0x529F10: drop})


def modes(a, kind):
    yield "plain"
    if kind in ("TS", "TR", "FR", "FS", "US", "W", "body"):
        yield "wake"
    if kind in ("TS", "TR", "body", "guard") or a in (
        0x529060,
        0x572220,
        0x593170,
        0x5307C0,
        0x587B50,
        0x588750,
        0x555360,
        0x594EB0,
    ):
        yield "empty"
    if a in TAGGED:
        yield "zero"
    if a in (0x57B770, 0x57D630, 0x5896C0):
        yield "payload"
    if kind == "FS":
        yield "busy"
    if a == 0x55B760:
        yield "optional"
    if kind == "connector":
        yield from ("1/0", "2/0", "3/0", "3/1", "3/3", "3/4")


def channels(q):
    compare(q)
    references(q)
    endpoints(q)
    need(
        MODELS.keys() == PARENTS.keys() | ENDPOINTS.keys() and len(MODELS) == 52,
        "channel models",
    )
    total = 0
    for a, (_, kind, _) in MODELS.items():
        for mode in modes(a, kind):
            for count in (1, 2):
                trial(q, a, count, mode)
                total += 1
        mutant = {"US": "wake", "FS": "busy"}.get(kind, "plain")
        q.reject(f"trace {a:#x}", lambda: trial(q, a, 1, mutant, mutate=True))
    q.reject("vtable relocation", lambda: q.vtable(0x964BA8, 0x550570, 16, 8, 0x599500))
    q.reject("vtable relocation", lambda: q.vtable(0x96CDA0, 0x5FB570, 32, 8, 0x5FCFA0))
    q.reject("vtable relocation", lambda: q.vtable(0x96CC30, 0x5FB550, 16, 8, 0x5FD0F0))
    q.reject("symbol", lambda: q.named(0x1DC640, "TrySendError"))
    q.reject("symbol", lambda: q.named(0x1DDB90, "oneshot::Receiver"))
    q.reject("edge", lambda: q.edge(0x593260, 0x59329B, 0x598250, "jmp", 0x9BC4D0))
    need(total == 264, "channel probe count")
    print(
        f"52 lifecycle bodies, 33 contextual call pairs, {total} isolated Linux cases."
    )
    return MODELS

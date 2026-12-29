"""Cross-check runtime, tiny_http shims, search objects and output capture."""

from collections import Counter
from itertools import product

from acceptance import need
from fde_dependency_x64 import OBJ, Probe, direct, slot


# Linux use, relocated first word, object layout, method, optional formatting label.
VTABLES = [
    (0x6D4B80, 0x6D4E22, 0x975998, 0x6D5200, 0xC8, 8, 0x6D5090, ""),
    (0x6DC620, 0x6DC997, 0x975C28, 0x6DD0A0, 0x40, 8, 0x6DCBC0, ""),
    (0x6DC080, 0x6DC3FE, 0x975C08, 0x6DD190, 0x48, 8, 0x6DCD60, ""),
    (0x75E6A0, 0x75E73B, 0x978F78, 0x762CC0, 0x218, 8, 0x765120, "Pre"),
    (0x75E2E0, 0x75E359, 0x978E28, 0x762D50, 0x10, 8, 0x764F30, "Pre"),
    (0x75E7F0, 0x75E871, 0x978FE8, 0x762D50, 0x10, 8, 0x765000, "Pre"),
    (0x75E920, 0x75E9A3, 0x979058, 0x762D50, 0x10, 8, 0x7650C0, "Pre"),
    (0x75E550, 0x75E5E6, 0x978F08, 0x762DB0, 0x108, 8, 0x764EC0, "Pre"),
    (0x75E190, 0x75E222, 0x978DB8, 0x762DD0, 0x20, 8, 0x765060, "Pre"),
    (0x764A60, 0x764A98, 0x979630, 0x763B00, 0x20, 8, 0x764C40, "RabinKarp"),
    (0x762A30, 0x762A80, 0x979670, 0x763B20, 8, 8, 0x764C90, "RegexInfo"),
    (0x762A30, 0x762AC4, 0x9796F0, 0x763C50, 0x30, 8, 0x764CF0, "PikeVM"),
    (0x765190, 0x765210, 0x9796B0, 0x763D80, 8, 8, 0x77FDA0, ""),
    (0x75EA50, 0x7610BE, 0x979310, 0x764020, 0xAC0, 16, 0x765190, "ReverseInner"),
    (0x765190, 0x7651D8, 0x979AA0, 0x764250, 0x2D0, 16, 0x7652D0, "ReverseHybrid"),
    (0x762A30, 0x762AD5, 0x979710, 0x764720, 0x38, 8, 0x765580, "BoundedBacktracker"),
    (0x765060, 0x765086, 0x979A00, 0x7647F0, 0x18, 8, 0x7655B0, "AhoCorasick"),
    (0x764A60, 0x764AE4, 0x9795F0, 0x764800, 8, 8, 0x7A3470, "Patterns"),
]
NESTED = [
    (0x765120, 0x979A40, 0x210, 0x765300, "Teddy"),
    (0x764F30, 0x9799A0, 1, 0x765430, "Memchr"),
    (0x765000, 0x9799E0, 2, 0x7654B0, "Memchr2"),
    (0x7650C0, 0x979A20, 3, 0x765500, "Memchr3"),
    (0x764EC0, 0x979960, 256, 0x765550, "ByteSet"),
    (0x765060, 0x979A00, 24, 0x7655B0, "AhoCorasick"),
]
LINKS = {
    0x57A150: (0x68CF70, 0x68D100),
    0x682BD0: (0x683040,),
    0x684B20: (0x6826B0, 0x6807D0, 0x683BF0),
    0x68D100: (0x6929D0,),
    0x6929D0: (0x697D60,),
    0x6D4B80: (0x6D6140, 0x6D6250),
    0x6D6440: (0x6D5840,),
    0x6D6140: (0x6D6000,),
    0x6D6000: (0x6DC620,),
    0x6DCBC0: (0x6D4690, 0x6DD4E0),
    0x6DCD60: (0x6D4B80, 0x6DCF00),
    0x6DD4E0: (0x6DA450,),
    0x6DCF00: (0x6DA240,),
    0x6D4690: (0x6DA450,),
    0x7638E0: (0x763B30,),
    0x77FDA0: (0x77FDB0,),
}


# Linux FDE -> (Mac entry and role, (object offset, Linux slow, Darwin slow)...).
# Unconditional calls before the reference-counted fields are specified separately.
RUNTIME = {
    0x683CA0: (
        0x2EE470,
        "futures_channel::mpsc::Receiver<core::result::Result<bytes::bytes::Bytes, hyper::error::Error>>",
        (0x0, 0x67FE60, 0x2F4490),
    ),
    0x683FA0: (
        0x2EE4D0,
        "futures_channel::oneshot::Sender<http::header::map::HeaderMap>",
        (0x0, 0x67FFC0, 0x2F45E0),
    ),
    0x684090: (
        0x2EE5B0,
        "futures_channel::oneshot::Receiver<http::header::map::HeaderMap>",
        (0x0, 0x67FFC0, 0x2F45E0),
    ),
    0x68BF90: (
        0x306480,
        "tokio::runtime::config::Config",
        (0x10, 0x695F40, 0x303A20),
        (0x20, 0x695F40, 0x303A20),
    ),
    0x697170: (
        0x301090,
        "tokio::sync::oneshot::Receiver<()>",
        (0x0, 0x6962A0, 0x303AB0),
    ),
    0x697210: (
        0x300FC0,
        "alloc::sync::ArcInner<tokio::sync::oneshot::Sender<()>>",
        (0x10, 0x6962A0, 0x303AB0),
    ),
    0x6D5090: (
        0x3480E0,
        "FnOnce<()>>::call_once::{shim:vtable#0}",
        (0xC0, 0x6DA240, 0x34BF90),
    ),
    0x6D5200: (
        0x346E00,
        "from_listener<tiny_http::connection::Listener>::{closure#0}::{closure#0}",
        (0xC0, 0x6DA240, 0x34BF90),
    ),
    0x6D5920: (
        0x347290,
        "tiny_http::util::task_pool::TaskPool",
        (0x0, 0x6DA450, 0x34C300),
    ),
    0x6DD0A0: (
        0x342270,
        "spawn_unchecked<<tiny_http::util::task_pool::TaskPool>::add_thread",
        (0x20, 0x6DA5A0, 0x34C0E0),
    ),
    0x6DD190: (
        0x342200,
        "spawn_unchecked<<tiny_http::Server>::from_listener",
        (0x20, 0x6DA5A0, 0x34C0E0),
    ),
    0x762CC0: (
        0x3D86B0,
        "strategy::Pre<regex_automata::util::prefilter::teddy::Teddy>",
        (0x210, 0x7A2950, 0x40BC70),
    ),
    0x762D50: (
        0x3D8730,
        "strategy::Pre<regex_automata::util::prefilter::memchr::Memchr>",
        (0x0, 0x7A2950, 0x40BC70),
    ),
    0x762DB0: (
        0x3D87B0,
        "strategy::Pre<regex_automata::util::prefilter::byteset::ByteSet>",
        (0x100, 0x7A2950, 0x40BC70),
    ),
    0x762DD0: (
        0x3D8650,
        "drop_glue::<regex_automata::meta::strategy::Pre<regex_automata::util::prefilter::aho_corasick::AhoCorasick>",
        (0x8, 0x7C1710, 0x44C4C0),
        (0x0, 0x7A2950, 0x40BC70),
    ),
    0x762F10: (
        0x3D8490,
        "ArcInner<regex_automata::meta::strategy::Pre<regex_automata::util::prefilter::aho_corasick::AhoCorasick>",
        (0x18, 0x7C1710, 0x44C4C0),
        (0x10, 0x7A2950, 0x40BC70),
    ),
    0x763290: (
        0x3D97A0,
        "regex_automata::hybrid::dfa::DFA",
        (0x60, 0x7A2B50, 0x40BA20),
        (0x2B0, 0x7A2D30, 0x40BE50),
    ),
    0x763B00: (
        0x3D8A60,
        "aho_corasick::packed::api::SearchKind",
        (0x0, 0x7C1710, 0x44C4C0),
    ),
    0x763B20: (
        0x3D8D60,
        "regex_automata::meta::regex::RegexInfo",
        (0x0, 0x7A2C10, 0x40BAB0),
    ),
    0x763C50: (
        0x3D9500,
        "regex_automata::meta::wrappers::PikeVM",
        (0x8, 0x7A2B50, 0x40BA20),
        (0x0, 0x7A2D30, 0x40BE50),
    ),
    0x763D80: (
        0x3D9C10,
        "drop_glue::<regex_automata::nfa::thompson::nfa::NFA>",
        (0x0, 0x7A2D30, 0x40BE50),
    ),
    0x764020: (
        0x3D8D80,
        "regex_automata::meta::strategy::ReverseInner",
        (0xA90, 0x7A2B50, 0x40BA20),
        (0xAB0, 0x7A2D30, 0x40BE50),
        (0x820, 0x7A2B50, 0x40BA20),
        (0xA70, 0x7A2D30, 0x40BE50),
    ),
    0x764250: (
        0x3D9280,
        "regex_automata::meta::wrappers::ReverseHybrid",
        (0x60, 0x7A2B50, 0x40BA20),
        (0x2B0, 0x7A2D30, 0x40BE50),
    ),
    0x764720: (
        0x3D9310,
        "regex_automata::meta::wrappers::BoundedBacktracker",
        (0x10, 0x7A2B50, 0x40BA20),
        (0x30, 0x7A2D30, 0x40BE50),
    ),
    0x7647F0: (
        0x3D9E80,
        "regex_automata::util::prefilter::aho_corasick::AhoCorasick",
        (0x0, 0x7C1710, 0x44C4C0),
    ),
    0x764800: (
        0x3D8470,
        "Arc<aho_corasick::packed::pattern::Patterns>",
        (0x0, 0x7C1640, 0x44C550),
    ),
}
BEFORE = {
    0x683CA0: [(0x0, 0x682BD0, 0x2F1FF0)],
    0x6D5090: [(0x0, 0x6D6440, 0x347D00), (0x0, 0x6D5840, 0x346E70)],
    0x6D5200: [(0x0, 0x6D5840, 0x346E70)],
    0x6D5920: [(0x1048, 0x8F49A0, 0x54A010)],
    0x6DD0A0: [(0x28, 0x6DD4E0, 0x3422E0), (0x0, 0x6DD350, 0x342460)],
    0x6DD190: [(0x28, 0x6DCF00, 0x342180), (0x0, 0x6DD350, 0x342460)],
    0x762CC0: [(0x0, 0x763850, 0x3D8A80), (0x60, 0x762F70, 0x3D87D0)],
    0x764020: [(0x0, 0x7638E0, 0x3D8F20)],
}

# Keys are actual Linux GOT addresses. Different keys can resolve to the same body.
# Values give Linux and Mac slow entries, the Mac name fragment and fixed Linux size.
N, P, S, REGEX_INFO = 0x9BE4F0, 0x9BE390, 0x9BE3F8, 0x9BE3F0
T, A, B, U, V, C = 0x9BE528, 0x9BE4E0, 0x9BE520, 0x9BC3D0, 0x9BAD60, 0x9BF560
SLOW = {
    N: (0x7A2D30, 0x40BE50, "thompson::nfa::Inner", 0x190),
    P: (0x7A2B50, 0x40BA20, "prefilter::PrefilterI", 0),
    S: (0x7A2B50, 0x40BA20, "strategy::Strategy", 0),
    REGEX_INFO: (0x7A2C10, 0x40BAB0, "regex::RegexInfoI", 0xB0),
    T: (0x7C1710, 0x44C4C0, "builder::SearcherT", 0),
    A: (0x7C1710, 0x44C4C0, "ahocorasick::AcAutomaton", 0),
    B: (0x7C1640, 0x44C550, "pattern::Patterns", 0x58),
    U: (0x7A2BE0, 0x40BF20, "Arc<str>", 0),
    V: (0x7A2BE0, 0x40BF20, "Arc<[u8]>", 0),
    C: (0x904540, 0x5596D0, "Mutex<alloc::vec::Vec<u8>>", 0x30),
}
nfa = "regex_automata::nfa::thompson::nfa::NFA"
searcher = "Arc<dyn aho_corasick::packed::teddy::builder::SearcherT>"
kind = "aho_corasick::packed::api::SearchKind"
patterns = "Arc<aho_corasick::packed::pattern::Patterns>"
hybrid = "regex_automata::hybrid::dfa::DFA"
capture = "Arc<std::sync::poison::mutex::Mutex<alloc::vec::Vec<u8>>>"
# (Mac entry, Mac name fragment, [(object offset, GOT, optional tag offset or -1 for null)])
dfa = [(0x60, P, 0x78), (0x2B0, N, None)]
PAIRED = {
    0x764810: (0x3D8310, "Option<" + nfa + ">", [(0, N, -1)]),
    0x779A70: (0x418460, nfa, [(0, N, None)]),
    0x78CE30: (0x417F50, searcher, [(0, T, None)]),
    0x78CFD0: (0x408990, hybrid, dfa),
    0x78D540: (0x408E40, nfa, [(0, N, None)]),
    0x79E150: (0x3D8A60, kind, [(0, T, -1)]),
    0x79E2B0: (
        0x3D9E80,
        "regex_automata::util::prefilter::aho_corasick::AhoCorasick",
        [(0, A, None)],
    ),
    0x79E2C0: (0x3D8470, patterns, [(0, B, None)]),
    0x7A22F0: (
        0x3F52F0,
        "ArcInner<regex_automata::meta::regex::RegexI>",
        [(16, S, None), (32, REGEX_INFO, None)],
    ),
    0x7A4000: (
        0x3F41C0,
        "RawTable<(alloc::sync::Arc<str>, regex_automata::util::primitives::SmallIndex)>",
        [(0, U, None)],
    ),
    0x7A4010: (
        0x3F41E0,
        "RawTable<(regex_automata::util::determinize::state::State, regex_automata::hybrid::id::LazyStateID)>",
        [(0, V, None)],
    ),
    0x7AA4E0: (
        0x408D40,
        "regex_automata::hybrid::regex::Regex",
        dfa + [(0x330, P, 0x348), (0x580, N, None)],
    ),
    0x7AA670: (
        0x408F00,
        "regex_automata::nfa::thompson::pikevm::PikeVM",
        [(8, P, 0x20), (0, N, None)],
    ),
    0x7AAC10: (
        0x409060,
        "regex_automata::nfa::thompson::backtrack::BoundedBacktracker",
        [(16, P, 0x28), (48, N, None)],
    ),
    0x7B9B10: (
        0x41F550,
        "aho_corasick::packed::api::Searcher",
        [(48, B, None), (24, B, None), (56, T, -1)],
    ),
    0x7BBD50: (
        0x44FDA0,
        "Arc<dyn aho_corasick::ahocorasick::AcAutomaton>",
        [(0, A, None)],
    ),
    0x7C14F0: (0x44BB80, searcher, [(0, T, None)]),
    0x7D5F20: (0x426510, patterns, [(0, B, None)]),
    0x7D8340: (0x444830, patterns, [(0, B, None)]),
    0x7D9F40: (0x44F2C0, kind, [(0, T, -1)]),
    0x7DA140: (0x44F2A0, patterns, [(0, B, None)]),
    0x8E59E0: (0x537C20, capture, [(0, C, None)]),
    0x8F1690: (
        0x53D5A0,
        "std::sys::thread_local::native::eager::destroy",
        [(0, C, -1)],
    ),
}

# Linux parent, lea, vtable, fmt, size, marker; Mac parent, lea, vtable, fmt.
TABLES = {
    0x764810: (
        0x764B10,
        0x764B90,
        0x9796D0,
        0x7649C0,
        8,
        "Core",
        0x3E9020,
        0x3E90A8,
        0x78CF20,
        0x3E8C60,
    ),
    0x779A70: (
        0x7794C0,
        0x779512,
        0x97A820,
        0x77FDA0,
        8,
        "DFA",
        0x41B490,
        0x41B4E2,
        0x790210,
        0x408140,
    ),
    0x78CE30: (
        0x78CBC0,
        0x78CC05,
        0x97C6C0,
        0x7A3450,
        16,
        "Searcher",
        0x41B580,
        0x41B5C4,
        0x7900D0,
        0x40CC80,
    ),
    0x78CFD0: (
        0x78CCA0,
        0x78CCCC,
        0x97C5A0,
        0x78DE10,
        720,
        "Regex",
        0x40C760,
        0x40C792,
        0x78EC40,
        0x40CED0,
    ),
    0x78D540: (
        0x78DE10,
        0x78DE5F,
        0x97C300,
        0x77FDA0,
        8,
        "DFA",
        0x40CED0,
        0x40CF1F,
        0x78EF10,
        0x408140,
    ),
    0x79E150: (
        0x79E400,
        0x79E438,
        0x97D388,
        0x79E4B0,
        32,
        "search_kind",
        0x3E9320,
        0x3E9356,
        0x78D150,
        0x3E9410,
    ),
    0x79E2B0: (
        0x79D1A0,
        0x79D48B,
        0x97D268,
        0x79E980,
        24,
        "AhoCorasick",
        0x3E8D10,
        0x3E8D3C,
        0x78CDC0,
        0x3E0D60,
    ),
    0x79E2C0: (
        0x79E690,
        0x79E714,
        0x97D348,
        0x7A3470,
        8,
        "RabinKarp",
        0x3DEB40,
        0x3DEBC7,
        0x78CB48,
        0x40CCB0,
    ),
    0x7BBD50: (
        0x7BBDD0,
        0x7BBDF2,
        0x97FB18,
        0x7C1880,
        16,
        "AhoCorasick",
        0x4504A0,
        0x4504C6,
        0x7937C0,
        0x44CF50,
    ),
    0x7C14F0: (
        0x7C13E0,
        0x7C1425,
        0x9801F8,
        0x7C1860,
        16,
        "Searcher",
        0x44CE10,
        0x44CE54,
        0x7932D8,
        0x44CF80,
    ),
    0x7D5F20: (
        0x7D60B0,
        0x7D60D9,
        0x9805C0,
        0x7C17A0,
        8,
        "Teddy",
        0x439740,
        0x43976F,
        0x791800,
        0x44CFB0,
    ),
    0x7D8340: (
        0x7D85E0,
        0x7D8609,
        0x980850,
        0x7C17A0,
        8,
        "Teddy",
        0x4463E0,
        0x44640F,
        0x792760,
        0x44CFB0,
    ),
    0x7D9F40: (
        0x7D9E00,
        0x7D9E38,
        0x980AC8,
        0x7DB040,
        32,
        "search_kind",
        0x44FBA0,
        0x44FBD6,
        0x793668,
        0x44FCC0,
    ),
    0x7DA140: (
        0x7DB090,
        0x7DB114,
        0x980A88,
        0x7C17A0,
        8,
        "RabinKarp",
        0x44FA10,
        0x44FA97,
        0x793588,
        0x44CFB0,
    ),
}

# Linux edges and analogous named Mac edges, not necessarily identical parents.
OTHER = {
    0x7A22F0: (0x79EA20, 0x79F8E1, 0x3F7ED0, 0x3F8DBF, "regex::Builder>::build"),
    0x7A4000: (0x7A48D0, 0x7A4C85, 0x59FAC0, 0x59FE64, "reserve_rehash"),
    0x7A4010: (0x7A4F40, 0x7A52F5, 0x5A0120, 0x5A04C4, "reserve_rehash"),
    0x7AA4E0: (0x7A8AC0, 0x7A96F2, 0x40A750, 0x40B129, "wrappers::Hybrid>::new"),
    0x7AA670: (0x7A9880, 0x7A9A41, 0x409D00, 0x409F4F, "wrappers::PikeVM>::new"),
    0x7AAC10: (
        0x7A8850,
        0x7A8A77,
        0x40A0C0,
        0x40A387,
        "wrappers::BoundedBacktracker>::new",
    ),
    0x7B9B10: (0x7B8B00, 0x7B995E, 0x41CFA0, 0x41D404, "teddy::Teddy>::new"),
    0x8E59E0: (0x905C89, 0x905DB1, 0x55A769, 0x55A887, "std::panicking::default_hook"),
    0x8F1690: (
        0x906350,
        0x9063C2,
        0x55AFA0,
        0x55AFF4,
        "std::io::stdio::try_set_output_capture",
    ),
}


# Additional Linux anchors, in the same order as the unprefixed PCs in the TSV.
RUNTIME_PINS = {
    0x683CA0: (
        "call 0x682bd0",
        "lock and qword ptr [r14 + 0x38], rax",
        "entry 0x67fe60",
    ),
    0x683FA0: (
        "call qword ptr [rax + 8]",
        "call qword ptr [rax + 0x18]",
        "entry 0x67ffc0",
    ),
    0x684090: (
        "call qword ptr [rax + 0x18]",
        "call qword ptr [rax + 8]",
        "entry 0x67ffc0",
    ),
    0x68BF90: ("call 0x68d100", "call 0x695f40", "jmp 0x695f40"),
    0x697170: (
        "lock cmpxchg qword ptr [r14 + 0x30], rcx",
        "call qword ptr [rcx + 0x10]",
        "mov byte ptr [r14 + 0x38], 0",
        "entry 0x6962a0",
    ),
    0x697210: (
        "mov rdx, qword ptr [rdi + 0x10]",
        "lock cmpxchg qword ptr [rdx + 0x30], rsi",
        "call qword ptr [rax + 0x10]",
        "entry 0x6962a0",
    ),
    0x6D5090: ("lea 0x975998", "call 0x6d6440", "lea 0x9759f0", "call 0x6d5200"),
    0x6D5200: ("cmp dword ptr [rdi], 3", "entry 0x6da240"),
    0x6D5920: (
        "mov qword ptr [r15 + 0x38], 0x3b9ac9ff",
        "call 0x8f49a0",
        "entry 0x6da450",
    ),
    0x6DD0A0: ("call 0x6d4690", "lea 0x975920", "call 0x6dd4e0"),
    0x6DD190: ("call 0x6d4b80", "lea 0x975968", "call 0x6dcf00"),
    0x762CC0: ("lea 0x979a40", "lock dec qword ptr [rax]"),
    0x762D50: ("entry 0x765430", "entry 0x7654b0", "entry 0x765500", "entry 0x7a2950"),
    0x762DB0: ("lea 0x979960", "entry 0x765550", "jmp 0x7a2950"),
    0x762DD0: ("lea 0x979a00", "call 0x7c1710", "jmp 0x7a2950"),
    0x762F10: ("lea 0x978db8", "lea rbx, [rdi + 0x10]", "call 0x7c1710"),
    0x763290: (
        "jmp 0x763b30",
        "add rbx, 0x2d0",
        "movzx eax, byte ptr [rdi + 0x78]",
        "lock dec qword ptr [rax]",
    ),
    0x763B00: (b"Teddy", b"RabinKarp", "jmp 0x7c1710"),
    0x763B20: (b"RegexInfo", "jmp 0x7a2c10", "entry 0x7a2c10"),
    0x763C50: (b"PikeVM", "call 0x7a2b50", "jmp 0x7a2d30"),
    0x763D80: ("jmp 0x77fdb0", b"thompson::NFA", "jmp 0x7a2d30"),
    0x764020: (b"ReverseInner", "call 0x7638e0", "call 0x764250"),
    0x764250: (b"ReverseHybrid", "pcmpeqb 0x19d230"),
    0x764720: (b"BoundedBacktracker", "cmp dword ptr [rdi], 2", "call 0x7a2b50"),
    0x7647F0: (b"AhoCorasick", "jmp 0x7c1710", "entry 0x7c1710"),
    0x764800: (b"Patterns", b"total_pattern_bytes", "jmp 0x7c1640"),
}


def runtime_sites(q):
    need(RUNTIME_PINS.keys() == RUNTIME.keys(), "runtime witness coverage")
    for x, expected in RUNTIME_PINS.items():
        q.witnesses(x, expected)
    q.reject("witness", lambda: q.witnesses(0x683FA0, RUNTIME_PINS[0x684090]))
    for f, pc, v, entry, width, align, method, label in VTABLES:
        q.edge(f, pc, v, "lea")
        q.vtable(v, entry, width, align, method)
        if label:
            q.literal(method, label)
        if label == "Pre":
            loc(q, f, 0x978DA0, "regex-automata-0.4.7/src/meta/strategy.rs", 200)
    for parent, v, width, method, label in NESTED:
        need(
            any(i[2] == "lea" and slot(i) == v for i in q.body(parent).values()),
            f"nested {parent:#x}",
        )
        need(
            q.elf.u64(v + 8) == width and q.rel[v + 24] == method,
            f"nested table {v:#x}",
        )
        q.literal(method, label)
        q.literal(parent, "group_info")
    for f, children in LINKS.items():
        need(
            set(children) <= {q.target(i) for i in q.body(f).values()}, f"links {f:#x}"
        )
    for f, v, path, line in (
        (0x57A150, 0x968FC8, "reqwest-0.12.5/src/blocking/client.rs", 1162),
        (0x6D4B80, 0x975968, "tiny_http-0.12.0/src/lib.rs", 292),
        (0x6D6440, 0x9759F0, "tiny_http-0.12.0/src/lib.rs", 330),
        (0x6D4690, 0x975920, "tiny_http-0.12.0/src/util/task_pool.rs", 111),
    ):
        loc(q, f, v, path, line)
    for f, label in (
        (0x6D4B80, "Running accept thread"),
        (0x764C40, "Teddy"),
        (0x77FDB0, "thompson::NFA"),
        (0x7A3470, "total_pattern_bytes"),
    ):
        q.literal(f, label)
    q.edge(0x7638E0, 0x7638FC, 0x7A2C10, via=0x9BE3F0)
    q.edge(0x57A150, 0x57A18F, 0x68D100, via=0x9BCE60)
    q.sequence(0x763B30, "add rbx, 0x2d0", "mov rdi, rbx", "call 0x763290")
    q.sequence(0x682BD0, "lock and qword ptr [r14 + 0x38], rax")
    for a in (0x697170, 0x697210):
        need(
            any(
                i[2] == "lock cmpxchg" and "+ 0x30]" in i[3] for i in q.body(a).values()
            ),
            "oneshot state",
        )
    need(q.normalized(0x6DD0A0) == q.normalized(0x6DD190), "thread wrappers")
    wrappers = (0x762D50, 0x763B20, 0x763D80, 0x7647F0, 0x764800)
    need(
        len({q.normalized(x) for x in wrappers}) == 1
        and len({q.target(q.body(x)[x + 9]) for x in wrappers}) == 5,
        "short wrappers",
    )
    need(q.read(0x19D230, 16) == (2).to_bytes(16, "little"), "reverse sentinel")


def loc(q, f, v, path, line):
    sites = [pc for pc, i in q.body(f).items() if slot(i) == v]
    need(sites, f"Location reference {f:#x}")
    q.location(f, sites[0], path, line, at=v)


def runtime_mac(q):
    def calls(m):
        return [
            direct(i)
            for i in q.body(m, True).values()
            if i[2] in ("call", "jmp") and direct(i)
        ]

    for x, (m, label, *fields) in RUNTIME.items():
        need(q.examples[x] == (m,), f"Mac example {x:#x}")
        q.named(m, "FnOnce" if x == 0x6D5090 else "drop_glue", label)
        for a, mac in ((x, False), (m, True)):
            need(
                any(i[2] == "lock dec" for i in q.body(a, mac).values()),
                f"atomic {a:#x}",
            )
        steps = [*BEFORE.get(x, ()), *fields]
        need({y for _, _, y in steps} <= set(calls(m)), f"Mac callees {m:#x}")
    for m, role, expected in (
        (
            0x2EEB30,
            "Incoming>::new_channel",
            [0x2F0500, 0x2F3760, 0x2EE5B0, 0x2EE4D0, 0x2EE470, 0x2EE3C0],
        ),
        (0x306FD0, "builder::Builder>::build", [0x306480]),
        (0x302110, "blocking::shutdown::channel", [0x300FC0, 0x301090]),
        (0x3480E0, "from_listener", [0x347D00, 0x346E70, 0x34BF90, 0x346E00]),
        (
            0x342AD0,
            "spawn_unchecked::<<tiny_http::util::task_pool::TaskPool>",
            [0x342270],
        ),
        (0x342530, "spawn_unchecked::<<tiny_http::Server>", [0x342200]),
        (0x3499F0, "TaskPool>::new", [0x3498D0, 0x349180]),
        (0x3498D0, "TaskPool>::add_thread", [0x342AD0]),
        (0x3D9F10, "aho_corasick::AhoCorasick>>::new", [0x3D8490]),
        (0x3D93F0, "meta::wrappers::Hybrid", [0x3D97A0]),
        (0x3D8D80, "strategy::ReverseInner", [0x3D8F20, 0x3D9280]),
    ):
        q.named(m, role)
        it = iter(calls(m))
        need(all(x in it for x in expected), f"Mac instruction order {m:#x}")
    for m, role in (
        (0x34BF90, "MessagesQueue<tiny_http::Message>"),
        (0x34C0E0, "Packet<()>"),
        (0x342460, "ChildSpawnHooks"),
        (0x346E70, "ClientConnection"),
        (0x34C300, "task_pool::Sharing"),
        (0x349180, "task_pool::TaskPool"),
        (0x54A010, "notify_all"),
        (0x40BC70, "GroupInfoInner"),
        (0x40BE50, "thompson::nfa::Inner"),
        (0x303AB0, "tokio::sync::oneshot::Inner<()>"),
        (0x3D8A80, "packed::api::Searcher"),
        (0x3D87D0, "aho_corasick::dfa::DFA"),
        (0x3D8F20, "strategy::Core"),
        (0x3D8310, "Option<regex_automata::nfa::thompson::nfa::NFA>"),
        (0x564E00, "mutex::"),
        (0x2F4490, "BoundedInner"),
        (0x2F45E0, "HeaderMap"),
    ):
        q.named(m, role)
    need(sum("::Fn<" in s for s in q.names[0x303A20]) >= 2, "callback variants")
    q.sequence(
        0x306480,
        "lea rdi, [rbx + 0x10]",
        "call 0x303a20",
        "lea rdi, [rbx + 0x20]",
        "call 0x303a20",
        "call 0x564e00",
        mac=True,
    )
    q.sequence(
        0x347290,
        "mov qword ptr [r15 + 0x50], 0x3b9ac9ff",
        "lea rdi, [r15 + 0x40]",
        "call 0x54a010",
        mac=True,
    )
    for m in (0x303A20, 0x40BA20, 0x44C4C0):
        need(sum("drop_slow" in name for name in q.names[m]) >= 2, "slow-path aliases")
    for m, slots in ((0x2EE4D0, [8, 24]), (0x2EE5B0, [24, 8])):
        need(
            [
                int(s.split("+ ")[1][:-1], 0)
                for _, _, op, s in q.body(m, True).values()
                if op == "call" and s.startswith("qword ptr [rax + ")
            ]
            == slots,
            "Mac wakers",
        )
    for m, optional in ((0x3D8310, True), (0x3D9C10, False)):
        need(
            any(i[2:] == ("test", "rax, rax") for i in q.body(m, True).values())
            == optional,
            "Mac NFA",
        )


def runtime_trial(q, x, count, *, omit=(), mem=(), state=None, swap=None):
    vm = Probe(q, x)
    tag = x in (0x6D5090, 0x6D5200) and mem
    want = [
        (dest, OBJ + off)
        for off, dest, _ in BEFORE.get(x, ())
        if not (tag and dest == 0x6D5840)
    ]
    first = OBJ + 0x1000
    after = {}
    for i, (off, dst, _) in enumerate(RUNTIME[x][2:]):
        ptr = first + 0x200 * i
        vm.put(OBJ + off, ptr)
        vm.put(ptr, count)
        after[ptr] = count - int(off not in omit)
        if count == 1 and off not in omit:
            want.append((dst, OBJ + off))

    def waker(off, method):
        table = OBJ + 0x5000
        vm.put(first + off, table)
        vm.put(first + off + 8, OBJ + off)
        vm.put(table + method, 0xA00200 + method)
        return 0xA00200 + method, OBJ + off

    if x in (0x683FA0, 0x684090):
        methods = (8, 24) if x == 0x683FA0 else (24, 8)
        want[:0] = [waker(off, method) for off, method in zip((120, 144), methods)]
        after.update({first + 168: 1, first + 120: 0, first + 144: 0})
    if x in (0x697170, 0x697210):
        receiver = x == 0x697170
        old = (8 if receiver else 1) if state is None else state
        vm.put(first + 48, old)
        vm.put(first + 56, 1)
        cb = waker(16 if receiver else 32, 16)
        if old & 10 == 8 if receiver else old & 5 == 1:
            want.insert(0, cb)
        if receiver:
            after[first + 48] = old | 4
            after[first + 56] = int(not old & 2)
        else:
            after[first + 48] = old if old & 4 else old | 2
    if x == 0x6D5920:
        after[first + 56] = 999999999
    for off, val, size in mem:
        vm.put(OBJ + off, val, size)
    if swap:
        vm.put(*swap)
    vm.run(want)
    need(all(vm.get(ptr) == n for ptr, n in after.items()), f"runtime state {x:#x}")


def runtime_probes(q):
    for x in RUNTIME:
        for count in (1, 2):
            runtime_trial(q, x, count)
    for x in (0x697170, 0x697210):
        for state in range(16):
            runtime_trial(q, x, 1, state=state)
    guards = [
        (0x683CA0, [0], (0, 0, 8)),
        (0x68BF90, [16], (16, 0, 8)),
        (0x68BF90, [32], (32, 0, 8)),
        (0x6D5090, [], (0, 3, 4)),
        (0x6D5200, [], (0, 3, 4)),
        (0x763B00, [0], (0, 0, 8)),
        (0x764020, [0x820, 0xA70], (0x7C0, 2, 16)),
        (0x764250, [96, 0x2B0], (0, 2, 16)),
        (0x764720, [16, 48], (0, 2, 4)),
    ]
    for a, off in (
        (0x763290, 96),
        (0x763C50, 8),
        (0x764020, 0x820),
        (0x764250, 96),
        (0x764720, 16),
    ):
        guards.extend((a, [off], (off + 24, tag, 1)) for tag in (2, 3))
    for x, omit, mem in guards:
        runtime_trial(q, x, 1, omit=omit, mem=[mem])
    need(len(RUNTIME) == 26 and len(guards) == 19, "runtime coverage")


def hash_inputs(q, f, mac, string):
    seq = list(q.body(f, mac).values())
    calls = [i for i, ins in enumerate(seq) if ins[2] == "call"]
    need(
        len(calls) == 2
        and {direct(seq[i]) for i in calls} == {0x40C7D0 if mac else 0x7A3710},
        "hash writes",
    )
    a, b = calls
    args = [f"{i[2]} {i[3]}" for i in seq]
    if string:
        need(
            args[a + 1].startswith("mov byte ptr ")
            and args[a + 1].endswith(", 0xff")
            and "mov edx, 1" in args[a:b],
            "string suffix",
        )
    else:
        need(
            "mov r14, qword ptr [rsi + 8]" in args[:a]
            and "mov edx, 8" in args[:a]
            and "mov rdx, r14" in args[a:b],
            "length prefix",
        )


def paired_sites(q):
    need(
        PAIRED.keys() == TABLES.keys() | OTHER.keys()
        and not TABLES.keys() & OTHER.keys(),
        "paired scope",
    )
    for via, (x, y, label, size) in SLOW.items():
        need(q.rel[via] == x and q.rel[0x9BA5A0] == 0x528070, f"slow {via:#x}")
        q.named(y, label, "::drop_slow")
        seq = q.body(x).values()
        need(
            any(i[2] == "lock dec" and "+ 8]" in i[3] for i in seq)
            and any(i[2] == "jmp" and slot(i) == 0x9BA5A0 for i in seq),
            f"weak {x:#x}",
        )
        if size:
            need(
                any(i[2:] == ("mov", f"esi, {size:#x}") for i in seq),
                f"release size {x:#x}",
            )
    for x, (y, label, fields) in PAIRED.items():
        q.named(y, label)
        if x not in (0x7A4000, 0x7A4010, 0x8F1690):
            q.named(y, "core::ptr::drop_glue::", label)
        if x in TABLES:
            f, pc, v, fmt, width, text, g, mc, mv, mf = TABLES[x]
            align = 16 if x == 0x78CFD0 else 8
            q.edge(f, pc, v, "lea")
            q.edge(g, mc, mv, "lea", mac=True)
            q.vtable(v, x, width, align, fmt)
            q.vtable(mv, y, width, align, mf, mac=True)
            for method in (g, mf):
                q.named(method, "as core::fmt::Debug>::fmt")
            q.literal(fmt if x == 0x79E2B0 else f, text)
        else:
            f, pc, g, mc, role = OTHER[x]
            op = "lea" if x in (0x7A4000, 0x7A4010, 0x8F1690) else "call"
            q.edge(f, pc, x, op)
            q.edge(g, mc, y, op, mac=True)
            q.named(g, role)
        need(
            q.pins[x]
            == ([fmt] if x in TABLES else [])
            + list(dict.fromkeys(v for _, v, _ in fields)),
            f"paired slots {x:#x}",
        )
        need(q.examples[x] == (y, mc), f"paired example {x:#x}")
        for off, via, tag in fields:
            seq = q.body(0x7B9BE0 if (x, off) == (0x7B9B10, 24) else x).values()
            need(
                any(i[2] in ("call", "jmp") and slot(i) == via for i in seq)
                and any(i[2:] == ("lock dec", "qword ptr [rax]") for i in seq),
                f"GOT {x:#x}",
            )
    for literal in ("Some", "None"):
        q.literal(0x7649C0, literal)
    for fmt in (0x79E4B0, 0x7DB040):
        q.literal(fmt, "TeddyRabinKarp")
        q.literal(fmt, "RabinKarp")
    for f, h, g, mh, typ, string in (
        (0x7A48D0, 0x7A27E0, 0x59FAC0, 0x409750, "Arc<str>", True),
        (0x7A4F40, 0x7A2380, 0x5A0120, 0x4098C0, "state::State", False),
    ):
        for mac, fun, hasher in ((False, f, h), (True, g, mh)):
            seq = q.body(fun, mac).values()
            need(
                sum(i[2] == "call" and direct(i) == hasher for i in seq) == 2,
                "reserve/hash",
            )
            need(any(i[2:] == ("mov", "ecx, 0x18") for i in seq), "entry size")
            hash_inputs(q, hasher, mac, string)
        q.named(mh, typ)
        q.named(g, typ)
    q.edge(0x7B9BD0, 0x7B9BD0, 0x7B9B10, "jmp")
    q.edge(0x7B9B10, 0x7B9B2E, 0x7B9BE0)
    q.edge(0x41F550, 0x41F570, 0x41F5E0, mac=True)
    q.named(0x41F5E0, "rabinkarp::RabinKarp")
    for pc in (0x905CFA, 0x905D68):
        q.edge(0x905C89, pc, 0x906350, via=0x9BF7E0)
    q.edge(0x905C89, 0x905DB9, 0x94B340)
    q.edge(0x906410, 0x90645E, 0x8F1690, "lea")
    q.edge(0x55B060, 0x55B177, 0x53D5A0, "lea", mac=True)
    q.named(0x55B060, "print_to_buffer_if_capture_used")
    q.named(0x53D5A0, capture)
    for f, pc in ((0x906350, 0x9063CC), (0x906410, 0x906468)):
        q.edge(f, pc, 0x908BA0, via=0x9BC1C0)
    q.edge(0x79EA20, 0x79F91F, 0x7A2B50, via=S)
    q.edge(0x79EA20, 0x79F947, 0x7A2C10, via=REGEX_INFO)


def paired_trial(q, x, mac, counts, tags, mutate=None):
    y, _, fields = PAIRED[x]
    nested = [0x41F5E0 if mac else 0x7B9BE0] if x == 0x7B9B10 else []
    vm = Probe(q, y if mac else x, *nested, mac=mac)
    expected, final = [], []
    for i, ((off, via, tag), count) in enumerate(zip(fields, counts, strict=True)):
        ptr = OBJ + 0x1000 + i * 0x100
        vm.put(ptr, count)
        vm.put(OBJ + off, ptr if count else 0)
        active = bool(count)
        if tag in tags:
            vm.put(OBJ + tag, tags[tag], 1)
            active = tags[tag] not in (2, 0xFF if mac else 3)
        if active and count == 1:
            expected.append((SLOW[via][mac], OBJ + off))
        final.append((ptr, count - int(active)))
    if mutate:
        vm.put(*mutate)
    trace = vm.run(expected)
    need(all(vm.get(ptr) == count for ptr, count in final), f"paired counts {x:#x}")
    if x == 0x8F1690:
        need(vm.get(OBJ + 8, 1) == 2, "TLS flag")
    return [addr - OBJ for _, addr in trace]


def paired_probes(q):
    trials, drift = 0, Counter()
    for x, (_, _, fields) in PAIRED.items():
        tags = [t for _, _, t in fields if t and t > 0]
        for counts in product(
            *[(0, 1, 2) if t == -1 else (1, 2) for _, _, t in fields]
        ):
            for vector in product((0, 1, 2, 3, 0xFF), repeat=len(tags)):
                case = dict(zip(tags, vector))
                a = paired_trial(q, x, False, counts, case)
                b = paired_trial(q, x, True, counts, case)
                if a != b:
                    need(set(vector) & {3, 0xFF}, "unexplained branch difference")
                    drift[x] += 1
                trials += 1
    need(
        trials == 514
        and drift == {0x78CFD0: 4, 0x7AA4E0: 144, 0x7AA670: 4, 0x7AAC10: 4},
        f"paired coverage {trials} {drift}",
    )
    print(
        f"23 paired bodies, {trials} cases per image, {sum(drift.values())} different exit-offset traces."
    )


def search(q):
    runtime_sites(q)
    runtime_mac(q)
    runtime_probes(q)
    print("26 runtime and search bodies, 103 isolated Linux cases.")
    paired_sites(q)
    paired_probes(q)
    q.reject("edge", lambda: q.edge(0x684B20, 0x684C1E, 0x683FA0))
    q.reject("edge", lambda: q.edge(0x765000, 0x765026, 0x979A20, "lea"))
    q.reject("vtable relocation", lambda: q.vtable(0x975C28, 0x6DD190, 64, 8, 0x6DCBC0))
    q.reject(
        "vtable relocation", lambda: q.vtable(0x975998, 0x6D5090, 200, 8, 0x6D5200)
    )
    q.reject("symbol", lambda: q.named(0x2EE4D0, "oneshot::Receiver"))
    q.reject("symbol", lambda: q.named(0x3D9C10, "Option<"))
    # Skip the actual closure call but preserve all subsequent cleanup instructions.
    q.reject(
        "trace 0x6d5090",
        lambda: runtime_trial(q, 0x6D5090, 1, swap=(0x6D5097, 0x9090909090, 5)),
    )
    q.reject("trace", lambda: runtime_trial(q, 0x763B20, 1, swap=(0x9BE3F0, 0x7A2D30)))
    q.reject("trace", lambda: runtime_trial(q, 0x6DD190, 1, swap=(0x9BE108, 0x6DA240)))
    q.reject("edge", lambda: q.edge(0x7A48D0, 0x7A4C85, 0x7A4010, "lea"))
    q.reject("vtable relocation", lambda: q.vtable(0x97A820, 0x78D540, 8, 8, 0x77FDA0))
    q.reject("vtable", lambda: q.vtable(0x97A820, 0x779A70, 16, 8, 0x77FDA0))
    q.reject("symbol", lambda: q.named(0x409060, "pikevm::PikeVM"))
    q.reject("length prefix", lambda: hash_inputs(q, 0x7A27E0, False, False))
    q.reject("string suffix", lambda: hash_inputs(q, 0x7A2380, False, True))
    q.reject(
        "trace", lambda: paired_trial(q, 0x779A70, False, [1], {}, (N, SLOW[B][0]))
    )
    need(q.read(0x78CFDC, 1) == b"\x03", "guard immediate")
    q.reject(
        "trace",
        lambda: paired_trial(
            q, 0x78CFD0, False, [1, 1], {0x78: 3}, (0x78CFDC, 0xFF, 1)
        ),
    )
    return RUNTIME.keys() | PAIRED.keys()

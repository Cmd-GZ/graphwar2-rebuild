//! Direct COFF entry probes for the supplied Windows x64 2.0.60 DLL.
//! Opt in with the supplied DLL and replay snapshot. See docs/06 §41.
#![cfg(all(target_os = "windows", target_arch = "x86_64"))]

use gw2_rebuild::graphwar_shot_calculator::GraphwarShotCalculator;
use gw2_rebuild::{math_function::MathFunction, Function, Token};
use std::ffi::c_void;
use std::fs;
use std::mem;
use std::os::windows::ffi::OsStrExt;
use std::ptr;

#[link(name = "crypt32")]
extern "system" {
    fn CryptHashCertificate2(
        algorithm: *const u16,
        flags: u32,
        reserved: *mut c_void,
        bytes: *const u8,
        len: u32,
        hash: *mut u8,
        size: *mut u32,
    ) -> i32;
}
#[link(name = "kernel32")]
extern "system" {
    fn LoadLibraryExW(path: *const u16, file: *mut c_void, flags: u32) -> *const u8;
}

fn image() -> *const u8 {
    let path = fs::canonicalize(".reference/windows/graphwarrust-2.0.60.dll").unwrap();
    let data = fs::read(&path).unwrap();
    let mut digest = [0u8; 32];
    let mut size = digest.len() as u32;
    let algorithm: Vec<_> = "SHA256\0".encode_utf16().collect();
    // SAFETY: inputs and the output buffer live through this synchronous Win32 call.
    let success = unsafe {
        CryptHashCertificate2(
            algorithm.as_ptr(),
            0,
            ptr::null_mut(),
            data.as_ptr(),
            data.len().try_into().unwrap(),
            digest.as_mut_ptr(),
            &mut size,
        )
    };
    assert_ne!(success, 0, "{}", std::io::Error::last_os_error());
    assert_eq!(size, 32);
    let digest: String = digest.iter().map(|b| format!("{b:02x}")).collect();
    assert_eq!(
        digest,
        "ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8"
    );
    let path: Vec<_> = path.as_os_str().encode_wide().chain([0]).collect();
    // SAFETY: use the pinned PE with an absolute path. Search only its directory and
    // the default DLL directories. Keep the mapping alive for the whole process.
    let image = unsafe { LoadLibraryExW(path.as_ptr(), ptr::null_mut(), 0x1100) };
    assert!(!image.is_null(), "{}", std::io::Error::last_os_error());
    image
}

// Original Vec<T> and String header. Only the image may grow or release its
// allocations. Never let a candidate Vec take ownership of a foreign pointer.
#[repr(C)]
struct Header {
    cap: usize,
    data: *mut u8,
    len: usize,
}

impl Header {
    fn empty() -> Self {
        Self {
            cap: 0,
            data: ptr::dangling_mut::<u64>().cast(),
            len: 0,
        }
    }

    fn borrowed(tokens: &[Token]) -> Self {
        Self {
            cap: tokens.len(),
            data: tokens.as_ptr().cast_mut().cast(),
            len: tokens.len(),
        }
    }

    fn check(&self) {
        assert!(self.len <= self.cap && self.cap <= 1 << 20);
        assert!(!self.data.is_null());
    }

    unsafe fn check_tokens(&self, tokens: &[Token]) {
        self.check();
        assert_eq!(self.len, tokens.len());
        for (i, token) in tokens.iter().enumerate() {
            let p = self.data.cast::<u64>().add(2 * i);
            assert_eq!(p.read(), token.tag() as u64);
            if let Token::CONST(value) = token {
                assert_eq!(p.add(1).read(), value.to_bits(), "constant {i}");
            }
        }
    }

    unsafe fn release(self, image: *const u8, width: usize, align: usize) {
        if self.cap != 0 {
            let dealloc: unsafe extern "C" fn(*mut u8, usize, usize) =
                mem::transmute(image.add(0x1e3160));
            dealloc(self.data, self.cap * width, align);
        }
    }
}

fn bits(s: &str) -> f64 {
    f64::from_bits(u64::from_str_radix(s.trim_start_matches("0x"), 16).unwrap())
}

fn decode(encoded: &str) -> MathFunction {
    let mut result = Vec::new();
    if encoded != "-" && !encoded.is_empty() {
        for t in encoded.split([',', ';']) {
            let (id, raw) = t.split_once(':').unwrap();
            let tag = Function::ALL[id.parse::<usize>().unwrap()];
            result.push(Token::from_parts(tag, bits(raw)));
        }
    }
    MathFunction::from_tokens(result)
}

// SAFETY: only call these internal Win64 ABIs on the pinned DLL. Inputs are
// complete readable headers. Outputs are distinct initially empty slots.
unsafe fn wrappers(base: *const u8) {
    let eval: unsafe extern "C" fn(*const Header, f64, f64, f64) -> f64 =
        mem::transmute(base.add(0x2f4f0));
    let simplify: unsafe extern "C" fn(*mut Header, *const Header) -> *mut Header =
        mem::transmute(base.add(0x2f520));
    let print: unsafe extern "C" fn(*mut Header, *const Header) -> *mut Header =
        mem::transmute(base.add(0x2f550));
    let offset: unsafe extern "C" fn(*const Header, *const [f64; 2], u8) -> f64 =
        mem::transmute(base.add(0x120410));
    let add: unsafe extern "C" fn(*mut Header, f64) = mem::transmute(base.add(0x2c920));
    let remove: unsafe extern "C" fn(*mut Header) = mem::transmute(base.add(0x2c9b0));
    let alloc: unsafe extern "C" fn(usize, usize) -> *mut u8 = mem::transmute(base.add(0x1e3150));

    let mut total = 0;
    for line in fs::read_to_string("fixtures/eval.tsv").unwrap().lines() {
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let f: Vec<_> = line.split('\t').collect();
        let function = decode(f[1]);
        let input = Header::borrowed(function.tokens());
        let (x, y, dy) = (bits(f[2]), bits(f[3]), bits(f[4]));
        let original = eval(&input, x, y, dy);
        assert_eq!(
            function.evaluate(x, y, dy).to_bits(),
            original.to_bits(),
            "{line}"
        );
        total += 1;
    }
    assert_eq!(total, 70);
    println!("evaluate: {total} exact values");

    let mut printed = 0;
    let mut folded = 0;
    let mut offsets = 0;
    let corpus = fs::read_to_string("fixtures/to_text.tsv").unwrap();
    // Incomplete subtrees may consume the appended constant themselves.
    let extra = [
        "-",
        "5:0",
        "6:0;0:0",
        "3:0;1:0",
        "0:0;1:0",
        "17:8000000000000000",
    ];
    for line in corpus
        .lines()
        .map(|row| row.split_once('\t').unwrap().0)
        .chain(extra)
    {
        let function = decode(line);
        let input = Header::borrowed(function.tokens());
        let mut text = Header::empty();
        let p = print(&mut text, &input);
        assert_eq!(p, ptr::addr_of_mut!(text));
        text.check();
        let rendered = function.to_string();
        assert_eq!(
            std::slice::from_raw_parts(text.data, text.len),
            rendered.as_bytes(),
            "{line}"
        );
        assert_eq!(text.cap, rendered.capacity(), "{line}");
        text.release(base, 1, 1);
        printed += 1;

        let mut reduced = Header::empty();
        let p = simplify(&mut reduced, &input);
        assert_eq!(p, ptr::addr_of_mut!(reduced));
        let simple = function.simplify().into_tokens();
        reduced.check_tokens(&simple);
        assert_eq!(reduced.cap, simple.capacity(), "{line}");
        reduced.release(base, 16, 8);
        folded += 1;

        for start in [[-0., -0.], [1.25, -3.0], [-4., 0.5]] {
            for flip in [false, true] {
                let original = offset(&input, &start, flip as u8);
                let rebuilt =
                    GraphwarShotCalculator::calculate_function_offset(&function, &start, flip);
                assert_eq!(
                    original.to_bits(),
                    rebuilt.to_bits(),
                    "{line}, start={start:?} flip={flip}"
                );
            }
        }

        let mut shifted = Header::empty();
        let mut candidate = function.clone();
        if !candidate.is_empty() {
            let n = candidate.len();
            let data = alloc(n * 16, 8);
            assert!(!data.is_null());
            ptr::copy_nonoverlapping(input.data, data, n * 16);
            shifted = Header {
                cap: n,
                data,
                len: n,
            };
        }
        for c in [3.125, -0.0, -17.0625] {
            add(&mut shifted, c);
            candidate.add_offset(c);
            shifted.check_tokens(candidate.tokens());
            assert_eq!(
                eval(&shifted, 2., 0., 0.).to_bits(),
                candidate.evaluate(2., 0., 0.).to_bits(),
                "offset {c} in {line}"
            );
            let storage = candidate.into_tokens();
            assert_eq!(shifted.cap, storage.capacity(), "{line}");
            candidate = MathFunction::from_tokens(storage);
            offsets += 1;
        }
        remove(&mut shifted);
        candidate.remove_offset();
        shifted.check_tokens(candidate.tokens());
        assert_eq!(shifted.cap, candidate.into_tokens().capacity());
        shifted.release(base, 16, 8);
    }
    assert_eq!(printed, 1032 + extra.len());
    println!("to_string: {printed}, simplify: {folded}, calculate_function_offset: {}, add_offset: {offsets}, remove_offset: {printed}", printed*6);
}

unsafe fn check_numeric(base: *const u8) {
    // The committed inputs also exercise the actual evaluator dispatch. The
    // imported MSVCRT on Wine can differ from the Windows host of the TSV.
    let eval: unsafe extern "C" fn(*const Token, f64, f64) -> f64 =
        mem::transmute(base.add(0x2cab0));
    let mut tested = 0;
    let mut recorded = std::collections::BTreeMap::new();
    let mut diffs = std::collections::BTreeMap::new();
    for line in fs::read_to_string("fixtures/windows_math_truth.tsv")
        .unwrap()
        .lines()
    {
        if line.starts_with('#') || line.starts_with("function\t") {
            continue;
        }
        let f: Vec<_> = line.split('\t').collect();
        let (op, b) = match f[0] {
            "pow" => (Token::POW, bits(f[3])),
            "sin" => (Token::SIN, 0.),
            "cos" => (Token::COS, 0.),
            "tan" => (Token::TAN, 0.),
            "log10" => (Token::LOG, 0.),
            "ln" => (Token::LN, 0.),
            "exp" => (Token::EXP, 0.),
            _ => panic!("{line}"),
        };
        let a = bits(f[1]);
        let expected = eval(&op, a, b);
        let got = MathFunction::evaluate_token(&op, a, b);
        if expected.to_bits() != bits(f[2]).to_bits() {
            *recorded.entry(f[0].to_owned()).or_insert(0) += 1;
        }
        if got.to_bits() != expected.to_bits() {
            let n = diffs.entry(f[0].to_owned()).or_insert(0);
            *n += 1;
            if *n <= 2 {
                println!(
                    "op {line} => original {:016x} rebuilt {:016x}",
                    expected.to_bits(),
                    got.to_bits()
                );
            }
        }
        tested += 1;
    }
    println!("evaluate_token: {tested} cases, archived vs runtime {recorded:?}, candidate vs runtime {diffs:?}");
    assert_eq!(tested, 30106);
    assert!(diffs.is_empty());
}

unsafe fn paths(base: *const u8) {
    use gw2_rebuild::graphwar_mode_manager::FunctionMode;
    let sample: unsafe extern "C" fn(*mut Header, f64, f64, *const Header, u8, f64, u8) =
        mem::transmute(base.add(0x11d000));
    let mut count = 0;
    let mut total = 0;
    let mut failures = 0;
    for line in fs::read_to_string("fixtures/path.tsv").unwrap().lines() {
        if line.starts_with('#') || line.is_empty() {
            continue;
        }
        let f: Vec<_> = line.split('\t').collect();
        let function = decode(f[6]);
        let input = Header::borrowed(function.tokens());
        let mut points = Header::empty();
        let flip = f[1] == "1";
        let mode = match f[2] {
            "0" => FunctionMode::NormalFunction,
            "1" => FunctionMode::DiffEqFunction,
            _ => panic!(),
        };
        let (x, y, step) = (bits(f[3]), bits(f[4]), bits(f[5]));
        sample(&mut points, x, y, &input, flip as u8, step, mode as u8);
        points.check();
        let candidate =
            GraphwarShotCalculator::calculate_function(&function, flip, mode, x, y, step);
        let original = std::slice::from_raw_parts(points.data.cast::<[u64; 2]>(), points.len);
        if (points.len, points.cap) != (candidate.len(), candidate.capacity())
            || !candidate
                .iter()
                .map(|(x, y)| [x.to_bits(), y.to_bits()])
                .eq(original.iter().copied())
        {
            if failures < 8 {
                println!(
                    "path {count} {id} len {} vs {} cap {} vs {}",
                    points.len,
                    candidate.len(),
                    points.cap,
                    candidate.capacity(),
                    id = f[0]
                );
            }
            failures += 1;
        }
        count += 1;
        total += points.len;
        points.release(base, 16, 8);
    }
    println!("calculate_function: {count} cases, {total} points, {failures} failures");
    assert_eq!(count, 224);
    assert_eq!(failures, 0);
}

fn control_word() -> u16 {
    let mut out = 0u16;
    // SAFETY: FNSTCW writes two bytes and leaves the floating point stack alone.
    unsafe { core::arch::asm!("fnstcw word ptr [{}]", in(reg) &mut out, options(nostack)) };
    out
}
fn set_control_word(word: u16) {
    // SAFETY: word lives through FLDCW, and both selected masks disable exceptions.
    unsafe { core::arch::asm!("fldcw word ptr [{}]", in(reg) &word, options(nostack)) };
}

fn replay_texts() -> std::collections::BTreeSet<String> {
    use std::io::Read;
    let dir = ".reference/replays/gw2-replays-snapshot/replays";
    let mut seen = std::collections::BTreeSet::new();
    for entry in fs::read_dir(dir).unwrap() {
        let path = entry.unwrap().path();
        let raw = fs::read(&path).unwrap();
        if !raw.starts_with(b"\x1f\x8b") {
            continue;
        }
        let mut text = String::new();
        flate2::read::GzDecoder::new(&raw[..])
            .read_to_string(&mut text)
            .unwrap();
        for line in text.lines().filter(|s| s.contains("\"FunctionInfo\"")) {
            let event: serde_json::Value = serde_json::from_str(line).unwrap();
            let Some(info) = event["event"]["FunctionInfo"].as_object() else {
                continue;
            };
            for key in ["function", "corrected_function"] {
                if let Some(s) = info
                    .get(key)
                    .and_then(|v| v.as_str())
                    .filter(|s| !s.is_empty())
                {
                    seen.insert(s.to_owned());
                }
            }
        }
    }
    seen
}

// Same inputs as tools/parse_matrix.py. Pass an owned String in the DLL's
// allocator. MathFunction::new consumes it even when no token is recognized.
unsafe fn parse_and_evaluate(base: *const u8, texts: &[String]) {
    let new: unsafe extern "C" fn(*mut Header, *mut Header) -> *mut Header =
        mem::transmute(base.add(0x2ead0));
    let eval: unsafe extern "C" fn(*const Header, f64, f64, f64) -> f64 =
        mem::transmute(base.add(0x2f4f0));
    let alloc: unsafe extern "C" fn(usize, usize) -> *mut u8 = mem::transmute(base.add(0x1e3150));
    let xyz = [
        (0., 0., 0.),
        (1., 0., 0.),
        (-2.5, 0., 0.),
        (std::f64::consts::PI, 0., 0.),
        (19., 0., 0.),
        (1e-8, 0., 0.),
        (2.25, 1.25, -0.5),
    ];
    let mut differences = 0;
    for (id, text) in texts.iter().enumerate() {
        let cap = text.len().max(1);
        let data = alloc(cap, 1);
        assert!(!data.is_null());
        ptr::copy_nonoverlapping(text.as_ptr(), data, text.len());
        let mut input = Header {
            cap,
            data,
            len: text.len(),
        };
        let mut out = Header::empty();
        let p = new(&mut out, &mut input);
        assert_eq!(p, ptr::addr_of_mut!(out));
        let parsed = MathFunction::new(text.clone());
        out.check_tokens(parsed.tokens());
        for (x, y, dy) in xyz {
            let expected = eval(&out, x, y, dy);
            let got = parsed.evaluate(x, y, dy);
            if expected.to_bits() != got.to_bits() {
                if differences < 6 {
                    println!(
                        "parsed {id} {text:?} at {x} expected {:016x} got {:016x}",
                        expected.to_bits(),
                        got.to_bits()
                    );
                }
                differences += 1;
            }
        }
        out.release(base, 16, 8);
    }
    println!(
        "parse: {} token streams, {} evaluations, {differences} differences",
        texts.len(),
        texts.len() * xyz.len()
    );
    assert_eq!(differences, 0);
}

#[test]
#[ignore = "requires the original x64 Windows DLL and frozen replay snapshot"]
fn original_windows_function_entries() {
    let base = image();
    let precedes: unsafe extern "C" fn(*const Token, *const Token) -> u8 =
        unsafe { mem::transmute(base.add(0x4a330)) };
    let mut earlier = 0;
    for i in Function::ALL {
        for j in Function::ALL {
            let a = Token::from_parts(i, -1.25);
            let b = Token::from_parts(j, 4.0);
            let result = unsafe { precedes(&a, &b) };
            assert_eq!(result, u8::from(a.precedes(&b)), "{a:?} vs {b:?}");
            earlier += usize::from(result);
        }
    }
    assert_eq!(earlier, 152);
    println!("precedes: 400 pairs, {earlier} true");
    let matrix: Vec<_> = fs::read_to_string("fixtures/parse_matrix.jsonl")
        .unwrap()
        .lines()
        .map(|s| {
            serde_json::from_str::<serde_json::Value>(s).unwrap()["text"]
                .as_str()
                .unwrap()
                .to_owned()
        })
        .collect();
    let replays: Vec<_> = replay_texts().into_iter().collect();
    println!("matrix {} replays {}", matrix.len(), replays.len());
    assert_eq!((matrix.len(), replays.len()), (7106, 16821));
    struct Restore(u16);
    impl Drop for Restore {
        fn drop(&mut self) {
            set_control_word(self.0);
        }
    }
    let _restore = Restore(control_word());
    for word in [0x037f, 0x027f] {
        println!("x87 {word:04x}");
        set_control_word(word);
        unsafe {
            wrappers(base);
            check_numeric(base);
            paths(base);
            parse_and_evaluate(base, &matrix);
            parse_and_evaluate(base, &replays);
        }
        assert_eq!(control_word(), word);
    }
}
